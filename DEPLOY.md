# Deploy to Streamlit Community Cloud

The app is `app/explorer.py` (Tab 1 "Explorer", Tab 2 "Ask the Data"). It reads
`data/labeled/extracted.jsonl` and `outputs/insights.md` from the repo, so the
only secret it needs is `GEMINI_API_KEY` (Tab 2 only — Tab 1 works without it).

## 1. Commit the project to git

```powershell
cd "C:\Users\Nirmaan aggarwal\discovery-engine"
git init
git add .
git commit -m "SIP discovery engine: collect, clean, extract, eval, synthesize, explorer app"
```

`.gitignore` already excludes `.env` (the API key), `.venv/`, raw dumps and
checkpoints. It *includes* `data/labeled/extracted.jsonl` (1.9 MB, the app's
data) and `outputs/insights.md` on purpose.

> Privacy note: `extracted.jsonl` contains verbatim quotes from public
> reviews/comments, anonymised via a salted hash. They are public already, but
> republishing them in a public repo is a judgement call — use a **private**
> GitHub repo if unsure (Streamlit Cloud deploys private repos too).

## 2. Create the GitHub repo and push

1. Go to <https://github.com/new>, name it (e.g. `sip-discovery-engine`),
   Public or Private, **do not** initialise with README.
2. Back in PowerShell:

```powershell
git branch -M main
git remote add origin https://github.com/<your-username>/sip-discovery-engine.git
git push -u origin main
```

First push opens a GitHub sign-in window (Git Credential Manager) — authorise it.
If `git` is missing: `winget install Git.Git`.

## 3. Deploy on Streamlit Cloud

1. Go to <https://share.streamlit.io> → **Sign in with GitHub** (same account).
2. **Create app** → **Deploy a public app from GitHub** (works for private repos too).
3. Fill in:
   - Repository: `<your-username>/sip-discovery-engine`
   - Branch: `main`
   - Main file path: `app/explorer.py`
   - (Advanced) Python version: 3.11 — default 3.12 also works
4. **Deploy.** First build installs `requirements.txt` (~5–10 min, one-time).
5. Open the URL it gives you (`https://<app-name>.streamlit.app`).

## 4. Add the Gemini secret

1. On the app page: **⋯ menu → Settings → Secrets**.
2. Paste:

```toml
GEMINI_API_KEY = "your-key-here"
```

3. Save — the app reboots. `config.require_api_key()` reads `st.secrets`
   automatically (see `config.py`); `.env` is never needed on Cloud.

Tab 2 now answers questions. Tab 1 needs no key and works immediately.

## 5. Everyday updates

```powershell
git add .
git commit -m "update"
git push
```

Streamlit Cloud auto-redeploys on every push (~2 min).

## Caveats

- The Cloud container gets a **fresh disk**, so the LLM answer cache in
  `data/labeled/cache/` only persists if committed; new questions bill fresh
  quota. Same free-tier limits as local: per-model per-day caps.
- The "Ask the Data" tab is capped at 10 questions per browser session, so a
  public URL cannot drain your quota quickly.
- Keep `ANON_SALT` out of secrets unless you plan to re-collect from the app
  (you shouldn't — collection is a local, one-time job).
