"""
Single entry point for every LLM call in the pipeline.

Provider: Google Gemini (google-generativeai) only. All calls are cached on disk
by sha256(prompt + payload + model), so reruns cost nothing.

    from src.llm import call_json
    result = call_json(PROMPT, {"items": batch})
"""

from __future__ import annotations

import json
import re
import time
import warnings
from typing import Any

warnings.filterwarnings("ignore", message=".*google.generativeai.*")
warnings.filterwarnings("ignore", message=".*google-genai.*")

import config as cfg
from src import cache
from src.logging_utils import get_logger

log = get_logger("llm")

_last_call_at = 0.0


def _strip_fences(text: str) -> str:
    """Models sometimes wrap JSON in ```json fences despite JSON mode."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _throttle() -> None:
    """Stay under the provider's requests/minute budget."""
    global _last_call_at
    min_gap = 60.0 / max(cfg.LLM_REQUESTS_PER_MINUTE, 1)
    wait = min_gap - (time.time() - _last_call_at)
    if wait > 0:
        time.sleep(wait)
    _last_call_at = time.time()


def _call_gemini(prompt: str, body: str, model_name: str) -> str:
    import google.generativeai as genai

    genai.configure(api_key=cfg.require_api_key())
    model = genai.GenerativeModel(
        model_name,
        generation_config={
            "temperature": cfg.LLM_TEMPERATURE,
            "max_output_tokens": cfg.LLM_MAX_TOKENS,
            "response_mime_type": "application/json",
        },
    )
    resp = model.generate_content(
        f"{prompt}\n\nINPUT:\n{body}",
        request_options={"timeout": cfg.LLM_TIMEOUT_SECONDS},
    )
    return resp.text


def call_json(prompt: str, payload: Any, model: str | None = None,
              use_cache: bool = True, retries: int = 3) -> dict[str, Any]:
    """Call Gemini and return parsed JSON. Cached by prompt+payload+model."""
    model_name = model or cfg.llm_model()
    key = cache.make_key(prompt, payload, model_name)

    if use_cache and cfg.LLM_CACHE_ENABLED:
        hit = cache.load(key)
        if hit is not None:
            return hit

    body = json.dumps(payload, ensure_ascii=False)
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            _throttle()
            raw = _call_gemini(prompt, body, model_name)
            result = json.loads(_strip_fences(raw))
            if use_cache and cfg.LLM_CACHE_ENABLED:
                cache.save(key, result)
            return result
        except Exception as exc:          # network, 429, malformed JSON
            last_exc = exc
            backoff = 5 * (2 ** attempt)
            log.warning("LLM call failed (%s: %s), retry in %ss",
                        type(exc).__name__, str(exc)[:120], backoff)
            time.sleep(backoff)

    raise RuntimeError(f"LLM call failed after {retries} attempts: {last_exc}")
