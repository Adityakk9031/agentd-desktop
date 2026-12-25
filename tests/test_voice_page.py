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
      for (const [block, times] of [[quiet, 20], [loud, 190], [quiet, 40]]) for (let i = 0; i < times; i++) feed(i % 12 ? block : quiet);  // speech dips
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
      for (const [b, times] of blocks) for (let i = 0; i < times; i++) { n++; feed(b && i % 12 ? loud : quiet); }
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


FEED = """((plan, how = {}) => { const out = []; let n = 0;
  const feed = Voice.sentenceFinder((s) => out.push(n), null, () => false, null, how.end);
  const block = (level) => new Float32Array(512).fill(level);
  for (const [level, times, dips] of plan) for (let i = 0; i < times; i++) { n++; feed(block(dips && i % 12 === 0 ? 0.001 : level)); }
  return { out, finished: how.finish ? feed.finish() : null, after: out.length }; })"""


def test_a_second_click_ends_the_sentence_and_keeps_it():
    assert node(FEED + "([[0.001,20],[0.2,40,1]], {finish:true})") == {"out": [60], "finished": True, "after": 1}
    assert node(FEED + "([[0.001,60]], {finish:true})") == {"out": [], "finished": False, "after": 0}


def test_a_pause_for_thought_does_not_end_a_task_in_the_chat_box():
    plan = "[[0.001,20],[0.2,30,1],[0.001,32],[0.2,30,1],[0.001,50]]"  # a pause of one second
    assert len(node(FEED + f"({plan})")["out"]) == 2
    assert len(node(FEED + f"({plan}, {{end:1300}})")["out"]) == 1


def test_a_fan_does_not_keep_the_microphone_waiting():
    # The fan is already loud when the microphone starts; then someone speaks over it, and stops
    out = node(FEED + "([[0.03,150],[0.25,40],[0.03,60]])")["out"]
    assert out[-1] < 150 + 40 + 40, "the end of the sentence was not found"


def _button(clicks, extra=""):
    """The chat box's own microphone code, with a pretend page, microphone and server."""
    app = (VOICE.parent / "app.js").read_text(encoding="utf-8")
    code = app[app.index("const MIC_SILENT_MS"):app.index("async function openVoice() {")]
    script = """
      const made = {}, $ = (id) => made[id] ??= { value: "", hidden: false, textContent: "", title: "", style: { setProperty() {} }, sent: 0,
        requestSubmit() { this.sent += 1; }, on: {}, addEventListener(name, f) { this.on[name] = f; },
        classList: { all: new Set(), add(...c) { c.forEach((x) => this.all.add(x)); }, remove(...c) { c.forEach((x) => this.all.delete(x)); },
          contains(c) { return this.all.has(c); }, toggle(c, on) { on ? this.all.add(c) : this.all.delete(c); } } };
      const calls = [], shellApp = { micInUse: (on) => calls.push(on) }, taskInput = $("task"), openVoice = () => calls.push("setup");
      let running = null, how = null, ready = true, finish = true;
      const api = async () => ({ ready }), Voice = { on: false, hush() {}, stop() { this.on = false; }, isStop: (t) => t === "stop",
        afterWake: (t) => ({ rest: t.replace(/^hey agentd,? */i, "") }), finish: () => finish, async listen(h) { how = h; this.on = true; } };
      const click = () => $("mic").on.click(), soon = () => new Promise((r) => setTimeout(r, 5));
    """ + code + f"(async () => {{ {clicks} ; process.stdout.write(JSON.stringify({{ task: taskInput.value, sent: $('composer').sent, hint: $('mic-hint').textContent, on: $('mic').classList.contains('on'), calls {extra} }})); process.exit(0); }})();"
    done = subprocess.run(["node", "-"], input=script.encode("utf-8"), capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr.decode("utf-8")
    return json.loads(done.stdout.decode("utf-8"))


def test_the_chat_microphone_sends_what_was_said():
    # Clicked again before the text is there: it still arrives, without the wake words, and "Hey agentd" rested meanwhile
    got = _button("await click(); await soon(); click(); how.onText('Hey agentd, open YouTube')")
    assert got == {"task": "open YouTube", "sent": 1, "hint": "", "on": False, "calls": [True, False]}


def test_the_chat_microphone_never_fails_silently():
    assert "heard nothing" in _button("finish = false; await click(); await soon(); click()")["hint"]
    assert "could not make out" in _button("await click(); await soon(); how.onEmpty()")["hint"]
    assert "another app" in _button("Voice.listen = async () => { throw Object.assign(new Error('x'), { name: 'NotReadableError' }); }; await click(); await soon()")["hint"].lower()
    lost = _button("Voice.listen = async () => { throw new Error('No connection'); }; await click(); await soon()")
    assert lost["hint"] == "No connection" and not lost["on"]
    assert "Listening" in _button("await click(); await new Promise((r) => setTimeout(r, 200))")["hint"]
    assert _button("ready = false; await click(); await soon()")["calls"] == [False, "setup"]


def test_natural_answers_are_understood():
    said = {
        "stop": ["Stop.", "please stop", "Stop it now!", "okay stop", "Top.", "bas karo", "ruk jao", "band karo", "Wait, wait"[:4], "that's enough", "रुको", "बस।", "cancel that please"],
        "yes": ["Yes.", "yeah", "Okay.", "ok go ahead", "yes please", "Sure!", "go ahead", "haan", "Haan kar do", "theek hai", "हाँ, कर दो।", "allow it"],
        "no": ["No.", "no, don't do that", "nope", "No thanks.", "nahi", "mat karo", "नहीं, मत करो।", "deny", "Don't."],
        "always": ["always", "yes to all", "Allow for this task."],
        "none": ["Yesterday I was sick", "no more than five shoes", "stop the timer at five", "okay open YouTube", "yes or no", "note this down", "allow me to explain"],
    }
    words = [w for group in said.values() for w in group]
    heard = node(f"{json.dumps(words)}.map((t) => Voice.isStop(t) ? 'stop' : Voice.isAlways(t) ? 'always' : Voice.isDeny(t) ? 'no' : Voice.isAllow(t) ? 'yes' : 'none')")
    assert dict(zip(words, heard)) == {w: kind for kind, group in said.items() for w in group}


def test_a_stray_yes_does_not_send_a_message():
    clear = ["Send it.", "yes, send it", "allow it", "bhej do", "Yes, delete it", "हाँ, भेज दो"]
    stray = ["Yes.", "okay", "haan", "go ahead", "do it", "sure"]
    assert node(f"{json.dumps(clear + stray)}.map((t) => Voice.isAllow(t, true))") == [True] * len(clear) + [False] * len(stray)


def test_words_into_the_room_are_not_tasks():
    assert node("['Hmm.', 'thank you', 'okay', 'achha', 'Hello?'].map(Voice.isFiller)") == [True] * 5
    assert node("['open YouTube', 'thank you, now close it'].map(Voice.isFiller)") == [False] * 2
