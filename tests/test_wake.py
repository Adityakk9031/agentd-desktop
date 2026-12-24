""""Hey agentd": the wake-word listener, with the real model on spoken recordings where Windows can speak them."""

import base64
import io
import subprocess
import sys
import wave
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
from agentd import wake  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOUD, SOFT = np.full(wake.BLOCK, 0.2, dtype=np.float32), np.full(wake.BLOCK, 0.001, dtype=np.float32)


class _Spotter:
    """Hears the wake words in the block with this number."""

    def __init__(self, at):
        self.at, self.fed, self.left = at, 0, 0

    def create_stream(self):
        return self

    def accept_waveform(self, rate, block):
        self.fed, self.left = self.fed + 1, 1

    def is_ready(self, stream):
        return self.left > 0

    def decode_stream(self, stream):
        self.left = 0

    def get_result(self, stream):
        return "HEY" if self.fed in self.at else ""

    def reset_stream(self, stream):
        pass


def _run(monkeypatch, at, blocks):
    monkeypatch.setattr(wake, "_spotter", lambda: _Spotter(at))
    said = []
    wake.listen(iter(blocks), said.append)
    assert said[0] == {"ready": True}
    return said[1:]


def _seconds(message):
    with wave.open(io.BytesIO(base64.b64decode(message["wav"]))) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (wake.RATE, 1, 2)
        return w.getnframes() / wake.RATE


def test_the_wake_words_alone_and_with_a_command(monkeypatch):
    alone = _run(monkeypatch, [10], [SOFT] * 4 + [LOUD] * 6 + [SOFT] * 20)
    assert [m["more"] for m in alone] == [False]
    command = _run(monkeypatch, [10], [SOFT] * 4 + [LOUD] * 16 + [SOFT] * 20)
    assert [m["more"] for m in command] == [True] and 1.5 < _seconds(command[0]) < 2.5


def test_a_video_that_goes_on_talking_does_not_hold_the_command_forever(monkeypatch):
    said = _run(monkeypatch, [10], [LOUD] * 130)
    assert len(said) == 1 and _seconds(said[0]) < wake.LONGEST_BLOCKS / 10 + 1


def test_nothing_is_reported_without_the_wake_words(monkeypatch):
    assert _run(monkeypatch, [], [LOUD, SOFT] * 50) == []


def test_the_model_is_shipped():
    for name in ("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt", "keywords.txt"):
        assert (wake.MODEL / name).stat().st_size > 100
    assert '"wake_model/*"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    build = (ROOT / "desktop" / "build_runtime.py").read_text(encoding="utf-8")
    assert all(f'"{name}"' in build for name in ("sherpa_onnx", "sounddevice"))


@pytest.fixture(scope="module")
def spoken(tmp_path_factory):
    if sys.platform != "win32":
        pytest.skip("Windows' voices make the recordings")
    pytest.importorskip("sherpa_onnx")
    folder = tmp_path_factory.mktemp("spoken")
    script = """Add-Type -AssemblyName System.Speech
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo 16000, Sixteen, Mono
$say = @{ wake = 'Hey agent dee, open my downloads folder.'; other = 'The agent said hey. Okay, agents are waiting outside. Hey, a gentleman called.' }
foreach ($k in $say.Keys) { $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SetOutputToWaveFile("$env:OUT\\$k.wav", $f); $s.Speak($say[$k]); $s.Dispose() }"""
    import os

    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env={**os.environ, "OUT": str(folder)},
                          capture_output=True, timeout=60)
    if done.returncode or not (folder / "other.wav").exists():
        pytest.skip("no Windows voice here")
    return folder


def test_the_real_model_hears_the_wake_words_and_only_them(spoken):
    said = []
    assert wake.main(str(spoken / "wake.wav"), said.append) == 0
    assert said[0] == {"ready": True} and [m["more"] for m in said[1:]] == [True]
    said.clear()
    wake.main(str(spoken / "other.wav"), said.append)
    assert said == [{"ready": True}]


def test_the_listener_ends_with_the_app(spoken):
    process = subprocess.Popen([sys.executable, "-m", "agentd", "wake"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    process.stdout.readline()    # ready, or no microphone here
    process.stdin.close()
    assert process.wait(timeout=10) is not None
    process.stdout.close()
