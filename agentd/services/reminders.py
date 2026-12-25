"""Reminders and timers said in one sentence, understood without an AI: free, at once, and also by voice.

"Remind me in 20 minutes to drink water", "remind me tomorrow at 9 am to call Raju", "set a timer for
ten minutes", "10 minute baad yaad dilana dawai leni hai". Anything less plain goes to the agent, which
can set reminders too.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
            "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "twenty five": 25, "thirty": 30, "forty": 40, "forty five": 45,
            "fifty": 50, "sixty": 60, "ninety": 90, "half an": 0.5, "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
            "das": 10, "pandrah": 15, "bees": 20, "tees": 30, "aadhe": 0.5}
_COUNT = r"(?P<count>\d{1,4}|" + "|".join(sorted((n.replace(" ", "[ -]") for n in _NUMBERS), key=len, reverse=True)) + r")"
_UNIT = r"(?P<unit>second|sec|minute|min|hour|hr|day|ghante|ghanta|din)s?"
_IN = rf"in {_COUNT} {_UNIT}"
_CLOCK = r"(?:at )?(?P<hour>\d{1,2})(?:[:.](?P<minute>\d{2}))?(?: ?(?P<half>a\.?m\.?|p\.?m\.?|o'?clock))?"
_DAY = r"(?P<day>today|tomorrow|tonight)"
_AT = rf"(?:{_DAY} {_CLOCK}|at (?P<hour2>\d{{1,2}})(?:[:.](?P<minute2>\d{{2}}))?(?: ?(?P<half2>a\.?m\.?|p\.?m\.?|o'?clock))?(?: (?P<day2>today|tomorrow|tonight))?)"
_WHAT = r"(?:to|that|about) (?P<what>.+?)"  # as little as possible: "call Raju tomorrow at 9" is not about calling "Raju tomorrow"
_ME = r"(?:please )?(?:can you )?(?:remind me|set (?:a|me a) reminder)"
_PATTERNS = [re.compile(p, re.I) for p in (
    rf"{_ME} {_IN} {_WHAT}", rf"{_ME} {_WHAT} {_IN}",
    rf"{_ME} {_AT} {_WHAT}", rf"{_ME} {_WHAT} {_AT}",
    rf"(?:please )?(?:set|start) (?:a |an )?timer (?:for |of )?{_COUNT} {_UNIT}(?: (?:for|to) (?P<what>.+))?",
    rf"(?:please )?(?:set|start) (?:a |an )?{_COUNT}[ -]{_UNIT} timer(?: (?:for|to) (?P<what>.+))?",
    rf"(?:mujhe )?{_COUNT} {_UNIT} (?:baad|ke baad|mein|me) (?:mujhe )?(?:yaad (?:dilana|dila dena|dila do)|remind (?:karna|kar dena|karo))(?: (?:ki|ke|k))?(?: (?P<what>.+))?",
)]
MOST = timedelta(days=366)


@dataclass(frozen=True)
class Reminder:
    what: str
    at: datetime


def _count(text: str) -> float:
    text = text.lower().replace("-", " ")
    return float(text) if text.isdigit() else _NUMBERS[text]


def parse(text: str, now: Optional[datetime] = None) -> Optional[Reminder]:
    """The reminder this sentence asks for, or None when it is something else or not plain enough."""
    now = now or datetime.now()
    said = re.sub(r"\s+", " ", (text or "").strip()).strip(" .!,")
    if len(said) > 300 or "\n" in (text or "").strip():
        return None
    for pattern in _PATTERNS:
        found = pattern.fullmatch(said)
        if not found:
            continue
        parts = found.groupdict()
        what = (parts.get("what") or "").strip(" .,")
        if re.search(r"\b(every|each|daily|weekly|weekdays?|when(ever)?|if|har|roz)\b", what, re.I):
            return None  # it repeats, or depends on something: the agent sets that up
        if parts.get("count"):
            unit = parts["unit"].lower()
            seconds = {"s": 1, "m": 60, "h": 3600, "g": 3600, "d": 86400}[unit[0]] * _count(parts["count"])
            at = now + timedelta(seconds=seconds)
        else:
            at = _clock(parts, now)
        if at is None or not timedelta(seconds=5) <= at - now <= MOST:
            return None
        return Reminder(what[:1].upper() + what[1:] if what else "Time is up.", at)
    return None


def _clock(parts: Dict[str, Any], now: datetime) -> Optional[datetime]:
    hour = int(parts.get("hour") or parts.get("hour2"))
    minute = int(parts.get("minute") or parts.get("minute2") or 0)
    half = (parts.get("half") or parts.get("half2") or "").lower().replace(".", "")
    day = (parts.get("day") or parts.get("day2") or "").lower()
    if hour > 23 or minute > 59 or (half in ("am", "pm") and not 1 <= hour <= 12):
        return None
    if half in ("am", "pm"):
        hours = [hour % 12 + (12 if half == "pm" else 0)]
    elif hour > 12 or hour == 0:
        hours = [hour]
    elif day == "tonight":
        hours = [hour % 12 + 12]
    else:  # "at 5": nobody means five in the morning unless they say so
        hours = [h for h in (hour % 12, hour % 12 + 12) if h >= 7]
    today = now.replace(second=0, microsecond=0)
    if day == "tomorrow":
        return (today + timedelta(days=1)).replace(hour=hours[0], minute=minute)
    coming = [t for t in (today.replace(hour=h, minute=minute) for h in hours) if t > now]
    if coming:
        return coming[0]
    return None if day else (today + timedelta(days=1)).replace(hour=hours[0], minute=minute)


def set_reminder(text: str, store: Any, phone: bool = False, now: Optional[datetime] = None) -> Optional[str]:
    """Set the reminder a sentence asks for and say when it comes; None when it is not one."""
    now = now or datetime.now()
    asked = parse(text, now)
    if asked is None:
        return None
    store.create(asked.what[:80], asked.what, now=now, kind="once", at=asked.at.isoformat(timespec="seconds"), reminder=True, phone=phone)
    days = (asked.at.date() - now.date()).days
    day = "" if days == 0 else " tomorrow" if days == 1 else f" on {asked.at:%d %B}"
    clock = f"{asked.at:%H:%M:%S}" if asked.at - now < timedelta(minutes=2) else f"{asked.at:%H:%M}"
    return f"Okay, at {clock}{day}: {asked.what}"
