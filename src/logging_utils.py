"""
Logging helpers.

Two jobs:
  1. log_run()  -> appends one row per stage to outputs/run_log.json.
                   This is the Evidence Log feed, so every stage must call it,
                   including stages that fail or return zero rows.
  2. get_logger() -> normal console/file logging for humans.

Row schema (first five keys are required):
    stage, source, rows_in, rows_out, timestamp,
    status ("ok" | "failed" | "skipped"), notes, error
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config as cfg  # config.py lives at the project root; run stages from there

# Guards against two collectors writing the log at the same time in one process.
_LOCK = threading.Lock()

# Console + file logging is configured once per process.
_LOGGING_READY = False


def _utc_now() -> str:
    """ISO-8601 UTC, e.g. 2026-11-03T10:22:31Z (sortable, timezone-explicit)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# --------------------------------------------------------------------------
# Run log
# --------------------------------------------------------------------------
def read_run_log(path: Path | None = None) -> list[dict[str, Any]]:
    """Return the current run log as a list. Never raises on a corrupt/missing file."""
    path = path or cfg.RUN_LOG_PATH
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        # A broken log should not kill the pipeline; keep it for inspection.
        try:
            path.replace(path.with_suffix(".corrupt.json"))
        except OSError:
            pass
        return []


def _write_run_log(rows: list[dict[str, Any]], path: Path) -> None:
    """Atomic write: temp file in the same dir, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def log_run(
    stage: str,
    source: str,
    rows_in: int = 0,
    rows_out: int = 0,
    status: str = "ok",
    notes: str = "",
    error: str = "",
    path: Path | None = None,
) -> dict[str, Any]:
    """
    Append one Evidence Log row and return it.

    stage   : pipeline step, e.g. "collect", "clean", "label"
    source  : where data came from, e.g. "reddit", "playstore", "all"
    status  : "ok" | "failed" | "skipped"
    """
    path = path or cfg.RUN_LOG_PATH
    row: dict[str, Any] = {
        "stage": stage,
        "source": source,
        "rows_in": int(rows_in),
        "rows_out": int(rows_out),
        "timestamp": _utc_now(),
        "status": status,
    }
    if notes:
        row["notes"] = notes
    if error:
        row["error"] = error

    with _LOCK:
        rows = read_run_log(path)
        rows.append(row)
        _write_run_log(rows, path)

    logging.getLogger("discovery").info(
        "[%s/%s] in=%s out=%s status=%s %s", stage, source, rows_in, rows_out, status, notes
    )
    return row


def log_failure(
    stage: str, source: str, error: Exception | str, rows_in: int = 0, path: Path | None = None
) -> dict[str, Any]:
    """Log a source/stage failure and continue. Never re-raises."""
    return log_run(
        stage=stage,
        source=source,
        rows_in=rows_in,
        rows_out=0,
        status="failed",
        error=str(error)[:500],
        path=path,
    )


# --------------------------------------------------------------------------
# Human logging
# --------------------------------------------------------------------------
def get_logger(name: str = "discovery") -> logging.Logger:
    """Logger that writes to stdout and outputs/logs/run.log."""
    global _LOGGING_READY
    logger = logging.getLogger(name)
    if _LOGGING_READY:
        return logger

    cfg.LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s", "%H:%M:%S")

    console = logging.StreamHandler(sys.stdout)   # stdout keeps PowerShell quiet
    console.setFormatter(fmt)
    logger.addHandler(console)

    file_handler = logging.FileHandler(cfg.LOG_DIR / "run.log", encoding="utf-8")
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    logger.propagate = False
    _LOGGING_READY = True
    return logger
