(() => {
  const hud = window.neonHud;
  if (!hud) return;

  let dlActive = false;
  let updState = 'idle';
  let updInfo = { state: 'idle', currentVersion: '', releaseUrl: '' };

  const btnRoms = document.getElementById('neonGetRomsBtn');
  const btnOrg = document.getElementById('neonOrgBtn');
  const btnFtp = document.getElementById('neonFtpBtn');
  const btnUpd = document.getElementById('neonUpdBtn');

  // ── Inject shared styles for Updates Modal & Bottom-Right Job Queue Dock ──
  const styleEl = document.createElement('style');
  styleEl.textContent = `
    #neon-upd-modal {
      position: fixed; inset: 0; z-index: 99990;
      display: none; align-items: center; justify-content: center;
      background: rgba(4, 6, 12, 0.72); backdrop-filter: blur(10px);
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }
    #neon-upd-modal.open { display: flex; }
    .neon-upd-card {
      width: min(440px, 92vw);
      background: rgba(14, 16, 26, 0.96);
      border: 1px solid rgba(255, 255, 255, 0.14);
      border-radius: 14px;
      padding: 20px;
      color: #f8fafc;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.65);
    }
    .neon-upd-title { font-size: 16px; font-weight: 700; margin-bottom: 4px; }
    .neon-upd-sub { font-size: 12px; color: #94a3b8; margin-bottom: 14px; }
    .neon-upd-status {
      padding: 10px 12px; border-radius: 9px;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.09);
      font-size: 13px; margin-bottom: 14px; line-height: 1.45;
    }
    .neon-upd-actions { display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }
    .neon-upd-btn {
      padding: 7px 14px; border-radius: 8px; border: 1px solid rgba(255, 255, 255, 0.16);
      background: rgba(255, 255, 255, 0.07); color: #f8fafc;
      font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .neon-upd-btn:hover { background: rgba(255, 255, 255, 0.14); }
    .neon-upd-btn.primary {
      background: #00f0ff; color: #05070d; border-color: #00f0ff;
    }
    .neon-upd-btn.primary:hover { filter: brightness(1.08); }

    #neon-job-dock {
      position: fixed; right: 0; bottom: 0; z-index: 99980;
      width: 340px; max-width: 100vw;
      display: none; flex-direction: column; gap: 8px;
      padding: 10px 14px; border-radius: 10px 0 0 0;
      background: rgba(11, 12, 16, 0.94);
      border-top: 1px solid rgba(255, 255, 255, 0.12);
      border-left: 1px solid rgba(255, 255, 255, 0.12);
      backdrop-filter: blur(14px);
      box-shadow: -6px -6px 28px rgba(0, 0, 0, 0.6);
      color: #f8fafc; cursor: pointer;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }
    #neon-job-dock.open { display: flex; }
    .neon-job-head {
      display: flex; align-items: center; justify-content: space-between;
      font-size: 10.5px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: #94a3b8;
    }
    .neon-job-row { display: flex; flex-direction: column; gap: 4px; }
    .neon-job-label {
      display: flex; justify-content: space-between; gap: 8px;
      font-size: 11.5px; color: #e2e8f0;
    }
    .neon-job-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .neon-job-pct { font-family: ui-monospace, monospace; font-size: 11px; color: #94a3b8; flex-shrink: 0; }
    .neon-job-track {
      height: 4px; border-radius: 999px; background: rgba(255, 255, 255, 0.1); overflow: hidden;
    }
    .neon-job-fill {
      height: 100%; border-radius: 999px;
      background: #f8fafc;
      transition: width 0.2s ease;
    }
    .neon-job-fill.indet {
      width: 40% !important;
      animation: neonJobSlide 1.2s infinite ease-in-out;
    }
    @keyframes neonJobSlide {
      0% { transform: translateX(-100%); }
      100% { transform: translateX(260%); }
    }
  `;
  document.head.appendChild(styleEl);

  // ── Updates Modal DOM ──────────────────────────────────────────────────────
  const updModal = document.createElement('div');
  updModal.id = 'neon-upd-modal';
  updModal.innerHTML = `
    <div class="neon-upd-card">
      <div class="neon-upd-title">Neon Retro Manager Updates</div>
      <div class="neon-upd-sub" id="neon-upd-ver">Checking current version...</div>
      <div class="neon-upd-status" id="neon-upd-msg">Idle</div>
      <div class="neon-upd-actions">
        <button class="neon-upd-btn" id="neon-upd-check-btn" type="button">⟳ Check Again</button>
        <button class="neon-upd-btn primary" id="neon-upd-dl-btn" type="button" style="display:none;">⬇ Download Update</button>
        <button class="neon-upd-btn primary" id="neon-upd-inst-btn" type="button" style="display:none;">↻ Restart &amp; Install</button>
        <button class="neon-upd-btn" id="neon-upd-close-btn" type="button">Close</button>
      </div>
    </div>
  `;
  document.body.appendChild(updModal);

  const updVerEl = document.getElementById('neon-upd-ver');
  const updMsgEl = document.getElementById('neon-upd-msg');
  const updCheckBtn = document.getElementById('neon-upd-check-btn');
  const updDlBtn = document.getElementById('neon-upd-dl-btn');
  const updInstBtn = document.getElementById('neon-upd-inst-btn');
  const updCloseBtn = document.getElementById('neon-upd-close-btn');

  function renderUpdaterModal() {
    const st = updInfo || {};
    const cur = st.currentVersion ? `Current version: v${st.currentVersion}` : 'Checking GitHub Releases...';
    updVerEl.textContent = cur;
    updDlBtn.style.display = 'none';
    updInstBtn.style.display = 'none';
    if (st.state === 'checking') {
      updMsgEl.textContent = '⟳ Checking GitHub for the latest release...';
    } else if (st.state === 'available') {
      updMsgEl.textContent = `✨ Update v${st.version} is available! Click Download Update to install or open the release.`;
      updDlBtn.style.display = 'inline-block';
    } else if (st.state === 'downloading') {
      updMsgEl.textContent = `⬇ Downloading update... ${Math.round(st.percent || 0)}%`;
    } else if (st.state === 'downloaded') {
      updMsgEl.textContent = '✅ Update downloaded and ready! Click Restart & Install to apply.';
      updInstBtn.style.display = 'inline-block';
    } else if (st.state === 'uptodate') {
      updMsgEl.textContent = '✓ You are running the latest version.';
    } else if (st.state === 'error') {
      updMsgEl.textContent = `⚠️ ${st.message || 'Update check failed. Try again or check GitHub Releases.'}`;
    } else {
      updMsgEl.textContent = 'Click Check Again to check GitHub for updates.';
    }
  }

  async function triggerUpdateCheck() {
    updInfo = { ...(updInfo || {}), state: 'checking' };
    updState = 'checking';
    renderUpdaterModal();
    try {
      const res = await hud.checkUpdate();
      if (res && res.status) applyUpdaterStatus(res.status);
    } catch (err) {
      applyUpdaterStatus({ state: 'error', message: String((err && err.message) || err || 'Update check failed') });
    }
  }

  function applyUpdaterStatus(st) {
    if (!st) return;
    updInfo = st;
    updState = st.state || 'idle';
    activeJobs.update = st;
    renderJobDock();
    if (updModal.classList.contains('open')) renderUpdaterModal();
    if (!btnUpd) return;
    btnUpd.classList.toggle('upd-avail', updState === 'available' || updState === 'downloaded');
    if (updState === 'checking') btnUpd.textContent = 'Checking...';
    else if (updState === 'available') btnUpd.textContent = `Update v${st.version}`;
    else if (updState === 'downloading') btnUpd.textContent = `Updating ${Math.round(st.percent || 0)}%`;
    else if (updState === 'downloaded') btnUpd.textContent = 'Restart & Install';
    else if (updState === 'uptodate') {
      btnUpd.textContent = 'Up to date';
      setTimeout(() => { if (updState === 'uptodate') btnUpd.textContent = 'Updates'; }, 3000);
    } else if (updState === 'error') {
      btnUpd.textContent = 'Updates';
      if (st.message) btnUpd.title = st.message;
    }
  }

  updCloseBtn.addEventListener('click', () => updModal.classList.remove('open'));
  updModal.addEventListener('click', (e) => { if (e.target === updModal) updModal.classList.remove('open'); });
  updCheckBtn.addEventListener('click', () => triggerUpdateCheck());
  updDlBtn.addEventListener('click', () => hud.downloadUpdate());
  updInstBtn.addEventListener('click', () => hud.installUpdate());

  // ── Bottom-Right Job Queue Dock ────────────────────────────────────────────
  const jobDock = document.createElement('div');
  jobDock.id = 'neon-job-dock';
  jobDock.title = 'Click to open Manager Queue';
  document.body.appendChild(jobDock);

  const activeJobs = {
    download: null,
    analyze: null,
    group: null,
    ftp: null,
    update: null,
  };
  let lastJobView = 'downloads';

  jobDock.addEventListener('click', () => hud.openOverlay(lastJobView));

  function renderJobDock() {
    const items = [];
    if (activeJobs.download && activeJobs.download.running) {
      const d = activeJobs.download;
      const st = d.stats || {};
      const slots = Array.isArray(d.slots) ? d.slots : Object.values(d.slots || {});
      const activeSlot = slots.find((s) => s.status && s.status !== 'Done' && s.status !== 'Error') || slots[0];
      const phase = activeSlot
        ? `${activeSlot.status}: ${activeSlot.filename}`
        : (d.phase || `Downloading ${st.done || 0}/${st.total || 0}`);
      const pct = activeSlot
        ? (typeof activeSlot.pct === 'number' ? Math.round(activeSlot.pct) : (activeSlot.total > 0 ? Math.round((activeSlot.downloaded / activeSlot.total) * 100) : 0))
        : (d.phase ? null : (st.total ? Math.round(((st.done || 0) / st.total) * 100) : 0));
      items.push({ label: phase, pct, sub: `${st.done || 0}/${st.total || 0}`, view: 'downloads' });
    }
    if (activeJobs.analyze && activeJobs.analyze.analyzing) {
      items.push({ label: activeJobs.analyze.status || 'Indexing sources...', pct: null, sub: 'Scraping', view: 'setup' });
    }
    if (activeJobs.group && activeJobs.group.scanning) {
      items.push({ label: activeJobs.group.status || 'Scanning directories...', pct: null, sub: 'Groups', view: 'groups' });
    }
    if (activeJobs.ftp && activeJobs.ftp.running) {
      const f = activeJobs.ftp;
      items.push({ label: f.current_file ? `FTP: ${f.current_file}` : 'Console FTP transfer...', pct: Math.round(f.pct || 0), sub: `${Math.round(f.pct || 0)}%`, view: 'ftp' });
    }
    if (activeJobs.update && activeJobs.update.state === 'downloading') {
      const pct = Math.round(activeJobs.update.percent || 0);
      items.push({ label: 'Downloading App Update', pct, sub: `${pct}%`, view: 'setup' });
    }

    if (!items.length) {
      jobDock.classList.remove('open');
      return;
    }
    lastJobView = items[0].view;
    jobDock.classList.add('open');
    jobDock.innerHTML = `
      <div class="neon-job-head">
        <span>Active Jobs (${items.length})</span>
        <span style="opacity:0.65;">Open</span>
      </div>
      ${items.map((it) => `
        <div class="neon-job-row">
          <div class="neon-job-label">
            <span class="neon-job-name">${String(it.label).replace(/</g, '&lt;')}</span>
            <span class="neon-job-pct">${String(it.sub)}</span>
          </div>
          <div class="neon-job-track">
            <div class="neon-job-fill ${it.pct === null ? 'indet' : ''}" style="width:${it.pct === null ? 45 : Math.max(2, Math.min(100, it.pct))}%"></div>
          </div>
        </div>
      `).join('')}
    `;
  }

  // ── Button Wiring ──────────────────────────────────────────────────────────
  if (btnRoms) {
    btnRoms.addEventListener('click', () => hud.openOverlay(dlActive ? 'downloads' : 'setup'));
  }
  if (btnOrg) {
    btnOrg.addEventListener('click', () => hud.openOverlay('organizer'));
  }
  if (btnFtp) {
    btnFtp.addEventListener('click', () => hud.openOverlay('ftp'));
  }
  if (btnUpd) {
    btnUpd.addEventListener('click', () => {
      updModal.classList.add('open');
      renderUpdaterModal();
      if (updState !== 'available' && updState !== 'downloading' && updState !== 'downloaded') {
        triggerUpdateCheck();
      }
    });
  }

  hud.onDlBadge((d) => {
    if (!btnRoms || !d) return;
    dlActive = Boolean(d.running);
    btnRoms.classList.toggle('dl-active', dlActive);
    if (dlActive) {
      btnRoms.textContent = `Downloading ${d.done || 0}/${d.total || 0}`;
    } else {
      btnRoms.textContent = 'Get ROMs';
    }
  });

  if (hud.onJobStatus) {
    hud.onJobStatus((ev) => {
      if (!ev) return;
      if (ev.type === 'download') activeJobs.download = ev.data;
      else if (ev.type === 'rgg_analysis_progress') activeJobs.analyze = ev.data;
      else if (ev.type === 'rgg_analysis_done') activeJobs.analyze = { analyzing: false };
      else if (ev.type === 'rgg_gg_progress') activeJobs.group = ev.data;
      else if (ev.type === 'ftp_progress') activeJobs.ftp = ev.data;
      renderJobDock();
    });
  }

  hud.onUpdaterStatus((st) => applyUpdaterStatus(st));

  // ── Boxshelf Navigation & Controls Settings ─────────────────────────────────
  const NAV_STORAGE_KEY = 'neon_boxshelf_nav_prefs';
  function loadNavPrefs() {
    try {
      const raw = JSON.parse(localStorage.getItem(NAV_STORAGE_KEY) || '{}');
      return {
        upDownMode: raw.upDownMode === 'systems' || raw.upDownMode === 'menus' ? raw.upDownMode : 'disabled',
        invertLR: Boolean(raw.invertLR),
        qeSwitchSystems: raw.qeSwitchSystems !== false,
      };
    } catch {
      return { upDownMode: 'disabled', invertLR: false, qeSwitchSystems: true };
    }
  }
  window.neonNavPrefs = loadNavPrefs();
  function saveNavPrefs() {
    try { localStorage.setItem(NAV_STORAGE_KEY, JSON.stringify(window.neonNavPrefs)); } catch {}
  }

  const navModal = document.createElement('div');
  navModal.id = 'neon-nav-modal';
  navModal.style.cssText = 'position:fixed;inset:0;z-index:99990;display:none;align-items:center;justify-content:center;background:rgba(4,6,12,0.72);backdrop-filter:blur(10px);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;';
  navModal.innerHTML = `
    <div class="neon-upd-card" style="width:min(460px,92vw);">
      <div class="neon-upd-title">Boxshelf Navigation &amp; Controls</div>
      <div class="neon-upd-sub">Customize how keyboard &amp; controller navigate the 3D shelf and menus</div>
      <div style="display:flex;flex-direction:column;gap:12px;margin-bottom:16px;">
        <label style="display:flex;flex-direction:column;gap:5px;font-size:12px;color:#e2e8f0;">
          <span>Up / Down Arrow &amp; D-Pad Behavior on Shelf</span>
          <select id="neon-nav-updown" style="padding:8px 10px;border-radius:8px;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.14);color:#f8fafc;font-size:12.5px;">
            <option value="disabled">Disabled (Don't scroll system tabs — use Q/E or L2/R2)</option>
            <option value="menus">Open Menus (Up = Quick Menu, Down = Game Details)</option>
            <option value="systems">Switch System Tabs (Classic)</option>
          </select>
        </label>
        <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;color:#e2e8f0;cursor:pointer;">
          <input type="checkbox" id="neon-nav-qe" />
          <span>Use Q / E keys to switch System Tabs (instead of page jump)</span>
        </label>
        <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;color:#e2e8f0;cursor:pointer;">
          <input type="checkbox" id="neon-nav-invertlr" />
          <span>Invert Left / Right shelf scrolling</span>
        </label>
      </div>
      <div class="neon-upd-actions">
        <button class="neon-upd-btn primary" id="neon-nav-close-btn" type="button">Done</button>
      </div>
    </div>
  `;
  document.body.appendChild(navModal);

  const btnNav = document.getElementById('neonNavBtn');
  const navUpDownSel = document.getElementById('neon-nav-updown');
  const navQeChk = document.getElementById('neon-nav-qe');
  const navInvChk = document.getElementById('neon-nav-invertlr');
  const navCloseBtn = document.getElementById('neon-nav-close-btn');

  function syncNavModalInputs() {
    if (navUpDownSel) navUpDownSel.value = window.neonNavPrefs.upDownMode;
    if (navQeChk) navQeChk.checked = window.neonNavPrefs.qeSwitchSystems;
    if (navInvChk) navInvChk.checked = window.neonNavPrefs.invertLR;
  }
  if (navUpDownSel) navUpDownSel.addEventListener('change', () => { window.neonNavPrefs.upDownMode = navUpDownSel.value; saveNavPrefs(); });
  if (navQeChk) navQeChk.addEventListener('change', () => { window.neonNavPrefs.qeSwitchSystems = navQeChk.checked; saveNavPrefs(); });
  if (navInvChk) navInvChk.addEventListener('change', () => { window.neonNavPrefs.invertLR = navInvChk.checked; saveNavPrefs(); });
  if (navCloseBtn) navCloseBtn.addEventListener('click', () => { navModal.style.display = 'none'; });
  navModal.addEventListener('click', (e) => { if (e.target === navModal) navModal.style.display = 'none'; });
  if (btnNav) {
    btnNav.addEventListener('click', () => {
      syncNavModalInputs();
      navModal.style.display = 'flex';
    });
  }

  const btnFs = document.getElementById('neonFsBtn');
  if (btnFs && hud.toggleFullscreen) {
    btnFs.addEventListener('click', async () => {
      const res = await hud.toggleFullscreen();
      if (res && typeof res.fullscreen === 'boolean') {
        btnFs.textContent = res.fullscreen ? '🗗' : '⛶';
        btnFs.title = res.fullscreen ? 'Exit Immersive Fullscreen (F11)' : 'Toggle Immersive Fullscreen (F11)';
      }
    });
  }
  if (btnFs && hud.onFullscreenChange) {
    hud.onFullscreenChange((isFs) => {
      btnFs.textContent = isFs ? '🗗' : '⛶';
      btnFs.title = isFs ? 'Exit Immersive Fullscreen (F11)' : 'Toggle Immersive Fullscreen (F11)';
    });
  }
})();
