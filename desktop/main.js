"use strict";
/*
 * agentd desktop shell (Electron, Windows + macOS).
 *
 * The app starts the agentd runtime as a background process on a random
 * localhost port, protected by a random token, waits until it is ready, and
 * then shows the runtime's own screens (served at /app). Closing the window
 * keeps agentd ready in the tray (shortcut, automations); Quit there ends it.
 *
 * Runtime lookup order:
 *   1. A bundled runtime in <resources>/runtime/agentd(.exe)   (packaged app)
 *   2. AGENTD_PYTHON, else `python` / `python3`, running `-m agentd`
 */

const { app, BrowserWindow, globalShortcut, ipcMain, Menu, Notification, screen, session, shell, dialog, Tray } = require("electron");
const { spawn, execFile } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");
const { listenForWake } = require("./wake.js");

const E2E = process.argv.includes("--e2e");      // drive the real screens end to end, print a report, quit
const SMOKE = process.argv.includes("--smoke") || E2E; // start, check, quit (used by tests)
if (SMOKE) {
  // Tests get their own profile, so they never touch the user's chats and can run while the app is open
  app.setPath("userData", path.join(app.getPath("temp"), "agentd-test-profile"));
}
if (E2E && process.env.AGENTD_E2E_AUDIO) {  // a recording stands in for the microphone
  app.commandLine.appendSwitch("use-fake-device-for-media-stream");
  app.commandLine.appendSwitch("use-file-for-fake-audio-capture", process.env.AGENTD_E2E_AUDIO + "%noloop");
}
const START_TIMEOUT_MS = 180_000;
const isWindows = process.platform === "win32";

let runtime = null;      // child process
let runtimeLog = "";     // last output, shown if startup fails
let mainWindow = null;
let barWindow = null;    // the floating bar, hidden until its shortcut is pressed
const BAR_SHORTCUT = process.env.AGENTD_SHORTCUT || "Control+Shift+Space";
const BAR_WIDTH = 580;
let quitting = false;
let tray = null;
const HIDDEN = process.argv.includes("--hidden");  // started at sign-in: only the tray icon

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

function runtimeCommand(...args) {
  const bundled = path.join(process.resourcesPath || "", "runtime", isWindows ? "agentd.exe" : "agentd");
  if (app.isPackaged && fs.existsSync(bundled)) {
    return { command: bundled, args, cwd: app.getPath("userData") };
  }
  const python = process.env.AGENTD_PYTHON || (isWindows ? "python" : "python3");
  // In development run from the repository so .env and data/ are found there;
  // an installed app keeps its settings in the user's app-data folder.
  const cwd = app.isPackaged ? app.getPath("userData") : path.resolve(__dirname, "..");
  return { command: python, args: ["-m", "agentd", ...args], cwd };
}

function startRuntime(port, token) {
  const { command, args, cwd } = runtimeCommand("serve", "--host", "127.0.0.1", "--port", String(port));
  fs.mkdirSync(cwd, { recursive: true });
  runtime = spawn(command, args, {
    cwd,
    env: { ...process.env, AGENTD_API_TOKEN: token, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8",
           ...(app.isPackaged ? { AGENTD_PACKAGED: "1" } : {}) },
    windowsHide: true,
  });
  const remember = (chunk) => { runtimeLog = (runtimeLog + chunk.toString()).slice(-4000); };
  runtime.stdout.on("data", remember);
  runtime.stderr.on("data", remember);
  return new Promise((resolve, reject) => {
    runtime.once("error", (error) => reject(new Error(
      `Could not start the agent (${command}): ${error.message}\n` +
      "Install Python 3.11+ and run `pip install -e .` in the project, or set AGENTD_PYTHON.")));
    runtime.once("exit", (code) => {
      runtime = null;
      if (code === 75 && !quitting) {  // the runtime installed an update and asks to be restarted
        quitting = true;
        app.relaunch();
        app.exit(0);
        return;
      }
      if (!quitting) reject(new Error(`The agent stopped unexpectedly (exit code ${code}).`));
    });
    waitForHealth(port).then(resolve, reject);
  });
}

function waitForHealth(port) {
  const deadline = Date.now() + START_TIMEOUT_MS;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      if (!runtime) return; // exit handler already rejected
      const request = http.get({ host: "127.0.0.1", port, path: "/health", timeout: 2000 }, (response) => {
        response.resume();
        if (response.statusCode === 200) resolve();
        else retry();
      });
      request.on("error", retry);
      request.on("timeout", () => request.destroy());
    };
    const retry = () => {
      if (Date.now() > deadline) reject(new Error("The agent took too long to start."));
      else setTimeout(attempt, 500);
    };
    attempt();
  });
}

function stopRuntime() {
  if (!runtime) return;
  const pid = runtime.pid;
  if (isWindows) execFile("taskkill", ["/pid", String(pid), "/T", "/F"], () => {});
  else runtime.kill("SIGTERM");
  runtime = null;
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1180,
    height: 800,
    minWidth: 720,
    minHeight: 480,
    show: !SMOKE && !HIDDEN,
    icon: path.join(__dirname, "icon.png"),
    backgroundColor: "#1b1b1a",
    title: "agentd",
    autoHideMenuBar: true,
    webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, preload: path.join(__dirname, "app-preload.js"),
      backgroundThrottling: false },  // the agent often works in a window that covers this one
  });
  mainWindow.on("focus", () => mainWindow.flashFrame(false));
  mainWindow.on("close", (event) => {
    if (quitting || !tray) return;
    event.preventDefault();
    mainWindow.hide();
    sayItStays();
  });
  for (const event of ["query-session-end", "session-end"]) mainWindow.on(event, () => { quitting = true; });  // Windows is shutting down
  mainWindow.on("closed", () => {
    mainWindow = null;
    if (barWindow) barWindow.destroy();  // the hidden bar must not keep the app running
  });
  return mainWindow;
}

// ----------------------------------------------------------------------- tray
// Closing the window leaves agentd ready: the shortcut opens the bar and automations run on time.

const settingsFile = () => path.join(app.getPath("userData"), "desktop.json");
const readSettings = () => { try { return JSON.parse(fs.readFileSync(settingsFile(), "utf-8")); } catch { return {}; } };

function openMain() {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

// ------------------------------------------------------------------- notices
// What automations and reminders have to tell. Each is shown once, also while the window is closed.

const shownNotices = new Set();  // kept until clicked or closed: otherwise a click could go nowhere
function showNotice({ title, body, page = "automations" }) {
  if (!Notification.isSupported()) return false;
  const notice = new Notification({ title, body: body.replace(/[*#`]/g, "").trim().slice(0, 240), icon: path.join(__dirname, "tray.png"),
    timeoutType: title.startsWith("Reminder") ? "never" : "default" });
  const forget = () => shownNotices.delete(notice);
  notice.on("click", () => {
    forget();
    openMain();
    if (mainWindow) mainWindow.webContents.executeJavaScript(page ? `location.hash = ${JSON.stringify(page)}` : "0").catch(() => {});
  });
  notice.on("close", forget);
  shownNotices.add(notice);
  if (shownNotices.size > 30) shownNotices.delete(shownNotices.values().next().value);
  notice.show();
  return true;
}

// The agent works in other windows, which then cover this one: a question must not wait behind them unseen.
// The window comes to the front without taking the keyboard, so nothing typed elsewhere can answer it.
ipcMain.on("app:attention", (event, what, text) => {
  if (!fromMain(event) || !mainWindow || mainWindow.isFocused() || SMOKE) return;
  mainWindow.flashFrame(true);
  if (what === "question" && mainWindow.isVisible() && !mainWindow.isMinimized()) {
    mainWindow.setAlwaysOnTop(true);
    mainWindow.setAlwaysOnTop(false);  // on top of the others, but not for ever
  } else showNotice({ title: what === "question" ? "agentd needs your answer" : "agentd has finished", body: text, page: "" });
});

function watchNotices(origin, token) {
  let asking = false;
  setInterval(async () => {
    if (asking || quitting) return;
    asking = true;
    try {
      const reply = await fetch(`${origin}/api/notices/take`, { method: "POST", headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(10000) });
      if (reply.ok) for (const notice of (await reply.json()).notices) { showNotice(notice); noticeCount += 1; }
    } catch { /* the runtime is busy or restarting: the notices wait there */ }
    asking = false;
  }, 3000);
}
let noticeCount = 0;

function createTray() {
  tray = new Tray(path.join(__dirname, "tray.png"));
  drawTray();
  tray.on("click", openMain);
}

function drawTray() {
  if (!tray) return;
  tray.setToolTip(handsFree.on ? "agentd (listening for “Hey agentd”)" : "agentd");
  const atSignIn = app.isPackaged && process.platform !== "linux";  // in development this would register electron.exe itself
  const entry = { path: process.execPath, args: ["--hidden"] };
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "Open agentd", click: openMain },
    { label: `Talk or type (${BAR_SHORTCUT.replace("Control", "Ctrl")})`, click: () => toggleBar() },
    { label: "Listen for “Hey agentd”", type: "checkbox", visible: isWindows, checked: handsFree.on, click: (item) => setHandsFree(item.checked).then((state) => {
      if (state.error) tray.displayBalloon({ title: "agentd cannot listen", content: state.error });
    }) },
    { type: "separator" },
    { label: "Start when I sign in", type: "checkbox", visible: atSignIn, checked: atSignIn && app.getLoginItemSettings(entry).openAtLogin,
      click: (item) => app.setLoginItemSettings({ ...entry, openAtLogin: item.checked }) },
    { label: "Quit agentd", click: () => { quitting = true; app.quit(); } },
  ]));
}

// ------------------------------------------------------------------ hands-free
// "Hey agentd" opens the bar. Off until the user turns it on; the listener rests while the bar itself listens.

const handsFree = { on: false, error: "", stop: null, chatUntil: 0 };  // chatUntil: the chat box has the microphone
const WAKE_ERRORS = {
  microphone: "No microphone could be used. Connect one, or allow it in Windows Settings, Privacy & security, Microphone.",
  missing: "Voice needs more packages: pip install agentd-desktop[voice]",
  failed: "Listening for the wake words stopped working. Try turning this on again.",
};

function startWake() {  // resolves when it listens, or with what went wrong
  if (!handsFree.on || handsFree.stop || (barWindow && barWindow.isVisible())) return Promise.resolve("");
  return new Promise((resolve) => {
    handsFree.stop = listenForWake({
      ...runtimeCommand("wake"),
      wav: E2E ? process.env.AGENTD_E2E_WAKE || "" : "",
      onReady: () => { handsFree.error = ""; resolve(""); },
      onWake: (said) => woken(said).catch(() => {}),
      onError: (why) => {
        handsFree.stop = null;
        handsFree.on = false;
        handsFree.error = WAKE_ERRORS[why] || WAKE_ERRORS.failed;
        drawTray();
        resolve(handsFree.error);
      },
    });
  });
}

function stopWake() {
  if (handsFree.stop) handsFree.stop();
  handsFree.stop = null;
}

async function setHandsFree(on) {
  handsFree.error = "";
  handsFree.on = Boolean(on) && isWindows;
  if (handsFree.on) await startWake(); else stopWake();
  try { fs.writeFileSync(settingsFile(), JSON.stringify({ ...readSettings(), handsFree: handsFree.on })); } catch { /* asked again next time */ }
  drawTray();
  return handsFreeState();
}
const handsFreeState = () => ({ possible: isWindows, on: handsFree.on, error: handsFree.error });

async function woken({ more, wav }) {
  if (!barWindow || !handsFree.stop || Date.now() < handsFree.chatUntil) return;  // turned off, the bar was opened meanwhile, or said to the chat box
  openBar();
  await barWindow.webContents.executeJavaScript(`barWoken(${JSON.stringify({ more, wav })})`, true);
}

const fromMain = (event) => mainWindow && event.sender === mainWindow.webContents;
ipcMain.handle("hands-free:get", (event) => (fromMain(event) ? handsFreeState() : null));
ipcMain.on("mic:in-use", (event, on) => { if (fromMain(event)) handsFree.chatUntil = Date.now() + (on ? 120_000 : 3000); });  // what it heard arrives a little later
ipcMain.handle("hands-free:set", (event, on) => (fromMain(event) ? setHandsFree(on) : null));

function sayItStays() {  // once, so nobody wonders where it went
  const settings = readSettings();
  if (settings.toldAboutTray || !isWindows) return;
  tray.displayBalloon({ title: "agentd is still ready", content: `Press ${BAR_SHORTCUT.replace("Control", "Ctrl")} to talk or type. To end it, right-click this icon and choose Quit.` });
  try { fs.writeFileSync(settingsFile(), JSON.stringify({ ...settings, toldAboutTray: true })); } catch { /* it is only a hint */ }
}

function lockDown(window, origin) {
  // The window only ever shows the local agent. Links to the web open in the
  // user's normal browser; nothing else may navigate or open windows.
  window.webContents.on("will-navigate", (event, url) => {
    if (!url.startsWith(origin + "/")) {
      event.preventDefault();
      if (/^https?:\/\//.test(url)) shell.openExternal(url);
    }
  });
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  // The agent's own pages may use the microphone (never the camera or screen) and copy text; nothing else is allowed.
  const own = (url) => { try { return new URL(url).origin === origin; } catch { return false; } };
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback, details) => {
    const sound = permission === "media" && (details.mediaTypes || []).length > 0 && details.mediaTypes.every((t) => t === "audio");
    callback(own(details.requestingUrl) && (sound || permission === "clipboard-sanitized-write"));
  });
  session.defaultSession.setPermissionCheckHandler((_wc, permission, requestingOrigin, details) =>
    own(requestingOrigin) && (permission === "clipboard-sanitized-write" || (permission === "media" && details.mediaType !== "video")));
}

// ---------------------------------------------------------------- floating bar
// A small bar over the other apps. It opens without taking the keyboard focus,
// so "type hello" goes where the user was typing. Screenshots do not include it.

function createBar(origin) {
  barWindow = new BrowserWindow({
    width: BAR_WIDTH, height: 76, show: false, frame: false, resizable: false, transparent: true, hasShadow: false,
    alwaysOnTop: true, skipTaskbar: true, fullscreenable: false, maximizable: false, minimizable: false, title: "agentd",
    webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, backgroundThrottling: false,
                      preload: path.join(__dirname, "bar-preload.js") },
  });
  barWindow.setAlwaysOnTop(true, "screen-saver");
  barWindow.setContentProtection(true);
  barWindow.on("page-title-updated", (event) => event.preventDefault());  // the agent recognises its own windows by this title
  barWindow.on("close", (event) => { if (!quitting && mainWindow) { event.preventDefault(); hideBar(); } });
  barWindow.on("closed", () => { barWindow = null; });
  barWindow.webContents.on("will-navigate", (event) => event.preventDefault());
  barWindow.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:\/\//.test(url)) shell.openExternal(url); return { action: "deny" }; });
  return barWindow.loadURL(`${origin}/app/bar.html`);
}

const fromBar = (event) => barWindow && event.sender === barWindow.webContents;
ipcMain.on("bar:hide", (event) => { if (fromBar(event)) hideBar(); });
ipcMain.on("bar:show", (event) => { if (fromBar(event) && !barWindow.isVisible()) barWindow.showInactive(); });  // a question or an answer
ipcMain.on("bar:open-app", (event) => { if (fromBar(event)) { hideBar(); openMain(); } });
ipcMain.on("bar:height", (event, height) => {
  if (!fromBar(event) || !Number.isFinite(height)) return;
  const box = barWindow.getBounds();
  const wanted = Math.round(Math.max(76, Math.min(height, 520)));
  if (wanted !== box.height) barWindow.setBounds({ x: box.x, y: box.y + box.height - wanted, width: BAR_WIDTH, height: wanted });  // grows upwards
});

function hideBar() {
  if (!barWindow || !barWindow.isVisible()) return;
  barWindow.webContents.executeJavaScript("barHidden()").catch(() => {});
  barWindow.hide();
  if (!quitting) startWake();
}

function toggleBar() {
  if (!barWindow) return;
  if (barWindow.isVisible()) return hideBar();
  openBar();
  barWindow.webContents.executeJavaScript("barShown()", true).catch(() => {});
}

function openBar() {
  stopWake();  // the bar listens now
  const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
  const { height } = barWindow.getBounds();
  barWindow.setBounds({ x: Math.round(area.x + (area.width - BAR_WIDTH) / 2), y: area.y + area.height - height - 18, width: BAR_WIDTH, height });
  barWindow.showInactive();
}

async function showMessage(window, message, detail = "") {
  await window.loadFile(path.join(__dirname, "loading.html"));
  await window.webContents.executeJavaScript(
    `document.getElementById("message").textContent = ${JSON.stringify(message)};` +
    `document.getElementById("detail").textContent = ${JSON.stringify(detail)};`);
}

async function boot() {
  const window = createWindow();
  await window.loadFile(path.join(__dirname, "loading.html"));

  const port = await freePort();
  const token = crypto.randomBytes(32).toString("hex");
  const origin = `http://127.0.0.1:${port}`;

  // Attach the token to requests for the local agent only. The page itself
  // never sees it, and it is never sent to any other address.
  session.defaultSession.webRequest.onBeforeSendHeaders({ urls: [`${origin}/*`] }, (details, callback) => {
    details.requestHeaders.Authorization = `Bearer ${token}`;
    callback({ requestHeaders: details.requestHeaders });
  });
  lockDown(window, origin);

  try {
    await startRuntime(port, token);
  } catch (error) {
    if (SMOKE) { console.error(`SMOKE FAIL: ${error.message}\n${runtimeLog}`); app.exit(1); return; }
    if (HIDDEN) openMain();  // a problem must not stay out of sight
    if (mainWindow) await showMessage(mainWindow, error.message, runtimeLog.trim().split("\n").slice(-12).join("\n"));
    return;
  }
  if (!mainWindow) return;
  await mainWindow.loadURL(`${origin}/app/`);
  await createBar(origin).catch((error) => console.error(`The floating bar could not open: ${error.message}`));
  if (!SMOKE && !globalShortcut.register(BAR_SHORTCUT, toggleBar)) console.error(`Another app already uses ${BAR_SHORTCUT}.`);

  if (!SMOKE && readSettings().handsFree) { handsFree.on = isWindows; startWake(); }
  if (!SMOKE || E2E) watchNotices(origin, token);
  if (!SMOKE || E2E) createTray();  // only once everything works: before that, closing the window quits

  if (E2E) await e2e(mainWindow);
  else if (SMOKE) await smoke(mainWindow, origin, token);
}

// "Remind me in 5 seconds": set without an AI, and it reaches Windows' notifications
async function reminderCheck(window) {
  const before = noticeCount;
  const answer = await window.webContents.executeJavaScript(`api("/api/submit", { method: "POST", body: JSON.stringify({ task: "remind me in 6 seconds to stretch" }) }).then((r) => r.final_answer)`);
  for (let i = 0; i < 60 && noticeCount === before; i += 1) await new Promise((r) => setTimeout(r, 500));
  await window.webContents.executeJavaScript(`api("/api/automations").then(({ automations }) => Promise.all(automations.filter((a) => a.name === "Stretch").map((a) => api("/api/automations/" + a.id, { method: "DELETE" }))))`);
  return { ok: /Stretch/.test(answer) && noticeCount > before && Notification.isSupported(), answer };
}

async function e2e(window) {
  window.showInactive();
  await window.webContents.executeJavaScript("localStorage.clear()");
  await window.webContents.reload();
  await new Promise((r) => setTimeout(r, 1500));
  const e2eDir = path.join(app.getPath("temp"), "agentd-e2e-files");
  fs.rmSync(e2eDir, { recursive: true, force: true });
  fs.mkdirSync(e2eDir, { recursive: true });
  await window.webContents.executeJavaScript(`window.E2E_DIR = ${JSON.stringify(e2eDir)}`);
  let report;
  try {
    report = JSON.parse(await window.webContents.executeJavaScript(require(process.env.AGENTD_E2E_SCRIPT || "./e2e.js")));
  } catch (error) {
    console.log(`E2E FAIL: ${error.message}`); quitting = true; stopRuntime(); app.exit(1); return;
  }
  fs.writeFileSync(path.join(app.getPath("temp"), "agentd-e2e.png"), (await window.webContents.capturePage()).toPNG());
  const note = path.join(e2eDir, "e2e-note.txt");
  report.fileOnDisk = fs.existsSync(note) ? fs.readFileSync(note, "utf-8").trim() : "(file was not created)";
  if (report.changeOfMind) {
    const [first, second] = ["e2e-first.txt", "e2e-second.txt"].map((name) => fs.existsSync(path.join(e2eDir, name)));
    Object.assign(report.changeOfMind, { ok: report.changeOfMind.ok && !first && second, onDisk: { first, second } });
  }
  report.reminder = await reminderCheck(window);
  report.bar = await barCheck();
  if (process.env.AGENTD_E2E_WAKE) report.wake = await wakeCheck();
  // Closing the window hides it, and the tray brings it back
  window.close();
  await new Promise((r) => setTimeout(r, 400));
  const kept = Boolean(mainWindow) && !window.isDestroyed() && !window.isVisible();
  openMain();
  report.tray = { ok: kept && window.isVisible(), hiddenNotClosed: kept };
  console.log("E2E REPORT " + JSON.stringify(report, null, 1));
  const failed = Object.entries(report).filter(([, value]) => value && value.ok === false).map(([name]) => name);
  console.log(failed.length ? `E2E FAIL: ${failed.join(", ")}` : "E2E OK");
  quitting = true;
  stopRuntime();
  app.exit(failed.length ? 1 : 0);
}

async function barCheck() {
  // The floating bar: opens without taking the focus, runs a typed command without a model, and (with a recording) a spoken one
  try {
    toggleBar();
    const result = JSON.parse(await barWindow.webContents.executeJavaScript(`(async () => {
      const wait = (ms) => new Promise((r) => setTimeout(r, ms));
      const answered = async (ms) => { for (let i = 0; i < ms / 200; i++) { await wait(200);
        if (document.querySelector("#bar-answer .md, #bar-answer .error")) return document.getElementById("bar-answer").textContent; } return ""; };
      const out = {};
      if (${Boolean(process.env.AGENTD_E2E_AUDIO)}) {
        out.spoken = await answered(25000);
        out.heard = document.getElementById("bar-said").textContent;
      }
      out.listening = Voice.on;
      document.getElementById("bar-answer").replaceChildren();
      document.getElementById("bar-input").value = "open my downloads folder";
      const started = Date.now();
      document.getElementById("bar-form").requestSubmit();
      out.typed = await answered(15000);
      out.typedMs = Date.now() - started;
      await wait(300);
      return JSON.stringify(out);
    })()`, true));
    fs.writeFileSync(path.join(app.getPath("temp"), "agentd-bar.png"), (await barWindow.webContents.capturePage()).toPNG());
    const shown = barWindow.isVisible(), focused = barWindow.isFocused(), height = barWindow.getBounds().height;
    hideBar();
    await new Promise((r) => setTimeout(r, 300));
    const stillListening = await barWindow.webContents.executeJavaScript("Voice.on");
    const ok = shown && !stillListening && /Opened Downloads/.test(result.typed) && (!process.env.AGENTD_E2E_AUDIO || /^Opened /.test(result.spoken));
    return { ok, ...result, shown, focused, height, stillListening };
  } catch (error) { return { ok: false, error: String(error && error.message || error) }; }
}

async function wakeCheck() {
  // A recording says "Hey agentd, open my downloads folder": the bar opens by itself, does it, answers aloud and goes back to sleep
  try {
    const started = Date.now(), page = barWindow.webContents;
    const state = await setHandsFree(true);
    const until = async (check, ms) => { for (let i = 0; i < ms / 200; i++) { if (await check()) return true; await new Promise((r) => setTimeout(r, 200)); } return false; };
    const opened = await until(() => barWindow.isVisible(), 30000);
    const openedMs = Date.now() - started;
    const done = await until(() => page.executeJavaScript('Boolean(document.querySelector("#bar-answer .md, #bar-answer .error"))'), 30000);
    const answered = Date.now();
    await until(() => page.executeJavaScript("Voice.on"), 8000);  // a quick command can be done before the microphone has started
    const micMs = Date.now() - answered;
    const result = await page.executeJavaScript('({ heard: document.getElementById("bar-said").textContent, answer: document.getElementById("bar-answer").textContent, listening: Voice.on, handsFree, talking: Voice.talking })');
    fs.writeFileSync(path.join(app.getPath("temp"), "agentd-wake.png"), (await page.capturePage()).toPNG());
    const resting = !handsFree.stop;  // the wake listener must not run while the bar listens
    handsFree.on = false;  // the recording would wake it again
    await page.executeJavaScript('heard("Go to sleep.")');
    const slept = await until(() => !barWindow.isVisible(), 3000) && !(await page.executeJavaScript("Voice.on || handsFree"));
    await setHandsFree(false);
    return { ok: opened && done && resting && slept && result.listening && result.handsFree && /^Opened Downloads/.test(result.answer), error: state.error || undefined, openedMs, micMs, resting, slept, ...result };
  } catch (error) { return { ok: false, error: String(error && error.message || error) }; }
}

async function smoke(window, origin, token) {
  // Proves the whole chain: runtime up, token enforced, screens rendered.
  const status = (headers) => new Promise((resolve) => {
    http.get(`${origin}/api/status`, { headers }, (r) => { r.resume(); resolve(r.statusCode); }).on("error", () => resolve(0));
  });
  const withoutToken = await status({});
  const withToken = await status({ Authorization: `Bearer ${token}` });
  await new Promise((r) => setTimeout(r, 2500));
  const statusText = await window.webContents.executeJavaScript('document.getElementById("status-text").textContent');
  // Models screen: load the provider's model list through the real form
  await window.loadURL(`${origin}/app/#automations`);
  await new Promise((r) => setTimeout(r, 2500));
  // Pictures of the main screens
  window.showInactive();
  for (const name of ["chat", "agents", "automations", "tools"]) {
    await window.loadURL(`${origin}/app/#${name}`);
    await window.webContents.executeJavaScript(`(async () => {
      const p = document.getElementById("chat-provider");
      for (let i = 0; i < 150 && p.dataset.ready !== "1"; i++) await new Promise((r) => setTimeout(r, 300));
      for (let i = 0; i < 80 && location.hash === "#tools" && !document.querySelector("#app-choices button"); i++) await new Promise((r) => setTimeout(r, 300));
      await new Promise((r) => setTimeout(r, 900));
    })()`);
    fs.writeFileSync(path.join(app.getPath("temp"), `agentd-ui-${name}.png`), (await window.webContents.capturePage()).toPNG());
  }

  // Picture of the chat box with the API-key dialog open
  window.showInactive();
  await window.loadURL(`${origin}/app/#chat`);
  await window.webContents.executeJavaScript(`(async () => {
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const provider = document.getElementById("chat-provider");
    for (let i = 0; i < 150 && provider.dataset.ready !== "1"; i++) await wait(300);
    provider.value = "xai"; provider.dispatchEvent(new Event("change"));
    await wait(1200);
  })()`);
  fs.writeFileSync(path.join(app.getPath("temp"), "agentd-smoke-dialog.png"), (await window.webContents.capturePage()).toPNG());
  await window.webContents.executeJavaScript('document.getElementById("key-cancel").click()');
  await window.loadURL(`${origin}/app/#automations`);
  await new Promise((r) => setTimeout(r, 1500));
  const loaded = await window.webContents.executeJavaScript(`(async () => {
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const started = Date.now();
    while (document.getElementById("chat-provider").dataset.ready !== "1" && Date.now() - started < 45000) await wait(300);
    // Chat box: four providers; one without a key must ask for it in a dialog
    const chatProvider = document.getElementById("chat-provider");
    const chatLabels = [...chatProvider.options].filter((o) => o.value).map((o) => o.textContent);
    chatProvider.value = "xai";
    chatProvider.dispatchEvent(new Event("change"));
    const dialog = document.getElementById("key-dialog");
    const grokSelect = document.getElementById("chat-model");
    for (let i = 0; i < 60 && !dialog.open && grokSelect.hidden; i++) await wait(300);
    // Without a Grok key the key dialog opens; with one, its models are listed
    const asked = dialog.open ? document.getElementById("key-title").textContent
      : (!grokSelect.hidden && grokSelect.options.length > 1 ? "listed Grok models" : "(nothing happened)");
    document.getElementById("key-cancel").click();
    // A provider whose key works must list only its own models
    chatProvider.value = "google_genai";
    chatProvider.dispatchEvent(new Event("change"));
    const chatModel = document.getElementById("chat-model");
    // With a saved Google key its models appear; on a fresh install the key dialog opens instead
    while (chatModel.hidden && !dialog.open && Date.now() - started < 70000) await wait(300);
    const googleAsked = dialog.open ? document.getElementById("key-title").textContent : "";
    if (dialog.open) document.getElementById("key-cancel").click();
    const chat = { chatLabels, asked, googleAsked, googleModels: chatModel.hidden ? 0 : chatModel.options.length - 1,
                   first: chatModel.options[1] ? chatModel.options[1].textContent : "" };
    return JSON.stringify({ chat, modelsNav: Boolean(document.querySelector('[data-view="models"]')) });
  })()`);
  const picker = JSON.parse(loaded);
  const chatOk = picker.chat.chatLabels.join() === "OpenAI,Google,Claude,Grok" && /Grok API key|listed Grok models/.test(picker.chat.asked)
    && (picker.chat.googleModels > 0 || /Google API key/.test(picker.chat.googleAsked));
  if (!chatOk || picker.modelsNav) {
    console.log(`SMOKE FAIL models: ${loaded}`); quitting = true; stopRuntime(); app.exit(1); return;
  }
  console.log(`SMOKE models: ${loaded}`);
  // Automation form: choosing an AI must offer that provider's models
  const autoModels = await window.webContents.executeJavaScript(`(async () => {
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    document.getElementById("automation-new").click();
    document.getElementById("auto-name").value = "Morning brief";
    document.getElementById("auto-task").value = "Find today's top AI news and summarise it in five lines";
    const provider = document.getElementById("auto-provider");
    provider.value = "google_genai"; provider.dispatchEvent(new Event("change"));
    const keyDialog = document.getElementById("key-dialog");
    for (let i = 0; i < 100 && document.getElementById("auto-model-field").hidden && !keyDialog.open; i++) await wait(300);
    if (keyDialog.open) {  // fresh install: no Google key yet, so it asks for one (correct behaviour)
      const title = document.getElementById("key-title").textContent;
      document.getElementById("key-cancel").click();
      return /Google API key/.test(title) ? 1 : -1;
    }
    const select = document.getElementById("auto-model");
    if (select.options.length > 1) select.selectedIndex = 1;
    return select.options.length - 1;
  })()`);
  if (autoModels < 1) { console.log("SMOKE FAIL automation models: " + autoModels); quitting = true; stopRuntime(); app.exit(1); return; }
  console.log("SMOKE automation models: " + autoModels);
  window.showInactive(); // a hidden window does not repaint, so the picture would be stale
  await new Promise((r) => setTimeout(r, 1200));
  const image = await window.webContents.capturePage();
  const out = path.join(app.getPath("temp"), "agentd-smoke.png");
  fs.writeFileSync(out, image.toPNG());
  const ok = withoutToken === 401 && withToken === 200 && statusText && !/not reachable/i.test(statusText);
  console.log(`SMOKE ${ok ? "OK" : "FAIL"}: no-token=${withoutToken} with-token=${withToken} status="${statusText}" screenshot=${out}`);
  quitting = true;
  stopRuntime();
  app.exit(ok ? 0 : 1);
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    openMain();
  });
  if (process.platform === "win32") app.setAppUserModelId(app.isPackaged ? "dev.agentd.desktop" : process.execPath);  // whose notifications they are
  app.whenReady().then(boot).catch((error) => {
    dialog.showErrorBox("agentd could not start", String(error && error.message || error));
    app.exit(1);
  });
  app.on("activate", () => { if (mainWindow) openMain(); else if (!quitting) boot(); });
  app.on("window-all-closed", () => { quitting = true; stopRuntime(); app.quit(); });
  app.on("before-quit", () => { quitting = true; stopWake(); stopRuntime(); });
  app.on("will-quit", () => globalShortcut.unregisterAll());
  process.on("exit", stopWake);  // the listener never outlives the app
}
