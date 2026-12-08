const { app, BrowserWindow, WebContentsView, ipcMain, dialog, protocol, shell, Tray, Menu, nativeImage, clipboard } = require('electron');
const { spawn } = require('child_process');
const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');

const IS_PORTABLE = Boolean(process.env.PORTABLE_EXECUTABLE_DIR);
const APP_ROOT = app.isPackaged
  ? (process.env.PORTABLE_EXECUTABLE_DIR || path.dirname(process.execPath))
  : path.resolve(__dirname, '..');

const DATA_ROOT = (app.isPackaged && !IS_PORTABLE)
  ? path.join(app.getPath('appData'), 'Neon Retro Manager', 'data')
  : path.join(APP_ROOT, 'data');
const BOXSHELF_DATA_DIR = path.join(DATA_ROOT, 'boxshelf');
fs.mkdirSync(DATA_ROOT, { recursive: true });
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

const ALLOW_MULTI = process.env.NEON_ALLOW_MULTI === '1';
const firstInstance = ALLOW_MULTI ? true : app.requestSingleInstanceLock();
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
let activeMode = 'boxshelf';
let overlayOpen = false;
let minimizeToTray = false;
let isQuitting = false;
const CHROME_H = 0;

function getTopOffset() {
  return 0;
}

const TITLEBAR_H = 32;

function layoutViews() {
  if (!hostWin || hostWin.isDestroyed()) return;
  const b = hostWin.getContentBounds();
  const top = hostWin.isFullScreen() ? 0 : TITLEBAR_H;
  const h = Math.max(0, b.height - top);
  if (boxshelfApi && boxshelfApi.setTopOffset) boxshelfApi.setTopOffset(top);
  if (boxshelfView) boxshelfView.setBounds({ x: 0, y: top, width: b.width, height: h });
  if (managerView) managerView.setBounds({ x: 0, y: top, width: b.width, height: h });
}

function openOverlay(viewName) {
  overlayOpen = true;
  activeMode = 'manager';
  if (managerView) {
    managerView.setVisible(true);
    layoutViews();
    if (viewName) managerView.webContents.send('neon:openView', String(viewName));
    managerView.webContents.focus();
  }
}

function closeOverlay() {
  overlayOpen = false;
  activeMode = 'boxshelf';
  if (managerView) managerView.setVisible(false);
  if (boxshelfView) boxshelfView.webContents.focus();
  if (enginePort) syncFromEnginePort(enginePort, boxshelfApi);
}

function switchMode(mode) {
  if (mode === 'manager') openOverlay();
  else closeOverlay();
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
      env: { ...process.env, NEON_APP_ROOT: APP_ROOT, NEON_DATA_DIR: DATA_ROOT },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    let buf = '';
    let stderrBuf = '';
    const timer = setTimeout(() => reject(new Error(`Python sidecar startup timeout\n${stderrBuf}`)), 30000);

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
      stderrBuf = (stderrBuf + d.toString('utf8')).slice(-4096);
    });
    engineProc.on('exit', (code) => {
      if (!isQuitting && enginePort === 0) {
        clearTimeout(timer);
        reject(new Error(`Sidecar exited early (${code})\n${stderrBuf}`));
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
        const eventLine = block.split('\n').find((l) => l.startsWith('event: '));
        const dataLine = block.split('\n').find((l) => l.startsWith('data: '));
        const evName = eventLine ? eventLine.slice(7).trim() : '';
        if (evName === 'library_updated') {
          syncFromEnginePort(port, boxshelfApi);
        } else if (dataLine && boxshelfView && boxshelfView.webContents && !boxshelfView.webContents.isDestroyed()) {
          try {
            const payload = JSON.parse(dataLine.slice(6));
            if (evName === 'rgg_dl_progress' || evName === 'rgg_download_progress') {
              const st = payload.stats || {};
              boxshelfView.webContents.send('neon:dlBadge', {
                running: Boolean(payload.running),
                done: st.done || 0,
                total: st.total || 0,
                speed_bps: st.speed_bps || 0,
              });
              boxshelfView.webContents.send('neon:jobStatus', { type: 'download', data: payload });
            } else if (evName === 'rgg_analysis_progress' || evName === 'rgg_analysis_done' || evName === 'rgg_gg_progress' || evName === 'ftp_progress') {
              boxshelfView.webContents.send('neon:jobStatus', { type: evName, data: payload });
            }
          } catch {}
        }
      }
    });
  });
  req.on('error', () => {
    if (!isQuitting) setTimeout(() => connectEngineEvents(port), 3000);
  });
}

function createHostWindow() {
  const iconPath = path.join(__dirname, '..', 'assets', 'neon-retro.ico');
  hostWin = new BrowserWindow({
    width: 1540,
    height: 920,
    minWidth: 1120,
    minHeight: 700,
    frame: false,
    titleBarStyle: 'hidden',
    titleBarOverlay: { color: '#07070c', symbolColor: '#e2e8f0', height: 32 },
    autoHideMenuBar: true,
    title: 'Neon Retro Manager',
    backgroundColor: '#07070c',
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    webPreferences: {
      preload: path.join(__dirname, 'preload-chrome.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  hostWin.setMenuBarVisibility(false);
  const titlebarHtml = `<!DOCTYPE html><html><head><style>
    html,body{margin:0;padding:0;height:${TITLEBAR_H}px;overflow:hidden;background:#07070c;color:#94a3b8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;user-select:none;}
    .tb{height:${TITLEBAR_H}px;display:flex;align-items:center;padding:0 12px;-webkit-app-region:drag;border-bottom:1px solid rgba(255,255,255,0.07);box-sizing:border-box;font-size:11.5px;font-weight:600;letter-spacing:0.03em;}
  </style></head><body><div class="tb">NEON RETRO MANAGER</div></body></html>`;
  hostWin.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(titlebarHtml));

  boxshelfView = new WebContentsView({
    webPreferences: {
      preload: path.join(__dirname, '..', 'boxshelf', 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  hostWin.contentView.addChildView(boxshelfView);
  boxshelfView.setVisible(true);

  boxshelfApi = boxshelfAdapter.initEmbeddedBoxshelf({
    hostWindow: hostWin,
    shelfView: boxshelfView,
    appRoot: APP_ROOT,
    topOffset: TITLEBAR_H,
  });

  managerView = new WebContentsView({
    webPreferences: {
      preload: path.join(__dirname, 'preload-neon.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  managerView.setBackgroundColor('#00000000');
  hostWin.contentView.addChildView(managerView);
  managerView.setVisible(false);
  managerView.webContents.loadURL(`http://127.0.0.1:${enginePort}/index.html`);

  // Wire Ctrl+B / Ctrl+D / Ctrl+K / F11 shortcuts across chrome and child views
  for (const wc of [hostWin.webContents, boxshelfView.webContents, managerView.webContents]) {
    wc.on('before-input-event', (e, input) => {
      if (input.type !== 'keyDown') return;
      if ((input.control || input.meta) && (input.key.toLowerCase() === 'b' || input.key.toLowerCase() === 'd')) {
        e.preventDefault();
        if (overlayOpen) closeOverlay();
        else openOverlay();
      } else if (input.key === 'F11') {
        e.preventDefault();
        hostWin.setFullScreen(!hostWin.isFullScreen());
      } else if ((input.control || input.meta) && input.key.toLowerCase() === 'k') {
        e.preventDefault();
        openOverlay();
        if (managerView) managerView.webContents.send('neon:openCmdPalette');
      }
    });
  }

  hostWin.on('resize', layoutViews);
  hostWin.on('enter-full-screen', () => {
    try { hostWin.setTitleBarOverlay({ color: '#00000000', symbolColor: '#00000000', height: 1 }); } catch {}
    layoutViews();
    if (boxshelfView && boxshelfView.webContents && !boxshelfView.webContents.isDestroyed()) {
      boxshelfView.webContents.send('neon:fullscreenChange', true);
    }
  });
  hostWin.on('leave-full-screen', () => {
    try { hostWin.setTitleBarOverlay({ color: '#07070c', symbolColor: '#e2e8f0', height: TITLEBAR_H }); } catch {}
    layoutViews();
    if (boxshelfView && boxshelfView.webContents && !boxshelfView.webContents.isDestroyed()) {
      boxshelfView.webContents.send('neon:fullscreenChange', false);
    }
  });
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
  const pngPath = path.join(__dirname, '..', 'assets', 'neon-icon-256.png');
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
  setTimeout(() => {
    if (engineProc && !engineProc.killed) {
      try { engineProc.kill(); } catch {}
    }
    app.quit();
  }, 250);
}

ipcMain.handle('neon:switchMode', (_e, mode) => { switchMode(mode); return { ok: true, mode: activeMode }; });
ipcMain.handle('neon:openOverlay', (_e, view) => { openOverlay(view); return { ok: true }; });
ipcMain.handle('neon:closeOverlay', () => { closeOverlay(); return { ok: true }; });
ipcMain.handle('neon:cmdPalette', () => {
  openOverlay();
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
ipcMain.handle('neon:pickFiles', async (_e, filters) => {
  const res = await dialog.showOpenDialog(hostWin, {
    filters: filters || [{ name: 'All Files', extensions: ['*'] }],
    properties: ['openFile', 'multiSelections'],
  });
  return { ok: !res.canceled, paths: res.filePaths || [] };
});
ipcMain.handle('neon:syncBoxshelf', async () => syncFromEnginePort(enginePort, boxshelfApi));
ipcMain.handle('neon:openExternal', (_e, u) => { if (typeof u === 'string' && u.startsWith('http')) shell.openExternal(u); return { ok: true }; });
ipcMain.handle('neon:copyText', (_e, text) => {
  clipboard.writeText(String(text || ''));
  return { ok: true };
});
ipcMain.handle('neon:appInfo', () => ({ appRoot: APP_ROOT, dataRoot: DATA_ROOT, isPortable: IS_PORTABLE, enginePort, version: app.getVersion() }));
ipcMain.handle('neon:toggleFullscreen', () => {
  if (!hostWin || hostWin.isDestroyed()) return { ok: false };
  hostWin.setFullScreen(!hostWin.isFullScreen());
  return { ok: true, fullscreen: hostWin.isFullScreen() };
});

// =====================================================================
// GITHUB AUTO-UPDATER (NSIS in-place autoUpdater + Portable release check)
// =====================================================================
let _autoUpdater = null;
let _latestReleaseUrl = 'https://github.com/astonat/neon-retro-manager/releases/latest';
let _lastUpdaterStatus = { state: 'idle', currentVersion: app.getVersion(), releaseUrl: _latestReleaseUrl };

function sendUpdaterStatus(payload) {
  const enriched = {
    ...(payload || {}),
    currentVersion: app.getVersion(),
    releaseUrl: _latestReleaseUrl,
  };
  _lastUpdaterStatus = enriched;
  if (hostWin && !hostWin.isDestroyed()) {
    hostWin.webContents.send('neon:updaterStatus', enriched);
  }
  if (boxshelfView && boxshelfView.webContents && !boxshelfView.webContents.isDestroyed()) {
    boxshelfView.webContents.send('neon:updaterStatus', enriched);
  }
  if (managerView && managerView.webContents && !managerView.webContents.isDestroyed()) {
    managerView.webContents.send('neon:updaterStatus', enriched);
  }
  return enriched;
}

function compareSemver(a, b) {
  const pa = String(a || '').replace(/^v/i, '').split('.').map(n => parseInt(n, 10) || 0);
  const pb = String(b || '').replace(/^v/i, '').split('.').map(n => parseInt(n, 10) || 0);
  const len = Math.max(pa.length, pb.length, 3);
  for (let i = 0; i < len; i++) {
    const va = pa[i] || 0;
    const vb = pb[i] || 0;
    if (va > vb) return 1;
    if (va < vb) return -1;
  }
  return 0;
}

function initUpdater() {
  if (app.isPackaged && !IS_PORTABLE) {
    try {
      const { autoUpdater } = require('electron-updater');
      autoUpdater.autoDownload = false;
      autoUpdater.on('checking-for-update', () => sendUpdaterStatus({ state: 'checking' }));
      autoUpdater.on('update-available', (info) => sendUpdaterStatus({ state: 'available', version: info.version }));
      autoUpdater.on('update-not-available', () => sendUpdaterStatus({ state: 'uptodate' }));
      autoUpdater.on('download-progress', (p) => sendUpdaterStatus({ state: 'downloading', percent: p.percent }));
      autoUpdater.on('update-downloaded', () => sendUpdaterStatus({ state: 'downloaded' }));
      autoUpdater.on('error', (err) => sendUpdaterStatus({ state: 'error', message: String((err && err.message) || err || 'Update failed') }));
      _autoUpdater = autoUpdater;
    } catch {}
  }
}

function checkGithubTagsFallback() {
  return new Promise((resolve) => {
    const req = https.get(
      'https://api.github.com/repos/astonat/neon-retro-manager/tags?per_page=15',
      { headers: { 'User-Agent': 'NeonRetroManager' } },
      (res) => {
        let body = '';
        res.on('data', (c) => (body += c));
        res.on('end', () => {
          try {
            const tags = JSON.parse(body);
            if (!Array.isArray(tags) || !tags.length) {
              resolve(sendUpdaterStatus({ state: 'uptodate' }));
              return;
            }
            let bestTag = '';
            let bestVer = '';
            for (const t of tags) {
              const name = String((t && t.name) || '');
              const ver = name.replace(/^v/i, '');
              if (!ver) continue;
              if (!bestVer || compareSemver(ver, bestVer) > 0) {
                bestVer = ver;
                bestTag = name;
              }
            }
            if (bestTag) _latestReleaseUrl = `https://github.com/astonat/neon-retro-manager/releases/tag/${bestTag}`;
            const cur = app.getVersion();
            if (bestVer && compareSemver(bestVer, cur) > 0) {
              resolve(sendUpdaterStatus({ state: 'available', version: bestVer }));
            } else {
              resolve(sendUpdaterStatus({ state: 'uptodate' }));
            }
          } catch {
            resolve(sendUpdaterStatus({ state: 'error', message: 'Failed to parse GitHub tags response' }));
          }
        });
      }
    );
    req.on('error', (err) => resolve(sendUpdaterStatus({ state: 'error', message: String((err && err.message) || 'Network error') })));
  });
}

function checkGithubReleaseFallback() {
  sendUpdaterStatus({ state: 'checking' });
  return new Promise((resolve) => {
    const req = https.get(
      'https://api.github.com/repos/astonat/neon-retro-manager/releases/latest',
      { headers: { 'User-Agent': 'NeonRetroManager' } },
      (res) => {
        let body = '';
        res.on('data', (c) => (body += c));
        res.on('end', () => {
          if (res.statusCode && res.statusCode >= 400) {
            checkGithubTagsFallback().then(resolve);
            return;
          }
          try {
            const data = JSON.parse(body);
            const tag = String(data.tag_name || '').replace(/^v/i, '');
            if (!tag) {
              checkGithubTagsFallback().then(resolve);
              return;
            }
            if (data.html_url) _latestReleaseUrl = data.html_url;
            const cur = app.getVersion();
            if (compareSemver(tag, cur) > 0) resolve(sendUpdaterStatus({ state: 'available', version: tag }));
            else resolve(sendUpdaterStatus({ state: 'uptodate' }));
          } catch {
            checkGithubTagsFallback().then(resolve);
          }
        });
      }
    );
    req.on('error', (err) => resolve(sendUpdaterStatus({ state: 'error', message: String((err && err.message) || 'Network error') })));
  });
}

ipcMain.handle('updater:check', async () => {
  if (_autoUpdater) {
    try {
      await _autoUpdater.checkForUpdates();
    } catch (err) {
      sendUpdaterStatus({ state: 'error', message: String((err && err.message) || 'Update check failed') });
    }
  } else {
    await checkGithubReleaseFallback();
  }
  return { ok: true, status: _lastUpdaterStatus };
});
ipcMain.handle('updater:download', async () => {
  if (_autoUpdater) { try { await _autoUpdater.downloadUpdate(); } catch { sendUpdaterStatus({ state: 'error' }); } }
  else shell.openExternal(_latestReleaseUrl);
  return { ok: true };
});
ipcMain.handle('updater:install', () => {
  if (_autoUpdater) _autoUpdater.quitAndInstall(false, true);
  return { ok: true };
});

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
      initUpdater();
      setTimeout(() => {
        if (_autoUpdater) _autoUpdater.checkForUpdates().catch(() => {});
        else checkGithubReleaseFallback();
      }, 4500);
    } catch (err) {
      dialog.showErrorBox('Neon Retro Manager Startup Error', String(err && err.stack || err));
      shutdownApp();
    }
  });
}

app.on('window-all-closed', () => shutdownApp());
