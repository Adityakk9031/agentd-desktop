"""Listens for "Hey agentd" (said "agent dee") and nothing else, on this computer.

The desktop app runs this as a small process of its own (`agentd wake`) while the floating bar is closed.
A 5 MB keyword model (sherpa-onnx, Apache-2.0) follows the microphone. Sound is kept for a few seconds in
memory; only from the wake words on is it handed to the app, which turns it into text. Unlike Windows' own
recogniser, the model never changes with what it hears.

Output: one line of JSON each. {"ready": true}, {"more": bool, "wav": base64}, or {"error": "microphone"}.
`more` says whether words followed the wake words; the sound starts at or just after "dee".
"""

import base64
import io
import json
import os
import sys
import threading
import time
import wave
from collections import deque
from pathlib import Path
from typing import Callable, Iterator, Optional

RATE = 16_000
BLOCK = RATE // 10      # a tenth of a second at a time
KEEP = int(0.4 * RATE)  # the model answers about 0.45 s after "dee" begins: said fast, the command has begun by then
QUIET_BLOCKS = 6        # this much quiet ends the command
LONGEST_BLOCKS = 100    # so does this much sound, if a video goes on talking
MODEL = Path(__file__).resolve().parent / "wake_model"


def _spotter():
    import sherpa_onnx

    return sherpa_onnx.KeywordSpotter(
        tokens=str(MODEL / "tokens.txt"), encoder=str(MODEL / "encoder.onnx"), decoder=str(MODEL / "decoder.onnx"),
        joiner=str(MODEL / "joiner.onnx"), keywords_file=str(MODEL / "keywords.txt"), num_threads=1, provider="cpu")


def _wav(samples) -> str:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((samples.clip(-1, 1) * 32767).astype("<i2").tobytes())
    return base64.b64encode(out.getvalue()).decode("ascii")


def listen(blocks: Iterator, say: Callable[[dict], None]) -> None:
    """Follows blocks of sound (float32, 16 kHz) and reports each time the wake words are said."""
    import numpy as np

    spotter = _spotter()
    stream = spotter.create_stream()
    recent = deque(maxlen=30)                      # the last 3 seconds
    level = lambda b: float(np.sqrt(np.mean(b ** 2)))  # noqa: E731
    after, still, quiet = None, 0.0, 0             # the sound since the wake words, while the command goes on
    say({"ready": True})
    for block in blocks:
        hit = False
        stream.accept_waveform(RATE, block)
        while spotter.is_ready(stream):
            spotter.decode_stream(stream)
            if spotter.get_result(stream):
                spotter.reset_stream(stream)
                hit = True
        if after is None:
            recent.append(block)
            if hit:
                levels = sorted(level(b) for b in recent)
                loud, room = levels[-3], levels[len(levels) // 5]
                still = max(loud * 0.15, min(loud * 0.6, (loud * room) ** 0.5))  # between the voice and the room's own noise
                after, quiet = [np.concatenate(recent)[-KEEP:]], 0
            continue
        after.append(block)
        quiet = quiet + 1 if level(block) < still else 0
        if quiet >= QUIET_BLOCKS or len(after) >= LONGEST_BLOCKS:
            say({"more": len(after) - quiet >= 2, "wav": _wav(np.concatenate(after))})
            after = None
            recent.clear()


def _microphone() -> Iterator:
    import numpy as np
    import sounddevice

    failures = 0
    while True:
        try:
            with sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=BLOCK) as mic:
                while True:
                    data, _ = mic.read(BLOCK)
                    failures = 0
                    yield np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
        except sounddevice.PortAudioError:
            failures += 1              # unplugged, or the default changed: look at the devices again
            if failures > 3:
                raise
            sounddevice._terminate()
            sounddevice.sleep(500)
            sounddevice._initialize()


def _recording(path: str) -> Iterator:
    import numpy as np

    with wave.open(path) as w:
        sound = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    sound = np.concatenate([sound, np.zeros(RATE, dtype=np.float32)])
    for i in range(0, len(sound) - BLOCK + 1, BLOCK):
        yield sound[i:i + BLOCK]


def _end_with_parent() -> None:
    """The app holds the other end of our input: when it is gone, so are we."""
    try:
        if sys.platform == "win32":  # looks instead of waiting: a waiting read blocks every library that loads meanwhile
            import _winapi
            import msvcrt

            handle = msvcrt.get_osfhandle(0)
            while True:
                _winapi.PeekNamedPipe(handle, 0)
                time.sleep(1)
        while sys.stdin.buffer.read(1024):
            pass
    except OSError:
        pass
    finally:
        os._exit(0)


def main(wav: str = "", out: Optional[Callable[[dict], None]] = None) -> int:
    say = out or (lambda what: print(json.dumps(what), flush=True))
    if not out and sys.stdin and not sys.stdin.isatty():
        threading.Thread(target=_end_with_parent, daemon=True).start()
    try:
        import sherpa_onnx  # noqa: F401
        import sounddevice
    except (ImportError, OSError):
        say({"error": "missing"})
        return 3
    try:
        listen(_recording(wav) if wav else _microphone(), say)
    except sounddevice.PortAudioError:
        say({"error": "microphone"})
        return 4
    return 0
