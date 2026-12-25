"""Commands: other alphabets survive, and stopping a command really ends it."""
import asyncio
import sys
import threading
import time

import pytest

from agentd.computer.tools import build_computer_tools, run_shell
from agentd.safety.gate import ActionGate

windows = pytest.mark.skipif(sys.platform != "win32", reason="PowerShell")


def run(command, folder, timeout=30):
    return run_shell(command, str(folder), timeout, threading.Event())


@windows
def test_other_alphabets_survive(tmp_path):
    (tmp_path / "नमस्ते.txt").write_text("कल बैठक है ₹500 ☕\n", encoding="utf-8")
    code, output, errors = run("Get-ChildItem | Select-Object -ExpandProperty Name; Get-Content '*.txt'; python -c \"print('plain')\"", tmp_path)
    assert "नमस्ते.txt" in output and "कल बैठक है ₹500 ☕" in output and not output.startswith("\ufeff")


@windows
def test_files_a_command_writes_can_be_read_back(tmp_path):
    run("'चाय' > a.txt; 'दूध' | Set-Content b.txt; 'चीनी' | Out-File c.txt", tmp_path)
    assert [(tmp_path / n).read_text("utf-8-sig").strip() for n in ("a.txt", "b.txt", "c.txt")] == ["चाय", "दूध", "चीनी"]


@windows
def test_exit_code_and_errors_are_kept(tmp_path):
    assert run("exit 3", tmp_path)[0] == 3
    code, output, errors = run("Get-Item missing-file", tmp_path)
    assert code == 1 and "missing-file" in errors
    assert run("Get-Content env:SystemRoot", tmp_path)[0] == 0  # not a file: the text format must not get in the way


@windows
def test_a_command_that_takes_too_long_ends_with_what_it_started(tmp_path):
    begun = time.monotonic()
    code, output, _ = run("'begun'; cmd /c 'ping -n 19 127.0.0.1 > nul & echo late > late.txt'", tmp_path, timeout=9)
    assert code is None and "begun" in output and time.monotonic() - begun < 17
    time.sleep(max(0, 23 - (time.monotonic() - begun)))
    assert not (tmp_path / "late.txt").exists()


@windows
def test_stop_ends_the_command_that_is_running(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    tool = next(t for t in build_computer_tools(ActionGate("auto", interactive=False)) if t.name == "run_command")

    async def press_stop():
        work = asyncio.create_task(tool.ainvoke({"command": "'x' > begun.txt; Start-Sleep 6; 'x' > late.txt"}))
        for _ in range(80):
            if (tmp_path / "begun.txt").exists():
                break
            await asyncio.sleep(0.1)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work
        await asyncio.sleep(7)

    asyncio.run(press_stop())
    assert (tmp_path / "begun.txt").exists() and not (tmp_path / "late.txt").exists()


@windows
def test_a_program_the_command_opened_for_the_user_stays_open(tmp_path):
    psutil = pytest.importorskip("psutil")
    code, output, errors = run("(Start-Process ping -ArgumentList '-n 30 127.0.0.1' -WindowStyle Hidden -PassThru).Id", tmp_path)
    number = int(output.strip())
    try:
        assert code == 0 and psutil.pid_exists(number)
    finally:
        if psutil.pid_exists(number):
            psutil.Process(number).kill()
