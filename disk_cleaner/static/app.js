"use strict";
/* Disk Cleaner screens. Plain JS, no libraries: everything works offline. */

// ---------------------------------------------------------------- shared screen pieces
const pathCell = (p) => el("span", { title: p }, p);
function sizeCell(size, max) {
  return el("div", {}, fmtBytes(size),
    max ? el("div", { class: "sizebar" }, el("span", { style: { width: `${Math.max(1, (size / max) * 100)}%` } })) : null);
}
function openFolder(path) {
  api("/api/open", { path }).catch((e) => toast(e.message));
}
function rowActions(path, size, label, extra = {}) {
  return [
    button({ variant: "small", title: "Show in file manager", onclick: () => openFolder(path) }, "Open"),
    button({ variant: "small", title: "Move to Trash",
      onclick: () => confirmDelete([{ path, size, label, ...extra }], "trash") }, "Trash"),
  ];
}

// ---------------------------------------------------------------- delete and undo
function confirmDelete(items, mode) {
  if (!items.length) return;
  const total = items.reduce((a, s) => a + (s.size || 0), 0);
  const permanent = mode === "permanent";
  dialog({
    title: permanent ? "Delete permanently?" : "Move to Trash?",
    confirmLabel: permanent ? "Delete permanently" : "Move to Trash",
    variant: permanent ? "danger" : "primary",
    typeDelete: items.some((i) => i.warn) || total > 10 * 1024 ** 3 || permanent && items.length > 50,
    body: [
      el("div", {}, `${items.length} item${items.length > 1 ? "s" : ""} · ${fmtBytes(total)}`),
      el("ul", {}, items.slice(0, 200).map((i) => el("li", {}, i.path, i.warn ? badge(` ${i.warn}`, "warn") : null)),
        items.length > 200 ? el("li", {}, `…and ${items.length - 200} more`) : null),
      permanent
        ? el("div", { class: "notice" }, "This cannot be undone. The files are removed immediately and the space is freed.")
        : el("div", { class: "muted" }, "You can undo this, or restore later from the Trash screen. Space is freed only when the Trash is emptied."),
    ],
    onConfirm: async (confirm) => {
      const res = await api("/api/delete", { paths: items.map((i) => i.path), mode, confirm });
      for (const i of items) selection.delete(i.path);
      renderSelbar();
      const failed = res.results.filter((r) => !r.ok);
      const ids = res.results.map((r) => r.trash_id).filter(Boolean);
      const done = permanent ? `Deleted · ${fmtBytes(res.freed)} freed` : `Moved to Trash · ${fmtBytes(res.freed)}`;
      toast(failed.length ? `${failed.length} failed: ${failed[0].error}` : done,
        { ms: ids.length ? 10000 : 6000, action: ids.length ? { label: "Undo", run: () => undoTrash(ids) } : null });
      refresh();
    },
  });
}
async function undoTrash(ids) {
  try {
    const res = await api("/api/trash/restore", { ids });
    const failed = res.results.filter((r) => !r.ok);
    toast(failed.length ? `${failed.length} could not be restored: ${failed[0].error} Try the Trash screen.`
      : `Restored ${ids.length} item(s). Rescanning to update the lists…`, 6000);
    // The saved scan dropped these items when they were deleted; a rescan lists them again.
    if (failed.length < ids.length) await api("/api/scan", {});
    pollStatus();
  } catch (e) { toast(e.message, 8000); }
}

// ---------------------------------------------------------------- navigation
// [screen, label, icon path, owner kinds whose size is shown beside it]
const NAV = [
  ["Home", [
    ["overview", "Overview", "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 3v9h9"],
    ["advisor", "AI Advisor", "M12 3l2 6 6 2-6 2-2 8-2-8-6-2 6-2z"]]],
  ["Explore", [
    ["explorer", "Explorer", "M3 6h6l2 2h10v11H3z"],
    ["apps", "Applications", "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z"],
    ["files", "Your Files", "M6 3h8l4 4v14H6zM14 3v4h4", ["user"]],
    ["dups", "Duplicates", "M8 8h12v12H8zM4 16V4h12"]]],
  ["Developer", [
    ["envs", "Environments", "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5", ["venv", "conda_env", "node_modules"]],
    ["libs", "Libraries", "M5 4v16M9 4v16M13 5l5 15", ["pylib", "lang_lib"]],
    ["toolchains", "Compilers", "M8 8l-4 4 4 4M16 8l4 4-4 4", ["toolchain"]],
    ["models", "AI Models", "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4", ["model"]]]],
  ["Clean up", [
    ["caches", "Caches & Junk", "M4 20l6-6M14 4l6 6-7 7-6-6z", ["cache", "build", "logs", "temp"]],
    ["trash", "Trash", "M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14", ["trash"]]]],
  ["App", [
    ["history", "History", "M3 12a9 9 0 1 0 3-7M3 3v5h5M12 8v5l3 2"],
    ["settings", "Settings", "M4 7h16M4 17h16M9 4v6M15 14v6"]]],
];
const SCREENS = NAV.flatMap(([, items]) => items);
const state = { screen: "overview", params: {}, status: null, summary: null, sizes: {}, theme: "auto" };

function go(screen, params = {}) {
  state.screen = screen;
  state.params = params;
  renderNav();
  render();
}
function renderNav() {
  const size = (kinds) => (kinds || []).reduce((a, k) => a + (state.sizes[k] || 0), 0);
  $("#nav").replaceChildren(...NAV.flatMap(([group, items]) => [
    el("div", { class: "nav-group" }, group),
    ...items.map(([key, label, icon, kinds]) => el("button", {
      "aria-current": state.screen === key ? "page" : null, onclick: () => go(key) },
    svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: icon })),
    el("span", { class: "name" }, label),
    size(kinds) ? el("span", { class: "count" }, fmtBytes(size(kinds))) : null))]));
}
async function loadNavSizes() {
  if (!state.status.has_scan) return;
  try {
    const s = await api("/api/summary");
    state.sizes = Object.fromEntries(s.by_owner.map((o) => [o.key, o.bytes]));
    renderNav();
  } catch (e) { /* sizes are a hint only */ }
}

// ---------------------------------------------------------------- theme
const THEMES = { auto: "Auto", light: "Light", dark: "Dark" };
function applyTheme(theme) {
  state.theme = THEMES[theme] ? theme : "auto";
  document.documentElement.dataset.theme = state.theme;
  const btn = $("#theme");
  btn.textContent = `Theme: ${THEMES[state.theme]}`;
  btn.title = "Switch between Auto (follow the desktop), Light and Dark";
}
async function cycleTheme() {
  const keys = Object.keys(THEMES);
  const next = keys[(keys.indexOf(state.theme) + 1) % keys.length];
  applyTheme(next);
  try { await api("/api/settings", { theme: next }); }
  catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- search (Ctrl+K)
const search = { hits: [], active: 0, seq: 0, timer: null };
function closeSearch() {
  clearTimeout(search.timer);
  search.seq++;  // drop answers still on their way
  $("#search-results").hidden = true;
  $("#search").setAttribute("aria-expanded", "false");
}
function pickHit(hit) {
  closeSearch();
  $("#search").value = "";
  $("#search").blur();
  hit.open();
}
function drawHits() {
  const box = $("#search-results");
  box.replaceChildren(...(search.hits.length ? search.hits.map((h, i) => el("button", {
    type: "button", role: "option", class: i === search.active ? "active" : "", "aria-selected": i === search.active ? "true" : "false",
    title: h.title || h.label, onmousedown: (e) => e.preventDefault(), onclick: () => pickHit(h) },
  el("span", { class: "what" }, h.label), el("span", { class: "muted" }, h.note))) : [el("div", { class: "empty" }, "No matches.")]));
  box.hidden = false;
  $("#search").setAttribute("aria-expanded", "true");
  box.querySelector(".active")?.scrollIntoView({ block: "nearest" });
}
function onSearchInput() {
  const q = $("#search").value.trim();
  if (!q) return closeSearch();
  clearTimeout(search.timer);
  const seq = ++search.seq;
  search.hits = SCREENS.filter(([, label]) => label.toLowerCase().includes(q.toLowerCase()))
    .map(([key, label]) => ({ label, note: "Screen", open: () => go(key) }));
  search.active = 0;
  drawHits();
  if (q.length < 2 || !state.status?.has_scan) return;
  search.timer = setTimeout(async () => {
    const r = await api("/api/files?" + new URLSearchParams({ q, limit: 8 })).catch(() => null);
    if (!r || seq !== search.seq) return;
    search.hits.push(...r.rows.map((f) => ({ label: f.name, title: f.path, note: fmtBytes(f.size),
      open: () => go("files", { q: f.path }) })));
    drawHits();
  }, 200);
}
function onSearchKey(e) {
  if (e.key === "Escape") { closeSearch(); e.target.blur(); return; }
  if ($("#search-results").hidden || !search.hits.length) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    search.active = (search.active + (e.key === "ArrowDown" ? 1 : -1) + search.hits.length) % search.hits.length;
    drawHits();
  } else if (e.key === "Enter") {
    e.preventDefault();
    pickHit(search.hits[search.active]);
  }
}
function initShell() {
  applyTheme("auto");
  $("#theme").onclick = cycleTheme;
  $("#smart").onclick = () => go("smart");
  $("#search").oninput = onSearchInput;
  $("#search").onfocus = onSearchInput;
  $("#search").onkeydown = onSearchKey;
  $("#search").onblur = closeSearch;
  addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && $("#modal").hidden) {
      e.preventDefault();
      $("#search").focus();
      $("#search").select();
    }
  });
}

async function render() {
  const main = $("#main");
  tip.hide();
  if (!state.status) return;
  if (!state.status.has_scan) {
    main.replaceChildren(el("h1", {}, "Welcome"),
      el("p", { class: "sub" }, "No scan yet. The first scan looks at the whole system and takes about a minute."),
      state.status.scanning ? el("p", {}, "Scanning…") : button({ variant: "primary", onclick: startScan }, "Scan now"));
    return;
  }
  const fn = RENDERERS[state.screen];
  try {
    const node = await fn(state.params);
    main.replaceChildren(node);
  } catch (e) {
    main.replaceChildren(el("div", { class: "empty" }, `Could not load this screen: ${e.message}`));
  }
}
function refresh() { pollStatus(); }

// ---------------------------------------------------------------- scan status
async function startScan() {
  try { await api("/api/scan", {}); toast("Scan started"); pollStatus(); }
  catch (e) { toast(e.message); }
}
// The top-bar search survives re-renders, so only fields inside the screen count.
const isTyping = () => document.activeElement?.matches?.("#main input[type=search], #main textarea");
let lastScanSeen = null;
let lastVersion = null;
async function pollStatus() {
  clearTimeout(pollStatus.timer);
  try {
    const st = await api("/api/status");
    const first = state.status == null;
    state.status = st;
    if (st.theme !== state.theme) applyTheme(st.theme);
    renderScanBox();
    // Re-render the open screen whenever anything changed: a scan, a delete, an uninstall, an AI review.
    if (first || st.last_scan !== lastScanSeen || st.version !== lastVersion) {
      lastScanSeen = st.last_scan;
      lastVersion = st.version;
      loadNavSizes();
      if (!first && isTyping()) {
        pollStatus.pending = true;  // don't wipe what the user is typing; refresh on next poll
      } else {
        pollStatus.pending = false;
        render();
      }
    } else if (pollStatus.pending && !isTyping()) {
      pollStatus.pending = false;
      render();
    }
  } catch (e) { /* server going away */ }
  const busy = state.status && (state.status.scanning || state.status.service_scanning);
  pollStatus.timer = setTimeout(pollStatus, busy ? 1000 : 4000);
}
function renderScanBox() {
  const st = state.status;
  const box = $("#scan-box");
  const pill = $("#scan-pill");
  if (st.scanning) {
    const p = st.progress;
    pill.replaceChildren(
      el("span", { class: "progress-text", title: p.current },
        `${p.phase === "saving" ? "Saving…" : "Scanning…"} ${fmtNum(p.files)} files · ${fmtBytes(p.bytes)}`),
      button({ onclick: () => api("/api/scan/cancel", {}) }, "Cancel"));
    box.replaceChildren(...[
      st.auto?.last_reason && Date.now() / 1000 - st.auto.last_auto < 300 ? el("div", {}, `Automatic: ${st.auto.last_reason}`) : null,
      el("div", { class: "progress-text" }, `${fmtNum(p.dirs)} folders`),
      el("div", { title: p.current, style: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" } }, p.current)].filter(Boolean));
    return;
  }
  pill.replaceChildren(button({ variant: "primary", disabled: st.service_scanning, onclick: startScan }, "Rescan"));
  const auto = st.auto;
  box.replaceChildren(...[
    el("div", {}, st.last_scan ? `Last scan: ${fmtAge(st.last_scan)}` : "Not scanned yet"),
    auto ? el("div", { title: auto.watching.join("\n") }, auto.enabled
      ? `Auto-scan on · watching ${auto.watching.length} folders${auto.pending ? " · changes seen" : ""}` : "Auto-scan off") : null,
    st.service_scanning ? el("div", {}, "Background scan running…") : null,
    st.error ? el("div", { class: "notice" }, st.error) : null].filter(Boolean));
}

const RENDERERS = { overview: renderOverview, advisor: renderAdvisor, apps: renderApps, explorer: renderExplorer, files: renderFiles, dups: renderDups, envs: renderEnvs, libs: renderLibs,
  toolchains: renderToolchains, models: renderModels, caches: renderCaches, trash: renderTrash, history: renderHistory,
  settings: renderSettings, smart: renderSmartClean };

// ---------------------------------------------------------------- start
initShell();
renderNav();
pollStatus();
