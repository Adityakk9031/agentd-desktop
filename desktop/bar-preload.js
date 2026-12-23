"use strict";
// The few things the floating bar may ask of the app window around it.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("agentdBar", {
  show: () => ipcRenderer.send("bar:show"),
  hide: () => ipcRenderer.send("bar:hide"),
  openApp: () => ipcRenderer.send("bar:open-app"),
  height: (pixels) => ipcRenderer.send("bar:height", pixels),
});
