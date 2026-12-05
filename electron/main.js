const { app, BrowserWindow, WebContentsView, ipcMain, dialog, protocol, shell, Tray, Menu, nativeImage } = require('electron');
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');

const APP_ROOT = app.isPackaged
  ? (process.env.PORTABLE_EXECUTABLE_DIR || path.dirname(process.execPath))
  : path.resolve(__dirname, '..');

const DATA_ROOT = path.join(APP_ROOT, 'data');
const BOXSHELF_DATA_DIR = path.join(DATA_ROOT, 'boxshelf');
fs.mkdirSync(BOXSHELF_DATA_DIR, { recursive: true });

if (process.platform === 'win32') {
  try { app.setAppUserModelId('Neon.RetroManager.Desktop.v1'); } catch {}
}

// Configure Boxshelf userData BEFORE requiring boxshelf/main.js
app.setPath('userData', BOXSHELF_DATA_DIR);

// Register Boxshelf custom protocol BEFORE app.whenReady()
protocol.registerSchemesAsPrivileged([
  { scheme: 'bsfile', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true, stream: true, bypassCSP: false } }
]);

const firstInstance = app.requestSingleInstanceLock();
if (!firstInstance) {
  app.quit();
}

const boxshelfAdapter = require('../boxshelf/main');
const { syncFromEnginePort } = require('./boxshelf-bridge');

let hostWin = null;
let managerView = null;
let boxshelfView = null;
let boxshelfApi = null;
let tray = null;
let engineProc = null;
let enginePort = 0;
let activeMode = 'manager';
let minimizeToTray = false;
let isQuitting = false;
const CHROME_H = 48;

function getTopOffset() {
  if (!hostWin || hostWin.isDestroyed()) return CHROME_H;
  return (activeMode === 'boxshelf' && hostWin.isFullScreen()) ? 0 : CHROME_H;
}

function layoutViews() {
  if (!hostWin || hostWin.isDestroyed()) return;
  const b = hostWin.getContentBounds();
  const top = getTopOffset();
  const h = Math.max(100, b.height - top);
  if (boxshelfApi && boxshelfApi.setTopOffset) boxshelfApi.setTopOffset(top);
  if (managerView) managerView.setBounds({ x: 0, y: CHROME_H, width: b.width, height: Math.max(100, b.height - CHROME_H) });
  if (boxshelfView) boxshelfView.setBounds({ x: 0, y: top, width: b.width, height: h });
}

function switchMode(mode) {
  activeMode = mode === 'boxshelf' ? 'boxshelf' : 'manager';
  if (managerView) managerView.setVisible(activeMode === 'manager');
  if (boxshelfView) boxshelfView.setVisible(activeMode === 'boxshelf');
  layoutViews();
  if (hostWin && !hostWin.isDestroyed()) {
    hostWin.webContents.send('neon:modeChanged', activeMode);
    if (activeMode === 'boxshelf' && boxshelfView) boxshelfView.webContents.focus();
    else if (managerView) managerView.webContents.focus();
  }
}

function startPythonSidecar() {
  return new Promise((resolve, reject) => {
    const packagedExe = path.join(process.resourcesPath || '', 'neon-engine', 'neon-engine.exe');
    let cmd, args;
    if (app.isPackaged && fs.existsSync(packagedExe)) {
      cmd = packagedExe;
      args = ['--port', '0'];
    } else {
      cmd = process.env.NEON_PYTHON || 'python';
      args = [path.join(APP_ROOT, 'engine', 'server.py'), '--port', '0'];
    }

    engineProc = spawn(cmd, args, {
      cwd: APP_ROOT,
      env: { ...process.env, NEON_APP_ROOT: APP_ROOT },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    let buf = '';
    const timer = setTimeout(() => reject(new Error('Python sidecar startup timeout')), 15000);

    engineProc.stdout.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      const lines = buf.split(/\r?\n/);
      buf = lines.pop() || '';
      for (const line of lines) {
        const idx = line.indexOf('NEON_ENGINE_READY ');
        if (idx !== -1) {
          try {
            const info = JSON.parse(line.slice(idx + 'NEON_ENGINE_READY '.length));
            clearTimeout(timer);
            resolve(info.port);
          } catch {}
        }
      }
    });
    engineProc.stderr.on('data', (d) => {
      // Logged silently in dev
    });
    engineProc.on('exit', (code) => {
      if (!isQuitting && enginePort === 0) {
        clearTimeout(timer);
        reject(new Error(`Sidecar exited early (${code})`));
      }
    });
  });
}

function connectEngineEvents(port) {
  const req = http.get(`http://127.0.0.1:${port}/api/events`, (res) => {
    let buf = '';
    res.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      const parts = buf.split('\n\n');
      buf = parts.pop() || '';
      for (const block of parts) {
        if (block.includes('event: library_updated')) {
          syncFromEnginePort(port, boxshelfApi);
        }
      }
    });
  });
  req.on('error', () => {
    if (!isQuitting) setTimeout(() => connectEngineEvents(port), 3000);
  });
}

function createHostWindow() {
  const iconPath = path.join(APP_ROOT, 'assets', 'neon-retro.ico');
  hostWin = new BrowserWindow({
    width: 1520,
    height: 940,
    minWidth: 1180,
    minHeight: 740,
    frame: false,
    backgroundColor: '#000000',
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    webPreferences: {
      preload: path.join(__dirname, 'preload-chrome.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  hostWin.loadFile(path.join(__dirname, 'chrome.html'));

  managerView = new WebContentsView({
    webPreferences: {
      preload: path.join(__dirname, 'preload-neon.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  hostWin.contentView.addChildView(managerView);
  managerView.webContents.loadURL(`http://127.0.0.1:${enginePort}/index.html`);

  boxshelfView = new WebContentsView({
    webPreferences: {
      preload: path.join(APP_ROOT, 'boxshelf', 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  hostWin.contentView.addChildView(boxshelfView);
  boxshelfView.setVisible(false);

  boxshelfApi = boxshelfAdapter.initEmbeddedBoxshelf({
    hostWindow: hostWin,
    shelfView: boxshelfView,
    appRoot: APP_ROOT,
    topOffset: CHROME_H,
  });

  // Wire Ctrl+B & F11 shortcuts across chrome and child views
  for (const wc of [hostWin.webContents, managerView.webContents, boxshelfView.webContents]) {
    wc.on('before-input-event', (e, input) => {
      if (input.type !== 'keyDown') return;
      if ((input.control || input.meta) && input.key.toLowerCase() === 'b') {
        e.preventDefault();
        switchMode(activeMode === 'manager' ? 'boxshelf' : 'manager');
      } else if (input.key === 'F11') {
        e.preventDefault();
        hostWin.setFullScreen(!hostWin.isFullScreen());
      } else if ((input.control || input.meta) && input.key.toLowerCase() === 'k') {
        if (activeMode === 'manager' && managerView) {
          managerView.webContents.send('neon:openCmdPalette');
        }
      }
    });
  }

  hostWin.on('resize', layoutViews);
  hostWin.on('enter-full-screen', layoutViews);
  hostWin.on('leave-full-screen', layoutViews);
  hostWin.on('close', (e) => {
    if (!isQuitting && minimizeToTray) {
      e.preventDefault();
      hostWin.hide();
    }
  });
  hostWin.on('closed', () => {
    hostWin = null;
    shutdownApp();
  });

  layoutViews();
  setTimeout(() => syncFromEnginePort(enginePort, boxshelfApi), 1500);
}

function setupTray() {
  const pngPath = path.join(APP_ROOT, 'assets', 'neon-icon-256.png');
  const icon = fs.existsSync(pngPath) ? nativeImage.createFromPath(pngPath).resize({ width: 32, height: 32 }) : nativeImage.createEmpty();
  tray = new Tray(icon);
  tray.setToolTip('Neon Retro Manager');
  const menu = Menu.buildFromTemplate([
    { label: 'Open Manager Workspace', click: () => { if (hostWin) { hostWin.show(); switchMode('manager'); } } },
    { label: 'Open 3D Boxshelf', click: () => { if (hostWin) { hostWin.show(); switchMode('boxshelf'); } } },
    { type: 'separator' },
    { label: 'Quit Neon Retro Manager', click: () => shutdownApp() },
  ]);
  tray.setContextMenu(menu);
  tray.on('double-click', () => { if (hostWin) { hostWin.show(); hostWin.focus(); } });
}

function shutdownApp() {
  if (isQuitting) return;
  isQuitting = true;
  if (enginePort) {
    try {
      const req = http.request(`http://127.0.0.1:${enginePort}/api/shutdown`, { method: 'POST' });
      req.on('error', () => {});
      req.end();
    } catch {}
  }
  if (engineProc && !engineProc.killed) {
    try { engineProc.kill(); } catch {}
  }
  app.quit();
}

ipcMain.handle('neon:switchMode', (_e, mode) => { switchMode(mode); return { ok: true, mode: activeMode }; });
ipcMain.handle('neon:cmdPalette', () => {
  if (activeMode !== 'manager') switchMode('manager');
  if (managerView) managerView.webContents.send('neon:openCmdPalette');
  return { ok: true };
});
ipcMain.handle('neon:windowAction', (_e, action) => {
  if (!hostWin || hostWin.isDestroyed()) return { ok: false };
  if (action === 'minimize') hostWin.minimize();
  else if (action === 'toggle_max') {
    if (hostWin.isMaximized()) hostWin.unmaximize();
    else hostWin.maximize();
  } else if (action === 'toggle_on_top') {
    const next = !hostWin.isAlwaysOnTop();
    hostWin.setAlwaysOnTop(next);
    hostWin.webContents.send('neon:windowState', { onTop: next });
    return { ok: true, onTop: next };
  } else if (action === 'close') {
    if (minimizeToTray) hostWin.hide();
    else shutdownApp();
  }
  return { ok: true };
});
ipcMain.handle('neon:pickFolder', async (_e, initial) => {
  const res = await dialog.showOpenDialog(hostWin, {
    defaultPath: initial && fs.existsSync(initial) ? initial : undefined,
    properties: ['openDirectory'],
  });
  return { ok: !res.canceled, path: res.filePaths && res.filePaths[0] ? res.filePaths[0] : '' };
});
ipcMain.handle('neon:pickFile', async (_e, filters) => {
  const res = await dialog.showOpenDialog(hostWin, {
    filters: filters || [{ name: 'DAT / XML Files', extensions: ['dat', 'xml'] }, { name: 'All Files', extensions: ['*'] }],
    properties: ['openFile'],
  });
  return { ok: !res.canceled, path: res.filePaths && res.filePaths[0] ? res.filePaths[0] : '' };
});
ipcMain.handle('neon:syncBoxshelf', async () => syncFromEnginePort(enginePort, boxshelfApi));
ipcMain.handle('neon:openExternal', (_e, u) => { if (typeof u === 'string' && u.startsWith('http')) shell.openExternal(u); return { ok: true }; });
ipcMain.handle('neon:appInfo', () => ({ appRoot: APP_ROOT, enginePort, version: app.getVersion() }));

if (firstInstance) {
  app.on('second-instance', () => {
    if (hostWin && !hostWin.isDestroyed()) {
      if (hostWin.isMinimized()) hostWin.restore();
      hostWin.show();
      hostWin.focus();
    }
  });

  app.whenReady().then(async () => {
    try {
      enginePort = await startPythonSidecar();
      connectEngineEvents(enginePort);
      createHostWindow();
      setupTray();
    } catch (err) {
      dialog.showErrorBox('Neon Retro Manager Startup Error', String(err && err.stack || err));
      shutdownApp();
    }
  });
}

app.on('window-all-closed', () => shutdownApp());
