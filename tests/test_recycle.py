"""Deleting goes to the Recycle Bin, asks first, and never takes a whole drive or main folder."""
import sys
from pathlib import Path

import pytest

from agentd.computer import recycle
from agentd.computer.tools import build_computer_tools
from agentd.safety.gate import ActionGate


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    gone = []

    def into_bin(paths):
        for p in paths:
            gone.append(p.name)
            p.rmdir() if p.is_dir() and not p.is_symlink() else p.unlink()

    monkeypatch.setattr(recycle, "recycle", into_bin)
    return tmp_path, gone


def tool(gate):
    return {t.name: t for t in build_computer_tools(gate)}["delete_files"]


class Answers(ActionGate):
    def __init__(self, yes):
        super().__init__()
        self.yes, self.asked = yes, []

    async def request(self, kind, title, detail="", force=False):
        self.asked.append((kind, title, detail))
        return self.yes


@pytest.mark.asyncio
async def test_it_asks_with_the_names_and_then_uses_the_bin(place):
    folder, gone = place
    (folder / "a.txt").write_text("a"); (folder / "b.txt").write_text("b")
    gate = Answers(True)
    said = await tool(gate).ainvoke({"paths": [str(folder / "a.txt"), str(folder / "b.txt"), str(folder / "c.txt")]})
    assert gone == ["a.txt", "b.txt"] and "Moved 2" in said and "Not found" in said and "c.txt" in said
    kind, title, detail = gate.asked[0]
    assert kind == "delete" and "2 files" in title and "a.txt" in detail and "b.txt" in detail


@pytest.mark.asyncio
async def test_no_means_nothing_is_deleted(place):
    folder, gone = place
    (folder / "a.txt").write_text("a")
    assert "declined" in await tool(Answers(False)).ainvoke({"paths": [str(folder / "a.txt")]})
    assert (folder / "a.txt").exists() and not gone


@pytest.mark.asyncio
async def test_main_folders_drives_and_keys_are_refused_even_with_full_access(place):
    folder, gone = place
    (folder / ".env").write_text("x")
    for path in (str(Path.home()), str(Path.home().parent), Path.home().anchor, str(folder / ".env")):
        assert (await tool(ActionGate(mode="auto")).ainvoke({"paths": [path]})).startswith("BLOCKED"), path
    assert not gone


def test_a_main_folder_is_too_much_but_a_folder_in_it_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "Documents" / "old").mkdir(parents=True)
    assert recycle.too_much(tmp_path / "Documents") and not recycle.too_much(tmp_path / "Documents" / "old")


@pytest.mark.asyncio
async def test_a_failure_is_told_and_nothing_is_forced(place, monkeypatch):
    folder, _ = place
    (folder / "a.txt").write_text("a")

    def fails(paths):
        raise OSError("no Recycle Bin here.")

    monkeypatch.setattr(recycle, "recycle", fails)
    said = await tool(Answers(True)).ainvoke({"paths": [str(folder / "a.txt")]})
    assert said.startswith("ERROR") and "a.txt" in said and (folder / "a.txt").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_a_drive_without_a_bin_is_refused(monkeypatch):
    with pytest.raises(OSError, match="no Recycle Bin"):
        recycle._windows([Path("\\\\nowhere\\share\\file.txt")])
