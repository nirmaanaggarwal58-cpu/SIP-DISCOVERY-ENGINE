"""
Disk cache for LLM calls.

Key = sha256(prompt + input payload + model). Reruns of a stage therefore cost
nothing and produce identical labels. Delete .cache/llm/ to force fresh calls.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import config as cfg  # config.py lives at the project root; run stages from there


def make_key(prompt: str, payload: Any, model: str = "") -> str:
    """Stable hash of everything that influences the model output."""
    blob = json.dumps(
        {"model": model or cfg.GEMINI_MODEL, "prompt": prompt, "payload": payload},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _path(key: str) -> Path:
    return cfg.CACHE_DIR / key[:2] / f"{key}.json"   # 2-char shard: keeps dirs small


def load(key: str) -> Any | None:
    """Return the cached value, or None on a miss."""
    path = _path(key)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def save(key: str, value: Any) -> None:
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def stats() -> dict[str, int]:
    """Cache size, useful for the README / cost story."""
    files = list(cfg.CACHE_DIR.rglob("*.json"))
    return {"entries": len(files), "bytes": sum(f.stat().st_size for f in files)}
