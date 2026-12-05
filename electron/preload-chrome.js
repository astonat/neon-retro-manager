const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('neonChrome', {
  switchMode: (mode) => ipcRenderer.invoke('neon:switchMode', mode),
  windowAction: (action) => ipcRenderer.invoke('neon:windowAction', action),
  triggerCommandPalette: () => ipcRenderer.invoke('neon:cmdPalette'),
  onModeChanged: (cb) => {
    const h = (_e, m) => cb(m);
    ipcRenderer.on('neon:modeChanged', h);
    return () => ipcRenderer.removeListener('neon:modeChanged', h);
  },
  onWindowState: (cb) => {
    const h = (_e, st) => cb(st);
    ipcRenderer.on('neon:windowState', h);
    return () => ipcRenderer.removeListener('neon:windowState', h);
  },
  checkUpdate: () => ipcRenderer.invoke('updater:check'),
  downloadUpdate: () => ipcRenderer.invoke('updater:download'),
  installUpdate: () => ipcRenderer.invoke('updater:install'),
  onUpdaterStatus: (cb) => {
    const h = (_e, st) => cb(st);
    ipcRenderer.on('neon:updaterStatus', h);
    return () => ipcRenderer.removeListener('neon:updaterStatus', h);
  },
});
