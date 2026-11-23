/* ==========================================================================
   ARGON RETRO MANAGER v3.0 — FRONTEND CONTROLLER
   Matches LeakBot Frameless / CreatorOS Monochrome OLED Operating Logic
   ========================================================================== */
const state = {
    config: {},
    systems: {},
    catalog: [],
    installed: {},
    emulators: {},
    downloads: [],
    logs: [],
    activeProcs: {},
    telemetry: { cpu: 0, ram: 0, total_roms: 0, retrobat_ok: false, error_count: 0 },
    selectedGameId: null,
    selectedConsole: "All Consoles",
    currentView: "library",
    scrapeHistory: [],
    scrapeResults: [],
    pendingConfigInject: null,
    cmdActiveIdx: 0,
    lastSourcesHash: ""
};

const VIEW_LABELS = {
    library: "Game Browser",
    installed: "Installed Audit",
    scraper: "Minerva Scraper",
    downloads: "Download Queue",
    sources: "Repositories & DB",
    paths: "Paths & Emulators",
    settings: "Theme Engine",
    logs: "Live Logs"
};

async function apiGet(path) {
    const res = await fetch(path, { cache: "no-store" });
    return await res.json();
}

async function apiPost(endpoint, payload = {}) {
    try {
        const res = await fetch(`/api/${endpoint}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        return await res.json();
    } catch (e) {
        showToast(`Request error: ${e.message}`);
        return { ok: false, error: e.message };
    }
}

function escHtml(s) {
    return String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

function showToast(msg, duration = 3200) {
    const stack = document.getElementById("toast-stack");
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
        el.style.opacity = "0";
        el.style.transition = "opacity 0.2s ease";
        setTimeout(() => el.remove(), 220);
    }, duration);
}

/* ==========================================================================
   FRAMELESS WINDOW CONTROLS, DRAG REGION & KEYBOARD SHORTCUTS
   ========================================================================== */
function setupFramelessWindowControls() {
    const topbar = document.querySelector(".topbar");
    const brand = document.querySelector(".brand-row");
    [topbar, brand].forEach(el => {
        if (!el) return;
        el.classList.add("pywebview-drag-region");
        el.style.cursor = "grab";
        el.addEventListener("dblclick", (e) => {
            if (e.target.closest("button, select, input, a, .cmd-search-trigger, .window-controls")) return;
            windowAction("toggle_max");
        });
    });

    document.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
            e.preventDefault();
            openCommandPalette();
        } else if (e.key === "F11") {
            e.preventDefault();
            windowAction("toggle_max");
        } else if (e.key === "Escape") {
            closeCommandPalette();
            closeGameModal();
            closeConfigPreview();
        }
    });
}

async function windowAction(action) {
    const res = await apiPost("window_control", { action });
    if (action === "toggle_max" && res && res.fallback_fullscreen) {
        if (!document.fullscreenElement) {
            document.documentElement.requestFullscreen().catch(() => {});
        } else {
            document.exitFullscreen().catch(() => {});
        }
    }
}

async function toggleWindowPinTop() {
    const res = await apiPost("window_control", { action: "toggle_on_top" });
    const btn = document.getElementById("btn-pin-top");
    if (btn && res && typeof res.on_top === "boolean") {
        btn.classList.toggle("pin-active", res.on_top);
        showToast(res.on_top ? "Pinned Always on Top" : "Unpinned from Top");
    }
}

function openExternalUrl(url) {
    apiPost("open_external", { url });
}

/* ==========================================================================
   VIEW NAVIGATION & THEME ENGINE
   ========================================================================== */
function switchView(view) {
    state.currentView = view;
    document.querySelectorAll(".view-pane").forEach(p => p.classList.remove("active"));
    const target = document.getElementById(`view-${view}`);
    if (target) target.classList.add("active");

    document.querySelectorAll(".nav-item[data-view]").forEach(btn => {
        btn.classList.toggle("active", btn.dataset.view === view);
    });
    document.getElementById("breadcrumb-text").textContent = VIEW_LABELS[view] || view;

    if (view === "sources") loadSourcesEditor();
    if (view === "logs") renderLogsView();
    if (view === "downloads") renderDownloadsView();
    if (view === "installed") renderInstalledAudit();
    if (view === "paths") renderPathsView();
}

function applyThemeToDOM() {
    const cfg = state.config || {};
    const preset = cfg.theme_preset || "leakbot";
    const density = cfg.theme_density || "balanced";
    const radius = String(cfg.theme_radius || "6");
    const zoom = Number(cfg.grid_zoom || 235);

    document.body.setAttribute("data-theme", preset);
    document.body.setAttribute("data-density", density);
    document.body.setAttribute("data-radius", radius);
    document.documentElement.style.setProperty("--grid-card-min", `${zoom}px`);

    const zoomSlider = document.getElementById("zoom-slider");
    if (zoomSlider) zoomSlider.value = String(zoom);
    const denSel = document.getElementById("set-density");
    if (denSel) denSel.value = density;
    const radSel = document.getElementById("set-radius");
    if (radSel) radSel.value = radius;
    const minTray = document.getElementById("cfg-minimize-tray");
    if (minTray) minTray.checked = Boolean(cfg.minimize_to_tray);

    document.querySelectorAll(".theme-card[data-preset]").forEach(c => {
        c.classList.toggle("active", c.dataset.preset === preset);
    });
}

async function setThemePreset(preset) {
    state.config.theme_preset = preset;
    applyThemeToDOM();
    await apiPost("save_appearance", { theme_preset: preset });
}
async function setThemeDensity(density) {
    state.config.theme_density = density;
    applyThemeToDOM();
    await apiPost("save_appearance", { theme_density: density });
}
async function setThemeRadius(radius) {
    state.config.theme_radius = radius;
    applyThemeToDOM();
    await apiPost("save_appearance", { theme_radius: radius });
}
let _zoomTimer = null;
function setGridZoom(val) {
    state.config.grid_zoom = Number(val);
    document.documentElement.style.setProperty("--grid-card-min", `${val}px`);
    clearTimeout(_zoomTimer);
    _zoomTimer = setTimeout(() => apiPost("save_appearance", { grid_zoom: Number(val) }), 250);
}
async function saveWindowBehavior() {
    const minTray = document.getElementById("cfg-minimize-tray").checked;
    state.config.minimize_to_tray = minTray;
    await apiPost("save_appearance", { minimize_to_tray: minTray });
    showToast(minTray ? "Close button will minimize to System Tray" : "Close button will exit app");
}

/* ==========================================================================
   STATE SYNC & POLLING
   ========================================================================== */
async function refreshState(forceFormSync = false) {
    try {
        const data = await apiGet("/api/state");
        state.config = data.config || {};
        state.systems = data.systems || {};
        state.catalog = data.catalog || [];
        state.installed = data.installed || {};
        state.emulators = data.emulators || {};
        state.downloads = data.downloads || [];
        state.logs = data.logs || [];
        state.activeProcs = data.active_processes || {};
        state.telemetry = data.telemetry || {};

        applyThemeToDOM();
        populateConsoleSelectors();
        updateSidebarAndTelemetry();

        if (forceFormSync || state.currentView === "paths") renderPathsFormValues(forceFormSync);
        if (state.currentView === "library") renderGameGrid();
        if (state.currentView === "installed") renderInstalledAudit();
        if (state.currentView === "downloads") renderDownloadsView();
        if (state.currentView === "logs") renderLogsView();
    } catch (e) {
        console.error("State refresh failed:", e);
    }
}

let _consolePopulated = false;
function populateConsoleSelectors() {
    if (_consolePopulated || !Object.keys(state.systems).length) return;
    _consolePopulated = true;

    const names = Object.keys(state.systems);
    const topSel = document.getElementById("topbar-console-filter");
    const scrSel = document.getElementById("scrape-console-select");
    const mgSel = document.getElementById("mg-console");

    topSel.innerHTML = `<option value="All Consoles">All Consoles</option>` +
        names.map(n => `<option value="${escHtml(n)}">${escHtml(n)}</option>`).join("");
    scrSel.innerHTML = names.map(n => `<option value="${escHtml(n)}">${escHtml(n)}</option>`).join("");
    mgSel.innerHTML = names.map(n => `<option value="${escHtml(n)}">${escHtml(n)}</option>`).join("");

    if (names.includes("Xbox 360")) scrSel.value = "Xbox 360";
    onScrapeConsoleChanged(scrSel.value);

    const presets = document.getElementById("scrape-repo-presets");
    const repos = (state.config._repo_presets || []);
    if (repos.length) {
        presets.innerHTML = `<option value="">Saved Repo Presets...</option>` +
            repos.map(u => `<option value="${escHtml(u)}">${escHtml(u.replace("https://", ""))}</option>`).join("");
    }
}

function updateSidebarAndTelemetry() {
    const t = state.telemetry || {};
    document.getElementById("badge-catalog-count").textContent = state.catalog.length;
    document.getElementById("badge-installed-count").textContent = t.total_roms || 0;
    const activeDls = state.downloads.filter(d => d.status === "downloading" || d.status === "queued" || d.status === "probing");
    document.getElementById("badge-dl-count").textContent = activeDls.length;
    document.getElementById("badge-emu-count").textContent = Object.values(state.emulators).filter(e => e.installed).length;
    document.getElementById("badge-error-count").textContent = t.error_count || 0;

    const dot = document.getElementById("rb-status-dot");
    const rbText = document.getElementById("rb-status-text");
    const procCount = Object.keys(state.activeProcs).length;
    dot.className = "status-dot " + (procCount > 0 ? "busy" : (t.retrobat_ok ? "online" : ""));
    rbText.textContent = t.retrobat_ok ? "RetroBat Ready" : "RetroBat Missing";
    document.getElementById("active-proc-text").textContent = procCount > 0 ? `${procCount} Active` : "Idle";

    document.getElementById("sys-cpu-text").textContent = `CPU: ${t.cpu ?? 0}%`;
    document.getElementById("sys-ram-text").textContent = `RAM: ${t.ram ?? 0}%`;
    document.getElementById("sys-roms-text").textContent = `ROMs: ${t.total_roms ?? 0}`;

    const dlWrap = document.getElementById("sidebar-dl-wrap");
    if (activeDls.length > 0) {
        const cur = activeDls[0];
        dlWrap.style.display = "block";
        document.getElementById("sidebar-dl-name").textContent = cur.filename || cur.title;
        document.getElementById("sidebar-dl-speed").textContent = `${(cur.speed_mbps || 0).toFixed(1)} MB/s`;
        document.getElementById("sidebar-dl-bar").style.width = `${Math.round((cur.progress || 0) * 100)}%`;
    } else {
        dlWrap.style.display = "none";
    }
}

/* ==========================================================================
   TAB 1: GAME BROWSER & INSPECTOR
   ========================================================================== */
function onConsoleFilterChange(val) {
    state.selectedConsole = val;
    renderGameGrid();
}

function getGameInstallStatus(game) {
    const sys = state.installed[game.system_folder] || { roms: [], updates: [], dlcs: [] };
    const romNames = sys.roms.map(r => r.name.toLowerCase());
    const targetName = (game.filename || "").toLowerCase();
    const isInstalled = targetName && romNames.some(r => r === targetName || r.startsWith(targetName.replace(/\.[^.]+$/, "")));
    const upd = game.update;
    const hasUpdate = !upd || sys.updates.map(u => u.toLowerCase()).includes((upd.filename || "").toLowerCase());
    const missingDlcs = (game.dlc || []).filter(d => !sys.dlcs.map(x => x.toLowerCase()).includes((d.filename || "").toLowerCase()));
    return { isInstalled, hasUpdate, missingDlcs };
}

function coverSrcFor(game) {
    const params = new URLSearchParams({
        title: game.title || "",
        console: game.console || "",
        url: game.cover_url || ""
    });
    return `/api/cover?${params.toString()}`;
}

function renderGameGrid() {
    const grid = document.getElementById("games-grid");
    const q = (document.getElementById("library-search-input").value || "").trim().toLowerCase();
    const statusFilter = document.getElementById("library-status-filter").value;

    const filtered = state.catalog.filter(g => {
        if (state.selectedConsole !== "All Consoles" && g.console !== state.selectedConsole) return false;
        if (q) {
            const hay = `${g.title} ${g.console} ${g.id} ${g.filename}`.toLowerCase();
            if (!hay.includes(q)) return false;
        }
        const st = getGameInstallStatus(g);
        if (statusFilter === "installed" && !st.isInstalled) return false;
        if (statusFilter === "missing" && st.isInstalled) return false;
        return true;
    });

    document.getElementById("library-summary-line").textContent =
        `${filtered.length} of ${state.catalog.length} catalog titles • ${state.telemetry.total_roms || 0} ROMs indexed in RetroBat`;

    if (!filtered.length) {
        grid.innerHTML = `<div class="glass-card" style="grid-column:1/-1;text-align:center;color:var(--text-muted);padding:36px;">
            No games match this filter. Try scraping <b>Minerva Archive</b> or clicking <b>➕ Add Game</b>.
        </div>`;
    } else {
        grid.innerHTML = filtered.map(g => {
            const st = getGameInstallStatus(g);
            const compatEntries = Object.entries(g.compatibility || {});
            const primaryCompat = compatEntries.length ? `${compatEntries[0][0]}: ${compatEntries[0][1].status || "Unknown"}` : "Unchecked";
            const isSelected = state.selectedGameId === g.id;
            return `
                <div class="game-card ${isSelected ? "selected" : ""}" onclick="selectGame('${escHtml(g.id)}')">
                    <div class="game-cover-box">
                        <img src="${coverSrcFor(g)}" alt="${escHtml(g.title)}" loading="lazy" />
                        <span class="cover-badge-tl">${escHtml((g.system_folder || "").toUpperCase())}</span>
                        <span class="cover-badge-tr">${st.isInstalled ? "INSTALLED" : "REMOTE"}</span>
                    </div>
                    <div class="game-card-body">
                        <div class="game-card-title" title="${escHtml(g.title)}">${escHtml(g.title)}</div>
                        <div class="game-card-sub">
                            <span>${escHtml(g.console)}</span>
                            <span class="mono">${escHtml(g.id || "N/A")}</span>
                        </div>
                        <div class="game-card-pills">
                            <span class="pill ${st.isInstalled ? "solid" : ""}">${st.isInstalled ? "✓ ROM" : "⬇ ROM"}</span>
                            <span class="pill">${escHtml(primaryCompat)}</span>
                            ${!st.hasUpdate ? `<span class="pill hi">Update Ready</span>` : ""}
                            ${st.missingDlcs.length ? `<span class="pill hi">${st.missingDlcs.length} DLC</span>` : ""}
                        </div>
                    </div>
                </div>
            `;
        }).join("");
    }

    if (state.selectedGameId) {
        const g = state.catalog.find(x => x.id === state.selectedGameId);
        if (g) renderInspector(g);
    } else if (filtered.length > 0 && !state.selectedGameId) {
        selectGame(filtered[0].id, false);
    }
}

function selectGame(gameId, rerenderGrid = true) {
    state.selectedGameId = gameId;
    const g = state.catalog.find(x => x.id === gameId);
    if (rerenderGrid) {
        document.querySelectorAll(".game-card").forEach(c => c.classList.remove("selected"));
        renderGameGrid();
        return;
    }
    if (g) renderInspector(g);
}

function renderInspector(game) {
    const pane = document.getElementById("inspector-pane");
    const st = getGameInstallStatus(game);
    const compat = game.compatibility || {};
    const emuNames = Object.keys(compat);
    const activeEmu = window._inspectorEmu && compat[window._inspectorEmu] ? window._inspectorEmu : (emuNames[0] || "");
    const activeProfile = activeEmu ? compat[activeEmu] : null;

    pane.innerHTML = `
        <div class="inspector-hero">
            <img class="inspector-cover" src="${coverSrcFor(game)}" alt="${escHtml(game.title)}" />
            <div style="min-width:0;flex:1;">
                <div style="font-size:17px;font-weight:800;line-height:1.25;margin-bottom:4px;">${escHtml(game.title)}</div>
                <div class="mono" style="font-size:11px;color:var(--text-secondary);margin-bottom:8px;">
                    ${escHtml(game.console)} (/${escHtml(game.system_folder)}) • ${escHtml(game.id)}
                </div>
                <div style="display:flex;flex-wrap:wrap;gap:4px;">
                    <span class="pill ${st.isInstalled ? "solid" : ""}">${st.isInstalled ? "✓ Installed" : "Not Downloaded"}</span>
                    <span class="pill">v${escHtml(game.latest_version || "1.0")}</span>
                </div>
                <div style="display:flex;gap:6px;margin-top:10px;">
                    <button class="icon-btn sm" onclick="openGameModal('${escHtml(game.id)}')">✏️ Edit</button>
                    <button class="icon-btn sm danger" onclick="deleteCatalogGame('${escHtml(game.id)}')">🗑️ Remove</button>
                </div>
            </div>
        </div>

        <div class="inspector-section">
            <div class="section-eyebrow">
                <span>ROM, Updates &amp; Launch</span>
                <span class="mono" style="font-size:10px;">${escHtml(game.filename)}</span>
            </div>
            <button class="icon-btn primary" style="width:100%;" onclick="downloadGameAsset('${escHtml(game.id)}', 'game')">
                ⬇ Download Game (Fastest Mirror)
            </button>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;">
                <button class="icon-btn" onclick="downloadGameAsset('${escHtml(game.id)}', 'update')">🔄 Update Patch</button>
                <button class="icon-btn" onclick="downloadGameAsset('${escHtml(game.id)}', 'dlc')">📦 Missing DLC</button>
            </div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;">
                <button class="icon-btn" onclick="launchGame('${escHtml(game.id)}')">🚀 Launch Game</button>
                <button class="icon-btn" onclick="openGameFolder('${escHtml(game.id)}')">📂 Open Folder</button>
            </div>
        </div>

        <div class="inspector-section">
            <div class="section-eyebrow">
                <span>Compatibility &amp; Auto-Config</span>
                <button class="icon-btn sm" onclick="scrapeGameCompatibility('${escHtml(game.id)}')">🌐 Scrape Live</button>
            </div>
            ${emuNames.length ? `
                <select class="glass-select" style="max-width:none;width:100%;" onchange="window._inspectorEmu=this.value; renderInspector(state.catalog.find(x=>x.id==='${escHtml(game.id)}'))">
                    ${emuNames.map(e => `<option value="${escHtml(e)}" ${e === activeEmu ? "selected" : ""}>${escHtml(e)} — ${escHtml(compat[e].status || "Unknown")}</option>`).join("")}
                </select>
                <div style="font-size:11.5px;color:var(--text-secondary);line-height:1.45;">
                    <div><b>Status:</b> ${escHtml(activeProfile.status || "Unknown")}</div>
                    <div><b>Source:</b> <span class="mono">${escHtml(activeProfile.source || "Local")}</span></div>
                    <div><b>Target Config:</b> <span class="mono">${escHtml(activeProfile.config_rel_path || "N/A")}</span></div>
                    <div style="margin-top:4px;">${escHtml(activeProfile.notes || "")}</div>
                </div>
                <pre class="mono" style="background:var(--bg-base);border:1px solid var(--border-subtle);border-radius:var(--radius-sm);padding:8px;font-size:10.5px;max-height:140px;overflow:auto;color:var(--text-secondary);">${escHtml(JSON.stringify(activeProfile.recommended_settings || {}, null, 2))}</pre>
                <button class="icon-btn primary" style="width:100%;" onclick="previewApplyEmuConfig('${escHtml(game.id)}', '${escHtml(activeEmu)}')">
                    ⚡ Preview &amp; Apply Settings to Emulator
                </button>
            ` : `
                <div style="font-size:12px;color:var(--text-muted);padding:8px 0;">
                    No compatibility profile yet. Click <b>🌐 Scrape Live</b> to query Xenia Canary DB, RPCS3 Official API, and EmuReady.
                </div>
            `}
        </div>
    `;
}

async function downloadGameAsset(gameId, assetType) {
    const res = await apiPost("download_game", { game_id: gameId, asset_type: assetType });
    if (res.redirect_scraper) {
        switchView("scraper");
        document.getElementById("scrape-url-input").value = res.url || "";
        document.getElementById("scrape-query-input").value = res.query || "";
        if (res.console) document.getElementById("scrape-console-select").value = res.console;
        runMinervaScraper();
        showToast("Mirror is a directory index — opened Minerva Scraper");
    } else if (res.opened_browser) {
        showToast("Opened Minerva ROM download page in browser");
    } else if (res.ok) {
        showToast(`Queued download: ${res.message || assetType}`);
        refreshState();
    } else {
        showToast(res.error || "No downloadable mirrors configured");
    }
}

async function launchGame(gameId) {
    const res = await apiPost("launch_game", { game_id: gameId });
    if (res.ok) showToast(res.message || "Launched!");
    else showToast(res.error || "Could not launch game");
}

async function launchRetroBat() {
    const res = await apiPost("launch_retrobat", {});
    if (res.ok) showToast("Launching RetroBat...");
    else showToast(res.error || "RetroBat executable not found");
}

async function openGameFolder(gameId) {
    await apiPost("open_game_folder", { game_id: gameId });
}

async function scrapeGameCompatibility(gameId) {
    showToast("Scraping live compatibility databases...");
    const res = await apiPost("scrape_compatibility", { game_id: gameId });
    if (res.ok) {
        showToast(`Updated ${res.count || 0} compatibility profile(s)`);
        await refreshState();
    } else {
        showToast(res.error || "No live compatibility match found");
    }
}

async function previewApplyEmuConfig(gameId, emuName) {
    const res = await apiPost("preview_emu_config", { game_id: gameId, emulator: emuName });
    if (!res.ok) {
        showToast(res.error || "Preview failed");
        return;
    }
    state.pendingConfigInject = { game_id: gameId, emulator: emuName };
    document.getElementById("cp-target-path").textContent = `${res.target_path} (${res.format.toUpperCase()} • ${res.exists ? "Will merge into existing file" : "Will create new file"})`;
    document.getElementById("cp-preview-text").textContent = res.preview || "";
    document.getElementById("modal-config-preview").classList.add("open");
}

function closeConfigPreview() {
    document.getElementById("modal-config-preview").classList.remove("open");
    state.pendingConfigInject = null;
}

async function confirmApplyEmuConfig() {
    if (!state.pendingConfigInject) return;
    const res = await apiPost("apply_emu_config", state.pendingConfigInject);
    closeConfigPreview();
    if (res.ok) showToast(`Settings injected into ${res.target_path}`);
    else showToast(res.error || "Config injection failed");
}

/* ==========================================================================
   ADD / EDIT / DELETE CATALOG GAME
   ========================================================================== */
function openGameModal(gameId) {
    const g = gameId ? state.catalog.find(x => x.id === gameId) : null;
    document.getElementById("modal-game-title").textContent = g ? "Edit Catalog Game" : "Add Catalog Game";
    document.getElementById("mg-orig-id").value = g ? g.id : "";
    document.getElementById("mg-title").value = g ? g.title : "";
    document.getElementById("mg-id").value = g ? g.id : `ARG-${Date.now().toString().slice(-5)}`;
    document.getElementById("mg-console").value = g ? g.console : Object.keys(state.systems)[0] || "Xbox 360";
    document.getElementById("mg-filename").value = g ? g.filename : "";
    document.getElementById("mg-version").value = g ? (g.latest_version || "1.0") : "1.0";
    document.getElementById("mg-cover").value = g ? (g.cover_url || "") : "";
    document.getElementById("mg-mirrors").value = g ? (g.mirrors || []).join("\n") : "";
    document.getElementById("modal-game").classList.add("open");
}

function closeGameModal() {
    document.getElementById("modal-game").classList.remove("open");
}

async function saveGameModal() {
    const payload = {
        orig_id: document.getElementById("mg-orig-id").value.trim(),
        title: document.getElementById("mg-title").value.trim(),
        id: document.getElementById("mg-id").value.trim(),
        console: document.getElementById("mg-console").value,
        filename: document.getElementById("mg-filename").value.trim(),
        latest_version: document.getElementById("mg-version").value.trim() || "1.0",
        cover_url: document.getElementById("mg-cover").value.trim(),
        mirrors: document.getElementById("mg-mirrors").value.split("\n").map(s => s.trim()).filter(Boolean)
    };
    if (!payload.title || !payload.filename) {
        showToast("Title and ROM filename are required");
        return;
    }
    const res = await apiPost("save_game", payload);
    if (res.ok) {
        closeGameModal();
        state.selectedGameId = res.id;
        showToast(`Saved "${payload.title}"`);
        await refreshState();
    } else {
        showToast(res.error || "Save failed");
    }
}

async function deleteCatalogGame(gameId) {
    if (!confirm("Remove this entry from argon_sources.json catalog? (Local ROM files on disk are NOT deleted.)")) return;
    const res = await apiPost("delete_game", { game_id: gameId });
    if (res.ok) {
        if (state.selectedGameId === gameId) state.selectedGameId = null;
        showToast("Removed from catalog");
        await refreshState();
    }
}

/* ==========================================================================
   TAB 2: INSTALLED AUDIT
   ========================================================================== */
function renderInstalledAudit() {
    const box = document.getElementById("installed-audit-container");
    const systemsWithRoms = Object.entries(state.installed).filter(([, v]) => v.roms && v.roms.length > 0);
    if (!systemsWithRoms.length) {
        box.innerHTML = `<div class="glass-card" style="text-align:center;color:var(--text-muted);padding:36px;">
            No local ROM files found in configured RetroBat folders.<br/>Check <b>Paths &amp; Emulators</b> or click <b>🔄 Rescan</b>.
        </div>`;
        return;
    }

    box.innerHTML = systemsWithRoms.map(([sfolder, info]) => `
        <div class="glass-card" style="margin-bottom:14px;">
            <div class="section-eyebrow" style="margin-bottom:10px;">
                <span>🕹️ ${escHtml(info.console)} (/${escHtml(sfolder)}) — ${info.roms.length} ROMs</span>
                <span class="mono" style="font-size:10px;">${escHtml(info.rom_dir)}</span>
            </div>
            <table class="data-table">
                <thead>
                    <tr>
                        <th>ROM File</th>
                        <th>Size</th>
                        <th>Catalog / Patch Status</th>
                        <th style="text-align:right;">Actions</th>
                    </tr>
                </thead>
                <tbody>
                    ${info.roms.map(r => {
                        const match = state.catalog.find(c => (c.filename || "").toLowerCase() === r.name.toLowerCase());
                        let badge = match ? "Cataloged" : "Unlinked Local ROM";
                        if (match) {
                            const st = getGameInstallStatus(match);
                            if (!st.hasUpdate) badge = `Update v${match.update.version} Ready`;
                            else if (st.missingDlcs.length) badge = `${st.missingDlcs.length} Missing DLC`;
                            else badge = "✓ Up to Date";
                        }
                        return `
                            <tr>
                                <td style="font-weight:600;">${escHtml(r.name)}</td>
                                <td class="mono" style="color:var(--text-secondary);">${escHtml(r.size_label)}</td>
                                <td><span class="pill ${badge.startsWith("✓") ? "solid" : ""}">${escHtml(badge)}</span></td>
                                <td style="text-align:right;">
                                    <button class="icon-btn sm" onclick="verifyCrc32('${escHtml(r.path.replace(/\\/g, "\\\\"))}')">🛡️ CRC32</button>
                                </td>
                            </tr>
                        `;
                    }).join("")}
                </tbody>
            </table>
        </div>
    `).join("");
}

async function rescanLibrary() {
    const res = await apiPost("rescan_library", {});
    showToast(`Scanned RetroBat: ${res.total_roms || 0} ROM(s) indexed`);
    await refreshState();
}

async function autoImportInstalled() {
    showToast("Importing local ROMs & scraping live compatibility...");
    const res = await apiPost("auto_import_installed", {});
    if (res.ok) showToast(`Imported ${res.added || 0} new local ROM(s)`);
    await refreshState();
}

async function verifyCrc32(filepath) {
    showToast("Computing CRC32 checksum...");
    const res = await apiPost("crc32", { path: filepath });
    if (res.ok) {
        showToast(`CRC32: ${res.crc32} (${res.size_mb} MB)`, 5500);
    } else {
        showToast(res.error || "Checksum failed");
    }
}

/* ==========================================================================
   TAB 3: MINERVA SCRAPER
   ========================================================================== */
function onScrapeConsoleChanged(cName) {
    const sys = state.systems[cName];
    if (sys && sys.minerva_paths && sys.minerva_paths.length) {
        document.getElementById("scrape-url-input").value = sys.minerva_paths[0];
    }
}

async function runMinervaScraper(pushHistory = true) {
    const url = document.getElementById("scrape-url-input").value.trim();
    const query = document.getElementById("scrape-query-input").value.trim();
    const consoleName = document.getElementById("scrape-console-select").value;
    const includeAll = document.getElementById("scrape-include-all").checked;

    if (pushHistory && url) {
        if (!state.scrapeHistory.length || state.scrapeHistory[state.scrapeHistory.length - 1] !== url) {
            state.scrapeHistory.push(url);
        }
    }
    document.getElementById("btn-scraper-back").style.display = state.scrapeHistory.length > 1 ? "inline-flex" : "none";

    const box = document.getElementById("scrape-results-container");
    box.innerHTML = `<div style="text-align:center;padding:30px;color:var(--text-secondary);">
        🕷️ Crawling Minerva Archive &amp; Repositories (${escHtml(consoleName)})...
    </div>`;

    const res = await apiPost("scrape_minerva", {
        url,
        query,
        console: consoleName,
        include_all: includeAll
    });

    state.scrapeResults = res.items || [];
    if (!state.scrapeResults.length) {
        box.innerHTML = `<div style="text-align:center;padding:30px;color:var(--text-muted);">
            No matching items returned. Clear the filter to browse directory indexes or check <b>Live Logs</b> for HTTP details.
        </div>`;
        return;
    }

    box.innerHTML = `<div style="margin-bottom:10px;font-size:11.5px;color:var(--text-secondary);">
        Showing ${state.scrapeResults.length} result(s)
    </div>` + state.scrapeResults.slice(0, 200).map((it, idx) => `
        <div class="list-row">
            <div style="display:flex;align-items:center;gap:10px;min-width:0;flex:1;">
                <span class="pill ${it.category.includes("Game") ? "solid" : "hi"}" style="flex-shrink:0;">${escHtml(it.category)}</span>
                <div style="min-width:0;">
                    <div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escHtml(it.title)}</div>
                    <div class="mono" style="font-size:10px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escHtml(it.url)}</div>
                </div>
            </div>
            <div style="display:flex;gap:6px;flex-shrink:0;">
                ${it.category === "Directory / Index"
                    ? `<button class="icon-btn sm" onclick="scraperOpenDir(${idx})">📂 Open Directory</button>`
                    : `<button class="icon-btn sm" onclick="downloadScrapedItem(${idx})">⬇ Download</button>
                       <button class="icon-btn sm primary" onclick="addScrapedItem(${idx})">➕ Catalog</button>`
                }
            </div>
        </div>
    `).join("");
}

function scraperOpenDir(idx) {
    const it = state.scrapeResults[idx];
    if (!it) return;
    document.getElementById("scrape-url-input").value = it.url;
    document.getElementById("scrape-include-all").checked = false;
    runMinervaScraper(true);
}

function scraperGoBack() {
    if (state.scrapeHistory.length <= 1) return;
    state.scrapeHistory.pop();
    const prev = state.scrapeHistory[state.scrapeHistory.length - 1];
    document.getElementById("scrape-url-input").value = prev;
    runMinervaScraper(false);
}

async function downloadScrapedItem(idx) {
    const it = state.scrapeResults[idx];
    const consoleName = document.getElementById("scrape-console-select").value;
    if (!it) return;
    const res = await apiPost("download_scraped", { item: it, console: consoleName });
    if (res.opened_browser) showToast("Opened Minerva ROM page in browser");
    else if (res.ok) {
        showToast(`Queued download: ${it.filename}`);
        refreshState();
    } else showToast(res.error || "Download failed");
}

async function addScrapedItem(idx) {
    const it = state.scrapeResults[idx];
    const consoleName = document.getElementById("scrape-console-select").value;
    if (!it) return;
    const res = await apiPost("add_scraped_to_catalog", { item: it, console: consoleName });
    if (res.ok) {
        showToast(`Added "${res.title}" to Game Browser`);
        await refreshState();
    }
}

/* ==========================================================================
   TAB 4: DOWNLOAD QUEUE
   ========================================================================== */
function renderDownloadsView() {
    const box = document.getElementById("downloads-list-container");
    if (!state.downloads.length) {
        box.innerHTML = `<div class="glass-card" style="text-align:center;color:var(--text-muted);padding:36px;">
            Download queue is empty. Start a download from the <b>Game Browser</b> or <b>Minerva Scraper</b>.
        </div>`;
        return;
    }

    box.innerHTML = state.downloads.slice().reverse().map(d => {
        const pct = Math.round((d.progress || 0) * 100);
        const active = ["queued", "probing", "downloading", "extracting"].includes(d.status);
        return `
            <div class="glass-card" style="margin-bottom:10px;">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:8px;">
                    <div style="min-width:0;">
                        <div style="font-weight:700;">${escHtml(d.filename || d.title)}</div>
                        <div class="mono" style="font-size:11px;color:var(--text-secondary);">
                            ${escHtml(d.host || "Selecting mirror...")} • ${escHtml(d.status.toUpperCase())} ${d.speed_mbps ? `• ${d.speed_mbps.toFixed(2)} MB/s` : ""}
                        </div>
                    </div>
                    <div style="display:flex;gap:6px;align-items:center;">
                        <span class="pill solid">${pct}%</span>
                        ${active ? `<button class="icon-btn sm danger" onclick="cancelDownload('${escHtml(d.id)}')">Cancel</button>` : ""}
                    </div>
                </div>
                <div class="mini-progress-track" style="height:6px;">
                    <div class="mini-progress-fill" style="width:${pct}%;"></div>
                </div>
                ${d.error ? `<div style="font-size:11px;color:#d4d4d4;margin-top:6px;">${escHtml(d.error)}</div>` : ""}
            </div>
        `;
    }).join("");
}

async function cancelDownload(id) {
    await apiPost("cancel_download", { id });
    showToast("Cancelling download...");
    refreshState();
}

async function clearFinishedDownloads() {
    await apiPost("clear_downloads", {});
    refreshState();
}

/* ==========================================================================
   TAB 5: EDITABLE SOURCES
   ========================================================================== */
async function loadSourcesEditor() {
    const data = await apiGet("/api/sources");
    document.getElementById("txt-sources-json").value = JSON.stringify(data, null, 4);
}

function formatSourcesJson() {
    const ta = document.getElementById("txt-sources-json");
    try {
        ta.value = JSON.stringify(JSON.parse(ta.value), null, 4);
        showToast("Formatted JSON");
    } catch (e) {
        showToast(`JSON syntax error: ${e.message}`);
    }
}

async function saveSourcesEditor() {
    try {
        const parsed = JSON.parse(document.getElementById("txt-sources-json").value);
        const res = await apiPost("save_sources", parsed);
        if (res.ok) {
            showToast("Saved argon_sources.json!");
            await refreshState();
        } else showToast(res.error || "Failed to save sources");
    } catch (e) {
        showToast(`Invalid JSON: ${e.message}`);
    }
}

async function resetDefaultSources() {
    if (!confirm("Reset argon_sources.json to default Minerva Archive & compatibility sources?")) return;
    const res = await apiPost("reset_sources", {});
    if (res.ok) {
        await loadSourcesEditor();
        await refreshState();
        showToast("Reset to default sources");
    }
}

/* ==========================================================================
   TAB 6: PATHS, EMULATORS & PLAYNITE
   ========================================================================== */
let _pathsInitialized = false;
function renderPathsFormValues(force = false) {
    if (_pathsInitialized && !force) return;
    _pathsInitialized = true;
    document.getElementById("cfg-retrobat-root").value = state.config.retrobat_root || "";
    document.getElementById("cfg-playnite-root").value = state.config.playnite_root || "";
    document.getElementById("cfg-auto-extract").checked = Boolean(state.config.auto_extract_zip);
    document.getElementById("cfg-delete-zip").checked = Boolean(state.config.delete_zip_after_extract);
}

function renderPathsView() {
    renderPathsFormValues(false);

    const emuBox = document.getElementById("detected-emulators-list");
    const emus = Object.entries(state.emulators || {});
    emuBox.innerHTML = emus.map(([name, info]) => `
        <div class="list-row" style="padding:6px 10px;">
            <div>
                <div style="font-weight:600;font-size:12px;">${escHtml(name)}</div>
                <div class="mono" style="font-size:10px;color:var(--text-muted);">${escHtml(info.exe_path || info.dir || "Not found")}</div>
            </div>
            <span class="pill ${info.installed ? "solid" : ""}">${info.installed ? "Installed" : "Missing"}</span>
        </div>
    `).join("");

    const grid = document.getElementById("console-paths-grid");
    const customPaths = state.config.custom_console_paths || {};
    const selEmus = state.config.selected_emulators || {};
    const rbRoot = state.config.retrobat_root || "C:\\RetroBat";

    grid.innerHTML = Object.entries(state.systems).map(([cname, meta]) => {
        const sf = meta.folder;
        const candidates = meta.emulator_candidates || [meta.emulator];
        const chosenEmu = selEmus[sf] || meta.emulator;
        return `
            <div class="list-row" style="display:grid;grid-template-columns:230px 160px 1fr auto;gap:10px;align-items:center;">
                <div style="font-weight:600;">${escHtml(cname)} <span class="mono" style="color:var(--text-muted);font-size:11px;">(/${escHtml(sf)})</span></div>
                <select class="glass-select" data-emu-folder="${escHtml(sf)}" style="max-width:none;">
                    ${candidates.map(e => `<option value="${escHtml(e)}" ${e === chosenEmu ? "selected" : ""}>${escHtml(e)}</option>`).join("")}
                </select>
                <input type="text" class="glass-input mono" id="cpath-${escHtml(sf)}" data-path-folder="${escHtml(sf)}"
                    value="${escHtml(customPaths[sf] || "")}"
                    placeholder="${escHtml(rbRoot)}\\roms\\${escHtml(sf)}" />
                <button class="icon-btn sm" onclick="pickFolderInto('cpath-${escHtml(sf)}')">Browse</button>
            </div>
        `;
    }).join("");
}

async function pickFolderInto(inputId) {
    const res = await apiPost("pick_folder", { initial: document.getElementById(inputId).value });
    if (res.ok && res.path) {
        document.getElementById(inputId).value = res.path;
    }
}

async function savePathsConfig() {
    const customPaths = {};
    document.querySelectorAll("[data-path-folder]").forEach(el => {
        const val = el.value.trim();
        if (val) customPaths[el.dataset.pathFolder] = val;
    });
    const selectedEmus = {};
    document.querySelectorAll("[data-emu-folder]").forEach(el => {
        selectedEmus[el.dataset.emuFolder] = el.value;
    });

    const payload = {
        retrobat_root: document.getElementById("cfg-retrobat-root").value.trim(),
        playnite_root: document.getElementById("cfg-playnite-root").value.trim(),
        auto_extract_zip: document.getElementById("cfg-auto-extract").checked,
        delete_zip_after_extract: document.getElementById("cfg-delete-zip").checked,
        custom_console_paths: customPaths,
        selected_emulators: selectedEmus
    };
    const res = await apiPost("save_paths", payload);
    if (res.ok) {
        showToast("Saved RetroBat paths & emulator preferences");
        await refreshState(true);
    } else showToast(res.error || "Save failed");
}

async function installPlaynitePlugin() {
    const res = await apiPost("install_playnite_plugin", {
        retrobat_root: document.getElementById("cfg-retrobat-root").value.trim(),
        playnite_root: document.getElementById("cfg-playnite-root").value.trim()
    });
    if (res.ok) showToast(`Playnite bridge installed to ${res.path}`, 5000);
    else showToast(res.error || "Plugin install failed");
}

/* ==========================================================================
   TAB 8: LIVE LOGS
   ========================================================================== */
function renderLogsView() {
    const level = document.getElementById("log-level-filter").value;
    const procs = Object.values(state.activeProcs || {});
    document.getElementById("logs-proc-banner").textContent = procs.length
        ? `Active Processes (${procs.length}): ${procs.join(" • ")}`
        : "Active Processes: 0 (Idle)";

    const filtered = state.logs.filter(e => level === "ALL" || e.level === level);
    const out = document.getElementById("logs-output");
    out.textContent = filtered.map(e => `[${e.time}] [${e.level.padEnd(8)}] ${e.message}`).join("\n");
    out.scrollTop = out.scrollHeight;
}

async function clearLogs() {
    await apiPost("clear_logs", {});
    await refreshState();
}

function copyAllLogs() {
    navigator.clipboard.writeText(document.getElementById("logs-output").textContent || "");
    showToast("Logs copied to clipboard");
}

function openLogFile() {
    apiPost("open_log_file", {});
}

/* ==========================================================================
   COMMAND PALETTE (Ctrl+K)
   ========================================================================== */
function openCommandPalette() {
    document.getElementById("modal-cmd").classList.add("open");
    const inp = document.getElementById("cmd-input");
    inp.value = "";
    state.cmdActiveIdx = 0;
    renderCommandPalette();
    setTimeout(() => inp.focus(), 20);
}

function closeCommandPalette() {
    document.getElementById("modal-cmd").classList.remove("open");
}

function buildCommandItems(q) {
    const actions = [
        { label: "🔄 Rescan RetroBat Library", hint: "Action", run: () => rescanLibrary() },
        { label: "🚀 Launch RetroBat Frontend", hint: "Action", run: () => launchRetroBat() },
        { label: "🕷️ Open Minerva Archive Scraper", hint: "View", run: () => switchView("scraper") },
        { label: "📂 Open Installed RetroBat Audit", hint: "View", run: () => switchView("installed") },
        { label: "⬇ Open Download Queue", hint: "View", run: () => switchView("downloads") },
        { label: "⚙️ Open Paths & Emulators", hint: "View", run: () => switchView("paths") },
        { label: "🎨 Open Theme Engine", hint: "View", run: () => switchView("settings") },
        { label: "⚠️ Open Live Logs", hint: "View", run: () => switchView("logs") },
        { label: "➕ Add New Game to Catalog", hint: "Action", run: () => openGameModal(null) }
    ];
    const gameItems = state.catalog.map(g => ({
        label: `🎮 ${g.title}`,
        hint: `${g.console} • ${g.id}`,
        run: () => { switchView("library"); selectGame(g.id); }
    }));
    const all = [...gameItems, ...actions];
    if (!q) return all.slice(0, 14);
    const low = q.toLowerCase();
    return all.filter(i => `${i.label} ${i.hint}`.toLowerCase().includes(low)).slice(0, 14);
}

function renderCommandPalette() {
    const q = document.getElementById("cmd-input").value.trim();
    const items = buildCommandItems(q);
    window._cmdItems = items;
    if (state.cmdActiveIdx >= items.length) state.cmdActiveIdx = 0;
    const box = document.getElementById("cmd-results");
    box.innerHTML = items.length ? items.map((it, i) => `
        <div class="cmd-item ${i === state.cmdActiveIdx ? "active" : ""}" onclick="runCmdIdx(${i})">
            <span>${escHtml(it.label)}</span>
            <span class="pill">${escHtml(it.hint)}</span>
        </div>
    `).join("") : `<div style="color:var(--text-muted);padding:12px;text-align:center;">No matching commands or games</div>`;
}

function runCmdIdx(i) {
    const it = (window._cmdItems || [])[i];
    closeCommandPalette();
    if (it && it.run) it.run();
}

function handleCmdKey(e) {
    const items = window._cmdItems || [];
    if (e.key === "ArrowDown") {
        e.preventDefault();
        state.cmdActiveIdx = (state.cmdActiveIdx + 1) % Math.max(1, items.length);
        renderCommandPalette();
    } else if (e.key === "ArrowUp") {
        e.preventDefault();
        state.cmdActiveIdx = (state.cmdActiveIdx - 1 + Math.max(1, items.length)) % Math.max(1, items.length);
        renderCommandPalette();
    } else if (e.key === "Enter") {
        e.preventDefault();
        runCmdIdx(state.cmdActiveIdx);
    }
}

/* ==========================================================================
   BOOT
   ========================================================================== */
document.addEventListener("DOMContentLoaded", () => {
    setupFramelessWindowControls();
    refreshState(true);
    setInterval(() => refreshState(false), 1500);
});
