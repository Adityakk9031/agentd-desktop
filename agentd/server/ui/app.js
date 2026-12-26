"use strict";
// The screens for agentd. Runs in the desktop app (Electron) and in a browser.
// All text from the agent is inserted with textContent, never as HTML.

// Shared helpers ($, el, api, store, pill) are in common.js; microphone and speech are in voice.js.

// ------------------------------------------------------------------ sessions
// A session is one conversation. mode: "single" (Chat) or "team" (Agents).

let sessions = store.get("agentd.sessions.v2", []);
let current = null;      // the open session
let mode = "single";     // mode of the composer when no session is open yet
let providers = [];
let currentModel = null;

const MODES = {
  single: {
    title: "What can I do for you?",
    sub: "I can work with your files, use your apps and browse the web. I ask before changing anything.",
    placeholder: "Give a task…",
    ideas: ["What is taking up space in my Downloads folder?", "Create a notes.txt on my Desktop with today's date", "Open YouTube and play some lofi music"],
  },
  team: {
    title: "Put a team of agents on it",
    sub: "A supervisor splits your task, agents work on the parts at the same time, and a lead writes the answer.",
    placeholder: "Describe a bigger task for the team…",
    ideas: [
      "Compare the three best laptops under 60,000 rupees and recommend one",
      "Plan a three-day trip to Goa: weather, places to see and a budget",
      "Research today's AI news and write a one-page brief",
    ],
  },
};

function saveSessions() {
  sessions = sessions.slice(0, 40);
  store.set("agentd.sessions.v2", sessions);
  renderRecents();
}

function renderRecents() {
  const list = $("recents");
  if (!sessions.length) return list.replaceChildren(el("div", { class: "none" }, "Your chats will appear here."));
  list.replaceChildren(...sessions.map((s) => el("button", {
    class: "recent" + (current && current.id === s.id ? " active" : ""), type: "button", onclick: () => openSession(s.id),
  },
    el("span", { class: "t" }, s.title || "New chat"),
    s.mode === "team" ? el("span", { class: "tag" }, "team") : null,
    el("span", { class: "x", title: "Delete", onclick: (event) => { event.stopPropagation(); deleteSession(s.id); } }, "×"))));
}

function deleteSession(id) {
  sessions = sessions.filter((s) => s.id !== id);
  if (current && current.id === id) startNew(mode);
  saveSessions();
}

function applyMode() {
  const info = MODES[mode];
  $("hero-title").textContent = info.title;
  $("hero-sub").textContent = info.sub;
  $("task").placeholder = info.placeholder;
  $("mode-chip").hidden = mode !== "team";
  document.querySelectorAll(".nav-item[data-mode]").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode && $("view-chat").classList.contains("active")));
  renderEmptyExtras();
}

function renderEmptyExtras() {
  const box = $("suggestions");
  const ready = Boolean(currentModel);
  if (!ready && $("chat-provider").dataset.ready === "1") {
    // First run: nothing connected yet
    return box.replaceChildren(el("div", { class: "onboard" },
      el("p", {}, "Connect an AI to get started. You bring the key; it stays on this computer."),
      el("div", { class: "choices" }, Object.entries(CHAT_PROVIDERS).map(([id, label]) =>
        el("button", { type: "button", onclick: () => { $("chat-provider").value = id; chooseProvider(id); } }, label)))));
  }
  box.replaceChildren(...MODES[mode].ideas.map((idea) =>
    el("button", { class: "suggestion", type: "button", onclick: () => { $("task").value = idea; $("task").focus(); } }, idea)));
}

function startNew(newMode) {
  mode = newMode || mode;
  current = null;
  messages.replaceChildren();
  $("view-chat").classList.add("empty");
  show("chat");
  applyMode();
  renderRecents();
  $("task").focus();
}

function openSession(id) {
  const session = sessions.find((s) => s.id === id);
  if (!session) return;
  current = session;
  mode = session.mode;
  messages.replaceChildren();
  $("view-chat").classList.remove("empty");
  for (const entry of session.entries) renderEntry(entry);
  show("chat");
  applyMode();
  renderRecents();
}

function record(entry) {
  if (!current) {
    current = { id: crypto.randomUUID(), mode, title: "", entries: [], updated: Date.now() };
    sessions.unshift(current);
  }
  if (entry.kind === "user" && !current.title) current.title = entry.text.slice(0, 60);
  current.entries.push(entry);
  current.entries = current.entries.slice(-60);
  current.updated = Date.now();
  sessions = [current, ...sessions.filter((s) => s.id !== current.id)];
  saveSessions();
}

function renderEntry(entry) {
  if (entry.kind === "user") addMessage("user", el("div", { class: "body" }, entry.text));
  else if (entry.kind === "result") renderResult(entry.result);
  else if (entry.kind === "error") addMessage("agent error", el("div", { class: "body" }, entry.text));
}

// ---------------------------------------------------------------- navigation

const loaders = { tools: loadTools, automations: loadAutomations, logins: loadLogins };

function show(view) {
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  document.querySelectorAll(".nav-item").forEach((b) =>
    b.classList.toggle("active", b.dataset.view === view && (!b.dataset.mode || b.dataset.mode === mode)));
  if (loaders[view]) loaders[view]();
}

document.querySelectorAll(".nav-item").forEach((button) => button.addEventListener("click", () => {
  if (button.dataset.mode) {
    // Chat / Agents: keep the open conversation if it is of that kind, else start fresh
    if (current && current.mode === button.dataset.mode) { mode = current.mode; show("chat"); applyMode(); }
    else startNew(button.dataset.mode);
  } else show(button.dataset.view);
}));
$("new-chat").addEventListener("click", () => startNew(mode));

// -------------------------------------------------------------------- status

async function refreshStatus() {
  try {
    const status = await api("/api/status");
    $("version").textContent = `v${status.version}`;
    const working = new Set(status.models.filter((m) => m.status === "ok").map((m) => m.role));
    const ready = working.has("planner") && working.has("worker");
    $("status-dot").className = `dot ${ready ? "ok" : "bad"}`;
    const planner = status.models.find((m) => m.role === "planner" && m.status === "ok");
    $("status-text").textContent = ready ? planner.model : "No model connected";
    return status;
  } catch {
    $("status-dot").className = "dot bad";
    $("status-text").textContent = "Agent not reachable";
    return null;
  }
}

// ---------------------------------------------------------------------- chat

const messages = $("messages");
const taskInput = $("task");

function addMessage(kind, ...content) {
  $("view-chat").classList.remove("empty");
  const node = el("div", { class: `msg ${kind}` }, ...content);
  messages.append(node);
  messages.scrollTop = messages.scrollHeight;
  return node;
}

// --- the agent team board: live while running, and kept with the answer

function teamBoard() {
  const head = el("span", {}, "Supervisor is planning the work…");
  const spinner = el("span", { class: "spinner" });
  const rows = el("div", {});
  const node = el("div", { class: "board" }, el("div", { class: "board-head" }, spinner, head), rows);
  const byId = new Map();

  function addAgent(agent) {
    const tools = el("div", { class: "tools" });
    const extra = el("div", {});
    const row = el("div", { class: "agent" },
      el("span", { class: "state" }),
      el("div", { class: "who" }, agent.name, " ", el("span", {}, "· " + agent.role)),
      el("div", { class: "job" }, agent.task), tools, extra);
    byId.set(agent.id, { row, tools, extra });
    rows.append(row);
  }
  function setTools(id, names) {
    const entry = byId.get(id);
    if (entry) entry.tools.replaceChildren(...[...new Set(names || [])].map((n) => pill(n)));
  }
  function finish(text) { spinner.remove(); head.textContent = text; }

  return {
    node,
    apply(events) {
      for (const event of events) {
        if (event.type === "planned" && !byId.size) {
          event.agents.forEach(addAgent);
          head.textContent = event.agents.length === 1 ? "One agent is on it" : `${event.agents.length} agents are working at the same time`;
        } else if (event.type === "agent_started" && byId.has(event.id)) {
          byId.get(event.id).row.className = "agent working";
        } else if (event.type === "agent_done" && byId.has(event.id)) {
          byId.get(event.id).row.className = "agent " + (event.success ? "done" : "failed");
          setTools(event.id, event.tools_used);
        } else if (event.type === "combining") {
          head.textContent = "Lead is writing the final answer…";
        }
      }
    },
    showFinal(agents) {
      if (!byId.size) agents.forEach(addAgent);
      for (const agent of agents) {
        const entry = byId.get(agent.id);
        if (!entry) continue;
        entry.row.className = "agent " + (agent.success ? "done" : "failed");
        setTools(agent.id, agent.tools_used);
        entry.extra.replaceChildren(agent.success
          ? el("details", {}, el("summary", {}, "Report"), el("div", { class: "report" }, renderMarkdown(agent.output)))
          : el("div", { class: "err" }, agent.error || "Failed"));
      }
      const failed = agents.filter((a) => !a.success).length;
      finish(`${agents.length} agent${agents.length > 1 ? "s" : ""} finished` + (failed ? `, ${failed} failed` : ""));
    },
  };
}

function activityFeed(runId) {
  // Shows each thing the agent does as it happens, and its questions.
  const list = el("div", { class: "activity" });
  const asks = el("div", {});
  const node = el("div", {}, list, asks);
  const rows = new Map();

  function addAction(id, summary, state) {
    const row = el("div", { class: "act " + state }, el("span", { class: "mark" }), el("span", { class: "text" }, summary));
    rows.set(id, row);
    list.append(row);
  }
  function question(event) {
    const card = el("div", { class: "ask" }, el("div", { class: "q" }, (event.kind === "handoff" ? "" : "The agent wants to: ") + event.title),
      event.detail ? el("pre", {}, event.detail) : null);
    const buttons = el("div", { class: "actions" });
    const answer = async (decision, label) => {
      buttons.querySelectorAll("button").forEach((b) => (b.disabled = true));
      try {
        await api(`/api/runs/${runId}/actions/${event.id}`, { method: "POST", body: JSON.stringify({ decision }) });
        buttons.replaceChildren(pill(label, decision === "deny" ? "fail" : "ok"));
      } catch (error) { buttons.replaceChildren(el("span", { class: "muted" }, error.message)); }
      card.classList.add("done");
    };
    buttons.append(
      el("button", { class: "btn small", type: "button", onclick: () => answer("once", event.kind === "handoff" ? "Continued" : "Allowed") },
        event.kind === "handoff" ? "I've done it, continue" : ({ purchase: "Yes, do it", connect: "Connect", automation: "Yes" })[event.kind] || "Allow once"),
      event.once_only ? null : el("button", { class: "btn small secondary", type: "button", onclick: () => answer("always", "Allowed for this task") }, "Allow for this task"),
      el("button", { class: "btn small secondary danger", type: "button", onclick: () => answer("deny", "Denied") }, "Deny"));
    card.append(buttons);
    card.dataset.ask = event.id;
    asks.append(card);
  }

  return {
    node,
    apply(events) {
      for (const event of events) {
        if (event.type === "action") addAction(event.id, event.summary, "running");
        else if (event.type === "action_done" && rows.has(event.id)) rows.get(event.id).className = "act " + (event.ok ? "ok" : "fail");
        else if (event.type === "approval") {
          question(event);
          if (window.agentdApp?.attention && !events.some((e) => e.type === "approval_resolved" && e.id === event.id)) window.agentdApp.attention("question", event.title);
        }
        else if (event.type === "note") list.append(el("div", { class: "act note" }, event.text));
        else if (event.type === "reviewed") addAction("reviewed-" + list.childElementCount, "Approved by the reviewer: " + event.title, "ok reviewed");
        else if (event.type === "approval_resolved") {
          const card = asks.querySelector(`[data-ask="${event.id}"]`);
          if (card && !card.classList.contains("done")) { card.classList.add("done"); card.querySelector(".actions").replaceChildren(pill({ deny: "Denied", changed: "You said something else" }[event.decision] || "Allowed", ["deny", "changed"].includes(event.decision) ? "fail" : "ok")); }
        }
      }
    },
  };
}

function actionList(actions) {
  return actions.map((a) => el("div", { class: "act " + (a.ok === false ? "fail" : "ok") },
    el("span", { class: "mark" }), el("span", { class: "text" }, a.summary)));
}

function copyButton(text) {
  // Copies the answer as written (Markdown), like other chat apps
  const button = el("button", { class: "copy-answer", type: "button", title: "Copy answer" }, "Copy");
  button.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(text); button.textContent = "Copied"; }
    catch { button.textContent = "Could not copy"; }
    setTimeout(() => { button.textContent = "Copy"; }, 1500);
  });
  return button;
}

function learnButton() {
  return el("button", { class: "copy-answer learn", type: "button", title: "Save how this was done as a skill, so the agent can do it again faster",
    onclick: (event) => {
      if (running) return;
      event.currentTarget.disabled = true;
      taskInput.value = "Save what you just did as a skill, so you can do it again next time.";
      $("composer").requestSubmit();
    } }, "Save as skill");
}

const tokens = (n) => n < 1000 ? String(n) : n < 1e6 ? `${(n / 1000).toFixed(n < 1e4 ? 1 : 0)}k` : `${(n / 1e6).toFixed(1)}M`;

// What this answer took: most of a long task is read again and again from the provider's cache, which costs far less
function usageNote(result) {
  if (result.model === "instant") return el("span", {}, "Done without the AI, no cost");
  const u = result.usage;
  if (!u || !u.calls) return null;
  return el("span", { title: `${u.calls} calls to the AI. Read: ${tokens(u.read)}, of that ${tokens(u.cached)} from the cheaper cache. Written: ${tokens(u.written)}.` },
    `${tokens(u.read + u.written)} tokens` + (u.cached ? `, ${Math.round(100 * u.cached / (u.read || 1))}% at the cheaper cache price` : ""));
}

function renderResult(result) {
  const text = result.final_answer || "Done.";
  const issues = result.issues || [];
  const parts = [];

  if (result.agents) {
    const board = teamBoard();
    board.showFinal(result.agents);
    parts.push(board.node);
  }
  // Tasks with several steps can be kept as a skill (Hermes Agent's /learn): the agent writes it, you approve it
  const learnable = !result.agents && (result.actions || []).filter((x) => x.ok !== false).length >= 2;
  parts.push(el("div", { class: "body answer" }, renderMarkdown(text), copyButton(text), learnable ? learnButton() : null));
  parts.push(el("div", { class: "meta" }, result.failed ? pill("Not finished", "fail") : null, usageNote(result)));
  if (result.actions && result.actions.length) {
    const failed = result.actions.filter((a) => a.ok === false).length;
    parts.push(el("details", {}, el("summary", {},
      `${result.actions.length} action${result.actions.length > 1 ? "s" : ""}` + (failed ? `, ${failed} did not work` : "")),
      el("div", { class: "activity" }, actionList(result.actions))));
  }
  if (issues.length && !result.failed) parts.push(el("details", {}, el("summary", {}, `${issues.length} problem${issues.length > 1 ? "s" : ""} on the way`),
    issues.map((issue) => el("div", { class: "step" }, issue))));
  addMessage("agent", ...parts);
}

taskInput.addEventListener("input", () => {
  showSend();
  taskInput.style.height = "auto";
  taskInput.style.height = `${taskInput.scrollHeight}px`;
});
taskInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); $("composer").requestSubmit(); }
});

let running = null; // AbortController of the task in progress
let next = "";      // written just as a task ended: sent right after it

// While the agent works the button is "Stop"; once you write something it sends that to the agent
const telling = () => Boolean(running && !running.team && taskInput.value.trim());
function showSend() {
  $("send").classList.toggle("stop", Boolean(running) && !telling());
  $("send").title = !running ? "Send" : telling() ? "Tell the agent" : "Stop";
  taskInput.placeholder = running && !running.team ? "Add or correct something while it works" : IDLE_TEXT;
}
const IDLE_TEXT = taskInput.placeholder;

async function tell(text) {
  const run = running;
  taskInput.value = ""; taskInput.style.height = "auto";
  showSend();
  try {
    const { answer } = await api(`/api/runs/${run.runId}/say`, { method: "POST", body: JSON.stringify({ text }) });
    addMessage("user", el("div", { class: "body" }, text));
    record({ kind: "user", text });
    if (answer) {  // done at once, beside the task
      addMessage("agent", el("div", { class: "body answer" }, answer));
      record({ kind: "result", result: { final_answer: answer, model: "instant" } });
    }
    messages.append(run.waiting);  // the work goes on below what you said
    messages.scrollTop = messages.scrollHeight;
  } catch {  // it had just finished
    taskInput.value = text;
    if (running) next = text; else $("composer").requestSubmit();
  }
}

$("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (telling()) return tell(taskInput.value.trim());
  if (running) {
    if (!taskInput.value.trim() || event.submitter) { next = ""; running.abort(); }  // an agent team can only be stopped
    return;
  }
  const task = taskInput.value.trim();
  if (!task) return;
  taskInput.value = ""; taskInput.style.height = "auto";
  running = new AbortController();
  running.team = mode === "team";
  showSend();
  addMessage("user", el("div", { class: "body" }, task));
  record({ kind: "user", text: task });

  const team = mode === "team";
  const runId = crypto.randomUUID();
  running.runId = runId;
  const started = Date.now();
  const label = el("span", {}, "Working… 0s");
  const board = team ? teamBoard() : null;
  const feed = activityFeed(runId);
  const waiting = addMessage("agent", board ? board.node : null, feed.node, el("div", { class: "working" }, el("span", { class: "spinner" }), label));
  running.waiting = waiting;
  let seen = 0;
  const timer = setInterval(async () => {
    label.textContent = `Working… ${Math.round((Date.now() - started) / 1000)}s`;
    try {
      const { events } = await api(`/api/runs/${runId}`);
      const fresh = events.slice(seen);
      seen = events.length;
      if (!fresh.length) return;
      if (board) board.apply(fresh);
      feed.apply(fresh);
      messages.scrollTop = messages.scrollHeight;
    } catch { /* progress is best-effort */ }
  }, 700);

  // Earlier turns of this conversation, so follow-up messages make sense
  const history = (current ? current.entries.slice(0, -1) : []).slice(-12).map((entry) => (
    entry.kind === "user" ? { role: "user", content: entry.text }
      : entry.kind === "result" ? { role: "assistant", content: (entry.result.final_answer || "")
          + (entry.result.journal ? "\n\nSteps taken:\n" + entry.result.journal : "") } : null)).filter(Boolean);

  const session = current;
  try {
    const result = await api("/api/submit", {
      method: "POST", signal: running.signal,
      body: JSON.stringify({ task, mode: team ? "team" : "agent", run_id: runId, access: $("access").value,
                             effort: $("effort").value, history }),
    });
    record({ kind: "result", result });
    if (current === session) { waiting.remove(); renderResult(result); }
    Voice.speak(result.final_answer || "");
    if (Date.now() - started > 8000 && window.agentdApp?.attention) window.agentdApp.attention("done", result.final_answer || "Done.");
  } catch (error) {
    const text = error.name === "AbortError" ? "Stopped." : error.message;
    record({ kind: "error", text });
    if (current === session) { waiting.remove(); addMessage("agent error", el("div", { class: "body" }, text)); }
  } finally {
    clearInterval(timer);
    running = null;
    showSend();
    taskInput.focus();
    refreshStatus();
    if (next && current === session) { next = ""; $("composer").requestSubmit(); }
  }
});

// --------------------------------------------------------------------- voice

const shellApp = window.agentdApp;  // only in the desktop app on Windows

const MIC_SILENT_MS = 8000, MIC_OFF_MS = 30000;  // say that nothing is heard; then switch off
let micWatch = 0, micProblem = 0;

// One line above the buttons says what the microphone is doing
function micHint(text, problem = false) {
  clearTimeout(micProblem);
  $("mic-hint").textContent = text;
  $("mic-hint").hidden = !text;
  $("mic-hint").classList.toggle("fail", problem);
  if (problem) micProblem = setTimeout(() => micHint(""), 12000);
}

function micOff(problem = "") {
  clearInterval(micWatch);
  Voice.stop();
  $("mic").classList.remove("on", "busy");
  $("mic").title = "Talk to agentd";
  micHint(problem, Boolean(problem));
  if (shellApp) shellApp.micInUse(false);
}

async function micOn() {
  Voice.hush();
  $("mic").classList.add("on");
  $("mic").title = "Listening. Click when you are done.";
  micHint("Starting the microphone…");
  let speaking = false, heardAt = Date.now(), said = "";
  const tell = (text) => { if (text !== said) micHint(said = text); };
  try {
    const status = await api("/api/voice");
    if (!status.ready) { micOff(); return openVoice(); }
    if (shellApp) shellApp.micInUse(true);  // "Hey agentd" must not open the bar as well
    await Voice.listen({
      endMs: 1300,  // people pause to think while they give a task
      onLevel: (level, talking) => {
        $("mic").style.setProperty("--level", level.toFixed(2));
        speaking = talking;
        if (talking) heardAt = Date.now();
      },
      onThinking: (busy) => { $("mic").classList.toggle("busy", busy); heardAt = Date.now(); },
      onError: (error) => micOff(error.message),
      onEmpty: () => micOff(MIC_UNCLEAR),
      onText: (text) => {  // one sentence, then it is sent
        micOff();
        if (running && Voice.isStop(text)) { running.abort(); return; }
        const task = Voice.afterWake(text).rest;  // "Hey agentd, ..." is not part of the task
        if (!task) return;
        taskInput.value = (taskInput.value.trim() + " " + task).trim();
        $("composer").requestSubmit();
      },
    });
    if (!Voice.on) return;  // switched off while starting
    heardAt = Date.now();
    clearInterval(micWatch);
    micWatch = setInterval(() => {
      const silent = Date.now() - heardAt;
      if ($("mic").classList.contains("busy")) tell("Turning your words into text…");
      else if (speaking) tell("Hearing you… pause or click the microphone when you are done.");
      else if (silent > MIC_OFF_MS) micOff("I heard nothing, so the microphone is off.");
      else if (silent > MIC_SILENT_MS) tell("I can’t hear you. Speak closer, or check the microphone in Windows Settings, System, Sound.");
      else tell("Listening… say your task.");
    }, 150);
  } catch (error) {
    micOff(error.name === "NotAllowedError" ? "agentd may not use the microphone. Allow it in Windows Settings, Privacy & security, Microphone."
      : error.name === "NotFoundError" ? "No microphone was found."
      : error.name === "NotReadableError" ? "The microphone could not be started. Another app may be using it." : error.message);
  }
}
const MIC_UNCLEAR = "I could not make out any words. Try again, a little louder.";

// The second click means "I am done": what was said is sent
$("mic").addEventListener("click", () => {
  if (!$("mic").classList.contains("on")) return micOn();
  if (!Voice.on) return micOff();  // still starting
  if (!Voice.finish()) return micOff("I heard nothing. Click the microphone, then speak.");
  $("mic").classList.add("busy");
});

async function openVoice() {
  $("voice-language").value = store.get("agentd.voice.language", "");
  $("voice-speak").checked = store.get("agentd.voice.speak", false);
  note("voice-status", "muted", "");
  $("voice-dialog").showModal();
  try { showVoice(await api("/api/voice")); await showHandsFree(); }
  catch (error) { note("voice-status", "fail", error.message); }
}
function showVoice(status) {
  if (status.ready) $("voice-model").value = status.model;
  const chosen = status.models.find((m) => m.id === $("voice-model").value);
  $("voice-get").disabled = status.downloading || !status.available;
  $("voice-get").hidden = chosen.ready;
  if (!status.available) note("voice-status", "fail", "Voice needs two more packages: pip install agentd-desktop[voice]");
  else if (chosen.ready) note("voice-status", "ok", "Voice is on. Click the microphone and speak.");
}
$("voice-open").addEventListener("click", openVoice);
async function showHandsFree() {
  const state = shellApp ? await shellApp.handsFree() : { possible: false };
  for (const id of ["hands-free-row", "hands-free-note"]) $(id).hidden = !state.possible;
  $("hands-free").checked = Boolean(state.on);
  if (state.error) note("voice-status", "fail", state.error);
}
$("hands-free").addEventListener("change", async () => {
  const wanted = $("hands-free").checked;
  $("hands-free").disabled = true;
  try {
    if (wanted && !(await api("/api/voice")).ready) {
      $("hands-free").checked = false;
      note("voice-status", "fail", "Turn voice on first, then choose this.");
      return;
    }
    note("voice-status", "muted", wanted ? "Starting…" : "");
    const state = await shellApp.setHandsFree(wanted);
    $("hands-free").checked = state.on;
    note("voice-status", state.error ? "fail" : "ok", state.error || (state.on ? "Say “Hey agentd” any time." : ""));
  } catch (error) { note("voice-status", "fail", error.message); }
  finally { $("hands-free").disabled = false; }
});
$("voice-close").addEventListener("click", () => $("voice-dialog").close());
$("voice-model").addEventListener("change", async () => {
  const model = $("voice-model").value;
  const status = await api("/api/voice");
  const ready = status.models.find((m) => m.id === model).ready;
  $("voice-get").hidden = ready;
  note("voice-status", "muted", "");
  if (ready) showVoice(await api("/api/voice/prepare", { method: "POST", body: JSON.stringify({ model }) }));  // already here: just use it
});
$("voice-language").addEventListener("change", () => store.set("agentd.voice.language", $("voice-language").value));
$("voice-speak").addEventListener("change", () => store.set("agentd.voice.speak", $("voice-speak").checked));
$("voice-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("voice-get").disabled = true;
  try {
    showVoice(await Voice.prepare($("voice-model").value, (done) =>
      note("voice-status", "muted", `Downloading the speech model… ${percent(done)}`)));
  } catch (error) { note("voice-status", "fail", error.message); }
  $("voice-get").disabled = false;
});

// The floating bar saves its conversations in the same place
window.addEventListener("storage", (event) => {
  if (event.key !== "agentd.sessions.v2") return;
  const saved = store.get("agentd.sessions.v2", []);
  sessions = current ? [current, ...saved.filter((s) => s.id !== current.id)] : saved;
  renderRecents();
});

// ------------------------------------------------- chat box: provider + model
// provider -> (API key, asked once) -> that provider's models -> configured.

const CHAT_PROVIDERS = { openai: "OpenAI", google_genai: "Google", anthropic: "Claude", xai: "Grok" };
const modelLists = {}; // provider id -> models its key can use

function savedKeyFor(providerId) {
  const found = providers.find((p) => p.id === providerId);
  return Boolean(found && found.has_key);
}

function showChatModels(provider, models) {
  const select = $("chat-model");
  const inUse = currentModel && currentModel.startsWith(provider + ":") ? currentModel.slice(provider.length + 1) : "";
  const options = models.map((m) => el("option", { value: m.id }, m.label || m.id));
  if (inUse && !models.some((m) => m.id === inUse)) options.unshift(el("option", { value: inUse }, inUse));
  select.replaceChildren(el("option", { value: "", hidden: true }, "Choose a model"), ...options);
  select.value = inUse;
  select.hidden = false;
}

function fillChatModels() {
  // Called after the catalog loads: show the provider and model in use now.
  const provider = currentModel ? currentModel.split(":")[0] : "";
  $("chat-provider").dataset.ready = "1";
  if (!CHAT_PROVIDERS[provider]) { $("chat-provider").value = ""; $("chat-model").hidden = true; }
  else {
    $("chat-provider").value = provider;
    const known = providers.find((p) => p.id === provider);
    showChatModels(provider, modelLists[provider] || (known && known.source === "provider" ? known.models : []));
  }
  renderEmptyExtras();
}

function askForKey(provider, reason) {
  // Resolves with the provider's models once a key is accepted, or null if cancelled.
  return new Promise((resolve) => {
    const dialog = $("key-dialog");
    $("key-title").textContent = "Enter your " + CHAT_PROVIDERS[provider] + " API key";
    $("key-input").value = "";
    note("key-error", reason ? "fail" : "", reason || "");
    const finish = (value) => { $("key-form").onsubmit = null; $("key-cancel").onclick = null; dialog.oncancel = null; dialog.close(); resolve(value); };
    $("key-cancel").onclick = () => finish(null);
    dialog.oncancel = (event) => { event.preventDefault(); finish(null); };
    $("key-form").onsubmit = async (event) => {
      event.preventDefault();
      const key = $("key-input").value.trim();
      if (!key) return note("key-error", "fail", "Paste your API key first.");
      $("key-ok").disabled = true;
      note("key-error", "muted", "Checking the key with " + CHAT_PROVIDERS[provider] + "…");
      try {
        const saved = await api("/api/settings/key", { method: "POST", body: JSON.stringify({ provider, api_key: key }) });
        finish(saved.models);
      } catch (error) {
        note("key-error", "fail", error.message);
      } finally {
        $("key-ok").disabled = false;
      }
    };
    dialog.showModal();
    $("key-input").focus();
  });
}

async function providerModels(provider) {
  // The models this provider's key can use; asks for the key if there is no working one.
  if (modelLists[provider]) return modelLists[provider];
  let models = null;
  let reason = "";
  if (savedKeyFor(provider)) {
    try {
      models = (await api("/api/settings/models/list", { method: "POST", body: JSON.stringify({ provider }) })).models;
    } catch (error) { reason = error.message; } // saved key no longer works: ask for a new one
  }
  if (!models) {
    models = await askForKey(provider, reason);
    if (models) await loadProviders(true);
  }
  if (models) modelLists[provider] = models;
  return models;
}

async function chooseProvider(provider) {
  $("chat-model").hidden = true;
  const models = await providerModels(provider);
  if (!models) return fillChatModels(); // cancelled: go back to what was in use
  $("chat-provider").value = provider;
  showChatModels(provider, models);
  if (!$("chat-model").value) $("chat-model").focus();
}

$("chat-provider").addEventListener("change", () => chooseProvider($("chat-provider").value));

$("chat-model").addEventListener("change", async () => {
  const provider = $("chat-provider").value;
  const model = $("chat-model").value;
  if (!provider || !model) return;
  try {
    const saved = await api("/api/settings/model", { method: "POST", body: JSON.stringify({ provider, model, test: false }) });
    if (!saved.ok) throw new Error(saved.message);
    currentModel = provider + ":" + model;
    renderEmptyExtras();
  } catch (error) {
    addMessage("agent error", el("div", { class: "body" }, "Could not switch model: " + error.message));
    fillChatModels();
  }
  refreshStatus();
});

async function loadProviders(refresh) {
  try {
    const catalog = await api("/api/settings/catalog" + (refresh ? "?refresh=true" : ""));
    providers = catalog.providers;
    currentModel = catalog.current;
    fillChatModels();
  } catch { /* shown by the status line */ }
}

// --------------------------------------------------------------------- tools

let appsTimer = null;

function appRow(app) {
  const status = app.status || {};
  const tools = status.tools || [];
  const remote = app.transport !== "stdio";
  const text = status.ok ? `Connected. ${tools.length} thing${tools.length === 1 ? "" : "s"} it can do.`
    : status.waiting ? "Finish signing in, in your browser."
    : status.sign_in ? status.error
    : status.error ? `Could not connect. ${status.error}` : "Connecting…";
  const button = remote && (status.sign_in || status.waiting)
    ? el("button", { class: "btn small", type: "button", onclick: () => signIn(app.name) }, status.waiting ? "Open the page again" : "Sign in")
    : status.error ? el("button", { class: "btn small secondary", type: "button", onclick: () => loadConnections(true) }, "Try again") : null;
  return el("div", { class: "tool-row", "data-app": app.name },
    el("div", { class: "label" }, app.label),
    el("div", { class: "desc" }, text),
    el("div", { class: "row-buttons" }, button, deleteButton(async () => {
      try { await api(`/api/connections/${encodeURIComponent(app.name)}`, { method: "DELETE" }); } catch { /* already gone */ }
      loadConnections();
    }, "Remove")),
    tools.length ? el("details", {}, el("summary", {}, "What it can do"),
      tools.map((t) => el("label", { class: "step rule" }, t.name.replace(/[_-]+/g, " "), ruleChoice(app.name, t)))) : null);
}

function ruleChoice(app, tool) {
  const choice = el("select", {}, [["auto", "On its own"], ["ask", "Asks first"], ["off", "Off"]]
    .filter(([value]) => value !== "auto" || !tool.spends)  // money is always asked about
    .map(([value, label]) => el("option", { value }, label)));
  choice.value = tool.rule;
  choice.addEventListener("change", async () => {
    try { await api(`/api/connections/${encodeURIComponent(app)}/rule`, { method: "PUT", body: JSON.stringify({ tool: tool.name, rule: choice.value }) }); tool.rule = choice.value; }
    catch { choice.value = tool.rule; }
  });
  return choice;
}

function showConnections({ servers, apps }) {
  $("connections").replaceChildren(...(servers.length ? servers.map(appRow)
    : [el("p", { class: "empty-note" }, "No apps yet. Add one, for example Notion or Todoist.")]));
  $("app-choices").replaceChildren(...apps.map((app) => el("button", { type: "button", "data-app": app.id, onclick: () => signIn(app.id) },
    el("strong", {}, app.label), el("span", {}, app.about))));
}

async function loadConnections(check = false) {
  clearTimeout(appsTimer);
  try {
    let shown = await api("/api/connections");
    showConnections(shown);
    if (check && shown.servers.length) showConnections(shown = await api("/api/connections?check=true"));
    // While the user signs in in the browser, look every two seconds whether it is done
    clearTimeout(appsTimer);
    if (shown.servers.some((s) => (s.status || {}).waiting) && $("view-tools").classList.contains("active")) appsTimer = setTimeout(loadConnections, 2000);
  } catch (error) { $("connections").replaceChildren(el("p", { class: "note fail" }, error.message)); }
}

async function signIn(name) {
  $("app-dialog").close();
  try { await api(`/api/connections/${encodeURIComponent(name)}/sign-in`, { method: "POST" }); }
  catch (error) { return $("connections").append(el("p", { class: "note fail" }, error.message)); }
  loadConnections();
}

$("app-add").addEventListener("click", () => { note("conn-error"); $("app-dialog").showModal(); });
$("app-close").addEventListener("click", () => $("app-dialog").close());

$("connection-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const target = $("conn-target").value.trim(), parts = target.split(/\s+/);
  const secrets = Object.fromEntries($("conn-secrets").value.split("\n").map((line) => line.trim()).filter((line) => line.includes("="))
    .map((line) => [line.split("=")[0].trim(), line.slice(line.indexOf("=") + 1).trim()]));
  const body = /^https?:/i.test(target)
    ? { name: $("conn-name").value, transport: "http", url: target, headers: secrets }
    : { name: $("conn-name").value, transport: "stdio", command: parts[0], args: parts.slice(1), env: secrets };
  try {
    await api("/api/connections", { method: "POST", body: JSON.stringify(body) });
    $("connection-form").reset();
    $("app-dialog").close();
    loadConnections(true);
  } catch (error) { note("conn-error", "fail", error.message); }
});

function loadTools() {
  loadConnections(true);
  loadChatApps();
}

const linkCodes = {};  // chat app -> { code, until, people }: the codes on show
let chatAppsTimer = null;

async function loadChatApps() {
  clearTimeout(chatAppsTimer);
  const list = $("chat-apps");
  try {
    const { apps } = await api("/api/chat-apps");
    for (const app of apps) {  // a code goes away once it is used or too old
      const shown = linkCodes[app.id];
      if (shown && (Date.now() > shown.until || app.people.map((p) => p.linked_at).join() !== shown.people)) delete linkCodes[app.id];
    }
    if (inUse(list)) {
      chatAppsTimer = setTimeout(loadChatApps, 2000);
      return;
    }
    list.replaceChildren(...apps.filter((app) => app.id !== "slack" || !app.missing.length).flatMap(chatAppRows));
    if (Object.keys(linkCodes).length && $("view-tools").classList.contains("active")) chatAppsTimer = setTimeout(loadChatApps, 2000);
  } catch (error) { list.replaceChildren(el("p", { class: "note fail" }, error.message)); }
}

const CHAT_APP_STEPS = {
  telegram: ["1. In Telegram, open @BotFather and send /newbot. Choose a name; it answers with a token.",
    "2. Paste the token here and click Connect.",
    "3. Send your bot the code agentd then shows. After that it obeys only you."],
  discord: ["1. On discord.com/developers, make an application. On its Bot page, turn on Message Content Intent and click Reset Token.",
    "2. Paste the token here and click Connect.",
    "3. Invite the bot to a server of yours, and send it the code agentd then shows."],
};
const botDrafts = {};  // what is typed so far: the rows are drawn anew while a code is on show
const botErrors = {};

function tokenForm(app) {
  const input = el("input", { type: "password", placeholder: `Paste your ${app.name} bot token`, "aria-label": `${app.name} bot token`,
    autocomplete: "off", spellcheck: "false", value: botDrafts[app.id] || "", oninput: () => { botDrafts[app.id] = input.value; } });
  const button = el("button", { class: "btn small", type: "submit" }, "Connect");
  const form = el("form", { class: "token-form", onsubmit: async (event) => {
    event.preventDefault();
    if (!input.value.trim()) return input.focus();
    button.disabled = input.disabled = true;
    button.textContent = "Checking…";
    delete botErrors[app.id];
    try {
      await api(`/api/chat-apps/${app.id}/token`, { method: "POST", body: JSON.stringify({ token: input.value.trim() }) });
      delete botDrafts[app.id];
      await showLinkCode(app);
    } catch (error) { botErrors[app.id] = error.message; }
    loadChatApps();
  } }, input, button);
  return [form, botErrors[app.id] ? el("p", { class: "note fail" }, botErrors[app.id]) : null];
}

async function showLinkCode(app) {
  const { code, minutes } = await api(`/api/chat-apps/${app.id}/code`, { method: "POST" });
  linkCodes[app.id] = { code, minutes, until: Date.now() + minutes * 60000, people: app.people.map((p) => p.linked_at).join() };
}

function chatAppRows(app) {
  const shown = linkCodes[app.id];
  const bot = app.bot || `your ${app.name} bot`;
  const here = app.id in CHAT_APP_STEPS;  // set up by pasting a token
  let text = app.people.length ? "On. Only the people below can use it." : "On, but it obeys nobody yet. Link your account to use it.";
  if (app.missing.length) text = "Not set up.";
  else if (app.problem) text = app.problem;
  else if (!app.running) text = "Could not start. Check the bot token.";
  else if (shown) text = `Send this code to ${bot} within ${shown.minutes} minutes. It works once, so do not share it.`;
  const link = async () => {
    try { await showLinkCode(app); loadChatApps(); }
    catch (error) { $("chat-apps").append(el("p", { class: "note fail" }, error.message)); }
  };
  const disconnect = async () => {
    try { await api(`/api/chat-apps/${app.id}/token`, { method: "DELETE" }); delete linkCodes[app.id]; delete botErrors[app.id]; } catch (error) { botErrors[app.id] = error.message; }
    loadChatApps();
  };
  const usable = app.running && !app.problem;
  return [
    el("div", { class: "tool-row" },
      el("div", { class: "label" }, app.name, app.bot && el("code", {}, app.bot)),
      el("div", { class: "desc" }, text, usable && app.url
        ? [" ", el("a", { href: app.url, target: "_blank", rel: "noreferrer" }, app.id === "discord" ? "Invite it to your server" : "Open it")] : null),
      app.missing.length ? null : el("div", { class: "row-buttons" },
        shown && usable ? el("div", { class: "link-code" }, shown.code)
          : usable && el("button", { class: "btn small secondary", type: "button", onclick: link }, app.people.length ? "Link another account" : "Link my account"),
        here && deleteButton(disconnect, "Disconnect")),
      here && (app.missing.length || !usable) ? el("div", { class: "bot-setup" },
        el("details", {}, el("summary", {}, "How to get a token"), CHAT_APP_STEPS[app.id].map((step) => el("div", { class: "step" }, step))),
        tokenForm(app)) : null),
    ...app.people.map((person) => el("div", { class: "tool-row person" },
      el("div", { class: "label" }, person.name || person.id, el("code", {}, person.id)),
      el("div", { class: "desc" }, `Linked ${when(person.linked_at)}`),
      deleteButton(async () => {
        try { await api(`/api/chat-apps/${app.id}/people/${encodeURIComponent(person.id)}`, { method: "DELETE" }); } catch { /* already gone */ }
        loadChatApps();
      }, "Unlink"))),
  ];
}

// --------------------------------------------------------------- automations

function when(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const sameDay = date.toDateString() === new Date().toDateString();
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return sameDay ? `today at ${time}` : `${date.toLocaleDateString([], { day: "numeric", month: "short" })} at ${time}`;
}

function deleteButton(onConfirm, label = "Delete") {
  // Two clicks instead of a pop-up: the first arms it, the second deletes
  const button = el("button", { class: "btn small secondary danger", type: "button" }, label);
  let armed = null;
  button.addEventListener("click", () => {
    if (armed) { clearTimeout(armed); delete button.dataset.armed; button.disabled = true; onConfirm(); return; }
    button.textContent = `Click again to ${label.toLowerCase()}`;
    button.dataset.armed = "1";
    armed = setTimeout(() => { armed = null; delete button.dataset.armed; button.textContent = label; }, 4000);
  });
  return button;
}

let automationTimer = null;

async function loadUsage() {
  try {
    const u = await api("/api/usage");
    $("usage-numbers").textContent = `The AI has used ${tokens(u.today)} tokens today and ${tokens(u.month)} this month. Your provider's page shows the price.`;
    $("usage-numbers").title = Object.entries(u.models).map(([name, n]) => `${name}: ${tokens(n)}`).join("\n");
    if (![...$("usage-limit").options].some((o) => o.value === String(u.limit))) $("usage-limit").append(el("option", { value: u.limit }, tokens(u.limit) + " tokens"));
    $("usage-limit").value = String(u.limit);
    $("usage-limit").disabled = u.fixed;
  } catch { $("usage-numbers").textContent = ""; }
}
$("usage-limit").addEventListener("change", async () => {
  try { await api("/api/usage", { method: "PUT", body: JSON.stringify({ limit: Number($("usage-limit").value) }) }); } catch { /* shown anew below */ }
  loadUsage();
});

// A list that refreshes itself must not swallow the first of the two clicks on Delete, or what is being typed
const inUse = (list) => list.querySelector("[data-armed]") || (list.contains(document.activeElement) && document.activeElement.tagName === "INPUT" && document.activeElement.type !== "checkbox");

async function loadAutomations(byItself = false) {
  const list = $("automations");
  loadUsage();
  clearTimeout(automationTimer);
  try {
    const { automations } = await api("/api/automations");
    if (byItself === true && inUse(list)) { automationTimer = setTimeout(loadAutomations, 2000, true); return; }
    if (!automations.length) {
      return list.replaceChildren(el("p", { class: "empty-note" }, "Nothing yet. Start with one of the ideas below, or tell agentd in the chat: “remind me at 6 to call home”."));
    }
    const statusPill = { ok: ["done", "ok"], quiet: ["nothing new", "ok"], review: ["needs you", "warn"], failed: ["failed", "fail"], skipped: ["missed", "warn"] };
    list.replaceChildren(...automations.map((a) => {
      const act = async (path, options) => {
        try { await api(path, options); await loadAutomations(); }
        catch (error) { await loadAutomations(); list.prepend(el("p", { class: "note fail" }, error.message)); }
      };
      const last = a.last_status ? statusPill[a.last_status] : null;
      return el("div", { class: "card" },
        el("div", { class: "title" }, a.name, a.reminder ? pill("reminder") : pill(a.mode === "team" ? "team of agents" : "one agent"),
          a.model && pill(a.model.split(":").slice(1).join(":")),
          a.notify === "news" ? pill(a.until_found ? "until it happens" : "only news") : null,
          a.phone ? pill("phone") : null,
          a.access === "smart" ? pill("routine changes allowed") : null,
          a.running ? pill("running now", "warn") : null,
          el("label", { class: "switch" },
            el("input", { type: "checkbox", checked: a.enabled, onchange: (e) => act(`/api/automations/${a.id}`, { method: "PATCH", body: JSON.stringify({ enabled: e.target.checked }) }) }),
            a.enabled ? "On" : a.kind === "once" || a.until_found ? "Finished" : "Paused")),
        a.reminder && a.task === a.name ? null : el("p", {}, a.task),
        el("p", { class: "muted" }, a.schedule + (a.enabled && a.next_run_at && (a.kind !== "once" || a.tries) ? ` · next run ${when(a.next_run_at)}` : "")),
        a.last_run_at ? el("div", { class: "result" },
          el("div", {}, pill(last[0], last[1]), " last run " + when(a.last_run_at)), renderMarkdown(a.last_result || "")) : null,
        a.last_run_at ? pastRuns(a, statusPill) : null,
        el("div", { class: "actions" },
          el("button", { class: "btn small secondary", type: "button", onclick: () => openAutomationForm(a) }, "Edit"),
          el("button", { class: "btn small secondary", disabled: a.running, onclick: () => act(`/api/automations/${a.id}/run`, { method: "POST" }) }, "Run now"),
          deleteButton(() => act(`/api/automations/${a.id}`, { method: "DELETE" }))));
    }));
    // Keep the page fresh: quickly while something runs, else now and then, as anything may start by itself
    if ($("view-automations").classList.contains("active")) {
      automationTimer = setTimeout(loadAutomations, automations.some((a) => a.running) ? 3000 : 15000, true);
    }
  } catch (error) { list.replaceChildren(el("p", { class: "empty-note" }, error.message)); }
}

const openPast = new Set();  // whose earlier runs are unfolded: the list is drawn anew while something runs

function pastRuns(a, pills) {
  const box = el("div", {});
  const fill = async () => {
    try {
      const { runs } = await api(`/api/automations/${a.id}/runs`);
      box.replaceChildren(...(runs.length > 1 ? runs.slice(1).map((run) => el("div", { class: "past" }, pill(...(pills[run.status] || [run.status])), ` ${when(run.at)}`, renderMarkdown(run.result)))
        : [el("p", { class: "muted" }, "Only the run above so far.")]));
    } catch (error) { box.replaceChildren(el("p", { class: "note fail" }, error.message)); }
  };
  const details = el("details", { open: openPast.has(a.id), ontoggle: () => {
    if (!details.open) return openPast.delete(a.id);
    openPast.add(a.id);
    fill();
  } }, el("summary", { class: "muted" }, "Earlier runs"), box);
  return details;
}

// Ready to use: what people run agents for most, from their own reports (docs/what-people-want.md)
const IDEAS = [
  { name: "Remind me", about: "A nudge at one time. No AI, no cost.", reminder: true, kind: "once", task: "[Call home]" },
  { name: "Morning briefing", about: "Weather and news in ten lines, every morning.", kind: "daily", daily_time: "08:00",
    task: "Write my morning briefing in at most ten short lines: today's weather in [Delhi] with the chance of rain, the three most important news stories in [India], and one about [technology]. Give the source of each story." },
  { name: "Price watch", about: "Tells you when it gets cheap enough, then stops.", kind: "interval", every_minutes: 360, notify: "once",
    task: "Look up the current price of [product name or link]. Tell me only when it is below [₹1,000], with the price, the shop and the link." },
  { name: "Tell me when it happens", about: "Tickets, results, a release, a job post.", kind: "interval", every_minutes: 180, notify: "once",
    task: "Check whether [the result of ... is out], best at [web address]. Tell me only when it really is, with the link." },
  { name: "Follow a topic", about: "Only new things, once a day.", kind: "daily", daily_time: "18:00", notify: "news",
    task: "Look for news from the last 24 hours about [topic]. Tell me at most five things that matter, one line each with a link." },
  { name: "New downloads", about: "Says what each new file is.", kind: "folder", watch: "Downloads",
    task: "Look at each new file and tell me in one line what it is and what I should do with it, if anything. Say so if it looks unsafe. Do not open programs." },
  { name: "Bills into a sheet", about: "Every bill you download goes into one Excel file.", kind: "folder", watch: "Downloads", access: "smart",
    task: "If a new file is a bill, invoice or receipt, add one row to Documents/expenses.xlsx with the date, the shop, the amount and the file name. Create the sheet with those headings if it is not there. Ignore every other file. Never change or delete the bill itself." },
  { name: "Start of the day", about: "Where you left off, when agentd starts.", kind: "start",
    task: "Look at which files in my Documents, Desktop and Downloads folders I changed last. Tell me in three lines what I was working on and what might still be open." },
  { name: "Weekly PC check-up", about: "Disk, memory and what fills them. Deletes nothing.", kind: "daily", daily_time: "11:00", weekdays: [6], access: "smart",
    task: "Check this computer without changing or deleting anything: free disk space, the five biggest folders in my user folder, and the five programs using the most memory. Tell me in simple words what I could do about it." },
  { name: "Drink water", about: "Every two hours in the day. No AI, no cost.", reminder: true, kind: "interval", every_minutes: 120, between: "08:00-22:00", task: "Drink a glass of water and stand up for a minute." },
];

let editing = null;  // the id of the automation being changed

function showAutomationFields() {
  const kind = $("auto-kind").value, reminder = $("auto-what").value === "reminder";
  $("auto-at-field").hidden = kind !== "once";
  $("auto-time-field").hidden = $("auto-days-field").hidden = kind !== "daily";
  $("auto-every-field").hidden = $("auto-between-field").hidden = kind !== "interval";
  $("auto-watch-field").hidden = kind !== "folder" && kind !== "app";
  $("auto-watch-label").textContent = kind === "app" ? "App" : "Folder";
  $("auto-watch").placeholder = kind === "app" ? "Spotify" : "Downloads";
  $("auto-notify-field").hidden = $("auto-access-field").hidden = $("auto-more").hidden = reminder;
  $("auto-task-label").textContent = reminder ? "What should it say?" : "What should the agent do?";
}

async function openAutomationForm(a = null, idea = false) {
  const s = a || {};
  editing = a && !idea ? a.id : null;
  $("automation-form").reset();
  note("automation-error");
  $("automation-title").textContent = editing ? "Change this automation" : "New automation";
  $("automation-save").textContent = editing ? "Save" : "Create";
  $("auto-what").value = s.reminder ? "reminder" : "task";
  $("auto-kind").value = s.kind === "event" ? s.event : s.kind || "daily";
  const soon = new Date(Date.now() + 3600000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  $("auto-at").value = s.at ? s.at.slice(0, 16) : soon;
  $("auto-time").value = s.daily_time || "09:00";
  for (const [id, value] of [["auto-every", String(s.every_minutes || 60)], ["auto-days", (s.weekdays || []).join(",")]]) {  // one made in the chat may have another
    if (![...$(id).options].some((o) => o.value === value)) $(id).append(el("option", { value }, id === "auto-every" ? `${value} minutes` : s.schedule || value));
    $(id).value = value;
  }
  [$("auto-from").value, $("auto-to").value] = (s.between || "-").split("-");
  $("auto-watch").value = s.watch || "";
  $("auto-name").value = s.name || "";
  $("auto-task").value = s.task || "";
  $("auto-notify").value = s.until_found ? "once" : s.notify || "always";
  $("auto-access").value = s.access || "ask";
  $("auto-phone").checked = Boolean(s.phone);
  $("auto-mode").value = s.mode || "single";
  $("auto-effort").value = s.effort || "";
  $("auto-model-field").hidden = true;
  $("auto-model").replaceChildren();
  if (s.model) {
    const [provider, ...rest] = s.model.split(":");
    if ([...$("auto-provider").options].some((o) => o.value === provider)) {
      $("auto-provider").value = provider;
      $("auto-model").replaceChildren(el("option", { value: rest.join(":") }, rest.join(":")));
      $("auto-model-field").hidden = false;
    }
  }
  showAutomationFields();
  $("automation-form").hidden = false;
  $("automation-form").scrollIntoView({ block: "nearest" });
  const blank = $("auto-task").value.match(/\[[^\]]*\]/);
  if (blank) { $("auto-task").focus(); $("auto-task").setSelectionRange(blank.index, blank.index + blank[0].length); }
  else $("auto-name").focus();
  try {
    const { apps } = await api("/api/chat-apps");
    const linked = apps.some((app) => app.running && app.people.length);
    $("auto-phone").disabled = !linked && !s.phone;
    $("auto-phone-note").textContent = linked ? "" : "(first connect a bot under Tools)";
  } catch { /* the box just stays as it is */ }
}

function closeAutomationForm() { editing = null; $("automation-form").hidden = true; note("automation-error"); }

$("automation-ideas").replaceChildren(...IDEAS.map((idea) => el("button", { class: "idea", type: "button",
  onclick: () => openAutomationForm({ ...idea, ...(["folder", "app", "start"].includes(idea.kind) ? { kind: "event", event: idea.kind } : {}), until_found: idea.notify === "once" }, true) },
  el("b", {}, idea.name), el("span", {}, idea.about))));
$("automation-new").addEventListener("click", () => openAutomationForm());
$("automation-cancel").addEventListener("click", closeAutomationForm);
$("auto-kind").addEventListener("change", showAutomationFields);
$("auto-what").addEventListener("change", showAutomationFields);
$("auto-provider").addEventListener("change", async () => {
  const provider = $("auto-provider").value;
  $("auto-model-field").hidden = true;
  if (!provider) return;
  const models = await providerModels(provider);
  if (!models) { $("auto-provider").value = ""; return; } // key dialog cancelled
  $("auto-model").replaceChildren(el("option", { value: "" }, "Choose a model…"), ...models.map((m) => el("option", { value: m.id }, m.label || m.id)));
  $("auto-model-field").hidden = false;
});

$("automation-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const provider = $("auto-provider").value, kind = $("auto-kind").value, happens = ["folder", "app", "start"].includes(kind);
    if (provider && !$("auto-model").value) throw new Error("Choose a model for " + CHAT_PROVIDERS[provider] + ", or pick \"Same as the chat\".");
    const blank = $("auto-task").value.match(/\[[^\]]*\]/);
    if (blank && IDEAS.some((idea) => idea.task.includes(blank[0]))) throw new Error(`Write your own words in place of ${blank[0]}.`);
    await api("/api/automations" + (editing ? `/${editing}` : ""), { method: editing ? "PUT" : "POST", body: JSON.stringify({
      name: $("auto-name").value, task: $("auto-task").value, reminder: $("auto-what").value === "reminder",
      kind: happens ? "event" : kind, event: happens ? kind : "", watch: kind === "folder" || kind === "app" ? $("auto-watch").value || (kind === "folder" ? "Downloads" : "") : "",
      between: kind === "interval" && $("auto-from").value && $("auto-to").value ? `${$("auto-from").value}-${$("auto-to").value}` : "",
      at: kind === "once" ? $("auto-at").value : "",
      every_minutes: Number($("auto-every").value), daily_time: $("auto-time").value || "09:00",
      weekdays: $("auto-days").value ? $("auto-days").value.split(",").map(Number) : [],
      notify: $("auto-notify").value === "once" ? "news" : $("auto-notify").value, until_found: $("auto-notify").value === "once",
      phone: $("auto-phone").checked, mode: $("auto-mode").value, effort: $("auto-effort").value, access: $("auto-access").value,
      model: provider ? provider + ":" + $("auto-model").value : "",
    }) });
    closeAutomationForm();
    loadAutomations();
  } catch (error) { note("automation-error", "fail", error.message); }
});

// -------------------------------------------------------------------- logins

async function loadLogins() {
  const list = $("logins");
  try {
    const { logins } = await api("/api/vault");
    if (!logins.length) return list.replaceChildren(el("p", { class: "empty-note" }, "No saved logins yet."));
    list.replaceChildren(...logins.map((login) => el("div", { class: "card tool-row" },
      el("div", { class: "label" }, login.site, el("code", {}, login.username)),
      el("div", { class: "desc" }, "Password saved, hidden from the agent"),
      deleteButton(async () => { await api(`/api/vault/${login.id}`, { method: "DELETE" }); loadLogins(); }))));
  } catch (error) { list.replaceChildren(el("p", { class: "empty-note" }, error.message)); }
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/vault", { method: "POST", body: JSON.stringify({
      site: $("login-site").value, username: $("login-user").value, password: $("login-pass").value }) });
    $("login-form").reset();
    note("login-error");
    loadLogins();
  } catch (error) { note("login-error", "fail", error.message); }
});

// ------------------------------------------------------------------- updates

let updateInfo = null;

function showUpdate(info) {
  updateInfo = info;
  $("update-title").textContent = `Version ${info.latest} is available`;
  $("update-sub").textContent = `You have ${info.current}. ` + (info.install === "source"
    ? "This copy runs from source code, so update it with git pull."
    : info.install === "packaged" ? "Update downloads the new installer." : "Update installs it and restarts the app.");
  $("update-notes").textContent = info.notes || "";
  $("update-now").textContent = info.install === "source" ? "OK" : info.install === "packaged" ? "Open download page" : "Update now";
  note("update-status");
  $("update-dialog").showModal();
}

async function checkForUpdate() {
  try {
    const info = await api("/api/update");
    if (!info.newer) return;
    $("update-badge").hidden = false;
    $("update-badge").textContent = `Update available: ${info.latest}`;
    // Ask once per version; the badge stays for later
    if (store.get("agentd.update.dismissed", "") !== info.latest) showUpdate(info);
  } catch { /* offline or GitHub unreachable: try again next time */ }
}

$("update-badge").addEventListener("click", () => updateInfo && showUpdate(updateInfo));
$("update-later").addEventListener("click", () => {
  if (updateInfo) store.set("agentd.update.dismissed", updateInfo.latest);
  $("update-dialog").close();
});
$("update-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!updateInfo || updateInfo.install === "source") return $("update-dialog").close();
  if (updateInfo.install === "packaged") { window.open(updateInfo.url, "_blank"); return $("update-dialog").close(); }
  $("update-now").disabled = true; $("update-later").disabled = true;
  note("update-status", "muted", "Downloading and installing… this can take a minute.");
  try {
    const result = await api("/api/update/install", { method: "POST" });
    note("update-status", result.ok ? "ok" : "fail", result.message);
    if (result.open) window.open(result.open, "_blank");
    if (!result.ok) { $("update-now").disabled = false; $("update-later").disabled = false; }
  } catch (error) {
    // The app restarting cuts the connection; that is expected after a successful install
    note("update-status", "muted", "Restarting…");
  }
});

// ---------------------------------------------------------------------- boot

function route() {
  const target = location.hash.slice(1);
  if (target === "agents") startNew("team");
  else if (target === "chat") startNew("single");
  else if (target && $("view-" + target)) show(target);
}
window.addEventListener("hashchange", route);

$("access").value = ["auto", "smart"].includes(store.get("agentd.access", "ask")) ? store.get("agentd.access", "ask") : "ask";
$("access").addEventListener("change", async () => {
  store.set("agentd.access", $("access").value);
  if (running && running.runId) {  // applies to the task already running, from its next action
    try { await api(`/api/runs/${running.runId}/access`, { method: "POST", body: JSON.stringify({ access: $("access").value }) }); }
    catch { /* the task may have just finished */ }
  }
});
$("effort").value = ["low", "medium", "high"].includes(store.get("agentd.effort", "")) ? store.get("agentd.effort", "") : "";
$("effort").addEventListener("change", () => store.set("agentd.effort", $("effort").value));

renderRecents();
applyMode();
loadProviders();
refreshStatus();
setInterval(refreshStatus, 15000);
setTimeout(checkForUpdate, 4000);
setInterval(checkForUpdate, 6 * 3600 * 1000);
route();
