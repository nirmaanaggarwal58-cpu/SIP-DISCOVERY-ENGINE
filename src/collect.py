"""
Stage 1 - collect public feedback.

One function per source, each independently wrapped so one dead source cannot
stop the run. Every source writes its own JSONL to data/raw/ and one row to
outputs/run_log.json.

Output schema (all 9 keys always present):
    id, source, date, rating, text, url, author_hash, product, thread_title

Usage:
    python -m src.collect --source all
    python -m src.collect --source youtube --limit 6
    python -m src.collect --dry-run

Anonymity: raw text stays local in data/raw/; usernames are already hashed here
with config.anon_id() so no later stage can leak them by accident.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from datetime import date, datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

import config as cfg
from src.logging_utils import get_logger, log_failure, log_run

log = get_logger("collect")

HEADERS = {"User-Agent": cfg.USER_AGENT, "Accept-Language": "en-IN,en;q=0.9"}


class SourceSkipped(Exception):
    """Raised when a source must not be collected (policy), not when it fails."""


# ===========================================================================
# Shared helpers
# ===========================================================================
def make_id(source: str, native_id: Any) -> str:
    """Stable id so re-runs overwrite rather than duplicate."""
    return hashlib.sha1(f"{source}:{native_id}".encode("utf-8")).hexdigest()[:16]


def clean_text(value: Any) -> str:
    """Collapse whitespace and strip HTML/zero-width junk."""
    if not value:
        return ""
    text = BeautifulSoup(str(value), "html.parser").get_text(" ")
    text = text.replace("\u200b", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def iso_date(value: Any) -> str | None:
    """Best-effort ISO date (YYYY-MM-DD) from datetime / epoch / string."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).date().isoformat()
    if isinstance(value, (datetime, date)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    return str(value)[:10]


def make_row(
    *,
    source: str,
    native_id: Any,
    text: Any,
    url: str,
    date_value: Any = None,
    author: str | None = None,
    rating: Any = None,
    product: str = "",
    thread_title: str | None = None,
) -> dict[str, Any]:
    """Build one record in the exact schema every downstream stage expects."""
    return {
        "id": make_id(source, native_id),
        "source": source,
        "date": iso_date(date_value),
        "rating": int(rating) if rating not in (None, "") else None,
        "text": clean_text(text),
        "url": url,
        "author_hash": cfg.anon_id(author) if author else None,
        "product": product,
        "thread_title": clean_text(thread_title) or None,
    }


def polite_sleep(seconds: float | None = None) -> None:
    """Never hammer a public endpoint."""
    time.sleep(seconds if seconds is not None else cfg.REQUEST_DELAY_SECONDS)


def http_get(url: str, *, params: dict | None = None, headers: dict | None = None,
             timeout: int | None = None) -> requests.Response:
    """
    GET with polite retries. 403/404 fail fast (retrying a block is rude and
    pointless); 5xx and connection errors back off and retry.
    """
    last: Exception | None = None
    for attempt in range(cfg.MAX_RETRIES):
        try:
            resp = requests.get(
                url,
                params=params,
                headers={**HEADERS, **(headers or {})},
                timeout=timeout or cfg.REQUEST_TIMEOUT_SECONDS,
            )
            if resp.status_code in (403, 404, 410):
                resp.raise_for_status()
            if resp.status_code >= 500:
                raise requests.HTTPError(f"{resp.status_code} server error", response=resp)
            resp.raise_for_status()
            return resp
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (403, 404, 410):
                raise
            last = exc
        except requests.RequestException as exc:
            last = exc
        polite_sleep(cfg.REQUEST_DELAY_SECONDS * (attempt + 1))
    raise last or RuntimeError(f"GET failed: {url}")


def robots_ok(url: str) -> bool:
    """Check robots.txt before scraping HTML. Unknown = allow (JSON APIs)."""
    try:
        parts = urlparse(url)
        rp = RobotFileParser()
        rp.set_url(f"{parts.scheme}://{parts.netloc}/robots.txt")
        rp.read()
        return rp.can_fetch(cfg.USER_AGENT, url)
    except Exception as exc:  # unreachable robots.txt should not kill the run
        log.warning("robots check failed for %s (%s) - allowing", url, exc)
        return True


def write_jsonl(source: str, rows: list[dict[str, Any]]) -> int:
    """
    Write rows to data/raw/<source>.jsonl, dropping duplicates by id and by
    normalized text. Overwrites the file so a re-run is idempotent.
    """
    cfg.ensure_dirs()
    seen_ids: set[str] = set()
    seen_text: set[str] = set()
    kept: list[dict[str, Any]] = []
    for row in rows:
        if len(row.get("text") or "") < 15:
            continue
        text_key = hashlib.sha1(row["text"].lower().encode("utf-8")).hexdigest()
        if row["id"] in seen_ids or text_key in seen_text:
            continue
        seen_ids.add(row["id"])
        seen_text.add(text_key)
        kept.append(row)

    path = cfg.DATA_RAW / f"{source}.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for row in kept:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    log.info("wrote %s rows -> %s", len(kept), path.name)
    return len(kept)


# ===========================================================================
# 1. Google Play
# ===========================================================================
def collect_playstore(limit: int | None = None) -> tuple[list[dict], str]:
    from google_play_scraper import Sort, reviews

    newest_cap = limit or cfg.PLAYSTORE_NEWEST
    bucket_cap = min(limit or cfg.PLAYSTORE_RATING_BUCKET, cfg.PLAYSTORE_RATING_BUCKET)
    rows: list[dict] = []
    per_app: list[str] = []

    for app_name, ids in cfg.APPS.items():
        package = ids.get("play")
        if not package:
            per_app.append(f"{app_name}: no package id")
            continue
        app_rows = 0
        try:
            # (a) newest reviews - the unbiased baseline
            got, _ = reviews(package, lang="en", country="in",
                             sort=Sort.NEWEST, count=newest_cap)
            for rev in got:
                rows.append(make_row(
                    source="playstore",
                    native_id=rev.get("reviewId"),
                    text=rev.get("content"),
                    rating=rev.get("score"),
                    date_value=rev.get("at"),
                    author=rev.get("userName"),
                    url=f"https://play.google.com/store/apps/details?id={package}",
                    product=app_name,
                ))
                app_rows += 1

            # (b) explicit 1-3 star buckets - otherwise the "newest" feed is
            # dominated by 4-5 star reviews and the drop-off signal disappears
            for star in (1, 2, 3):
                got_s, _ = reviews(package, lang="en", country="in",
                                   sort=Sort.NEWEST, count=bucket_cap,
                                   filter_score_with=star)
                for rev in got_s:
                    rows.append(make_row(
                        source="playstore",
                        native_id=rev.get("reviewId"),
                        text=rev.get("content"),
                        rating=rev.get("score"),
                        date_value=rev.get("at"),
                        author=rev.get("userName"),
                        url=f"https://play.google.com/store/apps/details?id={package}",
                        product=app_name,
                    ))
                    app_rows += 1
                polite_sleep(0.5)
            per_app.append(f"{app_name} {app_rows}")
        except Exception as exc:
            per_app.append(f"{app_name} FAILED ({type(exc).__name__})")
            log.warning("playstore %s failed: %s", app_name, exc)

    return rows, ", ".join(per_app)


# ===========================================================================
# 2. Apple App Store (public iTunes RSS JSON)
# ===========================================================================
def resolve_appstore_id(app_name: str) -> tuple[str | None, str | None]:
    """Look up the numeric App Store id via the public iTunes search API."""
    try:
        resp = http_get(
            "https://itunes.apple.com/search",
            params={"term": app_name, "country": "in", "entity": "software", "limit": 5},
        )
        needle = app_name.lower().split()[0]
        for hit in resp.json().get("results", []):
            if needle in (hit.get("trackName") or "").lower():
                return str(hit["trackId"]), hit.get("trackName")
    except Exception as exc:
        log.warning("appstore id lookup failed for %s: %s", app_name, exc)
    return None, None


def collect_appstore(limit: int | None = None) -> tuple[list[dict], str]:
    max_pages = cfg.APPSTORE_MAX_PAGES
    rows: list[dict] = []
    per_app: list[str] = []

    for app_name, ids in cfg.APPS.items():
        app_id, store_name = ids.get("appstore") or "", None
        if not app_id:
            app_id, store_name = resolve_appstore_id(app_name)
        if not app_id:
            per_app.append(f"{app_name}: id unresolved")
            continue

        app_rows = 0
        for page in range(1, max_pages + 1):
            url = (f"https://itunes.apple.com/in/rss/customerreviews/"
                   f"page={page}/id={app_id}/sortby=mostrecent/json")
            try:
                entries = http_get(url).json().get("feed", {}).get("entry", [])
            except Exception as exc:
                per_app.append(f"{app_name} stopped p{page} ({type(exc).__name__})")
                break
            if isinstance(entries, dict):     # single-entry feeds are dicts
                entries = [entries]
            if not entries:
                break
            for entry in entries:
                if "im:rating" not in entry:  # first entry is app metadata
                    continue
                rows.append(make_row(
                    source="appstore",
                    native_id=entry.get("id", {}).get("label"),
                    text=entry.get("content", {}).get("label"),
                    rating=entry.get("im:rating", {}).get("label"),
                    date_value=entry.get("updated", {}).get("label"),
                    author=entry.get("author", {}).get("name", {}).get("label"),
                    url=f"https://apps.apple.com/in/app/id{app_id}",
                    product=app_name,
                    thread_title=entry.get("title", {}).get("label"),
                ))
                app_rows += 1
            polite_sleep(1.0)
            if limit and app_rows >= limit:
                break
        per_app.append(f"{app_name} {app_rows}")

    note = ", ".join(per_app)
    if not rows:
        note += " | Apple RSS returned no reviews (endpoint is often empty for IN)"
    return rows, note


# ===========================================================================
# 3. Reddit - intentionally NOT collected
# ===========================================================================
REDDIT_LIMITATION = "reddit: blocked - API policy restriction, documented limitation"


def collect_reddit(limit: int | None = None) -> tuple[list[dict], str]:
    """
    Reddit is excluded by policy.

    No OAuth client, no public .json fallback, no scraping mirror, no
    third-party archive: the rule is to document a blocked source and move on,
    never to work around the block. YouTube volume was expanded to compensate.
    """
    raise SourceSkipped(REDDIT_LIMITATION)


# ===========================================================================
# 4. YouTube (Data API v3 if key, else yt-dlp)
# ===========================================================================
def _youtube_via_api(limit: int | None = None) -> tuple[list[dict], str]:
    """Key-based path: search queries + channels, up to YOUTUBE_MAX_COMMENTS."""
    max_videos = limit or cfg.YOUTUBE_MAX_VIDEOS
    rows: list[dict] = []
    videos: dict[str, str] = {}

    def search(**params: Any) -> list[dict]:
        return http_get(
            "https://www.googleapis.com/youtube/v3/search",
            params={"key": cfg.YOUTUBE_API_KEY, "part": "snippet",
                    "type": "video", "regionCode": "IN",
                    "relevanceLanguage": "en", "maxResults": 5, **params},
        ).json().get("items", [])

    for query in cfg.YOUTUBE_QUERIES:
        for item in search(q=query):
            vid = item.get("id", {}).get("videoId")
            if vid and len(videos) < max_videos:
                videos.setdefault(vid, item["snippet"]["title"])
        polite_sleep()

    # channels: resolve name -> channelId, then ask that channel for SIP videos
    for channel in cfg.YOUTUBE_CHANNELS:
        try:
            found = http_get(
                "https://www.googleapis.com/youtube/v3/search",
                params={"key": cfg.YOUTUBE_API_KEY, "part": "snippet",
                        "type": "channel", "q": channel, "maxResults": 1},
            ).json().get("items", [])
            channel_id = found[0]["id"]["channelId"] if found else None
        except Exception as exc:
            log.warning("youtube channel lookup %s failed: %s", channel, exc)
            channel_id = None
        if not channel_id:
            continue
        for item in search(channelId=channel_id, q="SIP for beginners", maxResults=3):
            vid = item.get("id", {}).get("videoId")
            if vid and len(videos) < max_videos:
                videos.setdefault(vid, item["snippet"]["title"])
        polite_sleep()

    for vid, title in videos.items():
        token, count = None, 0
        while count < cfg.YOUTUBE_MAX_COMMENTS:
            try:
                resp = http_get(
                    "https://www.googleapis.com/youtube/v3/commentThreads",
                    params={
                        "key": cfg.YOUTUBE_API_KEY, "part": "snippet",
                        "videoId": vid, "maxResults": 100,
                        "order": "relevance", "textFormat": "plainText",
                        **({"pageToken": token} if token else {}),
                    },
                )
            except Exception as exc:
                log.warning("youtube comments %s failed: %s", vid, exc)
                break
            data = resp.json()
            for item in data.get("items", []):
                sn = item["snippet"]["topLevelComment"]["snippet"]
                rows.append(make_row(
                    source="youtube",
                    native_id=item["id"],
                    text=sn.get("textDisplay"),
                    date_value=sn.get("publishedAt"),
                    author=sn.get("authorDisplayName"),
                    url=f"https://www.youtube.com/watch?v={vid}&lc={item['id']}",
                    product=cfg.TARGET_APP,
                    thread_title=title,
                ))
                count += 1
            token = data.get("nextPageToken")
            if not token:
                break
            polite_sleep()
        polite_sleep()

    return rows, f"api v3, {len(videos)} videos"


def _yt_search(ydl: Any, query: str, n: int) -> list[tuple[str, str]]:
    """yt-dlp search, returns [(video_id, title)]."""
    info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
    return [(e.get("id"), e.get("title") or "") for e in (info or {}).get("entries", []) or []
            if e.get("id")]


def _yt_channel_videos(ydl: Any, channel_name: str, query: str, n: int
                       ) -> list[tuple[str, str]]:
    """
    Videos matching `query` from one specific channel.

    Channel `/search` tabs are unreliable (some channels don't have one, and
    handle URLs 404), so we search and then keep only results whose channel
    name matches. Fallback: that channel's /videos tab, SIP-titled videos first.
    """
    tokens = [t.lower() for t in re.findall(r"[A-Za-z]+", channel_name) if len(t) > 3]
    try:
        info = ydl.extract_info(f"ytsearch{max(n * 4, 8)}:{channel_name} {query}",
                                download=False)
        entries = [e for e in (info or {}).get("entries", []) or [] if e.get("id")]
    except Exception as exc:
        log.warning("channel search %s failed: %s", channel_name, exc)
        return []

    matched = [e for e in entries
               if any(t in (e.get("channel") or e.get("uploader") or "").lower()
                      for t in tokens)]
    if matched:
        return [(e["id"], e.get("title") or "") for e in matched[:n]]

    # Fallback: go straight to the channel's uploads.
    channel_url = entries[0].get("channel_url") if entries else None
    if not channel_url:
        return []
    try:
        tab = ydl.extract_info(f"{channel_url}/videos", download=False)
        vids = [e for e in (tab or {}).get("entries", []) or [] if e.get("id")]
        sip = [e for e in vids if "sip" in (e.get("title") or "").lower()]
        return [(e["id"], e.get("title") or "") for e in (sip or vids)[:n]]
    except Exception as exc:
        log.warning("channel uploads %s failed: %s", channel_name, exc)
        return []


def _youtube_via_ytdlp(limit: int | None = None) -> tuple[list[dict], str]:
    """No API key: search queries + channels, skip low-signal videos."""
    import yt_dlp

    max_videos = limit or cfg.YOUTUBE_MAX_VIDEOS
    rows: list[dict] = []
    videos: dict[str, str] = {}

    search_opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                   "extract_flat": "in_playlist", "socket_timeout": 30}
    with yt_dlp.YoutubeDL(search_opts) as ydl:
        for query in cfg.YOUTUBE_QUERIES:
            for vid, title in _yt_search(ydl, query, cfg.YOUTUBE_VIDEOS_PER_QUERY):
                if len(videos) < max_videos:
                    videos.setdefault(vid, title)
            polite_sleep()

        for channel in cfg.YOUTUBE_CHANNELS:
            for vid, title in _yt_channel_videos(
                    ydl, channel, "SIP for beginners", cfg.YOUTUBE_VIDEOS_PER_CHANNEL):
                if len(videos) < max_videos:
                    videos.setdefault(vid, title)
            polite_sleep()

    log.info("youtube candidates: %s", len(videos))

    # Pass 1: light metadata check so we can honour the >=100 comments rule
    # without paying for a full comment download on dead videos.
    keep: list[tuple[str, str]] = []
    too_small = 0
    for vid, title in videos.items():
        try:
            with yt_dlp.YoutubeDL({**search_opts, "extract_flat": False}) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}",
                                        download=False)
            count = (info or {}).get("comment_count")
        except Exception as exc:
            log.warning("youtube metadata %s failed: %s", vid, exc)
            continue
        if isinstance(count, int) and count < cfg.YOUTUBE_MIN_COMMENTS:
            too_small += 1
            continue
        keep.append((vid, title))
        polite_sleep(0.5)

    comment_opts = {
        "quiet": True, "no_warnings": True, "skip_download": True,
        "getcomments": True, "socket_timeout": 30,
        "extractor_args": {"youtube": {
            "comment_sort": ["top"],
            # max_comments,max_parents,max_replies,max_replies_per_thread
            "max_comments": [f"{cfg.YOUTUBE_MAX_COMMENTS},{cfg.YOUTUBE_MAX_COMMENTS},0,0"],
        }},
    }
    for vid, title in keep:
        log.info("yt-dlp comments: %s", vid)
        try:
            with yt_dlp.YoutubeDL(comment_opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}",
                                        download=False)
        except Exception as exc:
            log.warning("yt-dlp comments %s failed: %s", vid, exc)
            polite_sleep()
            continue
        kept_here = 0
        for c in (info or {}).get("comments", []) or []:
            if c.get("parent") != "root":     # top-level only
                continue
            if kept_here >= cfg.YOUTUBE_MAX_COMMENTS:
                break
            rows.append(make_row(
                source="youtube",
                native_id=c.get("id"),
                text=c.get("text"),
                date_value=c.get("timestamp"),
                author=c.get("author"),
                url=f"https://www.youtube.com/watch?v={vid}&lc={c.get('id')}",
                product=cfg.TARGET_APP,
                thread_title=title,
            ))
            kept_here += 1
        polite_sleep()

    note = (f"yt-dlp, {len(keep)}/{len(videos)} videos "
            f"({too_small} skipped <{cfg.YOUTUBE_MIN_COMMENTS} comments)")
    return rows, note


def collect_youtube(limit: int | None = None) -> tuple[list[dict], str]:
    if cfg.YOUTUBE_API_KEY:
        return _youtube_via_api(limit)
    return _youtube_via_ytdlp(limit)


# ===========================================================================
# 5. Forums (Discourse JSON: TradingQ&A, ValuePickr; Quora skipped)
# ===========================================================================
FORUM_SITES = {
    "tradingqna": "https://tradingqna.com",
    "valuepickr": "https://forum.valuepickr.com",
    # Quora is intentionally absent: it blocks scripted access and its ToS
    # forbids scraping. Skipped rather than circumvented.
}


def _discourse_topic_text(base: str, topic_id: int) -> tuple[str | None, str | None]:
    """Fetch a topic and return (title, first-post text)."""
    data = http_get(f"{base}/t/{topic_id}.json").json()
    posts = data.get("post_stream", {}).get("posts", [])
    if not posts:
        return data.get("title"), None
    return data.get("title"), clean_text(posts[0].get("cooked"))


def collect_forums(limit: int | None = None) -> tuple[list[dict], str]:
    max_topics = limit or cfg.FORUM_MAX_TOPICS
    rows: list[dict] = []
    per_site: list[str] = []

    for site, base in FORUM_SITES.items():
        if not robots_ok(f"{base}/"):
            per_site.append(f"{site}: robots disallow")
            continue
        found: dict[int, dict] = {}
        for query in cfg.FORUM_QUERIES:
            try:
                payload = http_get(f"{base}/search.json", params={"q": query}).json()
            except Exception as exc:
                log.warning("%s search '%s' failed: %s", site, query, exc)
                continue
            for post in payload.get("posts", []):
                found.setdefault(post.get("topic_id"), post)
            polite_sleep()

        site_rows = 0
        for topic_id, post in list(found.items())[:max_topics]:
            title, body = post.get("blurb"), None
            try:
                title, body = _discourse_topic_text(base, topic_id)
            except Exception as exc:
                log.warning("%s topic %s failed: %s", site, topic_id, exc)
            rows.append(make_row(
                source="forums",
                native_id=f"{site}-{topic_id}",
                text=body or post.get("blurb"),
                url=f"{base}/t/{topic_id}",
                date_value=post.get("created_at"),
                author=post.get("username"),
                product=cfg.TARGET_APP,
                thread_title=title,
            ))
            site_rows += 1
            polite_sleep()
        per_site.append(f"{site} {site_rows}")

    per_site.append("quora skipped (ToS)")
    return rows, ", ".join(per_site)


# ===========================================================================
# Runner
# ===========================================================================
COLLECTORS: dict[str, Callable[..., tuple[list[dict], str]]] = {
    "playstore": collect_playstore,
    "appstore": collect_appstore,
    "reddit": collect_reddit,
    "youtube": collect_youtube,
    "forums": collect_forums,
}


def missing_keys() -> dict[str, str]:
    """Which sources are degraded because a credential is absent."""
    gaps: dict[str, str] = {}
    if not cfg.GEMINI_API_KEY:
        gaps["label (later)"] = "GEMINI_API_KEY missing"
    if not cfg.YOUTUBE_API_KEY:
        gaps["youtube"] = "YOUTUBE_API_KEY missing -> using yt-dlp fallback (no key required)"
    return gaps


def run_source(name: str, limit: int | None = None) -> dict[str, Any]:
    """Run one collector, log the outcome, never raise."""
    started = time.time()
    log.info("collecting: %s", name)
    try:
        rows, notes = COLLECTORS[name](limit)
        written = write_jsonl(name, rows)
        log_run("collect", name, rows_in=len(rows), rows_out=written, notes=notes)
        return {"source": name, "status": "ok", "fetched": len(rows),
                "written": written, "notes": notes, "seconds": time.time() - started}
    except SourceSkipped as exc:
        # Documented limitation, not a failure and not a work item.
        log_run("collect", name, rows_in=0, rows_out=0, status="skipped", notes=str(exc))
        return {"source": name, "status": "skipped", "fetched": 0, "written": 0,
                "notes": str(exc), "seconds": time.time() - started}
    except Exception as exc:
        log_failure("collect", name, exc)
        return {"source": name, "status": "failed", "fetched": 0, "written": 0,
                "notes": str(exc)[:120], "seconds": time.time() - started}


def print_table(results: list[dict[str, Any]]) -> None:
    headers = ("SOURCE", "STATUS", "FETCHED", "WRITTEN", "TIME", "NOTES")
    widths = (12, 8, 8, 8, 7, 62)
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    print("\n" + line)
    print("-" * len(line))
    for r in results:
        cells = (r["source"], r["status"], str(r["fetched"]), str(r["written"]),
                 f"{r['seconds']:.0f}s", r["notes"])
        print("  ".join(c[:w].ljust(w) for c, w in zip(cells, widths)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect public feedback for discovery.")
    parser.add_argument("--source", default="all",
                        choices=["all", *COLLECTORS.keys()],
                        help="which collector to run (default: all)")
    parser.add_argument("--limit", type=int, default=None,
                        help="override per-source cap (mainly for smoke tests)")
    parser.add_argument("--dry-run", action="store_true",
                        help="show what would run and which keys are missing")
    args = parser.parse_args()

    cfg.ensure_dirs()
    gaps = missing_keys()
    print("Target:", cfg.PRODUCT_NAME, "| competitors:",
          ", ".join(k for k in cfg.APPS if k != cfg.PRODUCT_NAME))
    if gaps:
        print("Credential gaps:")
        for source, note in gaps.items():
            print(f"  - {source}: {note}")

    names = list(COLLECTORS) if args.source == "all" else [args.source]
    if args.dry_run:
        print("\nWould run:", ", ".join(names))
        return

    results = [run_source(name, args.limit) for name in names]
    print_table(results)

    total = sum(r["written"] for r in results)
    print(f"\nTotal rows written: {total}")


if __name__ == "__main__":
    main()
