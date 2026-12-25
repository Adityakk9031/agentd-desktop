"""Speech to text on this computer.

You talk, Whisper turns it into text here, and only the text goes on (to an
instant command or to the model you chose). The sound is never saved and never
leaves the computer.

The speech model is downloaded once, when the user turns voice on: about 78 MB
for "base" and 250 MB for "small" (slower, better with accents and Hindi). Each
file is fetched from a fixed version and checked against a known SHA-256.

Whisper is by OpenAI (MIT); these ONNX files are by onnx-community (Apache-2.0)
and run with onnx-asr (MIT) and ONNX Runtime (MIT).
"""

import hashlib
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

from agentd import hearing

logger = logging.getLogger(__name__)

RATE = 16_000
MIN_SECONDS, MAX_SECONDS = 0.25, 60
QUIET = 0.004   # loudness below this is silence; Whisper invents words for silence
IDLE = 60       # seconds without speech after which the model is woken up again
LANGUAGES = ("", "en", "hi", "es", "fr", "de", "pt", "it", "ja", "ko", "zh", "ar", "bn", "ta", "te", "mr", "gu", "ur", "ru")

_SHARED = {
    "vocab.json": ("50d6a919f0a0601d56a04eb583c780d18553aa388254ba3158eb6a00f13e2c1a", 1_036_584),
    "added_tokens.json": ("9715fd2243b6f06a5858b5e32950d2853f73dd5bc201aafcf76f5082a2d8acd1", 34_604),
}
MODELS: Dict[str, Dict[str, Any]] = {
    "base": {
        "repo": "onnx-community/whisper-base", "revision": "27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c",
        "files": {**_SHARED,
                  "config.json": ("f4d0608f7d918166da7edb3e188de5ef1bfe70d9802e785d271fd88111e9cf4b", 2_243),
                  "onnx/encoder_model_int8.onnx": ("ca6177401f86a2c6b4dc5f7fc02fbca680678906bd0c22f6d89f0b80f124253f", 23_201_297),
                  "onnx/decoder_model_merged_int8.onnx": ("fa3ef9902734ce5ae6f9ef2bdb2ba9a6c4b5785b09f4f420ce036573dc9d090b", 53_693_315)},
    },
    "small": {
        "repo": "onnx-community/whisper-small", "revision": "36050c46d777d46dc4b5f43f6d90574fc38f8732",
        "files": {**_SHARED,
                  "config.json": ("457854d452f17661e197d74aee12b8e74fb75ba30ebfaa7426d0d61ea1e08a18", 2_227),
                  "onnx/encoder_model_int8.onnx": ("2601c9eb2d345c5916d4576d36f663a7c96589740fb2273828c48c3fc2c7db75", 92_326_127),
                  "onnx/decoder_model_merged_int8.onnx": ("ec07c3cbb64172c39791e26ee870a65ac22b458c36722bfe2776b3dbf741e0c9", 156_750_845)},
    },
}


def _loudest(sound) -> float:
    """Loudness of the loudest quarter second, so pauses around a few quiet words do not count."""
    import numpy as np

    size = RATE // 4
    return max((float(np.sqrt(np.mean(sound[i:i + size] ** 2))) for i in range(0, len(sound) - size + 1, size)), default=0.0)


class VoiceError(RuntimeError):
    """A problem the user can read."""


def installed() -> bool:
    import importlib.util

    return all(importlib.util.find_spec(name) for name in ("onnx_asr", "onnxruntime"))


def _folder(model: str) -> Path:
    return Path(os.getenv("AGENTD_VOICE_DIR") or Path("data") / "voice") / f"whisper-{model}"


def _chosen_file() -> Path:
    return _folder("base").parent / "chosen.txt"


def _have(model: str) -> bool:
    folder = _folder(model)
    return all((folder / name).is_file() and (folder / name).stat().st_size == size
               for name, (_, size) in MODELS[model]["files"].items())


class Voice:
    def __init__(self, transport: Optional[httpx.BaseTransport] = None):
        self._transport = transport
        self._lock = threading.Lock()        # one transcription at a time
        self._start_lock = threading.Lock()
        self._engine = None
        self._engine_name = ""
        self._listener = None                # (engine, hearing.Listener): hears with expected words
        self._download: Optional[threading.Thread] = None
        self.progress = 0.0
        self.error = ""
        self._used = 0.0                     # when the model last ran

    def choice(self) -> str:
        """The model the user chose last, else whichever is there."""
        try:
            chosen = _chosen_file().read_text(encoding="utf-8").strip()
        except OSError:
            chosen = ""
        if chosen in MODELS and _have(chosen):
            return chosen
        return "small" if _have("small") and not _have("base") else "base"

    def status(self) -> Dict[str, Any]:
        busy = self._download is not None and self._download.is_alive()
        return {"available": installed(), "ready": installed() and (_have("base") or _have("small")),
                "model": self.choice(), "downloading": busy, "progress": round(self.progress, 3), "error": self.error,
                "models": [{"id": name, "ready": _have(name),
                            "megabytes": round(sum(size for _, size in spec["files"].values()) / 1e6)}
                           for name, spec in MODELS.items()]}

    def prepare(self, model: str = "base") -> None:
        """Use this speech model from now on; downloads it in the background if it is not there yet."""
        if model not in MODELS:
            raise VoiceError("Unknown speech model.")
        if not installed():
            raise VoiceError("Voice needs two more packages: pip install agentd-desktop[voice]")
        with self._start_lock:
            if self._download is not None and self._download.is_alive():
                return
            _chosen_file().parent.mkdir(parents=True, exist_ok=True)
            _chosen_file().write_text(model, encoding="utf-8")
            self.progress, self.error = 0.0, ""
            if _have(model):
                self.progress = 1.0
                return
            self._download = threading.Thread(target=self._fetch, args=(model,), name="agentd-voice", daemon=True)
            self._download.start()

    def _fetch(self, model: str) -> None:
        spec, folder = MODELS[model], _folder(model)
        total, done = sum(size for _, size in spec["files"].values()), 0
        try:
            with httpx.Client(transport=self._transport, follow_redirects=True, timeout=60) as client:
                for name, (digest, size) in spec["files"].items():
                    target = folder / name
                    if target.is_file() and target.stat().st_size == size:
                        done += size
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    part, seen = target.with_name(target.name + ".part"), hashlib.sha256()
                    with client.stream("GET", f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{name}") as response:
                        response.raise_for_status()
                        with part.open("wb") as out:
                            for chunk in response.iter_bytes(1 << 18):
                                out.write(chunk)
                                seen.update(chunk)
                                done += len(chunk)
                                self.progress = min(done / total, 1.0)
                    if seen.hexdigest() != digest:
                        part.unlink(missing_ok=True)
                        raise VoiceError("The downloaded speech model is damaged. Try again.")
                    part.replace(target)
            self.progress = 1.0
            self.warm()
        except VoiceError as exc:
            self.error = str(exc)
        except Exception as exc:
            self.error = f"The speech model could not be downloaded ({type(exc).__name__}). Check your internet connection and try again."

    def _load(self):
        name = self.choice()
        if self._engine is None or self._engine_name != name:
            import onnx_asr
            import onnxruntime

            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = max(2, min(8, (os.cpu_count() or 4) // 2))  # leave room for the apps in use
            options.enable_cpu_mem_arena = False  # its reserve takes 380 MB more, to save a fraction of a second
            self._engine = onnx_asr.load_model("onnx-community/whisper-" + name, path=_folder(name), quantization="int8",
                                               sess_options=options, providers=["CPUExecutionProvider"])
            self._engine_name = name
        return self._engine

    def _hear(self, engine, piece, language: str) -> str:
        if language in ("", "en", "hi"):  # the languages agentd's commands are in: with expected words
            try:
                if self._listener is None or self._listener[0] is not engine:
                    self._listener = (engine, hearing.Listener(engine, self._engine_name == "small"))
                from agentd.computer import apps

                return self._listener[1].hear(piece, RATE, language, hearing.names_worth_expecting(list(apps.known_now())))
            except (AttributeError, ImportError, KeyError) as exc:  # another version of the speech library: without them
                logger.warning(f"Listening without expected words: {type(exc).__name__}")
        text = str(engine.recognize(piece, sample_rate=RATE, language=language or None)).strip()
        return "" if hearing.rambling(text) else text

    def warm(self) -> None:
        """Get the model ready ahead of the first words. Harmless when it is not there."""
        import numpy as np

        try:
            if self.status()["ready"] and time.monotonic() - self._used > IDLE:
                with self._lock:  # after a while Windows moves it out of memory; one short run brings it back
                    self._load().recognize(np.zeros(RATE // 2, dtype=np.float32), sample_rate=RATE, language="en")
                    self._used = time.monotonic()
        except Exception:
            pass

    def transcribe(self, pcm: bytes, language: str = "") -> Dict[str, Any]:
        """Text for 16 kHz mono 16-bit sound."""
        import numpy as np

        if not self.status()["ready"]:
            raise VoiceError("Turn voice on first: the speech model is not downloaded yet.")
        sound = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768
        sound = sound[: MAX_SECONDS * RATE]
        if len(sound) < MIN_SECONDS * RATE or _loudest(sound) < QUIET:
            return {"text": "", "seconds": 0.0}
        started = time.perf_counter()
        # Whisper looks at 30 seconds at a time
        pieces = [sound[i:i + 30 * RATE] for i in range(0, len(sound), 30 * RATE)]
        with self._lock:
            engine = self._load()
            text = " ".join(self._hear(engine, piece, language if language in LANGUAGES else "")
                            for piece in pieces if len(piece) >= MIN_SECONDS * RATE)
            self._used = time.monotonic()
        return {"text": text.strip(), "seconds": round(time.perf_counter() - started, 2)}


voice = Voice()
