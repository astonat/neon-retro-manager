const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('neon', {
  switchMode: (mode) => ipcRenderer.invoke('neon:switchMode', mode),
  openOverlay: (view) => ipcRenderer.invoke('neon:openOverlay', view),
  closeOverlay: () => ipcRenderer.invoke('neon:closeOverlay'),
  windowAction: (action) => ipcRenderer.invoke('neon:windowAction', action),
  pickFolder: (initial) => ipcRenderer.invoke('neon:pickFolder', initial),
  pickFile: (filters) => ipcRenderer.invoke('neon:pickFile', filters),
  pickFiles: (filters) => ipcRenderer.invoke('neon:pickFiles', filters),
  syncBoxshelf: () => ipcRenderer.invoke('neon:syncBoxshelf'),
  openExternal: (url) => ipcRenderer.invoke('neon:openExternal', url),
  copyText: (text) => ipcRenderer.invoke('neon:copyText', text),
  getAppInfo: () => ipcRenderer.invoke('neon:appInfo'),
  checkUpdate: () => ipcRenderer.invoke('updater:check'),
  downloadUpdate: () => ipcRenderer.invoke('updater:download'),
  installUpdate: () => ipcRenderer.invoke('updater:install'),
  onUpdaterStatus: (cb) => {
    const h = (_e, st) => cb(st);
    ipcRenderer.on('neon:updaterStatus', h);
    return () => ipcRenderer.removeListener('neon:updaterStatus', h);
  },
  onOpenView: (cb) => {
    const h = (_e, v) => cb(v);
    ipcRenderer.on('neon:openView', h);
    return () => ipcRenderer.removeListener('neon:openView', h);
  },
  onOpenCommandPalette: (cb) => {
    const h = () => cb();
    ipcRenderer.on('neon:openCmdPalette', h);
    return () => ipcRenderer.removeListener('neon:openCmdPalette', h);
  },
});
