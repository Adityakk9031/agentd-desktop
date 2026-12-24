"use strict";
// The one thing the main window may ask of the app around it: listening for "Hey agentd".
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("agentdApp", {
  handsFree: () => ipcRenderer.invoke("hands-free:get"),
  setHandsFree: (on) => ipcRenderer.invoke("hands-free:set", Boolean(on)),
});
