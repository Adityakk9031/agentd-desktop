"use strict";
// The floating bar: talk or type over any app. It keeps listening while it is
// open, so you can go on with the next thing, answer a question or say "stop".
// All text from the agent is inserted with textContent, never as HTML.

const shell = window.agentdBar || { show() {}, hide() {}, openApp() {}, height() {} };  // plain browser: nothing to resize
const FRESH_MS = 10 * 60 * 1000;  // after this long a new conversation starts

let running = null;     // { controller, runId }
let talk = null;        // this conversation, saved with the main window's chats
let question = null;    // the approval waiting for an answer
let next = "";          // said just as a task ended: done right after it
let open = false;       // whether the bar is on the screen
let handsFree = false;  // opened with "Hey agentd": answers and questions are spoken, and it closes by itself
let active = 0;         // when something last happened, for closing by itself
const REST_MS = 30 * 1000;  // hands-free, it stops listening after this long without a word

new ResizeObserver(() => shell.height($("bar").offsetHeight + 12)).observe($("bar"));

function clearCard(said) {
  $("bar-card").hidden = false;
  $("bar-said").textContent = said || "";
  for (const id of ["bar-steps", "bar-ask", "bar-answer"]) $(id).replaceChildren();
}
function show(text, bad) {
  $("bar-card").hidden = false;
  $("bar-answer").replaceChildren(bad ? el("div", { class: "error" }, text) : renderMarkdown(text));
}

function remember(entry) {
  if (!talk || Date.now() - talk.updated > FRESH_MS) talk = { id: crypto.randomUUID(), mode: "single", title: "", entries: [], updated: 0 };
  if (entry.kind === "user" && !talk.title) talk.title = entry.text.slice(0, 60);
  talk.entries = [...talk.entries, entry].slice(-60);
  talk.updated = Date.now();
  store.set("agentd.sessions.v2", [talk, ...store.get("agentd.sessions.v2", []).filter((s) => s.id !== talk.id)].slice(0, 40));
}

function history() {
  if (!talk || Date.now() - talk.updated > FRESH_MS) return [];
  return talk.entries.slice(-12).map((entry) => (entry.kind === "user" ? { role: "user", content: entry.text }
    : entry.kind === "result" ? { role: "assistant", content: (entry.result.final_answer || "")
        + (entry.result.journal ? "\n\nSteps taken:\n" + entry.result.journal : "") } : null)).filter(Boolean);
}

function ask(event) {
  const buttons = el("div", { class: "actions" });
  const answer = async (decision) => {
    question = null;
    $("bar-ask").replaceChildren();
    try { await api(`/api/runs/${running.runId}/actions/${event.id}`, { method: "POST", body: JSON.stringify({ decision }) }); }
    catch (error) { show(error.message, true); }
  };
  buttons.append(
    el("button", { class: "btn small", type: "button", onclick: () => answer("once") }, event.kind === "handoff" ? "I've done it, continue" : "Allow once"),
    event.once_only ? null : el("button", { class: "btn small secondary", type: "button", onclick: () => answer("always") }, "Allow for this task"),
    el("button", { class: "btn small secondary danger", type: "button", onclick: () => answer("deny") }, "Deny"));
  const sends = event.kind === "send";
  question = { id: event.id, answer, onceOnly: event.once_only, sends };
  if (handsFree) Voice.speak(event.kind === "handoff" ? event.title
    : `May I: ${event.title}? ${event.once_only ? "This one needs a click." : sends ? "Say send it, or no." : "Yes or no?"}`, true);
  $("bar-ask").replaceChildren(el("div", { class: "ask" },
    el("div", { class: "q" }, (event.kind === "handoff" ? "" : "May I: ") + event.title),
    event.detail ? el("pre", {}, event.detail) : null, buttons,
    el("p", { class: "muted" }, event.once_only ? "This one needs a click." : Voice.on ? (sends ? "Or say “send it” or “no”." : "Or say “yes”, “no”, or “always” for this task.") : "")));
}

function progress(events) {  // the bar comes back by itself when there is a question
  for (const event of events) {
    if (event.type === "action") {
      $("bar-steps").append(el("div", { class: "act running", id: "step-" + event.id }, el("span", { class: "mark" }), el("span", { class: "text" }, event.summary)));
      $("bar-steps").scrollTop = $("bar-steps").scrollHeight;
    } else if (event.type === "action_done") {
      const row = $("step-" + event.id);
      if (row) row.className = "act " + (event.ok ? "ok" : "fail");
    } else if (event.type === "note") {
      $("bar-answer").replaceChildren(el("div", { class: "working" }, event.text));
    } else if (event.type === "approval") { ask(event); shell.show(); }
    else if (event.type === "approval_resolved" && question && question.id === event.id) { question = null; $("bar-ask").replaceChildren(); }
  }
}

// Something new while a task runs: a correction, an addition or a question
async function tell(text) {
  Voice.hush();
  try {
    const { answer } = await api(`/api/runs/${running.runId}/say`, { method: "POST", body: JSON.stringify({ text }) });
    remember({ kind: "user", text });
    if (answer) {  // done at once, beside the task: its question, if any, still waits
      remember({ kind: "result", result: { final_answer: answer, model: "instant" } });
      $("bar-said").textContent = `${text}: ${answer}`;
      return;
    }
    question = null;
    $("bar-ask").replaceChildren();
    $("bar-said").textContent = text;
  } catch { next = text; if (!running) { next = ""; send(text); } }  // it had just finished
}

async function send(task, spoken = false) {
  if (!task) return;
  if (running) return tell(task);
  Voice.hush();
  const earlier = history();
  remember({ kind: "user", text: task });
  clearCard(task);
  $("bar-answer").replaceChildren(el("span", { class: "working" }, el("span", { class: "spinner" }), "Working…"));
  $("bar-stop").hidden = false;
  const runId = crypto.randomUUID();
  running = { controller: new AbortController(), runId };
  let seen = 0;
  const timer = setInterval(async () => {
    try {
      const { events } = await api(`/api/runs/${runId}`);
      const fresh = events.slice(seen);
      seen = events.length;
      progress(fresh);
    } catch { /* progress is best-effort */ }
  }, 400);
  try {
    const result = await api("/api/submit", { method: "POST", signal: running.controller.signal, body: JSON.stringify({
      task, mode: "agent", run_id: runId, source: "bar", spoken, access: store.get("agentd.access", "ask"),
      effort: store.get("agentd.effort", ""), history: earlier }) });
    remember({ kind: "result", result });
    show(result.final_answer || "Done.");
    shell.show();
    Voice.speak(result.final_answer || "", handsFree);
  } catch (error) {
    const text = error.name === "AbortError" ? "Stopped." : error.message;
    remember({ kind: "error", text });
    show(text, error.name !== "AbortError");
    if (handsFree && error.name !== "AbortError") Voice.speak("That did not work. The details are on the screen.", true);
  } finally {
    clearInterval(timer);
    running = null;
    question = null;
    active = Date.now();
    $("bar-ask").replaceChildren();
    $("bar-stop").hidden = true;
  }
  if (next) { const text = next; next = ""; send(text); }
}

function heard(said) {
  active = Date.now();
  const text = Voice.afterWake(said).rest;  // "Hey agentd" may be said again while it listens
  if (!text) return Voice.hush();
  if (Voice.isBye(text) && !question) { Voice.hush(); return shell.hide(); }  // a running task goes on
  if (Voice.isStop(text)) { Voice.hush(); next = ""; if (running) running.controller.abort(); return; }
  if (question) {
    if (Voice.isDeny(text)) return question.answer("deny");
    if (question.onceOnly && (Voice.isAllow(text) || Voice.isAlways(text))) return Voice.speak("This one needs a click.", true);  // paying and hand-overs
    if (Voice.isAlways(text) && !question.sends) return question.answer("always");
    if (Voice.isAllow(text, question.sends)) return question.answer("once");
    if (Voice.isAllow(text)) return Voice.speak("Say send it, to be sure.", true);  // a yes from somebody in the room is not enough
  }
  if (!running && Voice.isFiller(text) && !history().length) return;
  if (running && text.trim().split(/\s+/).length < 2) return;  // a stray word is not a new instruction
  send(text, true);
}

function micOff() {
  Voice.stop();
  $("bar-mic").classList.remove("on", "busy");
  $("bar-input").placeholder = "Say or type what you want done";
}

async function micOn() {
  let status;
  try { status = await api("/api/voice"); } catch (error) { return show(error.message, true); }
  if (!open) return;  // closed again meanwhile: a hidden bar never listens
  if (!status.ready) return offerVoice(status);
  $("bar-mic").classList.add("on");
  $("bar-input").placeholder = "Listening…";
  try {
    await Voice.listen({ onText: heard, onError: (error) => show(error.message, true),
      onLevel: (level) => $("bar-mic").style.setProperty("--level", level.toFixed(2)),
      onThinking: (busy) => $("bar-mic").classList.toggle("busy", busy) });
  } catch (error) {
    micOff();
    show(error.name === "NotAllowedError" ? "agentd may not use the microphone. Allow it in Windows Settings, Privacy & security, Microphone."
      : error.name === "NotFoundError" ? "No microphone was found. You can type here instead." : error.message, true);
  }
}

function offerVoice(status) {
  if (!status.available) return;  // typing still works
  clearCard("");
  const button = el("button", { class: "btn small", type: "button", onclick: async () => {
    button.disabled = true;
    try {
      await Voice.prepare("base", (done) => { button.textContent = `Downloading… ${percent(done)}`; });
      $("bar-card").hidden = true;
      micOn();
    } catch (error) { show(error.message, true); }
  } }, "Turn voice on (78 MB download)");
  $("bar-answer").replaceChildren(el("p", {}, "To talk to agentd, download the speech model once. Speech is turned into text on this computer and never sent anywhere."), button);
}

Voice.expectCommands();
$("bar-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const task = $("bar-input").value.trim();
  $("bar-input").value = "";
  if (question && Voice.isDeny(task)) return question.answer("deny");
  if (question && Voice.isAllow(task, question.sends) && !question.onceOnly) return question.answer("once");
  send(task);
});
$("bar-mic").addEventListener("click", () => (Voice.on ? micOff() : micOn()));
$("bar-stop").addEventListener("click", () => { next = ""; if (running) running.controller.abort(); });
$("bar-hide").addEventListener("click", () => shell.hide());
$("bar-open").addEventListener("click", () => shell.openApp());
window.addEventListener("keydown", (event) => { if (event.key === "Escape" && !running) shell.hide(); });

// Called by the desktop app when the bar appears and disappears
window.barShown = () => { open = true; if (!running) $("bar-card").hidden = true; micOn(); };
window.barHidden = () => { open = false; handsFree = false; micOff(); Voice.hush(); };  // a hidden bar never listens; a running task goes on

// Called when the wake words were heard. more: a command followed them, and wav is its sound.
window.barWoken = async ({ wav, more }) => {
  let rest = "";
  handsFree = true;
  active = Date.now();
  Voice.chime();
  window.barShown();
  if (more) {  // the command was said in the same breath
    clearCard("");
    $("bar-answer").replaceChildren(el("span", { class: "working" }, el("span", { class: "spinner" }), "One moment…"));
    try { rest = Voice.afterName((await Voice.transcribe(Voice.fromWav(wav))).text); }
    catch (error) { return show(error.message, true); }
    if (!running) $("bar-card").hidden = true;
  }
  if (rest) heard(rest);
};
setInterval(() => {
  if (!handsFree || running || question || Voice.talking || $("bar-input").value) { if (Voice.talking) active = Date.now(); return; }
  if (Date.now() - active > REST_MS) shell.hide();
}, 1000);
