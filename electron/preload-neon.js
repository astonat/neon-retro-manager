const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('neon', {
  switchMode: (mode) => ipcRenderer.invoke('neon:switchMode', mode),
  windowAction: (action) => ipcRenderer.invoke('neon:windowAction', action),
  pickFolder: (initial) => ipcRenderer.invoke('neon:pickFolder', initial),
  pickFile: (filters) => ipcRenderer.invoke('neon:pickFile', filters),
  pickFiles: (filters) => ipcRenderer.invoke('neon:pickFiles', filters),
  syncBoxshelf: () => ipcRenderer.invoke('neon:syncBoxshelf'),
  openExternal: (url) => ipcRenderer.invoke('neon:openExternal', url),
  getAppInfo: () => ipcRenderer.invoke('neon:appInfo'),
  onOpenCommandPalette: (cb) => {
    const h = () => cb();
    ipcRenderer.on('neon:openCmdPalette', h);
    return () => ipcRenderer.removeListener('neon:openCmdPalette', h);
  },
});
