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


def test_the_wake_words_are_recognised_and_taken_off():
    cases = {
        "Hey Agent D, open YouTube.": [True, "open YouTube."], "OK Agent D. Scroll down.": [True, "Scroll down."],
        "Hey agent D": [True, ""], "Hey agentd, close this tab": [True, "close this tab"], "Hey agent, open Notepad": [True, "open Notepad"],
        "Hey agent is waiting outside.": [False, "Hey agent is waiting outside."],
        "The agent said no.": [False, "The agent said no."], "Agents are here": [False, "Agents are here"],
        "open YouTube": [False, "open YouTube"], "My agent called": [False, "My agent called"],
    }
    heard = node(f"{json.dumps(list(cases))}.map((t) => {{ const a = Voice.afterWake(t); return [a.woken, a.rest]; }})")
    assert dict(zip(cases, heard)) == cases


def test_the_end_of_the_name_is_taken_off_a_command():
    cases = {"D, open YouTube": "open YouTube", "Dee. Scroll down.": "Scroll down.", "open YouTube": "open YouTube",
             "Hey agent D, close this tab": "close this tab", "Delete the last line": "Delete the last line", "D": ""}
    assert dict(zip(cases, node(f"{json.dumps(list(cases))}.map((t) => Voice.afterName(t))"))) == cases


def test_text_starts_during_the_pause_and_a_whole_command_does_not_wait():
    run = """((instant, blocks) => { const out = [], started = []; let n = 0;
      const feed = Voice.sentenceFinder((s, how) => out.push([n, s.length, how.cut, Boolean(how.early)]), null, () => false,
        (s) => { started.push(n); return { instant, text: null }; });
      const loud = new Float32Array(512).fill(0.2), quiet = new Float32Array(512).fill(0.001);
      for (const [b, times] of blocks) for (let i = 0; i < times; i++) { n++; feed(b ? loud : quiet); }
      return { out, started }; })"""
    plain = node(run + "(false, [[0,20],[1,30],[0,40]])")
    quick = node(run + "(true, [[0,20],[1,30],[0,40]])")
    assert len(plain["started"]) == len(quick["started"]) == 1
    assert quick["out"][0][0] < plain["out"][0][0] and quick["out"][0][2] is False and quick["out"][0][3]
    # Going on after a short pause: one sentence, the early text is thrown away, and it is not tried again
    on = node(run + "(true, [[0,20],[1,30],[0,11],[1,30],[0,40]])")
    assert len(on["out"]) == 1 and len(on["started"]) == 1 and on["out"][0][3] is False
    # A long sentence is not worth a try
    assert node(run + "(true, [[0,20],[1,150],[0,40]])")["started"] == []


def test_sound_from_the_wake_listener_is_read():
    wav = """(() => { const b = Buffer.alloc(44 + 8); b.write("RIFF", 0); b.write("WAVEfmt ", 8); b.writeUInt32LE(16, 16);
      b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22); b.writeUInt32LE(32000, 24); b.writeUInt16LE(16, 34); b.write("data", 36);
      b.writeUInt32LE(8, 40); [16384, 0, -16384, 0].forEach((v, i) => b.writeInt16LE(v, 44 + i * 2)); return b.toString("base64"); })()"""
    assert node(f"[...Voice.fromWav({wav})]") == [0.5, -0.5]


def test_a_microphone_stopped_while_starting_is_let_go():
    script = ("const window={speechSynthesis:{speaking:false,cancel(){}}},store={get:()=>''};let give,off=0;"
              "Object.defineProperty(globalThis,'navigator',{value:{mediaDevices:{getUserMedia:()=>new Promise((r)=>{give=r;})}}});"
              "globalThis.AudioContext=class{constructor(){throw new Error('must not start')}};"
              + VOICE.read_text(encoding="utf-8").replace('"use strict";', "", 1)
              + ";const l=Voice.listen({});Voice.stop();give({getTracks:()=>[{stop(){off++}}]});"
                "l.then(()=>process.stdout.write(JSON.stringify([off,Voice.on])))")
    done = subprocess.run(["node", "-"], input=script.encode("utf-8"), capture_output=True, timeout=30)
    assert json.loads(done.stdout.decode("utf-8")) == [1, False], done.stderr.decode("utf-8")
