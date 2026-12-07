"""Общий дневной лимит запусков агента (защита квоты GigaChat)."""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from threading import Lock

_lock = Lock()


def daily_limit() -> int:
    raw = os.getenv("DAILY_RUN_LIMIT", "200").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 200


def _path(outbox_dir: Path) -> Path:
    return outbox_dir / "daily_quota.json"


def _today() -> str:
    return date.today().isoformat()


def _load(path: Path) -> dict:
    if not path.exists():
        return {"date": _today(), "used": 0}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"date": _today(), "used": 0}
    if data.get("date") != _today():
        return {"date": _today(), "used": 0}
    used = data.get("used", 0)
    try:
        used = int(used)
    except (TypeError, ValueError):
        used = 0
    return {"date": _today(), "used": max(0, used)}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def quota_status(outbox_dir: Path) -> dict:
    limit = daily_limit()
    with _lock:
        state = _load(_path(outbox_dir))
        used = state["used"]
    remaining = max(0, limit - used) if limit else 0
    return {
        "date": state["date"],
        "used": used,
        "limit": limit,
        "remaining": remaining,
        "exhausted": limit > 0 and used >= limit,
    }


def try_consume_run(outbox_dir: Path) -> dict:
    """Списать один запуск. Если лимит исчерпан — status.exhausted=True, used не меняется."""
    limit = daily_limit()
    with _lock:
        path = _path(outbox_dir)
        state = _load(path)
        used = state["used"]
        if limit > 0 and used >= limit:
            return {
                "ok": False,
                "date": state["date"],
                "used": used,
                "limit": limit,
                "remaining": 0,
                "exhausted": True,
            }
        state["used"] = used + 1
        _save(path, state)
        remaining = max(0, limit - state["used"]) if limit else 0
        return {
            "ok": True,
            "date": state["date"],
            "used": state["used"],
            "limit": limit,
            "remaining": remaining,
            "exhausted": False,
        }
