"""What a misheard name was meant to be: "Spotty Pie" is Spotify, "your tube" is YouTube.

Speech to text writes what it hears as ordinary words. Names are compared by how they sound, not by how they are
spelled, and only a clear winner counts.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Iterable, Optional

_RULES = [(r"ph", "f"), (r"gh", ""), (r"ck", "k"), (r"qu", "kv"), (r"sch|sh|ch|tch", "s"), (r"th", "t"), (r"c(?=[eiy])", "s"), (r"[cq]", "k"), (r"x", "ks"),
          (r"z", "s"), (r"[wv]", "v"), (r"b", "p"), (r"d", "t"), (r"g(?=[eiy])", "s"), (r"g", "k"), (r"j", "s"), (r"h", "")]


_HINDI = {"क": "k", "ख": "kh", "ग": "g", "घ": "g", "ङ": "n", "च": "ch", "छ": "ch", "ज": "j", "झ": "j", "ञ": "n", "ट": "t", "ठ": "t", "ड": "d", "ढ": "d", "ण": "n",
          "त": "t", "थ": "t", "द": "d", "ध": "d", "न": "n", "प": "p", "फ": "f", "ब": "b", "भ": "b", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
          "ष": "sh", "स": "s", "ह": "h", "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "ai", "ो": "o", "ौ": "o", "ॉ": "o", "ॅ": "a", "ं": "n",
          "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "o", "ऑ": "o", "ऍ": "a"}


def in_latin(text: str) -> str:
    """Hindi script by its sound, roughly: only for comparing names."""
    return "".join(_HINDI.get(c, "" if "\u0900" <= c <= "\u097f" else c) for c in text)


@lru_cache(maxsize=2048)
def _letters(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", in_latin(name.casefold()))


@lru_cache(maxsize=2048)
def skeleton(name: str) -> str:
    """The consonants, with those that are easily confused made the same."""
    text = _letters(name)
    for pattern, put in _RULES:
        text = re.sub(pattern, put, text)
    text = text[:1] + re.sub(r"[aeiouy]", "", text[1:])
    text = ("a" if text[:1] in "aeiouy" and text else text[:1]) + text[1:]
    return re.sub(r"(.)\1+", r"\1", text)


def alike(one: str, other: str) -> float:
    """0 to 1: how much two names sound alike."""
    a, b = skeleton(one), skeleton(other)
    if not a or not b:
        return 0.0
    return 0.6 * SequenceMatcher(None, a, b).ratio() + 0.4 * SequenceMatcher(None, _letters(one), _letters(other)).ratio()


def meant(heard: str, names: Iterable[str], least: float = 0.69, lead: float = 0.1) -> Optional[str]:
    """The one name that sounds like what was heard, or None when none does, or two do."""
    if len(_letters(heard)) < 3:
        return None
    if len(_letters(heard)) < 5:  # short words are alike by chance
        least = max(least, 0.85)
    different = {_letters(name): name for name in names}  # "Spotify" the app and "spotify" the site are one name
    scores = sorted(((alike(heard, name), name) for name in different.values()), reverse=True)
    if not scores or scores[0][0] < least or (len(scores) > 1 and scores[0][0] - scores[1][0] < lead):
        return None
    return scores[0][1]
