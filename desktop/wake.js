"use strict";
// "Hey agentd": hears its wake words while the bar is closed.
//
// `agentd wake` (agentd/wake.py) does the listening, on this computer, in a small
// process of its own. It reports nothing but the wake words and the sentence they
// begin. Off until the user turns it on. Jiwa (MIT) has the same idea; this code is our own.

const { spawn } = require("node:child_process");

// Starts listening; returns stop(). command: how to run agentd, from main.js.
// onWake gets { more, wav }: whether a command followed, and its sound. onError gets a word for what went wrong.
function listenForWake({ command, args, cwd, onWake, onError, onReady = () => {}, wav = "" }) {
  const child = spawn(command, wav ? [...args, "--wav", wav] : args, {
    cwd, windowsHide: true, env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8" },
    stdio: ["pipe", "pipe", "ignore"],  // it ends when its input closes, so it never outlives the app
  });
  let stopped = false, failed = false, rest = "";
  const fail = (why) => { if (!stopped && !failed) { failed = true; onError(why); } };
  child.stdin.on("error", () => {});
  child.stdout.setEncoding("utf-8");
  child.stdout.on("data", (chunk) => {
    const lines = (rest + chunk).split("\n");
    rest = lines.pop();
    for (const line of lines) {
      let said;
      try { said = JSON.parse(line); } catch { continue; }
      if (stopped) return;
      if (said.error) fail(said.error);
      else if (said.ready) onReady();
      else onWake(said);
    }
  });
  child.on("error", () => fail("failed"));
  child.on("exit", (code) => { if (code || !wav) fail("failed"); });  // a recording ends, a microphone does not
  return () => { stopped = true; child.kill(); };
}

module.exports = { listenForWake };
