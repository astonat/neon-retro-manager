/* ==========================================================================
   NEON RETRO MANAGER — FRONTEND CONTROLLER (SSE + ROMGOGETTER CE + VAULT + BOXSHELF)
   ========================================================================== */
const state = {
    config: {},
    systems: [],
    library: { systems: {}, total_roms: 0 },
    emulators: {},
    rgg: {},
    logs: [],
    telemetry: {},
    currentView: "setup",
    selectedVaultRom: null,
    activePlan: null,
    pendingCfg: null,
    cmdIdx: 0,
    customExcludes: ["Demo", "Cheat", "Kiosk", "Beta", "Alpha", "Proto", "Prototype", "Sample", "Update"],
    extraRoots: [],
    extraRootsDirty: false
};

async function apiGet(path) {
    const r = await fetch(path, { cache: "no-store" });
    return await r.json();
}

async function apiPost(path, body = {}) {
    try {
        const r = await fetch(path, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body)
        });
        return await r.json();
    } catch (e) {
        showToast(`Error: ${e.message}`);
        return { ok: false, error: e.message };
    }
}

function esc(s) {
    return String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function fmtBytes(b) {
    if (!b || b <= 0) return "0 B";
    if (b >= 1024 ** 3) return `${(b / (1024 ** 3)).toFixed(2)} GB`;
    if (b >= 1024 ** 2) return `${(b / (1024 ** 2)).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(b / 1024))} KB`;
}

function showToast(msg, ms = 3200) {
    const st = document.getElementById("toast-stack");
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    st.appendChild(el);
    setTimeout(() => { el.style.opacity = "0"; setTimeout(() => el.remove(), 220); }, ms);
}

/* ==========================================================================
   NAVIGATION, THEME & BOXSHELF BRIDGE
   ========================================================================== */
function switchView(v) {
    state.currentView = v;
    document.querySelectorAll(".view-pane").forEach(p => p.classList.remove("active"));
    const target = document.getElementById(`view-${v}`);
    if (target) target.classList.add("active");
    document.querySelectorAll(".nav-item[data-view]").forEach(b => b.classList.toggle("active", b.dataset.view === v));

    if (v === "vault") renderVaultGrid();
    if (v === "organizer") renderOrganizerView(true);
    if (v === "ftp") renderFtpView(true);
    if (v === "emulators") renderEmulatorsView(true);
    if (v === "logs") renderLogs();
    if (v === "selection") renderSelectionView();
    if (v === "compat") renderCompatView();
    if (v === "downloads") renderDownloadsView();
}

function openBoxshelfView() {
    closeNeonOverlay();
}

function closeNeonOverlay() {
    if (window.neon && window.neon.closeOverlay) {
        window.neon.closeOverlay();
    } else if (window.neon && window.neon.switchMode) {
        window.neon.switchMode("boxshelf");
    } else {
        showToast("Boxshelf 3D view is available in the Electron desktop window.");
    }
}

async function syncBoxshelfNow() {
    if (window.neon && window.neon.syncBoxshelf) {
        const res = await window.neon.syncBoxshelf();
        showToast(res && res.ok ? "Synced ROM folders & emulators to 3D Boxshelf" : "Boxshelf sync complete");
    } else {
        await apiGet("/api/boxshelf/sync_map");
        showToast("Boxshelf sync map refreshed");
    }
}

async function pickFolderInto(inputId) {
    const cur = document.getElementById(inputId)?.value || "";
    if (window.neon && window.neon.pickFolder) {
        const res = await window.neon.pickFolder(cur);
        if (res && res.ok && res.path) document.getElementById(inputId).value = res.path;
    } else {
        showToast("Folder picker requires Electron desktop shell.");
    }
}

function applyAppearanceToDOM() {
    const c = state.config || {};
    document.body.setAttribute("data-theme", c.theme_preset || "leakbot");
    document.body.setAttribute("data-accent", c.neon_accent || "mono");
    document.body.setAttribute("data-density", c.theme_density || "balanced");
    document.body.setAttribute("data-radius", String(c.theme_radius || "6"));
    document.documentElement.style.setProperty("--grid-card-min", `${c.grid_zoom || 230}px`);

    document.querySelectorAll("[data-preset]").forEach(b => b.classList.toggle("active", b.dataset.preset === (c.theme_preset || "leakbot")));
    document.querySelectorAll("[data-accent-opt]").forEach(b => b.classList.toggle("active", b.dataset.accentOpt === (c.neon_accent || "mono")));
    const d = document.getElementById("set-density"); if (d) d.value = c.theme_density || "balanced";
    const r = document.getElementById("set-radius"); if (r) r.value = String(c.theme_radius || "6");
    const z = document.getElementById("vault-zoom"); if (z) z.value = String(c.grid_zoom || 230);
}

async function setAppearance(patch) {
    Object.assign(state.config, patch);
    applyAppearanceToDOM();
    await apiPost("/api/config/save", patch);
}

let _zoomTimer = null;
function setGridZoom(val) {
    state.config.grid_zoom = Number(val);
    document.documentElement.style.setProperty("--grid-card-min", `${val}px`);
    clearTimeout(_zoomTimer);
    _zoomTimer = setTimeout(() => apiPost("/api/config/save", { grid_zoom: Number(val) }), 250);
}

/* ==========================================================================
   STATE LOAD & SSE LIVE STREAM
   ========================================================================== */
async function loadState(syncInputs = false) {
    const data = await apiGet("/api/state");
    state.config = data.config || {};
    state.systems = data.systems || [];
    state.library = data.library || { systems: {}, total_roms: 0 };
    state.emulators = data.emulators || {};
    state.rgg = data.rgg || {};
    state.ftp = data.ftp || { presets: {}, profiles: [], active_job: null };
    state.logs = data.logs || [];
    state.telemetry = data.telemetry || {};
    if (syncInputs || !state.extraRootsDirty) {
        state.extraRoots = listClone(state.config.extra_rom_roots || []);
    }

    applyAppearanceToDOM();
    populateSelectors();
    updateTelemetry();

    if (syncInputs) {
        syncRggSetupInputs();
        renderExcludeChips();
        loadDirectPresets();
    }
    if (state.currentView === "selection") renderSelectionView();
    if (state.currentView === "compat") renderCompatView();
    if (state.currentView === "downloads") renderDownloadsView();
    if (state.currentView === "vault") renderVaultGrid();
    if (state.currentView === "organizer") renderOrganizerView(syncInputs);
    if (state.currentView === "emulators") renderEmulatorsView(syncInputs);
    if (state.currentView === "logs") renderLogs();
}

function listClone(a) { return Array.isArray(a) ? [...a] : []; }

let _selectorsDone = false;
function populateSelectors() {
    const grpSel = document.getElementById("rgg-group-select");
    if (grpSel) {
        const cur = grpSel.value;
        const groups = Object.keys(state.rgg.groups || {}).sort();
        grpSel.innerHTML = `<option value="">Load Saved URL Group...</option>` +
            groups.map(g => `<option value="${esc(g)}">${esc(g)}</option>`).join("");
        if (cur && groups.includes(cur)) grpSel.value = cur;
    }

    if (_selectorsDone) return;
    _selectorsDone = true;

    const topnPlat = document.getElementById("topn-platform");
    if (topnPlat) {
        const raSys = state.rgg.ra_systems || ["PlayStation 2", "PlayStation", "GameCube", "Nintendo 64", "SNES", "NES", "GBA"];
        topnPlat.innerHTML = raSys.map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
    }
    const compatSel = document.getElementById("compat-emu-select");
    if (compatSel) {
        const emus = state.rgg.compat_emulators || [];
        compatSel.innerHTML = emus.map(e => `<option value="${esc(e)}">${esc(e)}</option>`).join("");
    }
    const vaultFilter = document.getElementById("vault-console-filter");
    if (vaultFilter) {
        vaultFilter.innerHTML = `<option value="ALL">All Consoles</option>` +
            state.systems.map(s => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("");
    }
}

function updateTelemetry() {
    const t = state.telemetry || {};
    const rgg = state.rgg || {};
    document.getElementById("badge-rgg-selected").textContent = (rgg.summary && rgg.summary.selected_titles) || 0;
    document.getElementById("badge-vault-count").textContent = t.total_roms || 0;
    document.getElementById("badge-emu-count").textContent = t.emulators_installed || 0;
    document.getElementById("badge-error-count").textContent = t.error_count || 0;
    document.getElementById("badge-dl-status").textContent = rgg.dl_running ? (rgg.dl_paused ? "Paused" : "Active") : "Idle";

    const dot = document.getElementById("rb-dot");
    dot.className = "status-dot " + (rgg.dl_running || rgg.analyzing ? "busy" : (t.retrobat_ok ? "online" : ""));
    document.getElementById("rb-text").textContent = t.retrobat_ok ? "RetroBat Linked" : "Custom Roots";
    document.getElementById("sys-cpu").textContent = `CPU: ${t.cpu ?? 0}%`;
    document.getElementById("sys-ram").textContent = `RAM: ${t.ram ?? 0}%`;
    document.getElementById("sys-roms").textContent = `ROMs: ${t.total_roms ?? 0}`;

    const dlWrap = document.getElementById("sidebar-dl-wrap");
    if (rgg.dl_running) {
        dlWrap.style.display = "block";
        const stats = rgg.dl_stats || {};
        const pct = stats.total ? Math.round(((stats.done || 0) / stats.total) * 100) : 0;
        document.getElementById("sidebar-dl-speed").textContent = `${((stats.speed_bps || 0) / (1024 * 1024)).toFixed(1)} MB/s`;
        document.getElementById("sidebar-dl-bar").style.width = `${pct}%`;
    } else {
        dlWrap.style.display = "none";
        document.getElementById("sidebar-dl-speed").textContent = "Idle";
    }
    if (typeof renderJobDock === "function") renderJobDock();
}

function connectSSE() {
    const es = new EventSource("/api/events");
    es.addEventListener("log", (e) => {
        try {
            state.logs.push(JSON.parse(e.data));
            if (state.logs.length > 400) state.logs.shift();
            if (state.currentView === "logs") renderLogs();
        } catch {}
    });
    es.addEventListener("rgg_analysis_progress", (e) => {
        const d = JSON.parse(e.data);
        const st = document.getElementById("setup-status-text");
        if (st) st.textContent = d.status || "Fetching...";
    });
    es.addEventListener("rgg_analysis_done", async (e) => {
        await refreshRggState();
        const d = JSON.parse(e.data);
        if (d.error) showToast(`Analysis failed: ${d.error}`);
        else if (!d.reset) {
            showToast(`Indexed ${d.count || 0} ROMs`);
            switchView("selection");
        }
    });
    es.addEventListener("rgg_selection_updated", () => refreshRggState());
    es.addEventListener("rgg_compat_progress", async (e) => {
        const d = JSON.parse(e.data);
        const el = document.getElementById("compat-status-text");
        if (el) el.textContent = d.status || "";
        if (!d.fetching) await refreshRggState();
    });
    es.addEventListener("rgg_dl_progress", (e) => {
        const d = JSON.parse(e.data);
        state.rgg.dl_running = d.running;
        if (d.paused !== undefined) state.rgg.dl_paused = d.paused;
        if (d.phase !== undefined) state.rgg.dl_phase = d.phase;
        if (d.slots) state.rgg.dl_slots = d.slots;
        if (d.stats) state.rgg.dl_stats = d.stats;
        updateTelemetry();
        if (state.currentView === "downloads") renderDownloadsView();
    });
    es.addEventListener("gg_progress", async (e) => {
        const d = JSON.parse(e.data);
        const el = document.getElementById("gg-status-text");
        if (el) el.textContent = d.status || "";
        if (!d.scanning) await refreshRggState();
    });
    es.addEventListener("library_updated", () => loadState(false));
    es.addEventListener("ftp_progress", (e) => {
        try {
            const job = JSON.parse(e.data);
            renderFtpProgress(job);
            if (job.status === "completed") {
                showToast(`FTP ${job.direction} finished: ${job.filename}`);
                if (job.direction === "upload") ftpRefreshDir();
            } else if (job.status === "failed") {
                showToast(`FTP error: ${job.error || "Transfer failed"}`, 5000);
            }
        } catch {}
    });
}

async function refreshRggState() {
    state.rgg = await apiGet("/api/rgg/state");
    populateSelectors();
    updateTelemetry();
    if (state.currentView === "selection") renderSelectionView();
    if (state.currentView === "compat") renderCompatView();
    if (state.currentView === "groups") renderGroupGenTable();
    if (state.currentView === "downloads") renderDownloadsView();
    const st = document.getElementById("setup-status-text");
    if (st) st.textContent = state.rgg.analysis_status || "Idle";
}

/* ==========================================================================
   1. SETUP & SOURCES (ROMGOGETTER CE)
   ========================================================================== */
function syncRggSetupInputs() {
    const r = state.rgg;
    document.getElementById("rgg-urls").value = (r.urls || []).join("\n");
    document.getElementById("rgg-dest-dir").value = r.dest_base || "";
    document.getElementById("rgg-local-source").value = r.local_source || "";
    document.getElementById("rgg-exclude-dir").value = r.exclude_dir || "";
    document.getElementById("rgg-use-vault-exclude").checked = r.use_vault_exclude !== false;
    document.getElementById("rgg-setup-filter-mode").value = r.setup_filter_mode || "No filter";
    document.getElementById("dl-parallel").value = (r.settings && r.settings.parallel) || 4;
    document.getElementById("dl-verify").value = (r.settings && r.settings.verify_mode) || "Size";
    document.getElementById("dl-aria2-split").value = (r.settings && r.settings.aria2_split) || 5;
    document.getElementById("dl-aria2-speed").value = (r.settings && r.settings.aria2_speed) || "0";
}

function renderExcludeChips() {
    const allTags = ["Demo", "Cheat", "Kiosk", "Beta", "Alpha", "Proto", "Prototype", "Sample", "Update"];
    const box = document.getElementById("rgg-exclude-chips");
    box.innerHTML = allTags.map(t => {
        const active = state.customExcludes.includes(t);
        return `<button class="chip-toggle ${active ? "active" : ""}" onclick="toggleExcludeChip('${t}')">${t}</button>`;
    }).join("");
}

function toggleExcludeChip(tag) {
    if (state.customExcludes.includes(tag)) state.customExcludes = state.customExcludes.filter(x => x !== tag);
    else state.customExcludes.push(tag);
    renderExcludeChips();
}

function onSelectUrlGroup(name) {
    if (!name) return;
    const raw = (state.rgg.groups || {})[name] || "";
    document.getElementById("rgg-urls").value = raw;
}

let _saveModalMode = "url_group";
function saveCurrentUrlGroup() {
    const urls = document.getElementById("rgg-urls").value.split("\n").map(s => s.trim()).filter(Boolean);
    if (!urls.length) return showToast("Enter at least one source URL first.");
    _saveModalMode = "url_group";
    document.getElementById("modal-save-title").textContent = "💾 Save URL Group";
    const inp = document.getElementById("grp-save-name");
    inp.value = document.getElementById("rgg-group-select").value || "";
    document.getElementById("modal-group-save").classList.add("open");
    setTimeout(() => inp.focus(), 20);
}
function closeGroupSaveModal() {
    document.getElementById("modal-group-save").classList.remove("open");
}
async function confirmSaveNameModal() {
    const name = document.getElementById("grp-save-name").value.trim();
    if (!name) return showToast("Enter a name.");
    if (_saveModalMode === "ftp_mkdir") {
        const cur = (document.getElementById("ftp-remote-path").value || "/").replace(/\/+$/, "");
        const target = (cur === "/" ? "" : cur) + "/" + name.replace(/^\/+/, "");
        let res;
        if (_transferMode === "adb") {
            const serial = document.getElementById("adb-device-select").value;
            res = await apiPost("/api/adb/mkdir", { serial, path: target });
        } else {
            res = await apiPost("/api/ftp/mkdir", { ..._ftpConnPayload(), remote_path: target });
        }
        if (res.ok) {
            closeGroupSaveModal();
            showToast(`Created folder "${name}"`);
            ftpRefreshDir();
        } else {
            showToast(res.error || "Failed to create folder");
        }
        return;
    }
    if (_saveModalMode === "ftp_profile") {
        const res = await apiPost("/api/ftp/profile/save", {
            name,
            preset: document.getElementById("ftp-preset-select").value,
            host: document.getElementById("ftp-host").value.trim(),
            port: Number(document.getElementById("ftp-port").value || 21),
            user: document.getElementById("ftp-user").value.trim() || "anonymous",
            password: document.getElementById("ftp-pass").value
        });
        if (res.ok) {
            state.ftp.profiles = res.profiles;
            populateFtpSelectors();
            document.getElementById("ftp-profile-select").value = name;
            closeGroupSaveModal();
            showToast(`Saved console "${name}"`);
        }
        return;
    }
    const urls = document.getElementById("rgg-urls").value.split("\n").map(s => s.trim()).filter(Boolean);
    const res = await apiPost("/api/rgg/group/save", { name, urls });
    if (res.ok) {
        state.rgg.groups = res.groups;
        populateSelectors();
        document.getElementById("rgg-group-select").value = name;
        closeGroupSaveModal();
        showToast(`Saved URL Group "${name}"`);
    } else {
        showToast(res.error || "Failed to save group");
    }
}

async function deleteCurrentUrlGroup() {
    const name = document.getElementById("rgg-group-select").value;
    if (!name) return showToast("Select a saved group to delete.");
    const res = await apiPost("/api/rgg/group/delete", { name });
    if (res.ok) {
        state.rgg.groups = res.groups;
        populateSelectors();
        showToast(`Deleted "${name}"`);
    }
}

async function checkSourceHealth() {
    const urls = document.getElementById("rgg-urls").value.split("\n").map(s => s.trim()).filter(Boolean);
    if (!urls.length) return showToast("Enter at least one URL to check.");
    showToast("Checking source health...");
    const res = await apiPost("/api/rgg/health", { urls });
    const summary = (res.results || []).map(r => `${r.ok ? "✓" : "✕"} ${r.status}`).join(" | ");
    showToast(summary || "Done", 5000);
}

async function runGoGet() {
    const payload = {
        urls: document.getElementById("rgg-urls").value.split("\n").map(s => s.trim()).filter(Boolean),
        dest_base: document.getElementById("rgg-dest-dir").value.trim(),
        local_source: document.getElementById("rgg-local-source").value.trim(),
        exclude_dir: document.getElementById("rgg-exclude-dir").value.trim(),
        use_vault_exclude: document.getElementById("rgg-use-vault-exclude").checked,
        setup_filter_mode: document.getElementById("rgg-setup-filter-mode").value,
        custom_excludes: state.customExcludes
    };
    await apiPost("/api/rgg/settings", { dest_dir: payload.dest_base, local_source: payload.local_source });
    const res = await apiPost("/api/rgg/analyze", payload);
    if (!res.ok) showToast(res.error || "GoGet failed");
}

function quickStartSource(kind) {
    if (kind === "lolroms") {
        presetGroupScan("LoLRoms", "https://lolroms.com/");
        switchView("groups");
    } else if (kind === "minerva") {
        presetGroupScan("Minerva", "https://minerva-archive.org/browse/");
        switchView("groups");
    } else {
        const ta = document.getElementById("rgg-urls");
        if (ta) ta.focus();
        showToast("Paste any Archive.org /download/ URL, LoLROMs URL, or direct HTTP ROM directory URL above, then click GoGet!", 5000);
    }
}

function presetGroupScan(provider, url) {
    document.getElementById("gg-provider").value = provider;
    document.getElementById("gg-root-url").value = url;
    startGroupScan();
}

let _directPresetsLoaded = false;
async function loadDirectPresets() {
    if (_directPresetsLoaded) return;
    try {
        const res = await apiGet("/api/rgg/direct-presets");
        if (!res || !res.ok) return;
        const myrSel = document.getElementById("direct-myrient-select");
        if (myrSel) {
            const lolDict = res.lolroms || res.myrient;
            const buildLolGroup = (dict) => {
                if (!dict) return "";
                return `<optgroup label="LoLROMs — Direct HTTPS (Fast, No Torrents)">` +
                    Object.entries(dict).map(([k, u]) => `<option value="${esc(u)}">LoLROMs (Direct): ${esc(k)}</option>`).join("") +
                    `</optgroup>`;
            };
            const buildMinervaGroups = (dict) => {
                if (!dict) return "";
                const redump = Object.entries(dict).filter(([k]) => k.includes("Redump"));
                const noIntro = Object.entries(dict).filter(([k]) => !k.includes("Redump"));
                let out = "";
                if (redump.length) {
                    out += `<optgroup label="Minerva — Redump (Torrents)">` +
                        redump.map(([k, u]) => `<option value="${esc(u)}">Minerva (Torrent): ${esc(k)}</option>`).join("") +
                        `</optgroup>`;
                }
                if (noIntro.length) {
                    out += `<optgroup label="Minerva — No-Intro (Torrents)">` +
                        noIntro.map(([k, u]) => `<option value="${esc(u)}">Minerva (Torrent): ${esc(k)}</option>`).join("") +
                        `</optgroup>`;
                }
                return out;
            };
            myrSel.innerHTML = `<option value="">Console Preset (LoLROMs Direct &amp; Minerva)...</option>` +
                buildLolGroup(lolDict) +
                buildMinervaGroups(res.minerva);
        }
        const vimmSel = document.getElementById("direct-vimm-system");
        if (vimmSel && Array.isArray(res.vimm_systems)) {
            vimmSel.innerHTML = res.vimm_systems.map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
        }
        _directPresetsLoaded = true;
    } catch {}
}

function onDirectProviderChange() {
    const prov = document.getElementById("direct-search-provider").value;
    const vimmSel = document.getElementById("direct-vimm-system");
    if (vimmSel) vimmSel.style.display = prov === "vimm" ? "inline-block" : "none";
}

async function loadMyrientPreset() {
    const url = document.getElementById("direct-myrient-select").value;
    if (!url) { showToast("Choose a console preset first"); return; }
    document.getElementById("rgg-urls").value = url;
    await runGoGet();
}

async function runDirectSearch() {
    const provider = document.getElementById("direct-search-provider").value;
    const query = (document.getElementById("direct-search-query").value || "").trim();
    const system = (document.getElementById("direct-vimm-system").value || "PS2").trim();
    if (!query) { showToast("Enter a game or collection name to search"); return; }
    const box = document.getElementById("direct-search-results");
    const btn = document.getElementById("btn-direct-search");
    btn.disabled = true;
    box.style.display = "block";
    box.innerHTML = `<div class="mono" style="font-size:11px;color:var(--text-secondary);">Searching ${esc(provider === "vimm" ? "Vimm's Lair" : "Archive.org")}...</div>`;
    const res = await apiPost("/api/rgg/direct-search", { provider, query, system });
    btn.disabled = false;
    if (!res.ok) {
        box.innerHTML = `<div class="mono" style="font-size:11px;color:var(--danger);">${esc(res.error || "Search failed")}</div>`;
        return;
    }
    const items = res.results || [];
    if (!items.length) {
        box.innerHTML = `<div class="mono" style="font-size:11px;color:var(--text-secondary);">No results found.</div>`;
        return;
    }
    box.innerHTML = items.map(it => `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:5px 6px;border-bottom:1px solid var(--border-subtle);">
            <div style="min-width:0;flex:1;">
                <div style="font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(it.title)}</div>
                <div class="mono" style="font-size:10.5px;color:var(--text-secondary);">${esc(it.meta || "")} — ${esc(it.url)}</div>
            </div>
            ${it.open_external
                ? `<button class="icon-btn sm" onclick="openExternalUrl('${esc(it.url)}')">🌐 Open in Browser</button>`
                : `<button class="icon-btn sm primary" onclick="pickDirectResult('${esc(it.url)}')">⚡ Load &amp; GoGet!</button>`}
        </div>
    `).join("");
}

function openExternalUrl(url) {
    if (window.neon && window.neon.openExternal) window.neon.openExternal(url);
    else window.open(url, "_blank");
}

async function pickDirectResult(url) {
    document.getElementById("rgg-urls").value = url;
    await runGoGet();
}

async function downloadSelectedNow() {
    await startRggDownload();
    switchView("downloads");
}

async function softResetRgg() {
    await apiPost("/api/rgg/reset");
    await refreshRggState();
    showToast("RomGoGetter session reset");
}

/* ==========================================================================
   2. GROUP GENERATOR
   ========================================================================== */
async function startGroupScan() {
    const provider = document.getElementById("gg-provider").value;
    const root_url = document.getElementById("gg-root-url").value.trim();
    if (!root_url) return showToast("Enter a root URL to scan");
    await apiPost("/api/rgg/gg/scan", { provider, root_url });
}

async function cancelGroupScan() { await apiPost("/api/rgg/gg/cancel"); }

function renderGroupGenTable() {
    const q = (document.getElementById("gg-filter").value || "").toLowerCase();
    const rows = (state.rgg.gg_results || [])
        .map((r, i) => ({ ...r, _origIdx: i }))
        .filter(r => !q || `${r.name} ${r.url}`.toLowerCase().includes(q));
    document.getElementById("gg-tbody").innerHTML = rows.slice(0, 300).map((r) => `
        <tr>
            <td><input type="checkbox" ${r.selected ? "checked" : ""} onchange="rggToggleGg(${r._origIdx}, this.checked)" /></td>
            <td style="font-weight:600;">${esc(r.name)}</td>
            <td class="mono" style="font-size:11px;color:var(--text-secondary);">${esc(r.url)}</td>
            <td><span class="pill ${r.exists ? "" : "hi"}">${r.exists ? "Saved" : "New"}</span></td>
        </tr>
    `).join("");
}

function rggToggleGg(idx, checked) {
    if (state.rgg.gg_results && state.rgg.gg_results[idx]) state.rgg.gg_results[idx].selected = checked;
}
function ggSetAll(v) { (state.rgg.gg_results || []).forEach(r => r.selected = v); renderGroupGenTable(); }
function ggSelectNew() { (state.rgg.gg_results || []).forEach(r => r.selected = !r.exists); renderGroupGenTable(); }
async function saveGeneratedGroups() {
    const res = await apiPost("/api/rgg/gg/save_selected", { items: state.rgg.gg_results || [] });
    if (res.ok) {
        state.rgg.groups = res.groups;
        populateSelectors();
        showToast(`Saved ${res.saved || 0} URL group(s)`);
    }
}

/* ==========================================================================
   3. SELECTION & 1G1R
   ========================================================================== */
function renderSelectionView() {
    const r = state.rgg;
    const sum = r.summary || {};
    document.getElementById("stat-total-titles").textContent = sum.total_titles || 0;
    document.getElementById("stat-selected").textContent = `${sum.selected_titles || 0} (${sum.selected_size || "0 B"})`;
    document.getElementById("stat-non-en").textContent = sum.non_english_titles || 0;
    document.getElementById("stat-owned").textContent = sum.excluded_files || 0;

    const regSel = document.getElementById("sel-region");
    const langSel = document.getElementById("sel-language");
    regSel.innerHTML = (r.available_regions || ["All Regions"]).map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
    langSel.innerHTML = (r.available_languages || ["All Languages"]).map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
    regSel.value = r.region_filter || "All Regions";
    langSel.value = r.language_filter || "All Languages";
    document.getElementById("sel-mode").value = r.mode || "1G1R";

    renderSelectionTable();
}

function renderSelectionTable() {
    const q = (document.getElementById("sel-search").value || "").toLowerCase();
    const rows = (state.rgg.rows || []).filter(r => !q || r.filename.toLowerCase().includes(q));
    window._visibleSelectionRows = rows;
    window._visibleSelectionKeys = rows.map(r => r.key);
    const slice = rows.slice(0, 400);
    let html = slice.map((r, idx) => `
        <tr>
            <td><input type="checkbox" ${r.selected ? "checked" : ""} onchange="toggleSingleRowIdx(${idx}, this.checked)" /></td>
            <td style="font-weight:${r.selected ? 700 : 400};color:${r.selected ? "var(--text-primary)" : "var(--text-secondary)"};">${esc(r.filename)}</td>
            <td class="mono">${esc(r.size || "--")}</td>
            <td><span class="pill ${r.selected ? "solid" : ""}">${r.selected ? "Selected" : (r.non_english ? "Non-EN" : "Skipped")}</span></td>
        </tr>
    `).join("");
    if (rows.length > 400) {
        html += `<tr><td colspan="4" class="mono" style="text-align:center;color:var(--text-muted);font-size:11px;">Showing 400 of ${rows.length} titles — use search to filter.</td></tr>`;
    }
    document.getElementById("selection-tbody").innerHTML = html;
}

async function applyRggSelection() {
    const res = await apiPost("/api/rgg/select", {
        mode: document.getElementById("sel-mode").value,
        region: document.getElementById("sel-region").value,
        language: document.getElementById("sel-language").value
    });
    if (res.ok && res.state) { state.rgg = res.state; renderSelectionView(); updateTelemetry(); }
}

async function toggleSingleRowIdx(idx, selected) {
    const row = (window._visibleSelectionRows || [])[idx];
    if (!row) return;
    await apiPost("/api/rgg/toggle_rows", { keys: [row.key], selected });
    await refreshRggState();
}

async function bulkToggleVisible(selected) {
    const keys = window._visibleSelectionKeys || [];
    if (!keys.length) return;
    await apiPost("/api/rgg/toggle_rows", { keys, selected });
    await refreshRggState();
}

async function applyDatFile() {
    if (!window.neon || !window.neon.pickFile) return showToast("Requires Electron desktop shell");
    const fp = await window.neon.pickFile();
    if (!fp || !fp.ok || !fp.path) return;
    const res = await apiPost("/api/rgg/dat/apply", { path: fp.path });
    if (res.ok) { await refreshRggState(); showToast(`DAT matched ${res.matched} title(s)`); }
}

async function exportDatFile() {
    const res = await apiPost("/api/rgg/dat/export", { scope: "selected" });
    if (res.ok && res.xml) {
        const blob = new Blob([res.xml], { type: "application/xml" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "neon_retro_export.dat";
        a.click();
        showToast("Exported XML DAT file");
    }
}

async function applyTopN() {
    const res = await apiPost("/api/rgg/top_n", {
        source: document.getElementById("topn-source").value,
        platform: document.getElementById("topn-platform").value,
        top_n: Number(document.getElementById("topn-count").value || 25),
        max_size_gb: Number(document.getElementById("topn-max-gb").value || 0)
    });
    if (res.ok) { await refreshRggState(); showToast(`Top-N matched ${res.matched} of ${res.ranked} titles`); }
}

/* ==========================================================================
   4. COMPATIBILITY MATRIX
   ========================================================================== */
async function fetchCompatDb() {
    const emu = document.getElementById("compat-emu-select").value;
    await apiPost("/api/rgg/compat/fetch", { emulator: emu });
}

function renderCompatView() {
    document.getElementById("compat-status-text").textContent = state.rgg.compat_status || "Idle";
    const rows = state.rgg.compat_results || [];
    document.getElementById("compat-tbody").innerHTML = rows.slice(0, 300).map(r => `
        <tr>
            <td style="font-weight:600;">${esc(r.filename)}</td>
            <td class="mono">${esc(r.size)}</td>
            <td><span class="pill ${r.rank <= 1 ? "solid" : ""}">${esc(r.status)}</span></td>
            <td style="color:var(--text-secondary);">${esc(r.matched)}</td>
        </tr>
    `).join("");
}

async function applyCompatThreshold(maxRank) {
    await apiPost("/api/rgg/compat/threshold", { max_rank: maxRank });
    await refreshRggState();
    showToast("Updated selection by compatibility threshold");
}

/* ==========================================================================
   5. DOWNLOAD QUEUE
   ========================================================================== */
async function saveRggDlSettings() {
    await apiPost("/api/rgg/settings", {
        parallel: Number(document.getElementById("dl-parallel").value || 4),
        verify_mode: document.getElementById("dl-verify").value,
        aria2_split: Number(document.getElementById("dl-aria2-split").value || 5),
        aria2_speed: document.getElementById("dl-aria2-speed").value.trim() || "0"
    });
    showToast("Saved downloader settings");
}

async function startRggDownload() {
    await apiPost("/api/rgg/settings", {
        dest_dir: document.getElementById("rgg-dest-dir").value.trim(),
        parallel: Number(document.getElementById("dl-parallel").value || 4),
        verify_mode: document.getElementById("dl-verify").value,
        aria2_split: Number(document.getElementById("dl-aria2-split").value || 5),
        aria2_speed: document.getElementById("dl-aria2-speed").value.trim() || "0"
    });
    const res = await apiPost("/api/rgg/download/start", {});
    await refreshRggState();
    if (res.ok) showToast("Download engine started");
    else showToast(res.error || "Select ROMs in Selection & 1G1R first", 4500);
}
async function pauseResumeDownload() { await apiPost("/api/rgg/download/pause", {}); }
async function stopRggDownload() { await apiPost("/api/rgg/download/stop", {}); }
async function openDownloadDest() { await apiPost("/api/rgg/download/open_dest", {}); }

function fmtEta(sec) {
    const s = Math.max(0, Math.round(sec || 0));
    if (!s) return "";
    if (s >= 3600) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
    if (s >= 60) return `${Math.floor(s / 60)}m ${s % 60}s`;
    return `${s}s`;
}

function renderDownloadsView() {
    const st = state.rgg.dl_stats || {};
    const running = Boolean(state.rgg.dl_running);
    const paused = Boolean(state.rgg.dl_paused);
    const btnStart = document.getElementById("btn-dl-start");
    const btnPause = document.getElementById("btn-dl-pause");
    const btnStop = document.getElementById("btn-dl-stop");
    if (btnStart) btnStart.disabled = running;
    if (btnPause) {
        btnPause.disabled = !running;
        btnPause.textContent = paused ? "▶ Resume" : "⏸ Pause";
    }
    if (btnStop) btnStop.disabled = !running;

    document.getElementById("dl-stat-done").textContent = `${st.done || 0} / ${st.total || 0}`;
    const spdStr = `${((st.speed_bps || 0) / (1024 * 1024)).toFixed(2)} MB/s`;
    const etaStr = st.eta_s ? ` • ETA ${fmtEta(st.eta_s)}` : "";
    document.getElementById("dl-stat-speed").textContent = spdStr + etaStr;
    document.getElementById("dl-stat-skip").textContent = st.skipped || 0;
    document.getElementById("dl-stat-fail").textContent = st.failed || 0;

    const destBanner = document.getElementById("dl-dest-banner");
    if (destBanner) destBanner.textContent = `Destination: ${st.dest_dir || state.rgg.dest_resolved || ""}`;

    const issBox = document.getElementById("dl-issues-box");
    const issues = st.issues || [];
    if (issBox) {
        if (issues.length) {
            issBox.style.display = "block";
            issBox.innerHTML = `<div class="glass-card" style="border-color:rgba(255,255,255,0.28);padding:10px 14px;">
                <div class="section-eyebrow" style="margin-bottom:6px;">Download Issues (${issues.length})</div>
                ${issues.slice(-8).map(i => `<div class="mono" style="font-size:11px;color:var(--text-secondary);">${esc(i)}</div>`).join("")}
            </div>`;
        } else {
            issBox.style.display = "none";
        }
    }

    const slots = Object.entries(state.rgg.dl_slots || {});
    const box = document.getElementById("dl-slots-container");
    if (!slots.length) {
        const phaseTxt = state.rgg.dl_phase || "Preparing download queue &amp; connecting to peers...";
        box.innerHTML = `<div class="glass-card" style="text-align:center;color:var(--text-secondary);padding:28px;">
            ${running ? `<div style="margin-bottom:8px;font-weight:600;">${esc(phaseTxt)}</div><div class="mini-progress-track" style="max-width:360px;margin:0 auto;"><div class="mini-progress-fill indet"></div></div>` : "No active download slots. Select games in <b>Selection &amp; 1G1R</b> and click <b>▶ Start Download</b>."}
        </div>`;
        return;
    }
    box.innerHTML = slots.map(([sid, s]) => {
        const pct = typeof s.pct === "number"
            ? Math.max(0, Math.min(100, Math.round(s.pct)))
            : (s.total > 0 ? Math.min(100, Math.round((s.downloaded / s.total) * 100)) : 0);
        const sizeProg = s.total > 1 ? `${fmtBytes(s.downloaded)} / ${fmtBytes(s.total)}` : "";
        const spd = s.speed_bps > 0 ? `${(s.speed_bps / (1024 * 1024)).toFixed(2)} MB/s` : "";
        const peerTag = (s.peers !== undefined || s.seeds !== undefined) ? `Peers: ${s.peers || 0} • Seeds: ${s.seeds || 0}` : "";
        const meta = [sizeProg, spd, peerTag, s.eta || ""].filter(Boolean).join(" • ");
        return `
            <div class="glass-card" style="margin-bottom:10px;">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;">
                    <div style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><b>[Slot ${esc(sid)}]</b> ${esc(s.filename)}</div>
                    <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
                        <button class="icon-btn sm" onclick="tryAnotherSource('${esc(s.filename)}')" title="Search Archive.org / Vimm's Lair for a faster direct source">🔄 Try Another Source</button>
                        <span class="pill solid">${pct}% • ${esc(s.status)}</span>
                    </div>
                </div>
                ${meta ? `<div class="mono" style="font-size:11px;color:var(--text-secondary);margin-bottom:6px;">${esc(meta)}</div>` : ""}
                <div class="mini-progress-track"><div class="mini-progress-fill" style="width:${pct}%;"></div></div>
            </div>
        `;
    }).join("");
}

function tryAnotherSource(filename) {
    const cleanTitle = String(filename || "")
        .replace(/\.[^.]+$/, "")
        .replace(/\s*\([^)]*\)/g, "")
        .replace(/\s*\[[^\]]*\]/g, "")
        .trim();
    switchView("setup");
    const prov = document.getElementById("direct-search-provider");
    const inp = document.getElementById("direct-search-query");
    if (prov) { prov.value = "archive"; onDirectProviderChange(); }
    if (inp) { inp.value = cleanTitle; inp.focus(); }
    if (cleanTitle) runDirectSearch();
}

/* ==========================================================================
   6. INSTALLED VAULT
   ========================================================================== */
function renderVaultGrid() {
    const sysFilter = document.getElementById("vault-console-filter").value;
    const q = (document.getElementById("vault-search").value || "").toLowerCase();
    const allRoms = [];
    for (const [sid, sdata] of Object.entries((state.library && state.library.systems) || {})) {
        if (sysFilter !== "ALL" && sid !== sysFilter) continue;
        for (const r of (sdata.roms || [])) {
            if (q && !`${r.name} ${sdata.name}`.toLowerCase().includes(q)) continue;
            allRoms.push({ ...r, sys_id: sid, sys_name: sdata.name });
        }
    }

    document.getElementById("vault-summary").textContent = `${allRoms.length} game(s) across linked RetroBat & custom folders`;
    const grid = document.getElementById("vault-grid");
    if (!allRoms.length) {
        grid.innerHTML = `<div class="glass-card" style="grid-column:1/-1;text-align:center;color:var(--text-muted);padding:32px;">
            No installed ROMs found for this filter. Link folders in <b>Folder Organizer</b> or download games with <b>RomGoGetter CE</b>.
        </div>`;
        return;
    }

    grid.innerHTML = allRoms.slice(0, 300).map((r, idx) => {
        const isSel = state.selectedVaultRom && state.selectedVaultRom.path === r.path;
        const covUrl = `/api/cover?title=${encodeURIComponent(r.title || r.name)}&sys_id=${encodeURIComponent(r.sys_id)}`;
        return `
            <div class="game-card ${isSel ? "selected" : ""}" onclick="selectVaultRom(${idx})">
                <div class="game-cover-box">
                    <img src="${covUrl}" alt="${esc(r.name)}" loading="lazy" />
                    <span class="cover-badge-tl">${esc(r.sys_id.toUpperCase())}</span>
                </div>
                <div class="game-card-body">
                    <div class="game-card-title">${esc(r.title || r.name)}</div>
                    <div style="font-size:11px;color:var(--text-secondary);display:flex;justify-content:space-between;">
                        <span>${esc(r.sys_name)}</span>
                        <span class="mono">${esc(r.size_label)}</span>
                    </div>
                </div>
            </div>
        `;
    }).join("");
    window._vaultDisplayed = allRoms;
}

function selectVaultRom(idx) {
    const r = (window._vaultDisplayed || [])[idx];
    if (!r) return;
    state.selectedVaultRom = r;
    renderVaultGrid();
    const covUrl = `/api/cover?title=${encodeURIComponent(r.title || r.name)}&sys_id=${encodeURIComponent(r.sys_id)}`;
    document.getElementById("vault-inspector").innerHTML = `
        <div style="display:flex;gap:12px;">
            <img src="${covUrl}" style="width:88px;height:120px;object-fit:cover;border-radius:6px;border:1px solid var(--border-subtle);" />
            <div style="min-width:0;flex:1;">
                <div style="font-size:16px;font-weight:800;">${esc(r.title || r.name)}</div>
                <div class="mono" style="font-size:11px;color:var(--text-secondary);margin:4px 0;">${esc(r.sys_name)} • ${esc(r.size_label)}</div>
                <div class="mono" style="font-size:10px;color:var(--text-muted);word-break:break-all;">${esc(r.path)}</div>
            </div>
        </div>
        <button class="icon-btn primary" style="width:100%;" onclick="launchVaultRom()">🚀 Launch Game via Emulator</button>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;">
            <button class="icon-btn" onclick="openBoxshelfView()">📦 View in 3D Boxshelf</button>
            <button class="icon-btn" onclick="apiPost('/api/library/open_folder',{path:state.selectedVaultRom.path})">📂 Open Folder</button>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;">
            <button class="icon-btn" onclick="hashVaultRom('crc32')">🛡️ Verify CRC32</button>
            <button class="icon-btn" onclick="hashVaultRom('md5')">🔐 Verify MD5</button>
        </div>
    `;
}

async function launchVaultRom() {
    if (!state.selectedVaultRom) return;
    const res = await apiPost("/api/library/launch", { sys_id: state.selectedVaultRom.sys_id, path: state.selectedVaultRom.path });
    showToast(res.ok ? res.message : (res.error || "Launch failed"));
}

async function hashVaultRom(algo) {
    if (!state.selectedVaultRom) return;
    showToast(`Computing ${algo.toUpperCase()}...`);
    const res = await apiPost("/api/library/hash", { path: state.selectedVaultRom.path, algo });
    if (res.ok) showToast(`${algo.toUpperCase()}: ${res.hash}`, 6000);
}

async function rescanVault() {
    const res = await apiPost("/api/library/rescan", {});
    await loadState(false);
    showToast(`Indexed ${res.total_roms || 0} ROM(s)`);
}

async function launchRetroBat() {
    const res = await apiPost("/api/retrobat/launch", {});
    if (!res.ok) showToast(res.error || "RetroBat not found");
}

/* ==========================================================================
   7. FOLDER ORGANIZER (DUAL MODE)
   ========================================================================== */
function renderOrganizerView(syncInputs = false) {
    const c = state.config || {};
    if (syncInputs) {
        document.getElementById("org-rb-root").value = c.retrobat_root || "";
        document.getElementById("org-mode").value = c.organization_mode || "link_only";
        document.getElementById("org-auto-extract").checked = c.auto_extract_zip !== false;
        document.getElementById("org-delete-zip").checked = Boolean(c.delete_zip_after_extract);

        const grid = document.getElementById("console-overrides-grid");
        const customPaths = c.custom_console_paths || {};
        const selEmus = c.selected_emulators || {};
        grid.innerHTML = state.systems.map(s => `
            <div class="list-row" style="display:grid;grid-template-columns:190px 150px 1fr auto;gap:8px;align-items:center;">
                <span style="font-weight:600;">${esc(s.name)} <span class="mono" style="color:var(--text-muted);font-size:10px;">/${esc(s.id)}</span></span>
                <select class="glass-select" data-emu-id="${esc(s.id)}">
                    ${s.candidates.map(e => `<option value="${esc(e)}" ${(selEmus[s.id] || s.emulator) === e ? "selected" : ""}>${esc(e)}</option>`).join("")}
                </select>
                <input type="text" class="glass-input mono" id="cpath-${esc(s.id)}" data-cpath-id="${esc(s.id)}" value="${esc(customPaths[s.id] || "")}" placeholder="${esc((c.retrobat_root || "RetroBat") + "\\roms\\" + s.id)}" />
                <button class="icon-btn sm" onclick="pickFolderInto('cpath-${esc(s.id)}')">Browse</button>
            </div>
        `).join("");
    }

    const exBox = document.getElementById("extra-roots-list");
    exBox.innerHTML = state.extraRoots.length
        ? state.extraRoots.map((p, i) => `
            <div class="list-row" style="padding:5px 10px;">
                <span class="mono" style="font-size:11px;">${esc(p)}</span>
                <button class="icon-btn sm danger" onclick="state.extraRoots.splice(${i},1);state.extraRootsDirty=true;renderOrganizerView(false)">✕</button>
            </div>`).join("")
        : `<div style="font-size:11.5px;color:var(--text-muted);">No extra ROM roots linked beyond RetroBat.</div>`;
}

async function addExtraRomRoot() {
    if (!window.neon || !window.neon.pickFolder) return showToast("Requires Electron desktop shell");
    const res = await window.neon.pickFolder("");
    if (res && res.ok && res.path) {
        if (!state.extraRoots.includes(res.path)) {
            state.extraRoots.push(res.path);
            state.extraRootsDirty = true;
        }
        renderOrganizerView(false);
    }
}

async function savePathsAndSync() {
    const custom_console_paths = {};
    document.querySelectorAll("[data-cpath-id]").forEach(el => {
        const v = el.value.trim();
        if (v) custom_console_paths[el.dataset.cpathId] = v;
    });
    const selected_emulators = {};
    document.querySelectorAll("[data-emu-id]").forEach(el => { selected_emulators[el.dataset.emuId] = el.value; });

    await apiPost("/api/config/save", {
        retrobat_root: document.getElementById("org-rb-root").value.trim(),
        organization_mode: document.getElementById("org-mode").value,
        auto_extract_zip: document.getElementById("org-auto-extract").checked,
        delete_zip_after_extract: document.getElementById("org-delete-zip").checked,
        extra_rom_roots: state.extraRoots,
        custom_console_paths,
        selected_emulators
    });
    state.extraRootsDirty = false;
    await syncBoxshelfNow();
    await loadState(false);
    showToast("Saved folder roots & synced Boxshelf!");
}

async function previewOrganizePlan() {
    const src = document.getElementById("wiz-src-dir").value.trim();
    if (!src) return showToast("Pick a messy source folder first");
    const res = await apiPost("/api/organize/preview", {
        source_dirs: [src],
        action: document.getElementById("wiz-action").value,
        extract_zips: document.getElementById("wiz-extract").checked,
        dedup_1g1r: document.getElementById("wiz-1g1r").checked
    });
    if (!res.ok) return showToast(res.error || "Preview failed");
    state.activePlan = res.plan;
    document.getElementById("organize-preview-card").style.display = "block";
    document.getElementById("btn-exec-org").disabled = !(res.plan.summary.ready > 0);
    document.getElementById("org-plan-summary").textContent =
        `Dry-Run Preview: ${res.plan.summary.ready} Ready • ${res.plan.summary.duplicates} Duplicates • ${res.plan.summary.ambiguous} Ambiguous`;

    document.getElementById("org-plan-tbody").innerHTML = res.plan.items.slice(0, 200).map((it, idx) => `
        <tr>
            <td><input type="checkbox" ${it.approved ? "checked" : ""} onchange="state.activePlan.items[${idx}].approved=this.checked" /></td>
            <td style="font-weight:600;">${esc(it.filename)} <span class="mono" style="color:var(--text-muted);">(${esc(it.size_label)})</span></td>
            <td class="mono">${esc(it.system_id)}</td>
            <td><span class="pill ${it.approved ? "solid" : ""}">${esc(it.status)}</span></td>
            <td class="mono" style="font-size:10.5px;color:var(--text-secondary);">${esc(it.dest || it.reason)}</td>
        </tr>
    `).join("");
}

async function executeOrganizePlan() {
    if (!state.activePlan) return;
    const res = await apiPost("/api/organize/execute", { plan_id: state.activePlan.plan_id, items: state.activePlan.items });
    if (res.ok) {
        showToast(`Organized ${res.executed} file(s)!`);
        document.getElementById("organize-preview-card").style.display = "none";
        await syncBoxshelfNow();
        await loadState(false);
    }
}

async function undoLastOrganize() {
    const res = await apiPost("/api/organize/undo", {});
    showToast(`Restored ${res.undone || 0} moved file(s)`);
    await loadState(false);
}

/* ==========================================================================
   7B. CONSOLE FTP (JAILBROKEN CONSOLES)
   ========================================================================== */
let _ftpInited = false;
let _transferMode = "ftp";
function setTransferMode(mode) {
    _transferMode = mode === "adb" ? "adb" : "ftp";
    document.querySelectorAll("#view-ftp .ftp-only").forEach(el => el.style.display = _transferMode === "ftp" ? "" : "none");
    document.querySelectorAll("#view-ftp .adb-only").forEach(el => el.style.display = _transferMode === "adb" ? "" : "none");
    if (_transferMode === "adb") {
        document.getElementById("ftp-remote-path").value = "/sdcard/ROMs";
        document.getElementById("ftp-target-dir-lbl").textContent = "/sdcard/ROMs";
        adbRefreshDevices();
    } else {
        const cur = document.getElementById("ftp-preset-select").value;
        if (cur) onFtpPresetChange(cur);
    }
}
async function adbRefreshDevices() {
    const badge = document.getElementById("adb-status-badge");
    const sel = document.getElementById("adb-device-select");
    const qBox = document.getElementById("adb-quick-paths");
    if (badge) badge.textContent = "ADB: Scanning...";
    const res = await apiGet("/api/adb/devices");
    if (!res || !res.ok) { if (badge) badge.textContent = "ADB: Error"; return; }
    if (!res.adb_path) {
        if (badge) badge.textContent = "adb.exe missing (place in data/adb/)";
        if (sel) sel.innerHTML = `<option value="">adb.exe not found</option>`;
        return;
    }
    const devs = res.devices || [];
    if (badge) badge.textContent = `ADB Ready (${devs.length} device${devs.length === 1 ? "" : "s"})`;
    if (sel) {
        sel.innerHTML = devs.length
            ? devs.map(d => `<option value="${esc(d.serial)}">${esc(d.model)} (${esc(d.serial)} — ${esc(d.state)})</option>`).join("")
            : `<option value="">No USB/Wi-Fi ADB devices found (enable USB Debugging)</option>`;
    }
    if (qBox && Array.isArray(res.paths)) {
        qBox.innerHTML = res.paths.map(p => `<button class="chip-toggle" onclick="ftpListDir('${esc(p)}')">${esc(p)}</button>`).join("");
    }
    if (devs.length && devs[0].state === "device") {
        ftpListDir(document.getElementById("ftp-remote-path").value || "/sdcard/ROMs");
    }
}
function adbConnectSelected() {
    const serial = document.getElementById("adb-device-select").value;
    if (serial) ftpListDir(document.getElementById("ftp-remote-path").value || "/sdcard/ROMs");
}
async function cancelActiveTransfer() {
    await apiPost(_transferMode === "adb" ? "/api/adb/cancel" : "/api/ftp/cancel");
}

function renderFtpView(sync = false) {
    populateFtpSelectors();
    if (!_ftpInited && sync) {
        _ftpInited = true;
        const firstPreset = Object.keys((state.ftp && state.ftp.presets) || {})[0];
        if (firstPreset) onFtpPresetChange(firstPreset);
    }
    const qBox = document.getElementById("ftp-vault-quicklist");
    const items = [];
    for (const [sid, sdata] of Object.entries((state.library && state.library.systems) || {})) {
        for (const r of (sdata.roms || [])) {
            if (!r.is_folder) items.push({ ...r, sys_id: sid });
        }
    }
    window._ftpVaultItems = items.slice(0, 120);
    qBox.innerHTML = window._ftpVaultItems.length
        ? window._ftpVaultItems.map((r, i) => `
            <div class="list-row" style="padding:6px 10px;">
                <div style="min-width:0;flex:1;">
                    <div style="font-weight:600;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(r.name)}</div>
                    <div class="mono" style="font-size:10px;color:var(--text-muted);">${esc(r.sys_id.toUpperCase())} • ${esc(r.size_label)}</div>
                </div>
                <button class="icon-btn sm primary" onclick="ftpUploadVaultIdx(${i})">⬆ Send</button>
            </div>`).join("")
        : `<div style="color:var(--text-muted);font-size:12px;">No vault ROMs scanned yet. Use <b>⬆ Pick &amp; Upload ROM/PKG</b> above.</div>`;
}

function ftpUploadVaultIdx(idx) {
    const r = (window._ftpVaultItems || [])[idx];
    if (r) ftpUploadLocalPaths([r.path]);
}

function populateFtpSelectors() {
    const pSel = document.getElementById("ftp-preset-select");
    const presets = (state.ftp && state.ftp.presets) || {};
    if (pSel && !pSel.options.length && Object.keys(presets).length) {
        pSel.innerHTML = Object.keys(presets).map(k => `<option value="${esc(k)}">${esc(k)}</option>`).join("");
    }
    const profSel = document.getElementById("ftp-profile-select");
    const profs = (state.ftp && state.ftp.profiles) || [];
    if (profSel) {
        const cur = profSel.value;
        profSel.innerHTML = `<option value="">Saved Consoles...</option>` + profs.map(p => `<option value="${esc(p.name)}">${esc(p.name)} (${esc(p.host)})</option>`).join("");
        if (cur) profSel.value = cur;
    }
}

function onFtpPresetChange(name) {
    const preset = ((state.ftp && state.ftp.presets) || {})[name];
    if (!preset) return;
    document.getElementById("ftp-port").value = preset.port || 21;
    const qp = document.getElementById("ftp-quick-paths");
    qp.innerHTML = (preset.paths || []).map(p => `<button class="chip-toggle" onclick="ftpListDir('${esc(p)}')">${esc(p)}</button>`).join("");
}

function onSelectFtpProfile(name) {
    const p = ((state.ftp && state.ftp.profiles) || []).find(x => x.name === name);
    if (!p) return;
    document.getElementById("ftp-preset-select").value = p.preset || "Custom";
    onFtpPresetChange(p.preset || "Custom");
    document.getElementById("ftp-host").value = p.host || "";
    document.getElementById("ftp-port").value = p.port || 21;
    document.getElementById("ftp-user").value = p.user || "anonymous";
    document.getElementById("ftp-pass").value = p.password || "";
}

function saveFtpProfile() {
    _saveModalMode = "ftp_profile";
    document.getElementById("modal-save-title").textContent = "💾 Save Console FTP Profile";
    const inp = document.getElementById("grp-save-name");
    inp.value = document.getElementById("ftp-profile-select").value || "";
    document.getElementById("modal-group-save").classList.add("open");
    setTimeout(() => inp.focus(), 20);
}

async function deleteFtpProfile() {
    const name = document.getElementById("ftp-profile-select").value;
    if (!name) return;
    const res = await apiPost("/api/ftp/profile/delete", { name });
    if (res.ok) { state.ftp.profiles = res.profiles; populateFtpSelectors(); showToast(`Removed "${name}"`); }
}

function _ftpConnPayload() {
    return {
        host: document.getElementById("ftp-host").value.trim(),
        port: Number(document.getElementById("ftp-port").value || 21),
        user: document.getElementById("ftp-user").value.trim() || "anonymous",
        password: document.getElementById("ftp-pass").value
    };
}

async function ftpConnect() {
    await ftpListDir(document.getElementById("ftp-remote-path").value || "/");
}
async function ftpRefreshDir() {
    await ftpListDir(document.getElementById("ftp-remote-path").value || "/");
}
function ftpUpDir() {
    const cur = (document.getElementById("ftp-remote-path").value || "/").replace(/\/+$/, "");
    const idx = cur.lastIndexOf("/");
    ftpListDir(idx <= 0 ? "/" : cur.slice(0, idx));
}

async function ftpListDir(remotePath) {
    let res;
    if (_transferMode === "adb") {
        const serial = document.getElementById("adb-device-select").value;
        if (!serial) return showToast("Connect an Android device with USB Debugging first.");
        res = await apiPost("/api/adb/list", { serial, path: remotePath || "/sdcard/ROMs" });
    } else {
        const conn = _ftpConnPayload();
        if (!conn.host) return showToast("Enter console IP address first.");
        res = await apiPost("/api/ftp/list", { ...conn, remote_path: remotePath });
    }
    if (!res.ok) return showToast(res.error || "Browse failed", 5000);
    const cwd = (res.cwd || remotePath || "/").replace(/\/+$/, "") || "/";
    document.getElementById("ftp-remote-path").value = cwd;
    document.getElementById("ftp-target-dir-lbl").textContent = cwd;
    const basePrefix = cwd === "/" ? "" : cwd;
    window._ftpRemoteEntries = (res.entries || []).map(e => ({
        ...e,
        fullPath: `${basePrefix}/${e.name}`,
    }));
    const tbody = document.getElementById("ftp-remote-tbody");
    tbody.innerHTML = window._ftpRemoteEntries.map((e, idx) => `
        <tr>
            <td style="font-weight:${e.is_dir ? 700 : 400};cursor:${e.is_dir ? "pointer" : "default"};" ${e.is_dir ? `onclick="ftpOpenEntryIdx(${idx})"` : ""}>
                ${e.is_dir ? "📁" : "📄"} ${esc(e.name)}
            </td>
            <td class="mono">${e.is_dir ? "--" : fmtBytes(e.size)}</td>
            <td style="text-align:right;white-space:nowrap;">
                ${!e.is_dir ? `<button class="icon-btn sm" onclick="ftpPullEntryIdx(${idx})">⬇ Pull</button>` : ""}
                <button class="icon-btn sm danger" onclick="ftpDeleteEntryIdx(${idx})">🗑️</button>
            </td>
        </tr>
    `).join("");
}

function ftpOpenEntryIdx(idx) {
    const e = (window._ftpRemoteEntries || [])[idx];
    if (e && e.is_dir) ftpListDir(e.fullPath);
}
function ftpPullEntryIdx(idx) {
    const e = (window._ftpRemoteEntries || [])[idx];
    if (e && !e.is_dir) ftpPullFile(e.fullPath, e.size);
}
function ftpDeleteEntryIdx(idx) {
    const e = (window._ftpRemoteEntries || [])[idx];
    if (e) ftpDeleteRemote(e.fullPath, e.is_dir);
}

function ftpCreateFolder() {
    _saveModalMode = "ftp_mkdir";
    document.getElementById("modal-save-title").textContent = "📁 New Remote Folder";
    const inp = document.getElementById("grp-save-name");
    inp.value = "";
    document.getElementById("modal-group-save").classList.add("open");
    setTimeout(() => inp.focus(), 20);
}

async function ftpPickAndUpload() {
    if (!window.neon) return showToast("Requires Electron desktop shell");
    if (window.neon.pickFiles) {
        const res = await window.neon.pickFiles([{ name: "ROMs & Packages", extensions: ["*"] }]);
        if (!res || !res.ok || !(res.paths || []).length) return;
        await ftpUploadLocalPaths(res.paths);
        return;
    }
    const fp = await window.neon.pickFile([{ name: "ROMs & Packages", extensions: ["*"] }]);
    if (!fp || !fp.ok || !fp.path) return;
    await ftpUploadLocalPaths([fp.path]);
}

async function ftpPickAndUploadFolder() {
    if (!window.neon || !window.neon.pickFolder) return showToast("Requires Electron desktop shell");
    const res = await window.neon.pickFolder("");
    if (!res || !res.ok || !res.path) return;
    await ftpUploadLocalPaths([res.path]);
}

async function ftpUploadLocalPaths(localPaths) {
    const remoteDir = document.getElementById("ftp-remote-path").value || "/";
    let res;
    if (_transferMode === "adb") {
        const serial = document.getElementById("adb-device-select").value;
        res = await apiPost("/api/adb/push", { serial, local_paths: localPaths, remote_dir: remoteDir });
    } else {
        const conn = _ftpConnPayload();
        res = await apiPost("/api/ftp/upload", { ...conn, local_paths: localPaths, remote_dir: remoteDir });
    }
    if (!res.ok) showToast(res.error || "Upload failed");
}

async function ftpPullFile(remoteFile, size) {
    if (!window.neon || !window.neon.pickFolder) return showToast("Requires Electron desktop shell");
    const dest = await window.neon.pickFolder("");
    if (!dest || !dest.ok || !dest.path) return;
    let res;
    if (_transferMode === "adb") {
        const serial = document.getElementById("adb-device-select").value;
        res = await apiPost("/api/adb/pull", { serial, remote_file: remoteFile, local_dir: dest.path, size });
    } else {
        const conn = _ftpConnPayload();
        res = await apiPost("/api/ftp/download", { ...conn, remote_file: remoteFile, local_dir: dest.path, size });
    }
    if (!res.ok) showToast(res.error || "Download failed");
}

async function ftpDeleteRemote(remotePath, isDir) {
    let res;
    if (_transferMode === "adb") {
        const serial = document.getElementById("adb-device-select").value;
        res = await apiPost("/api/adb/delete", { serial, path: remotePath });
    } else {
        const conn = _ftpConnPayload();
        res = await apiPost("/api/ftp/delete", { ...conn, remote_path: remotePath, is_dir: isDir });
    }
    if (res.ok) ftpRefreshDir();
    else showToast(res.error || "Delete failed");
}

function renderFtpProgress(job) {
    const card = document.getElementById("ftp-transfer-card");
    if (!card || !job) return;
    card.style.display = "block";
    const pct = job.total_bytes > 0 ? Math.min(100, Math.round((job.bytes_done / job.total_bytes) * 100)) : 0;
    document.getElementById("ftp-tx-label").textContent = `${job.direction === "upload" ? "⬆" : "⬇"} ${job.filename} (${job.status})`;
    document.getElementById("ftp-tx-speed").textContent = `${pct}% • ${(job.speed_mbps || 0).toFixed(2)} MB/s`;
    document.getElementById("ftp-tx-bar").style.width = `${pct}%`;
}

/* ==========================================================================
   8. EMULATORS, BRIDGES & API KEYS
   ========================================================================== */
const EMU_PRESETS = {
    "RPCS3": { Video: { Renderer: "Vulkan", "Resolution Scale": 200, Framelimit: 60, "Write Color Buffers": true }, Core: { "PPU Decoder": "Recompiler (LLVM)", "SPU Decoder": "Recompiler (LLVM)" } },
    "Xenia Canary": { GPU: { gpu: "d3d12", vsync: false, render_target_path_d3d12: "rov" }, CPU: { break_on_unimplemented_instructions: false } },
    "Dolphin": { Core: { CPUThread: "True", GFXBackend: "Vulkan" }, Video_Settings: { InternalResolution: "3", ShaderCompilationMode: "2", WaitForShadersBeforeStarting: "True" } },
    "PCSX2": { EmuCore: { Speedhacks: "true" }, GS: { Renderer: "14", upscale_multiplier: "3", vsync: "0" } },
    "DuckStation": { GPU: { Renderer: "Vulkan", ResolutionScale: "4", TrueColor: "true" } },
    "xemu": { display: { renderer: "OPENGL" }, general: { show_welcome: false } },
    "Ryujinx": { graphics_backend: "Vulkan", res_scale: 2, enable_vsync: true },
    "PPSSPP": { Graphics: { GraphicsBackend: "3 (VULKAN)", InternalResolution: "4" } },
    "Azahar": { Renderer: { graphics_api: "2", resolution_factor: "3", use_vsync_new: "true" } }
};

function renderEmulatorsView(syncInputs = false) {
    const box = document.getElementById("emulators-detected-list");
    box.innerHTML = Object.entries(state.emulators || {}).map(([name, info]) => `
        <div class="list-row">
            <div>
                <div style="font-weight:600;">${esc(name)}</div>
                <div class="mono" style="font-size:10.5px;color:var(--text-muted);">${esc(info.exe_path || info.dir || "Not detected")}</div>
            </div>
            <div style="display:flex;gap:6px;align-items:center;">
                ${info.installed && EMU_PRESETS[name] ? `<button class="icon-btn sm" onclick="previewEmuPreset('${esc(name)}')">⚡ Config</button>` : ""}
                <span class="pill ${info.installed ? "solid" : ""}">${info.installed ? "Installed" : "Missing"}</span>
            </div>
        </div>
    `).join("");

    if (syncInputs) {
        document.getElementById("cfg-playnite-root").value = state.config.playnite_root || "";
        const s = state.rgg.settings || {};
        document.getElementById("key-ia-access").value = s.access || "";
        document.getElementById("key-ia-secret").value = s.secret || "";
        document.getElementById("key-gh-token").value = s.gh_token || "";
    }
}

async function previewEmuPreset(name) {
    const info = (state.emulators || {})[name];
    const settings = EMU_PRESETS[name];
    if (!info || !settings) return;
    const payload = {
        config_format: info.config_format || "ini",
        config_rel_path: info.config_rel_path || "",
        recommended_settings: settings
    };
    const res = await apiPost("/api/emu/preview", payload);
    if (!res.ok) return showToast(res.error || "Preview failed");
    state.pendingCfg = payload;
    document.getElementById("cfg-prev-path").textContent = `${res.target_path} (${res.format.toUpperCase()} • ${res.exists ? "Will merge into existing" : "Will create new"})`;
    document.getElementById("cfg-prev-text").textContent = res.preview || "";
    document.getElementById("modal-cfg-preview").classList.add("open");
}

async function syncGamelists() {
    const res = await apiPost("/api/retrobat/sync_gamelists", {});
    showToast(`Updated ${res.added || 0} RetroBat gamelist.xml entry(ies)`);
}

async function installPlaynite() {
    const res = await apiPost("/api/playnite/install", {
        playnite_root: document.getElementById("cfg-playnite-root").value.trim(),
        retrobat_root: state.config.retrobat_root
    });
    showToast(res.ok ? `Playnite bridge installed: ${res.path}` : (res.error || "Failed"), 5000);
}

async function saveApiCredentials() {
    await apiPost("/api/config/save", { playnite_root: document.getElementById("cfg-playnite-root").value.trim() });
    await apiPost("/api/rgg/settings", {
        access: document.getElementById("key-ia-access").value.trim(),
        secret: document.getElementById("key-ia-secret").value.trim(),
        gh_token: document.getElementById("key-gh-token").value.trim()
    });
    showToast("Saved Playnite path & API keys");
}

function closeCfgModal() { document.getElementById("modal-cfg-preview").classList.remove("open"); }
async function confirmApplyCfg() {
    if (!state.pendingCfg) return;
    const res = await apiPost("/api/emu/apply", state.pendingCfg);
    closeCfgModal();
    showToast(res.ok ? `Applied config: ${res.target_path}` : "Config write failed");
}

/* ==========================================================================
   10. LIVE LOGS & COMMAND PALETTE
   ========================================================================== */
function renderLogs() {
    const lvl = document.getElementById("log-level-filter").value;
    const rows = state.logs.filter(l => lvl === "ALL" || l.level === lvl);
    const pre = document.getElementById("logs-pre");
    pre.textContent = rows.map(l => `[${l.time}] [${l.level.padEnd(8)}] ${l.message}`).join("\n");
    pre.scrollTop = pre.scrollHeight;
}
async function copyLogs() {
    const pre = document.getElementById("logs-pre");
    let text = (pre && pre.textContent) || "";
    if (!text && Array.isArray(state.logs) && state.logs.length) {
        text = state.logs.map(l => `[${l.time}] [${l.level.padEnd(8)}] ${l.message}`).join("\n");
    }
    if (!text) {
        showToast("No logs to copy");
        return;
    }
    try {
        if (window.neon && typeof window.neon.copyText === "function") {
            const res = await window.neon.copyText(text);
            if (res && res.ok) { showToast("Logs copied"); return; }
        }
    } catch {}
    try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            await navigator.clipboard.writeText(text);
            showToast("Logs copied");
            return;
        }
    } catch {}
    try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        const ok = document.execCommand("copy");
        document.body.removeChild(ta);
        if (ok) { showToast("Logs copied"); return; }
    } catch {}
    showToast("Copy failed", "error");
}
async function clearLogs() { await apiPost("/api/logs/clear"); state.logs = []; renderLogs(); }

function openCmd() {
    document.getElementById("modal-cmd").classList.add("open");
    const inp = document.getElementById("cmd-input");
    inp.value = "";
    state.cmdIdx = 0;
    renderCmd();
    setTimeout(() => inp.focus(), 20);
}
function closeCmd() { document.getElementById("modal-cmd").classList.remove("open"); }
function renderCmd() {
    const q = (document.getElementById("cmd-input").value || "").toLowerCase();
    const items = [
        { label: "📦 Switch to 3D Boxshelf", hint: "Ctrl+B", run: () => openBoxshelfView() },
        { label: "⚡ 1. Setup & Sources (GoGet!)", hint: "View", run: () => switchView("setup") },
        { label: "🕷️ 2. Group Generator", hint: "View", run: () => switchView("groups") },
        { label: "🎯 3. Selection & 1G1R", hint: "View", run: () => switchView("selection") },
        { label: "🧪 4. Compatibility Matrix (9 Emulators)", hint: "View", run: () => switchView("compat") },
        { label: "⬇ 5. Download Queue", hint: "View", run: () => switchView("downloads") },
        { label: "🎮 Installed Vault", hint: "View", run: () => switchView("vault") },
        { label: "🗂️ Folder Organizer", hint: "View", run: () => switchView("organizer") },
        { label: "📡 Console FTP (PS3/PS4/Vita/Switch/360)", hint: "View", run: () => switchView("ftp") },
        { label: "⚙️ Emulators & API Keys", hint: "View", run: () => switchView("emulators") },
        { label: "🎨 Theme Engine", hint: "View", run: () => switchView("theme") },
        { label: "🔄 Rescan Vault & Sync Boxshelf", hint: "Action", run: () => rescanVault().then(syncBoxshelfNow) },
        { label: "🚀 Launch RetroBat", hint: "Action", run: () => launchRetroBat() }
    ].filter(i => !q || `${i.label} ${i.hint}`.toLowerCase().includes(q));
    window._cmdItems = items;
    if (state.cmdIdx >= items.length) state.cmdIdx = 0;
    document.getElementById("cmd-list").innerHTML = items.map((it, i) => `
        <div class="cmd-item ${i === state.cmdIdx ? "active" : ""}" onclick="runCmd(${i})">
            <span>${esc(it.label)}</span><span class="pill">${esc(it.hint)}</span>
        </div>
    `).join("");
}
function runCmd(i) { const it = (window._cmdItems || [])[i]; closeCmd(); if (it) it.run(); }
function cmdKey(e) {
    const len = (window._cmdItems || []).length;
    if (e.key === "ArrowDown") { e.preventDefault(); state.cmdIdx = (state.cmdIdx + 1) % Math.max(1, len); renderCmd(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); state.cmdIdx = (state.cmdIdx - 1 + Math.max(1, len)) % Math.max(1, len); renderCmd(); }
    else if (e.key === "Enter") { e.preventDefault(); runCmd(state.cmdIdx); }
    else if (e.key === "Escape") closeCmd();
}

document.addEventListener("click", (e) => {
    if (e.target === document.body) closeNeonOverlay();
});

document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openCmd(); }
    else if (e.key === "Escape") {
        const anyModal = document.querySelector(".modal-backdrop.open");
        if (anyModal) { closeCmd(); closeCfgModal(); closeGroupSaveModal(); }
        else closeNeonOverlay();
    }
});
if (window.neon && window.neon.onOpenCommandPalette) {
    window.neon.onOpenCommandPalette(() => openCmd());
}
if (window.neon && window.neon.onOpenView) {
    window.neon.onOpenView((v) => {
        if (v) switchView(v);
        loadState(false);
    });
}

let _neonUpdaterState = "idle";
let _neonUpdaterInfo = { state: "idle", currentVersion: "", releaseUrl: "" };
function closeUpdaterModal() {
    const m = document.getElementById("modal-updater");
    if (m) m.classList.remove("open");
}
function renderManagerUpdaterModal() {
    const st = _neonUpdaterInfo || {};
    const verEl = document.getElementById("mgr-upd-ver");
    const msgEl = document.getElementById("mgr-upd-msg");
    const dlBtn = document.getElementById("mgr-upd-dl-btn");
    const instBtn = document.getElementById("mgr-upd-inst-btn");
    if (!verEl || !msgEl) return;
    verEl.textContent = st.currentVersion ? `Current version: v${st.currentVersion}` : "Checking GitHub Releases...";
    if (dlBtn) dlBtn.style.display = "none";
    if (instBtn) instBtn.style.display = "none";
    if (st.state === "checking") {
        msgEl.textContent = "⟳ Checking GitHub for the latest release...";
    } else if (st.state === "available") {
        msgEl.textContent = `✨ Update v${st.version} is available! Click Download Update to install or open the release.`;
        if (dlBtn) dlBtn.style.display = "inline-flex";
    } else if (st.state === "downloading") {
        msgEl.textContent = `⬇ Downloading update... ${Math.round(st.percent || 0)}%`;
    } else if (st.state === "downloaded") {
        msgEl.textContent = "✅ Update downloaded and ready! Click Restart & Install to apply.";
        if (instBtn) instBtn.style.display = "inline-flex";
    } else if (st.state === "uptodate") {
        msgEl.textContent = "✓ You are running the latest version.";
    } else if (st.state === "error") {
        msgEl.textContent = `⚠️ ${st.message || "Update check failed. Try again or check GitHub Releases."}`;
    } else {
        msgEl.textContent = "Click Check Again to check GitHub for updates.";
    }
}
async function triggerManagerUpdateCheck() {
    if (!window.neon) return;
    _neonUpdaterInfo = { ...(_neonUpdaterInfo || {}), state: "checking" };
    _neonUpdaterState = "checking";
    renderManagerUpdaterModal();
    try {
        const res = await window.neon.checkUpdate();
        if (res && res.status) applyManagerUpdaterStatus(res.status);
    } catch (err) {
        applyManagerUpdaterStatus({ state: "error", message: String((err && err.message) || err || "Update check failed") });
    }
}
function applyManagerUpdaterStatus(st) {
    if (!st) return;
    _neonUpdaterInfo = st;
    _neonUpdaterState = st.state || "idle";
    renderManagerUpdaterModal();
    renderJobDock();
    const btn = document.getElementById("btn-neon-updater");
    if (!btn) return;
    if (st.state === "checking") btn.textContent = "⟳ Checking...";
    else if (st.state === "available") {
        btn.textContent = `⬇ Update v${st.version}`;
        btn.classList.add("primary");
        showToast(`Update v${st.version} available!`);
    } else if (st.state === "downloading") {
        btn.textContent = `⬇ ${Math.round(st.percent || 0)}%`;
    } else if (st.state === "downloaded") {
        btn.textContent = "↻ Restart & Install";
        btn.classList.add("primary");
    } else if (st.state === "uptodate") {
        btn.textContent = "✓ Up to date";
        setTimeout(() => { if (_neonUpdaterState === "uptodate") btn.textContent = "⟳ Check Updates"; }, 3500);
    } else if (st.state === "error") {
        btn.textContent = "⟳ Check Updates";
        btn.title = st.message || "Update check failed";
    }
}
function handleNeonUpdateClick() {
    if (!window.neon) { showToast("Updater only available in desktop app"); return; }
    const m = document.getElementById("modal-updater");
    if (m) m.classList.add("open");
    renderManagerUpdaterModal();
    if (_neonUpdaterState !== "available" && _neonUpdaterState !== "downloading" && _neonUpdaterState !== "downloaded") {
        triggerManagerUpdateCheck();
    }
}
if (window.neon && window.neon.onUpdaterStatus) {
    window.neon.onUpdaterStatus((st) => applyManagerUpdaterStatus(st));
}

function renderJobDock() {
    const dock = document.getElementById("neon-job-dock");
    if (!dock) return;
    const items = [];
    if (state.rgg && state.rgg.dl_running) {
        const st = state.rgg.dl_stats || {};
        const slots = Object.values(state.rgg.dl_slots || {});
        const activeSlot = slots.find(s => s.status && s.status !== "Done" && s.status !== "Error") || slots[0];
        const pct = activeSlot
            ? (typeof activeSlot.pct === "number" ? Math.round(activeSlot.pct) : (activeSlot.total > 0 ? Math.round((activeSlot.downloaded / activeSlot.total) * 100) : 0))
            : (state.rgg.dl_phase ? null : (st.total ? Math.round(((st.done || 0) / st.total) * 100) : 0));
        const label = activeSlot
            ? `${activeSlot.status}: ${activeSlot.filename}`
            : (state.rgg.dl_phase || `Downloading ${st.done || 0}/${st.total || 0}`);
        items.push({ label, pct, sub: `${st.done || 0}/${st.total || 0}`, view: "downloads" });
    }
    if (state.rgg && state.rgg.analyzing) {
        items.push({ label: state.rgg.analysis_status || "Indexing sources...", pct: null, sub: "Scraping", view: "setup" });
    }
    if (state.rgg && state.rgg.gg_scanning) {
        items.push({ label: state.rgg.gg_status || "Scanning directories...", pct: null, sub: "Groups", view: "groups" });
    }
    if (state.ftp && state.ftp.active_job && state.ftp.active_job.running) {
        const f = state.ftp.active_job;
        items.push({ label: f.current_file ? `FTP: ${f.current_file}` : "Console FTP transfer...", pct: Math.round(f.pct || 0), sub: `${Math.round(f.pct || 0)}%`, view: "ftp" });
    }
    if (_neonUpdaterState === "downloading") {
        const pct = Math.round(_neonUpdaterInfo.percent || 0);
        items.push({ label: "Downloading App Update", pct, sub: `${pct}%`, view: "setup" });
    }
    if (!items.length) {
        dock.classList.remove("open");
        return;
    }
    dock.classList.add("open");
    dock.onclick = () => switchView(items[0].view);
    dock.innerHTML = `
        <div class="job-dock-head"><span>Active Jobs (${items.length})</span><span style="opacity:0.65;">Open</span></div>
        ${items.map(it => `
            <div class="job-dock-row">
                <div class="job-dock-label">
                    <span class="job-dock-name">${esc(it.label)}</span>
                    <span class="job-dock-pct">${esc(it.sub)}</span>
                </div>
                <div class="mini-progress-track">
                    <div class="mini-progress-fill ${it.pct === null ? "indet" : ""}" style="width:${it.pct === null ? 45 : Math.max(2, Math.min(100, it.pct))}%"></div>
                </div>
            </div>
        `).join("")}
    `;
}

document.addEventListener("DOMContentLoaded", () => {
    loadState(true);
    connectSSE();
    setInterval(() => loadState(false), 5000);
});
