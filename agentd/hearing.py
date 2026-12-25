"""Speech to text that expects commands.

Whisper guesses better when it knows what may be said. It is given a short list of expected words (sites, the apps on
this computer, common commands), chooses only between the languages the user speaks instead of all ninety-nine, and is
stopped when it starts to ramble. Measured with two Indian voices on 30 everyday commands: about half right before,
about 85 to 90 percent after. Built on the parts of onnx-asr's Whisper model (MIT).
"""
from __future__ import annotations

import re
from typing import Any, List, Optional, Sequence, Tuple

ENGLISH = ("Hey agentd, open YouTube, Spotify, Chrome, Edge, Gmail, WhatsApp, Telegram, Notepad, Calculator, Settings, Microsoft Store, Downloads. "
           "Apply for jobs on Naukri, LinkedIn, Indeed. Full stack developer jobs in Bengaluru, Bangalore. "
           "Close this tab. New tab. Next tab. Scroll down. Volume up. Mute. Pause the music. Gaana band karo. Stop. Yes, allow it. No.")
HINDI = "यूट्यूब खोलो, स्पॉटिफाई, क्रोम, व्हाट्सएप, जीमेल। गाना बंद करो। गाना चलाओ। आवाज़ बढ़ाओ। यह टैब बंद करो। रुको। हाँ, कर दो। नहीं, मत करो। मौसम कैसा है।"
MAX_NAMES = 14          # more expected words cost time and help less
HINDI_FROM = 0.35       # below this share for Hindi only English is tried: short English with an Indian accent often looks like Hindi
SURE = -0.12            # so sure of the English words that Hindi need not be tried
NOT_SPEECH = 0.6
_PER_SECOND = {"en": 9, "hi": 24}  # tokens nobody can exceed by talking fast


def expected(names: Sequence[str]) -> str:
    """The English hint, with names of apps on this computer that are not in it yet."""
    known = ENGLISH.casefold()
    extra = [n for n in names if re.fullmatch(r"[A-Za-z][\w+ -]{2,20}", n) and n.casefold() not in known][:MAX_NAMES]
    return ENGLISH.replace("Downloads.", "Downloads" + "".join(f", {n}" for n in extra) + ".", 1)


# What Whisper writes for a cough or a door: it learned from video subtitles
_SUBTITLES = re.compile(r"^\W*(thanks? (you )?(so much )?for (watching|listening)|(please )?(like and )?subscribe.*|you|bye|the end|\[.*\]|\(.*\)|♪.*)\W*$", re.I)


def rambling(text: str) -> bool:
    """The same word or syllable again and again: what Whisper makes of a sound it does not understand."""
    words = re.findall(r"[^\W_]+", text.casefold())
    if len(words) >= 5 and len(set(words)) <= max(1, len(words) // 4):
        return True
    return bool(re.search(r"(.{1,6}?)\1{7,}", text.casefold()))


class Listener:
    def __init__(self, engine: Any, good_at_hindi: bool = False) -> None:
        import numpy as np
        from onnx_asr.models.whisper import bytes_to_unicode

        self._np, self._bytes = np, bytes_to_unicode()
        model = getattr(engine, "asr", engine)
        for part in ("_tokens", "_encode", "_decode", "_create_state", "_decode_tokens"):
            if not hasattr(model, part):
                raise AttributeError(f"This version of onnx-asr has no {part}")
        self._model, self._t = model, model._tokens
        self._start, self._end = self._t["<|startoftranscript|>"], self._t["<|endoftext|>"]
        self._silence = self._t.get("<|nospeech|>", self._t.get("<|nocaptions|>"))
        self._hints: dict = {}
        self._lead = 0.05 if good_at_hindi else 0.45  # the small model writes nonsense in Hindi and is sure of it

    def _tokens(self, text: str) -> List[int]:
        if text not in self._hints:
            spelled, out, at = "".join(self._bytes[b] for b in (" " + text).encode()), [], 0
            while at < len(spelled):
                size = next((n for n in range(min(24, len(spelled) - at), 0, -1) if spelled[at:at + n] in self._t), 0)
                if size:
                    out.append(self._t[spelled[at:at + size]])
                at += size or 1
            self._hints[text] = out
        return self._hints[text]

    def _chances(self, logits) -> Any:
        x = self._np.exp(logits - logits.max())
        return x / x.sum()

    def _write(self, sound: Any, hint: str, language: str, seconds: float) -> Tuple[str, float]:
        """(text, how sure): the average of the logarithm of each word's chance, so 0 is certain."""
        np = self._np
        before = ([self._t["<|startofprev|>"], *self._tokens(hint)] if hint else []) + [
            self._start, self._t[f"<|{language}|>"], self._t["<|transcribe|>"], self._t["<|notimestamps|>"]]
        tokens, state, sure = np.array([before], dtype=np.int64), self._model._create_state(), []
        for _ in range(int(seconds * _PER_SECOND.get(language, 20)) + 16):
            logits, state = self._model._decode(tokens, state, sound)
            chances = self._chances(logits[0, -1])
            best = int(chances.argmax())
            sure.append(float(np.log(chances[best] + 1e-9)))
            tokens = np.hstack((tokens, [[best]]))
            if best == self._end:
                break
        said = np.array([t for t in tokens[0, len(before):] if t < self._end], dtype=np.int64)
        return str(self._model._decode_tokens(said).text).strip(), float(np.mean(sure))

    def hear(self, sound: Any, rate: int, language: str = "", names: Sequence[str] = ()) -> str:
        """sound: mono samples from -1 to 1. language: empty for English and Hindi, whichever fits better."""
        np = self._np
        wave = sound[None].astype(np.float32)
        encoded = self._model._encode(wave, np.array([wave.shape[1]], dtype=np.int64))
        seconds, hints = len(sound) / rate, {"en": expected(names), "hi": HINDI}
        logits, _ = self._model._decode(np.array([[self._start]], dtype=np.int64), self._model._create_state(), encoded)
        chances = self._chances(logits[0, -1])
        silence = float(chances[self._silence]) if self._silence is not None else 0.0
        if language:
            text, sure = self._write(encoded, hints.get(language, ""), language, seconds)
        else:
            english, hindi = float(chances[self._t["<|en|>"]]), float(chances[self._t["<|hi|>"]])
            share = hindi / ((english + hindi) or 1)
            text, sure = self._write(encoded, hints["en"], "en", seconds)
            if share > HINDI_FROM and sure < SURE:
                other, how_sure = self._write(encoded, hints["hi"], "hi", seconds)
                if (how_sure > sure + self._lead or rambling(text)) and not rambling(other):
                    text, sure = other, how_sure
        if rambling(text) or _SUBTITLES.match(text) or (silence > NOT_SPEECH and sure < -0.7):
            return ""
        return text


def names_worth_expecting(installed: Optional[Sequence[str]]) -> List[str]:
    """Apps people open by name; not the tools that come with Windows and with programming languages."""
    dull = re.compile(r"\b(uninstall|install\w*|documentation|manuals?|docs|help|tools?|diagnostic|recorder|viewer|monitor|cmd|bash|gui|faqs?|notes|"
                      r"configuration|information|services|driver?|sources|initiator|scheduler|legacy|backup|powershell|node|python|git|character|"
                      r"component|computer|defragment|disk|registry|iscsi|odbc|wsl|settings|run|family|get|started|on|x86|bit)\b", re.I)
    return sorted((n for n in (installed or ()) if not dull.search(n)), key=len)
