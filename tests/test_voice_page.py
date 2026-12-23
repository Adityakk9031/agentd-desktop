"""Talking over a spoken answer: the page's own JavaScript, run with Node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

VOICE = Path(__file__).resolve().parent.parent / "agentd" / "server" / "ui" / "voice.js"
SAID = "The weather in Delhi is foggy today, with a high of eighteen degrees. Bangalore is milder."

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def node(expression):
    script = ('const window={speechSynthesis:{speaking:false,cancel(){}}},store={get:()=>""};'
              + VOICE.read_text(encoding="utf-8").replace('"use strict";', "", 1)
              + f";process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run(["node", "-"], input=script.encode("utf-8"), capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr.decode("utf-8")
    return json.loads(done.stdout.decode("utf-8"))


def test_its_own_voice_is_not_taken_for_the_user():
    cases = {
        "The weather in Delhi is foggy": "", "in deli is foggy today": "", "in deli its foggy": "", "foggy today banana": "",
        "is foggy today stop": "stop", "is foggy stop": "stop", "Stop!": "Stop!", "stop the weather in Delhi is": "stop",
        "with a high of wait only Bangalore please": "wait only Bangalore please",
        "open the calculator instead": "open the calculator instead", "No, tell me about Mumbai": "No, tell me about Mumbai",
        "मुंबई का मौसम बताओ": "मुंबई का मौसम बताओ",
    }
    heard = node(f"{json.dumps(list(cases))}.map((h) => Voice.withoutEcho(h, {json.dumps(SAID)}))")
    assert dict(zip(cases, heard)) == cases


def test_sound_is_cut_into_pieces_only_while_agentd_talks():
    listen = """((over) => { const out = [];
      const feed = Voice.sentenceFinder((s, how) => out.push(how), null, () => over);
      const loud = new Float32Array(512).fill(0.2), quiet = new Float32Array(512).fill(0.001);
      for (const [block, times] of [[quiet, 20], [loud, 190], [quiet, 40]]) for (let i = 0; i < times; i++) feed(block);
      return out; })"""
    assert node(listen + "(false)") == [{"during": False, "cut": False}]
    pieces = node(listen + "(true)")
    assert len(pieces) == 3 and all(p["during"] for p in pieces) and [p["cut"] for p in pieces] == [True, True, False]
