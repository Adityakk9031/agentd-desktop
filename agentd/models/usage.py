"""What the AI costs, counted where every call goes through: tokens per task, per day and per model.

Shown under each answer and on the Automations page. Prices differ and change, so this counts
tokens and leaves the money to the provider's own bill. Because an automation runs when nobody
is looking, automations stop for the day at a limit (AGENTD_DAILY_LIMIT, or the app's setting).

Kept in data/usage.json: numbers only, never any text.
"""

import json
import logging
import os
import threading
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from langchain_core.callbacks import BaseCallbackHandler

logger = logging.getLogger("agentd.models.usage")

DEFAULT_LIMIT = 2_000_000  # tokens a day at which automations stop; 0 = no limit
KEEP_DAYS = 62
_lock = threading.Lock()
_task: ContextVar[Optional[Dict[str, int]]] = ContextVar("agentd_usage", default=None)


def store_path() -> Path:
    return Path(os.getenv("AGENTD_USAGE_FILE") or Path("data") / "usage.json")


def _empty() -> Dict[str, int]:
    return {"calls": 0, "read": 0, "cached": 0, "written": 0}


def count_task() -> Dict[str, int]:
    """Start counting a task. What runs from here on, also in tasks it starts, adds to the result."""
    counted = _empty()
    _task.set(counted)
    return counted


def _load() -> Dict[str, Any]:
    try:
        data = json.loads(store_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("days"), dict) else {"days": {}}
    except (OSError, ValueError):
        return {"days": {}}


def _save(data: Dict[str, Any]) -> None:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temp, path)


def record(model: str, usage: Dict[str, Any]) -> None:
    """Add one call. usage: LangChain's usage_metadata, the same for every provider."""
    call = {"calls": 1, "read": int(usage.get("input_tokens") or 0), "written": int(usage.get("output_tokens") or 0),
            "cached": int((usage.get("input_token_details") or {}).get("cache_read") or 0)}
    task = _task.get()
    with _lock:
        if task is not None:
            for name, value in call.items():
                task[name] += value
        try:
            data = _load()
            today = data["days"].setdefault(f"{datetime.now():%Y-%m-%d}", {}).setdefault(model, _empty())
            for name, value in call.items():
                today[name] = today.get(name, 0) + value
            for old in sorted(data["days"])[:-KEEP_DAYS]:
                del data["days"][old]
            _save(data)
        except OSError as exc:  # counting must never stop the work
            logger.warning(f"Could not note the usage: {type(exc).__name__}")


class Counter(BaseCallbackHandler):
    """Put on every model that is built."""

    run_inline = True  # in the caller's own context, so the task is known

    def __init__(self, model: str):
        self.model = model

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        for generations in response.generations or []:
            for generation in generations:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None)
                if usage:
                    record(self.model, usage)


def _total(days: Dict[str, Any]) -> int:
    return sum(m.get("read", 0) + m.get("written", 0) for models in days.values() for m in models.values())


def limit() -> int:
    """Tokens a day at which automations stop. 0: none."""
    for value in (os.getenv("AGENTD_DAILY_LIMIT"), _load().get("limit")):
        try:
            if value not in (None, ""):
                return max(0, int(value))
        except (TypeError, ValueError):
            pass
    return DEFAULT_LIMIT


def set_limit(tokens: int) -> None:
    with _lock:
        _save({**_load(), "limit": max(0, int(tokens))})


def over_limit() -> bool:
    most = limit()
    return bool(most) and today() >= most


def today() -> int:
    day = f"{datetime.now():%Y-%m-%d}"
    return _total({day: _load()["days"].get(day, {})})


def summary() -> Dict[str, Any]:
    days = _load()["days"]
    month = {d: m for d, m in days.items() if d.startswith(f"{datetime.now():%Y-%m}")}
    models: Dict[str, int] = {}
    for used in month.values():
        for name, m in used.items():
            models[name] = models.get(name, 0) + m.get("read", 0) + m.get("written", 0)
    return {"today": today(), "month": _total(month), "models": dict(sorted(models.items(), key=lambda x: -x[1])), "limit": limit(),
            "fixed": bool(os.getenv("AGENTD_DAILY_LIMIT"))}
