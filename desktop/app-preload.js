"use strict";
// All the main window may ask of the app around it: listening for "Hey agentd", or not while its own microphone is on,
// and being seen when a question waits behind another window.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("agentdApp", {
  handsFree: () => ipcRenderer.invoke("hands-free:get"),
  setHandsFree: (on) => ipcRenderer.invoke("hands-free:set", Boolean(on)),
  attention: (what, text) => ipcRenderer.send("app:attention", String(what), String(text)),  // "question" or "done"
  micInUse: (on) => ipcRenderer.send("mic:in-use", Boolean(on)),
});
