"""Windows' own Save dialog: agentd must save under the name it typed, never over the file the dialog suggested."""

import os
import subprocess
import sys
import time

import pytest

from agentd.computer import desktop
from agentd.safety.gate import ActionGate

ASK_WHERE = """
import sys, tkinter, tkinter.filedialog
root = tkinter.Tk(); root.withdraw()
print(tkinter.filedialog.asksaveasfilename(title="agentd save test", initialdir=sys.argv[1], initialfile="milk.txt"), flush=True)
"""


@pytest.fixture
def dialog(tmp_path):
    if sys.platform != "win32":
        pytest.skip("Windows only")
    auto = pytest.importorskip("uiautomation")
    pytest.importorskip("tkinter")
    (tmp_path / "milk.txt").write_text("mine", encoding="utf-8")
    process = subprocess.Popen([sys.executable, "-c", ASK_WHERE, str(tmp_path)], stdout=subprocess.PIPE, text=True, encoding="utf-8",
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    window = auto.WindowControl(searchDepth=1, Name="agentd save test")
    if not window.Exists(15, 0.3):
        process.kill()
        pytest.skip("The dialog did not open")
    desktop.worker().window = window
    yield process, tmp_path
    desktop.worker().window = None
    process.kill()


def _ref(label, kind):
    for name, control in desktop.worker().refs.items():
        if desktop._label(control).startswith(label) and control.ControlTypeName == kind:
            return name
    raise AssertionError(f"{label} not found: {[desktop._label(c) for c in desktop.worker().refs.values()]}")


async def ref(label, kind):
    return await desktop.worker().run(_ref, label, kind)  # controls may only be used on agentd's desktop thread


@pytest.mark.asyncio
async def test_the_typed_name_is_the_one_saved(dialog):
    process, folder = dialog
    asked = []
    gate = ActionGate(mode="ask", interactive=True, on_event=lambda e: e["type"] == "approval" and (asked.append(e["title"]), gate.resolve(e["id"], "once")))
    tools = {t.name: t for t in desktop.build_desktop_tools(gate)}
    await tools["desktop_read"].ainvoke({})

    # the name that is there already: Windows asks whether to replace it, and "No" must work
    started = time.monotonic()
    seen = await tools["desktop_click"].ainvoke({"ref": await ref("Save", "ButtonControl")})
    assert "already exists" in seen, seen
    seen = await tools["desktop_click"].ainvoke({"ref": await ref("No", "ButtonControl")})
    assert "already exists" not in seen and "ERROR" not in seen, seen
    assert any("already exists" in title for title in asked)  # the question is shown, not only "Click No"
    assert time.monotonic() - started < 25

    target = folder / "list चाय.txt"
    said = await tools["desktop_type"].ainvoke({"ref": await ref("File name", "EditControl"), "text": str(target)})
    assert "WARNING" not in said, said
    await tools["desktop_click"].ainvoke({"ref": await ref("Save", "ButtonControl")})
    out, _ = process.communicate(timeout=10)
    assert out.strip().replace("/", "\\") == str(target)
    assert (folder / "milk.txt").read_text(encoding="utf-8") == "mine"
