"use strict";
/* Disk Cleaner UI. Plain JS, no libraries: everything works offline. */

const TOKEN = new URLSearchParams(location.search).get("token") || "";
const $ = (sel, root = document) => root.querySelector(sel);

// ---------------------------------------------------------------- utilities
async function api(path, body) {
  const opts = { headers: { "X-Token": TOKEN } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function fmtBytes(n) {
  if (n == null) return "–";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (Math.abs(n) >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return i === 0 ? `${n} B` : `${n.toFixed(n >= 100 ? 0 : 1)} ${units[i]}`;
}
const fmtNum = (n) => (n ?? 0).toLocaleString();
const fmtPct = (x) => (x >= 0.1 ? Math.round(x * 100) : (x * 100).toFixed(1)) + "%";
function fmtAge(ts) {
  if (!ts) return "–";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  for (const [u, n] of [["year", 31536000], ["month", 2592000], ["day", 86400], ["hour", 3600], ["minute", 60]]) {
    if (s >= n) { const v = Math.floor(s / n); return `${v} ${u}${v > 1 ? "s" : ""} ago`; }
  }
  return "";
}
const fmtDate = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString() : "–");

/** Tiny DOM builder: el("div", {class: "x", onclick: fn}, child, "text") */
function el(tag, attrs = {}, ...children) {
  const node = document.createElementNS(
    attrs.svg ? "http://www.w3.org/2000/svg" : "http://www.w3.org/1999/xhtml", tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "svg" || v == null || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}
const svg = (tag, attrs = {}, ...children) => el(tag, { ...attrs, svg: true }, ...children);

function toast(msg, ms = 3500) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), ms);
}

// ---------------------------------------------------------------- tooltip
const tip = {
  show(evt, html) {
    const t = $("#tooltip");
    t.replaceChildren(...html);
    t.hidden = false;
    this.move(evt);
  },
  move(evt) {
    const t = $("#tooltip");
    const x = Math.min(evt.clientX + 14, innerWidth - t.offsetWidth - 8);
    const y = Math.min(evt.clientY + 14, innerHeight - t.offsetHeight - 8);
    t.style.left = x + "px";
    t.style.top = y + "px";
  },
  hide() { $("#tooltip").hidden = true; },
};

// ---------------------------------------------------------------- donut chart
const SERIES = 8;
/**
 * slices: [{key, label, value, sub?}]; max 7 named slices + "Other".
 * opts: {centerLabel, onSelect(slice)}
 */
function donut(slices, opts = {}) {
  const total = slices.reduce((a, s) => a + s.value, 0);
  let shown = slices.filter((s) => s.value > 0);
  if (shown.length > SERIES) {
    const keep = shown.slice(0, SERIES - 1);
    const rest = shown.slice(SERIES - 1);
    keep.push({ key: "__other", label: `Other (${rest.length})`, value: rest.reduce((a, s) => a + s.value, 0),
      other: true, members: rest });
    shown = keep;
  }
  const color = (i, s) => (s.other ? "var(--other)" : `var(--series-${i + 1})`);
  const R = 96, r = 62, C = 110;
  const g = svg("g");
  const root = el("div", { class: "donut-wrap" });
  const chart = el("div", { class: "donut" });
  const legend = el("div", { class: "legend", role: "list" });
  const paths = [], rows = [];

  const highlight = (i) => {
    chart.classList.toggle("dim", i != null);
    paths.forEach((p, j) => p.classList.toggle("hot", j === i));
    rows.forEach((b, j) => b.classList.toggle("hot", j === i));
  };
  const tipFor = (s) => [el("b", {}, s.label), `${fmtBytes(s.value)} · ${fmtPct(s.value / total)}`,
    s.sub ? el("div", { class: "muted" }, s.sub) : null,
    s.other ? el("div", { class: "muted" }, s.members.map((m) => m.label).join(", ")) : null];

  let angle = -Math.PI / 2;
  shown.forEach((s, i) => {
    const frac = total ? s.value / total : 0;
    const a0 = angle, a1 = angle + frac * Math.PI * 2;
    angle = a1;
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const p = (rad, a) => `${C + rad * Math.cos(a)} ${C + rad * Math.sin(a)}`;
    const d = frac >= 0.9999
      ? `M ${C} ${C - R} A ${R} ${R} 0 1 1 ${C - 0.01} ${C - R} L ${C - 0.01} ${C - r} A ${r} ${r} 0 1 0 ${C} ${C - r} Z`
      : `M ${p(R, a0)} A ${R} ${R} 0 ${large} 1 ${p(R, a1)} L ${p(r, a1)} A ${r} ${r} 0 ${large} 0 ${p(r, a0)} Z`;
    const path = svg("path", {
      d, fill: color(i, s), stroke: "var(--surface-1)", "stroke-width": 2,
      onmouseenter: (e) => { highlight(i); tip.show(e, tipFor(s)); },
      onmousemove: (e) => tip.move(e),
      onmouseleave: () => { highlight(null); tip.hide(); },
      onclick: () => opts.onSelect && opts.onSelect(s),
    });
    paths.push(path);
    g.append(path);
    const row = el("button", {
      role: "listitem", title: s.label,
      onmouseenter: () => highlight(i), onmouseleave: () => highlight(null),
      onclick: () => opts.onSelect && opts.onSelect(s),
    }, el("span", { class: "sw", style: { background: color(i, s) } }), el("span", { class: "name" }, s.label),
    el("span", { class: "num" }, fmtBytes(s.value)), el("span", { class: "num muted" }, fmtPct(total ? s.value / total : 0)));
    rows.push(row);
    legend.append(row);
  });
  g.append(
    svg("text", { x: C, y: C, "text-anchor": "middle", class: "center-value" }, fmtBytes(total)),
    svg("text", { x: C, y: C + 16, "text-anchor": "middle", class: "center-label" }, opts.centerLabel || "total"));
  chart.append(svg("svg", { viewBox: "0 0 220 220", role: "img", "aria-label": opts.centerLabel || "chart" }, g));
  root.append(chart, legend);
  return root;
}

// ---------------------------------------------------------------- selection
const selection = new Map(); // path -> {path, size, label, warn}

function toggleSelect(item, on) {
  if (on) selection.set(item.path, item);
  else selection.delete(item.path);
  renderSelbar();
}
function clearSelection() {
  selection.clear();
  document.querySelectorAll("input.sel").forEach((c) => (c.checked = false));
  renderSelbar();
}
function renderSelbar() {
  const bar = $("#selbar");
  if (!selection.size) { bar.hidden = true; return; }
  const total = [...selection.values()].reduce((a, s) => a + (s.size || 0), 0);
  bar.hidden = false;
  bar.replaceChildren(
    el("strong", {}, `${selection.size} selected · ${fmtBytes(total)}`),
    el("span", { class: "grow" }),
    el("button", { class: "btn", onclick: clearSelection }, "Clear"),
    el("button", { class: "btn primary", onclick: () => confirmDelete([...selection.values()], "trash") }, "Move to Trash"),
    el("button", { class: "btn danger", onclick: () => confirmDelete([...selection.values()], "permanent") }, "Delete permanently"));
}

// ---------------------------------------------------------------- tables
/**
 * columns: [{key, label, cls, width, render(row), sort}], rows: [...]
 * opts: {select: row => item|null, empty, actions(row)}
 */
function table(columns, rows, opts = {}) {
  if (!rows.length) return el("div", { class: "empty" }, opts.empty || "Nothing here.");
  const head = el("tr", {},
    opts.select ? el("th", { class: "check" }) : null,
    columns.map((c) => el("th", { class: c.cls || "", style: c.width ? { width: c.width } : null }, c.label)),
    opts.actions ? el("th", { style: { width: opts.actionsWidth || "150px" } }) : null);
  const body = el("tbody");
  for (const row of rows) {
    const item = opts.select ? opts.select(row) : null;
    body.append(el("tr", {},
      opts.select ? el("td", { class: "check" }, item ? el("input", {
        type: "checkbox", class: "sel", checked: selection.has(item.path), "aria-label": "Select",
        onchange: (e) => toggleSelect(item, e.target.checked) }) : null) : null,
      columns.map((c) => el("td", { class: c.cls || "" }, c.render ? c.render(row) : row[c.key])),
      opts.actions ? el("td", { class: "actions" }, opts.actions(row)) : null));
  }
  return el("table", {}, el("thead", {}, head), body);
}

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
    el("button", { class: "btn small", title: "Show in file manager", onclick: () => openFolder(path) }, "Open"), " ",
    el("button", { class: "btn small", title: "Move to Trash",
      onclick: () => confirmDelete([{ path, size, label, ...extra }], "trash") }, "Trash"),
  ];
}

// ---------------------------------------------------------------- modal + delete
function modal(...content) {
  const back = $("#modal");
  const box = el("div", { class: "modal", role: "dialog", "aria-modal": "true" }, ...content);
  back.replaceChildren(box);
  back.hidden = false;
  const close = () => { back.hidden = true; back.replaceChildren(); };
  back.onclick = (e) => { if (e.target === back) close(); };
  return close;
}

function confirmDelete(items, mode) {
  if (!items.length) return;
  const total = items.reduce((a, s) => a + (s.size || 0), 0);
  const risky = items.some((i) => i.warn) || total > 10 * 1024 ** 3 || mode === "permanent" && items.length > 50;
  const input = risky ? el("input", { placeholder: "Type DELETE to confirm", "aria-label": "Confirmation" }) : null;
  const permanent = mode === "permanent";
  const close = modal(
    el("h2", {}, permanent ? "Delete permanently?" : "Move to Trash?"),
    el("div", {}, `${items.length} item${items.length > 1 ? "s" : ""} · ${fmtBytes(total)}`),
    el("ul", {}, items.slice(0, 200).map((i) => el("li", {}, i.path, i.warn ? el("span", { class: "badge warn" }, ` ${i.warn}`) : null)),
      items.length > 200 ? el("li", {}, `…and ${items.length - 200} more`) : null),
    permanent
      ? el("div", { class: "notice" }, "This cannot be undone. The files are removed immediately and the space is freed.")
      : el("div", { class: "muted" }, "You can restore these from the Trash screen. Space is freed only when the Trash is emptied."),
    input,
    el("div", { class: "buttons" },
      el("button", { class: "btn", onclick: () => close() }, "Cancel"),
      el("button", {
        class: permanent ? "btn danger" : "btn primary",
        onclick: async (e) => {
          if (input && input.value.trim() !== "DELETE") { input.focus(); return; }
          e.target.disabled = true;
          try {
            const res = await api("/api/delete", { paths: items.map((i) => i.path), mode, confirm: input ? "DELETE" : "" });
            close();
            for (const i of items) selection.delete(i.path);
            renderSelbar();
            const failed = res.results.filter((r) => !r.ok);
            toast(failed.length ? `${failed.length} failed: ${failed[0].error}`
              : permanent ? `Deleted · ${fmtBytes(res.freed)} freed` : `Moved to Trash · ${fmtBytes(res.freed)}`, 6000);
            refresh();
          } catch (err) { e.target.disabled = false; toast(err.message); }
        },
      }, permanent ? "Delete permanently" : "Move to Trash")));
  if (input) input.focus();
}

// ---------------------------------------------------------------- navigation
const SCREENS = [
  ["overview", "Overview"],
  ["advisor", "AI Advisor"],
  ["explorer", "Explorer"],
  ["apps", "Applications"],
  ["files", "Your Files"],
  ["dups", "Duplicates"],
  ["envs", "Environments"],
  ["libs", "Libraries"],
  ["toolchains", "Compilers & Interpreters"],
  ["models", "AI Models"],
  ["caches", "Caches & Junk"],
  ["trash", "Trash"],
  ["history", "History"],
  ["settings", "Settings"],
];
const state = { screen: "overview", params: {}, status: null, summary: null };

function go(screen, params = {}) {
  state.screen = screen;
  state.params = params;
  renderNav();
  render();
}
function renderNav() {
  $("#nav").replaceChildren(...SCREENS.map(([key, label]) => el("button", {
    "aria-current": state.screen === key ? "page" : null, onclick: () => go(key) }, el("span", {}, label))));
}

async function render() {
  const main = $("#main");
  tip.hide();
  if (!state.status) return;
  if (!state.status.has_scan) {
    main.replaceChildren(el("h1", {}, "Welcome"),
      el("p", { class: "sub" }, "No scan yet. The first scan looks at the whole system and takes about a minute."),
      state.status.scanning ? el("p", {}, "Scanning…") : el("button", { class: "btn primary", onclick: startScan }, "Scan now"));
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
let lastScanSeen = null;
let lastVersion = null;
async function pollStatus() {
  clearTimeout(pollStatus.timer);
  try {
    const st = await api("/api/status");
    const first = state.status == null;
    state.status = st;
    renderScanBox();
    // Re-render the open screen whenever anything changed: a scan, a delete, an uninstall, an AI review.
    if (first || st.last_scan !== lastScanSeen || st.version !== lastVersion) {
      lastScanSeen = st.last_scan;
      lastVersion = st.version;
      if (!first && document.activeElement?.matches?.("input[type=search], textarea")) {
        pollStatus.pending = true;  // don't wipe what the user is typing; refresh on next poll
      } else {
        pollStatus.pending = false;
        render();
      }
    } else if (pollStatus.pending && !document.activeElement?.matches?.("input[type=search], textarea")) {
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
  if (st.scanning) {
    const p = st.progress;
    box.replaceChildren(
      el("div", {}, el("strong", {}, p.phase === "saving" ? "Saving…" : "Scanning…"),
      st.auto?.last_reason && Date.now() / 1000 - st.auto.last_auto < 300 ? el("div", {}, `Automatic: ${st.auto.last_reason}`) : null),
      el("div", { class: "progress-text" }, `${fmtNum(p.dirs)} folders · ${fmtNum(p.files)} files · ${fmtBytes(p.bytes)}`),
      el("div", { class: "muted", title: p.current, style: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" } }, p.current),
      el("button", { class: "btn small", onclick: () => api("/api/scan/cancel", {}) }, "Cancel"));
    return;
  }
  const auto = st.auto;
  box.replaceChildren(...[
    el("div", {}, st.last_scan ? `Last scan: ${fmtAge(st.last_scan)}` : "Not scanned yet"),
    auto ? el("div", { title: auto.watching.join("\n") }, auto.enabled
      ? `Auto-scan on · watching ${auto.watching.length} folders${auto.pending ? " · changes seen" : ""}` : "Auto-scan off") : null,
    st.service_scanning ? el("div", {}, "Background scan running…") : null,
    st.error ? el("div", { class: "notice" }, st.error) : null,
    el("button", { class: "btn primary", disabled: st.service_scanning, onclick: startScan }, "Rescan now")].filter(Boolean));
}

// ---------------------------------------------------------------- Overview
async function renderOverview() {
  const s = await api("/api/summary");
  state.summary = s;
  const mounts = s.mounts.map((m) => {
    const pct = m.used / m.total;
    return el("div", { class: "disk" },
      el("div", { class: "row" }, el("strong", {}, m.path), el("span", { class: "muted" },
        `${fmtBytes(m.used)} used of ${fmtBytes(m.total)} · `, el("strong", {}, `${fmtBytes(m.free)} free`))),
      el("div", { class: `bar ${pct > 0.85 ? "warn" : ""}` }, el("span", { style: { width: `${pct * 100}%` } })));
  });
  const q = s.quick;
  const tiles = [
    ["Caches", q.cache, "caches", "Safe to clear; apps re-download what they need"],
    ["Build output & bytecode", q.build, "caches", "__pycache__, build folders, tool caches"],
    ["Trash", q.trash, "trash", "Freed only when emptied"],
    [`Virtual envs (${q.venvs.count})`, q.venvs.bytes, "envs", "Python venvs and conda envs"],
    ["node_modules", q.node_modules, "envs", "Reinstallable with npm install"],
    ["Logs", q.logs, "caches", "/var/log and similar"],
  ].map(([label, value, screen, hint]) => el("button", { class: "card tile", title: hint, onclick: () => go(screen) },
    el("span", { class: "value" }, fmtBytes(value)), el("span", { class: "label" }, label)));

  const maxItem = s.top_items[0]?.size || 1;
  const maxFile = s.top_files[0]?.size || 1;
  return el("div", {},
    el("h1", {}, "Overview"),
    el("p", { class: "sub" }, `Scanned ${fmtNum(s.scan.file_count)} files in ${fmtNum(s.scan.dir_count)} folders · `,
      `${fmtBytes(s.scan.total_size)} counted · last scan ${fmtAge(s.scan.finished)}`,
      s.scan.freed ? ` · ${fmtBytes(s.scan.freed)} cleaned since` : "",
      s.scan.unreadable_count ? ` · ${fmtNum(s.scan.unreadable_count)} folders need administrator access` : ""),
    el("div", { class: "card", style: { marginBottom: "16px" } }, mounts),
    el("div", { class: "grid two", style: { marginBottom: "16px" } },
      el("div", { class: "card" }, el("h2", {}, "What is using space"),
        donut(s.by_owner.map((o) => ({ key: o.key, label: o.label, value: o.bytes }))
          , { centerLabel: "on disk", onSelect: (sl) => go(OWNER_SCREEN[sl.key] || "explorer") })),
      el("div", { class: "card" }, el("h2", {}, "Your files by type"),
        donut(s.by_type.map((t) => ({ key: t.key, label: t.label, value: t.bytes, sub: `${fmtNum(t.count)} files` })),
          { centerLabel: "your files", onSelect: (sl) => go("files", { category: sl.key === "__other" ? "" : sl.key }) }))),
    el("div", { class: "grid four", style: { marginBottom: "16px" } }, tiles),
    el("div", { class: "grid" },
      el("div", { class: "card" }, el("h2", {}, "Biggest folders & libraries"),
        table([
          { label: "Name", width: "28%", cls: "name", render: (r) => el("span", { title: r.path }, r.label) },
          { label: "Location", cls: "path", render: (r) => pathCell(r.path) },
          { label: "Type", width: "190px", render: (r) => el("span", { class: "badge" }, r.kind_label) },
          { label: "Size", cls: "num", width: "100px", render: (r) => sizeCell(r.size, maxItem) },
        ], s.top_items, { select: (r) => ({ path: r.path, size: r.size, label: r.label }),
          actions: (r) => rowActions(r.path, r.size, r.label) })),
      el("div", { class: "card" }, el("h2", {}, "Biggest files"),
        table([
          { label: "File", cls: "path", render: (r) => pathCell(r.path) },
          { label: "Type", width: "190px", render: (r) => el("span", { class: "badge" }, r.owner === "user" ? r.category_label : r.owner_label) },
          { label: "Size", cls: "num", width: "100px", render: (r) => sizeCell(r.size, maxFile) },
        ], s.top_files, { select: (r) => ({ path: r.path, size: r.size }), actions: (r) => rowActions(r.path, r.size) }))));
}

// ---------------------------------------------------------------- AI Advisor
async function askAi(folder) {
  try {
    await api("/api/ai/review", folder ? { folder } : {});
    toast(folder ? "Asking the AI about this folder…" : "AI review started…");
    go("advisor");
  } catch (e) { toast(e.message, 8000); }
}
const fmtTime = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

async function renderAdvisor(params) {
  const st = await api("/api/ai/status");
  const reports = (await api("/api/ai/reports")).items;
  const wanted = params.id || st.last_id;
  const report = wanted ? await api(`/api/ai/report?id=${encodeURIComponent(wanted)}`).catch(() => st.latest) : st.latest;
  if (st.running) setTimeout(() => state.screen === "advisor" && render(), 2000);

  const b = st.budget;
  const canAsk = st.key_found && st.settings.enabled && !st.running && b.left > 0;
  const picker = reports.length > 1 ? el("select", { "aria-label": "Past reports",
    onchange: (e) => go("advisor", { id: e.target.value }) }, reports.map((r) => el("option", {
      value: r.id, selected: report && r.id === report.id },
    `${fmtTime(r.created)} · ${r.kind === "folder" ? "folder" : r.kind}${r.count ? ` · ${r.count} suggestions` : ""}`))) : null;

  const notices = [
    !st.key_found ? el("div", { class: "notice" }, "No Gemini API key found. Add ", el("code", {}, "GEMINI_API_KEY=…"),
      " to the .env file in the app folder, then reopen this screen.") : null,
    !st.settings.enabled ? el("div", { class: "notice" }, "The AI Advisor is turned off in Settings.") : null,
    st.error ? el("div", { class: "notice" }, st.error) : null,
    b.left <= 0 ? el("div", { class: "notice" }, `Today's AI requests are used up. They reset ${fmtTime(b.resets_at)}.`) : null,
  ].filter(Boolean);

  const head = el("div", {},
    el("h1", {}, "AI Advisor"),
    el("p", { class: "sub" }, `${st.settings.model} · ${b.used} / ${b.cap} requests used today · `,
      st.settings.auto_review ? "reviews automatically after the daily background scan" : "daily review off",
      ". Only names, sizes and dates are sent, never file contents."),
    el("div", { class: "toolbar" },
      el("button", { class: "btn primary", disabled: !canAsk, onclick: () => askAi(), title: "Uses 1–3 requests" },
        st.running ? "Reviewing…" : "Ask again"),
      picker, el("span", { style: { flex: 1 } }),
      report ? el("span", { class: "muted" }, `Report from ${fmtTime(report.created)}`) : null),
    notices.length ? el("div", { style: { display: "grid", gap: "8px", marginBottom: "16px" } }, notices) : null);

  if (st.running) {
    head.append(el("div", { class: "card", style: { marginBottom: "16px" } },
      el("strong", {}, st.focus ? `Reviewing ${st.focus}…` : "Reviewing the whole system…"),
      el("div", { class: "muted" }, "Checking candidates locally, then asking Gemini. This takes 10–60 seconds.")));
  }
  if (!report) {
    return el("div", {}, head, el("div", { class: "card" }, el("div", { class: "empty" },
      "No AI review yet. Press “Ask again” to get your first summary and suggestions.")));
  }

  const keepBtn = (s) => el("button", { class: "btn small", title: "Don't suggest this again",
    onclick: async () => { await api("/api/ai/keep", { path: s.path, keep: true }); toast("Won't suggest it again"); render(); } }, "Keep");
  const badges = (s) => el("div", {},
    el("span", { class: `badge ${s.risk === "safe" ? "good" : "warn"}` }, s.risk === "safe" ? "safe" : "caution"), " ",
    el("span", { class: "badge" }, `${s.confidence} confidence`));
  const cols = (max) => [
    { label: "Item", render: (s) => el("div", {}, el("div", { class: "pathline", title: s.path }, el("span", {}, s.path + (s.is_dir ? "/" : ""))),
      el("div", { class: "muted reason", title: s.signals.join("\n") }, s.reason)) },
    { label: "Type", width: "170px", render: (s) => el("span", { class: "badge" }, s.kind) },
    { label: "Assessment", width: "130px", render: badges },
    { label: "Size", cls: "num", width: "100px", render: (s) => sizeCell(s.size, max) },
  ];
  const toTrash = report.suggestions.filter((s) => s.action === "trash");
  const toReview = report.suggestions.filter((s) => s.action === "review");
  const max = Math.max(1, ...report.suggestions.map((s) => s.size));
  const opts = { select: (s) => ({ path: s.path, size: s.size, warn: s.warn }), actionsWidth: "190px",
    actions: (s) => [el("button", { class: "btn small", onclick: () => openFolder(s.path) }, "Open"), " ", keepBtn(s), " ",
      el("button", { class: "btn small", onclick: () => confirmDelete([{ path: s.path, size: s.size, warn: s.warn }], "trash") }, "Trash")] };
  const selectAll = () => { toTrash.forEach((s) => selection.set(s.path, { path: s.path, size: s.size, warn: s.warn })); renderSelbar(); render(); };

  return el("div", {}, head,
    el("div", { class: "card ai-summary", style: { marginBottom: "16px" } },
      el("h2", {}, report.focus ? `About ${report.focus}` : "Today's summary"),
      el("p", {}, report.summary || "No summary."),
      report.highlights.length ? el("ul", {}, report.highlights.map((h) => el("li", {}, h))) : null,
      report.growth?.length ? el("div", {}, el("strong", {}, "Grew since the last review"),
        el("ul", {}, report.growth.map((g) => el("li", {}, `${g.path}: +${fmtBytes(g.grew_by)} (now ${fmtBytes(g.now)})${g.new ? " · new" : ""}`)))) : null),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      el("div", { class: "toolbar" }, el("h2", { style: { margin: 0, flex: 1 } },
        `Suggested to move to Trash · ${fmtBytes(report.trash_bytes)}`),
        toTrash.length ? el("button", { class: "btn small", onclick: selectAll }, "Select all") : null),
      table(cols(max), toTrash, { ...opts, empty: "Nothing the AI is confident about." })),
    el("div", { class: "card", style: { marginBottom: "16px" } }, el("h2", {}, "Worth a look"),
      el("p", { class: "muted" }, "Possibly deletable, but check first: personal files, things in use or with unsaved git work."),
      table(cols(max), toReview, { ...opts, empty: "Nothing to review." })),
    report.apps?.length ? el("div", { class: "card", style: { marginBottom: "16px" } },
      el("h2", {}, "Applications"),
      el("p", { class: "muted" }, "Based on when each app was last opened. Removal is only suggested for apps unused for 2+ months."),
      table([
        { label: "App", cls: "name", render: (a) => el("div", { class: "app-cell" }, appIcon(a.app_id, a.has_icon, a.name),
          el("div", { style: { minWidth: 0 } }, el("div", { class: "app-name" }, a.name, " ",
            el("span", { class: `badge ${a.action === "keep" ? "good" : "warn"}` }, a.action === "keep" ? "keep" : "remove")),
            el("div", { class: "muted reason" }, a.reason))) },
        { label: "Source", width: "110px", render: (a) => el("span", { class: "badge" }, SOURCE_LABEL[a.source] || a.source) },
        { label: "Last opened", width: "120px", render: (a) => (a.last_opened ? fmtAge(a.last_opened) : el("span", { class: "muted", title: "The desktop has no record of opening it" }, "No record")) },
        { label: "Space", cls: "num", width: "100px", render: (a) => fmtBytes(a.size + a.cache_size + a.data_size) },
      ], report.apps, { actionsWidth: "170px", actions: (a) => [
        a.action === "remove" ? el("button", { class: "btn small danger-outline", onclick: () => uninstallModal({ id: a.app_id, name: a.name }) }, "Uninstall") : null, " ",
        el("button", { class: "btn small", title: "Don't suggest this app again", onclick: async () => {
          await api("/api/ai/keep", { app_id: a.app_id, keep: true }); toast("Won't suggest it again"); } }, "Keep")] })) : null,
    report.gone ? el("p", { class: "muted" }, `${report.gone} suggestion(s) hidden: already deleted or uninstalled.`) : null,
    el("p", { class: "muted" }, `${report.candidates} candidates checked locally · ${report.requests} AI request(s)`,
      report.dropped ? ` · ${report.dropped} suggestion(s) dropped by safety checks` : ""),
    st.keep.length ? el("details", { class: "group" }, el("summary", {}, el("strong", {}, `Never suggest (${st.keep.length})`)),
      el("div", {}, table([{ label: "Path", cls: "path", render: (p) => pathCell(p) }], st.keep, {
        actions: (p) => el("button", { class: "btn small", onclick: async () => {
          await api("/api/ai/keep", { path: p, keep: false }); render(); } }, "Remove") }))) : null);
}

// ---------------------------------------------------------------- Explorer
async function renderExplorer(params) {
  const t = await api("/api/tree" + (params.path ? `?path=${encodeURIComponent(params.path)}` : ""));
  const node = t.node;
  const open = (path) => go("explorer", { path });
  const slices = t.children.map((c) => ({
    key: c.path, label: c.name, value: c.size, dir: c,
    sub: c.unit ? `${c.unit.kind_label}${c.unit.detail ? " · " + c.unit.detail : ""}` : `${fmtNum(c.count)} files`,
  }));
  const fileTotal = t.files.reduce((a, f) => a + f.disk, 0) + t.other_files.size;
  if (fileTotal > 0) slices.push({ key: "__files", label: "Files in this folder", value: fileTotal,
    sub: `${fmtNum(t.files.length + t.other_files.count)} files` });
  slices.sort((a, b) => b.value - a.value);

  const max = Math.max(t.children[0]?.size || 0, t.files[0]?.disk || 0, 1);
  const rows = [
    ...t.children.map((c) => ({ ...c, isDir: true })),
    ...t.files.map((f) => ({ ...f, size: f.disk, isDir: false })),
  ].sort((a, b) => b.size - a.size);

  return el("div", {},
    el("h1", {}, node.unit ? node.unit.label : node.name),
    el("div", { class: "crumbs" }, t.crumbs.map((c, i) => [
      i ? el("span", {}, "/") : null,
      el("button", { onclick: () => open(c.path) }, c.name)])),
    el("p", { class: "sub" }, `${fmtBytes(node.size)} · ${fmtNum(node.count)} files · `,
      node.unit ? el("span", { class: "badge" }, node.unit.kind_label) : el("span", { class: "badge" }, node.owner_label),
      node.unit?.detail ? ` ${node.unit.detail}` : "",
      ` · newest change ${fmtAge(node.newest)} · `,
      el("button", { class: "btn small", title: "Uses 1–2 of today's AI requests",
        onclick: () => askAi(node.path) }, "Ask AI about this folder")),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      slices.length ? donut(slices, { centerLabel: node.name, onSelect: (sl) => sl.dir && open(sl.dir.path) })
        : el("div", { class: "empty" }, "Empty folder")),
    el("div", { class: "card" },
      table([
        { label: "Name", cls: "name", render: (r) => r.isDir
          ? el("button", { class: "link", title: r.path, onclick: () => open(r.path) }, `${r.name}/`)
          : el("span", { title: r.path }, r.name) },
        { label: "Kind", width: "240px", render: (r) => r.isDir
          ? (r.unit ? el("span", { class: "badge" }, r.unit.kind_label, r.unit.detail ? ` · ${r.unit.detail}` : "")
            : r.unreadable ? el("span", { class: "badge warn" }, "Needs administrator") : el("span", { class: "muted" }, `${fmtNum(r.count)} files`))
          : el("span", { class: "badge" }, r.owner === "user" ? r.category_label : "file") },
        { label: "Modified", width: "120px", render: (r) => fmtAge(r.isDir ? r.newest : r.mtime) },
        { label: "Size", cls: "num", width: "110px", render: (r) => sizeCell(r.size, max) },
      ], rows, {
        select: (r) => ({ path: r.path, size: r.size, warn: r.warn }),
        actions: (r) => rowActions(r.path, r.size, r.name, { warn: r.warn }),
        empty: "No sub-folders or large files.",
      }),
      t.more_dirs ? el("div", { class: "more muted" }, `…and ${fmtNum(t.more_dirs)} smaller folders`) : null,
      t.other_files.count ? el("div", { class: "more muted" },
        `${fmtNum(t.other_files.count)} more files in this folder (${fmtBytes(t.other_files.size)}) are part of `,
        `${node.owner_label.toLowerCase()} or too small to list.`) : null));
}

// ---------------------------------------------------------------- Applications
const SOURCE_LABEL = { apt: "APT", snap: "Snap", flatpak: "Flatpak", manual: "Installed manually", webapp: "Web app", script: "Install script" };
function appIcon(id, hasIcon, name, size = 32) {
  const fallback = () => el("span", { class: "app-icon placeholder", style: { width: `${size}px`, height: `${size}px` } },
    (name || "?").trim().charAt(0).toUpperCase());
  if (!hasIcon) return fallback();
  const img = el("img", { class: "app-icon", width: size, height: size, alt: "", loading: "lazy",
    src: `/api/apps/icon?id=${encodeURIComponent(id)}&token=${encodeURIComponent(TOKEN)}` });
  img.onerror = () => img.replaceWith(fallback());
  return img;
}
function lastOpened(a, usageKnown) {
  if (a.last_opened) return fmtAge(a.last_opened);
  return usageKnown ? el("span", { class: "muted", title: "The desktop has no record of opening it" }, "No record") : "–";
}

async function pollAppsJob() {
  clearTimeout(pollAppsJob.timer);
  try {
    const job = await api("/api/apps/job");
    if (job.running) { pollAppsJob.timer = setTimeout(pollAppsJob, 1500); if (state.screen === "apps") renderJobBox(job); return; }
    if (job.ok === true) toast(`${job.name}: done${job.errors?.length ? ` (${job.errors.length} file(s) not moved)` : ""}`, 6000);
    else if (job.ok === false) toast(`${job.name}: ${job.error}`, 10000);
    pollStatus();  // every screen picks up the change
  } catch (e) { toast(e.message); }
}
function renderJobBox(job) {
  const box = $("#apps-job");
  if (!box) return;
  box.hidden = !job.running;
  box.replaceChildren(el("strong", {}, `${job.name}: `), job.status || "Working…",
    el("div", { class: "muted" }, "If a password dialog is open, enter your password there (only once per session)."));
}
async function runAppsAction(id, removeData, confirmText) {
  await api("/api/apps/run", { id, remove_data: removeData, confirm: confirmText || "" });
  toast("Started");
  pollAppsJob();
  if (state.screen === "apps") render(); else go("apps");
}

function uninstallModal(app) {
  let removeData = false;
  const body = el("div", { style: { display: "grid", gap: "10px" } }, el("div", { class: "muted" }, "Checking what will be removed…"));
  const go_ = el("button", { class: "btn danger", disabled: true }, "Uninstall");
  const close = modal(el("h2", {}, `Uninstall ${app.name}?`), body,
    el("div", { class: "buttons" }, el("button", { class: "btn", onclick: () => close() }, "Cancel"), go_));
  let input = null, plan = null;
  const load = async () => {
    go_.disabled = true;
    try {
      plan = await api("/api/apps/plan", { id: app.id, remove_data: removeData });
    } catch (e) {
      body.replaceChildren(el("div", { class: "notice" }, e.message));
      return;
    }
    input = plan.confirm ? el("input", { placeholder: "Type DELETE to confirm", "aria-label": "Confirmation" }) : null;
    const dataBox = el("input", { type: "checkbox", checked: removeData, onchange: (e) => { removeData = e.target.checked; load(); } });
    body.replaceChildren(
      el("div", {}, el("strong", {}, plan.source === "apt" ? "Packages removed by apt:" : "Removes:"),
        el("ul", {}, plan.packages.slice(0, 40).map((p) => el("li", {}, p)),
          plan.packages.length > 40 ? el("li", {}, `…and ${plan.packages.length - 40} more`) : null)),
      el("label", {}, dataBox, app.id === "script:ollama" ? " Also delete downloaded models, settings and the 'ollama' system user" : " Also delete its settings and data",
        removeData && plan.data_bytes ? ` (${fmtBytes(plan.data_bytes)}, moved to Trash)` : ""),
      removeData && plan.trash_paths.length ? el("ul", { class: "muted" }, plan.trash_paths.map((p) => el("li", {}, p))) : null,
      plan.warnings.map((w) => el("div", { class: "notice" }, w)),
      app.running ? el("div", { class: "notice" }, `${app.name} is running. Close it first.`) : null,
      plan.needs_password ? el("div", { class: "muted" }, "You'll be asked for your password once; no more passwords until you close the app.")
        : plan.needs_admin ? el("div", { class: "muted" }, "🔓 No password needed: admin actions are unlocked for this session.") : null,
      input);
    go_.disabled = false;
    if (input) input.focus();
  };
  go_.onclick = async () => {
    if (input && input.value.trim() !== "DELETE") { input.focus(); return; }
    go_.disabled = true;
    try { close(); await runAppsAction(app.id, removeData, input ? "DELETE" : ""); }
    catch (e) { toast(e.message, 8000); }
  };
  load();
}

function clearCacheModal(app) {
  const items = app.cache.filter((c) => c.size !== 0);
  const total = items.reduce((a, c) => a + (c.size || 0), 0);
  const close = modal(el("h2", {}, `Clear ${app.name}'s cache?`),
    el("div", {}, `${items.length} folder${items.length > 1 ? "s" : ""} · ${fmtBytes(total)}`),
    el("ul", {}, items.map((c) => el("li", {}, c.path, c.shared ? el("span", { class: "badge warn" }, " shared with another app") : null))),
    el("div", { class: "muted" }, "Caches are re-created when the app needs them. They are deleted right away (not moved to Trash), so the space is freed now."),
    app.running ? el("div", { class: "notice" }, `${app.name} is running. Close it first, or it may misbehave.`) : null,
    el("div", { class: "buttons" }, el("button", { class: "btn", onclick: () => close() }, "Cancel"),
      el("button", { class: "btn primary", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const res = await api("/api/delete", { paths: items.map((c) => c.path), mode: "permanent", confirm: "DELETE" });
          close();
          const failed = res.results.filter((r) => !r.ok);
          toast(failed.length ? `${failed.length} failed: ${failed[0].error}` : `Cache cleared · ${fmtBytes(res.freed)} freed`, 6000);
          await api("/api/apps?refresh=1");
          render();
        } catch (err) { e.target.disabled = false; toast(err.message); }
      } }, "Clear cache")));
}

function adminBadgeSimple(admin) {
  return admin.active ? `🔓 Unlocked ${fmtAge(admin.since)}; locks when you close the app` : admin.unlocking ? "Waiting for your password…" : "🔒 Locked";
}
function adminNote(admin) {
  return admin?.active ? "🔓 No password needed: admin actions are unlocked for this session."
    : "You'll be asked for your password once; no more passwords until you close the app.";
}
function adminBadge(admin) {
  const poll = () => setTimeout(async () => {
    const st = await api("/api/admin").catch(() => null);
    if (st && st.unlocking) return poll();
    if (state.screen === "apps") render();
  }, 1000);
  if (admin.unlocking) { poll(); return el("span", { class: "badge" }, "Waiting for your password…"); }
  if (admin.active) {
    return el("span", { class: "admin-badge on", title: `Unlocked ${fmtAge(admin.since)}` }, "🔓 Admin unlocked for this session ",
      el("button", { class: "link", onclick: async () => {
        try { await api("/api/admin/lock", {}); toast("Locked: the next admin action will ask for your password"); render(); }
        catch (e) { toast(e.message); }
      } }, "Lock"));
  }
  return el("span", { class: "admin-badge" }, "🔒 Admin actions locked ",
    el("button", { class: "link", onclick: async () => { await api("/api/admin/unlock", {}); render(); } }, "Unlock"),
    admin.error ? el("span", { class: "muted" }, ` · ${admin.error}`) : null);
}

function systemTile(label, value, sub, action, button, hint, admin) {
  return el("div", { class: "card tile static", title: hint },
    el("span", { class: "value" }, fmtBytes(value)), el("span", { class: "label" }, label),
    sub ? el("span", { class: "label" }, sub) : null,
    el("div", {}, el("button", { class: "btn small", disabled: !value, onclick: () => {
      const close = modal(el("h2", {}, `${button}?`), el("div", {}, hint),
        el("div", { class: "muted" }, adminNote(admin)),
        el("div", { class: "buttons" }, el("button", { class: "btn", onclick: () => close() }, "Cancel"),
          el("button", { class: "btn primary", onclick: async () => {
            close();
            try { await runAppsAction(`system:${action}`, false); } catch (e) { toast(e.message, 8000); }
          } }, button)));
    } }, button)));
}

async function renderApps(params) {
  const tab = params.tab || "apps";
  const r = await api("/api/apps" + (params.refresh ? "?refresh=1" : ""));
  if (r.job.running) pollAppsJob();
  const sys = r.system;
  const head = el("div", {},
    el("h1", {}, "Applications"),
    el("p", { class: "sub" }, `${r.apps.length} apps · programs ${fmtBytes(r.totals.size)} · caches ${fmtBytes(r.totals.cache)} · `,
      `settings & data ${fmtBytes(r.totals.data)} · `,
      el("button", { class: "link", onclick: () => go("apps", { ...params, refresh: 1 }) }, "Refresh"), " · ", adminBadge(r.admin)),
    el("div", { id: "apps-job", class: "card job", hidden: !r.job.running }),
    el("div", { class: "grid four", style: { marginBottom: "16px" } },
      systemTile("Old snap versions", sys.snap_old_size, `${sys.snap_old.length} old revisions`, "snap_old", "Remove old versions",
        "Snap keeps the previous version of every snap. Removing them frees space; the current versions stay.", r.admin),
      systemTile("APT download cache", sys.apt_cache, "downloaded .deb files", "apt_clean", "Clean APT cache",
        "Deletes downloaded package files in /var/cache/apt. Installed software is not affected.", r.admin),
      systemTile("Unused packages", sys.autoremove_size, `${sys.autoremove.length} packages`, "autoremove", "Remove unused packages",
        `Packages installed as dependencies that nothing needs any more: ${sys.autoremove.map((p) => p.name).join(", ") || "none"}.`, r.admin)),
    el("div", { class: "tabs" },
      [["apps", `Your apps (${r.apps.length})`], ["apt", `APT packages (${fmtNum(r.counts.apt)})`],
        ["snap", `Snaps (${r.counts.snap})`], ["flatpak", `Flatpak (${r.counts.flatpak})`]].map(([k, l]) =>
        el("button", { "aria-selected": tab === k ? "true" : "false", onclick: () => go("apps", { tab: k }) }, l))));
  if (r.job.running) setTimeout(() => renderJobBox(r.job), 0);
  if (tab !== "apps") return el("div", {}, head, await renderPackages(tab, r.apps));

  const search = el("input", { type: "search", placeholder: "Search apps", value: params.q || "" });
  const source = el("select", {}, [["", "All sources"], ...Object.entries(SOURCE_LABEL)].map(([v, l]) =>
    el("option", { value: v, selected: params.source === v }, l)));
  const sort = el("select", {}, [["total", "Biggest first"], ["opened", "Least recently opened"], ["name", "Name"]].map(([v, l]) =>
    el("option", { value: v, selected: (params.sort || "total") === v }, l)));
  const box = el("div");
  const total = (a) => a.size + a.cache_size + a.data_size;
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    let rows = r.apps.filter((a) => (!source.value || a.source === source.value) &&
      (!q || `${a.name} ${a.comment} ${a.package}`.toLowerCase().includes(q)));
    const by = sort.value;
    rows.sort(by === "name" ? (a, b) => a.name.localeCompare(b.name)
      : by === "opened" ? (a, b) => (a.last_opened || 0) - (b.last_opened || 0) || total(b) - total(a)
        : (a, b) => total(b) - total(a));
    const max = Math.max(1, ...rows.map(total));
    box.replaceChildren(table([
      { label: "App", cls: "name", render: (a) => el("div", { class: "app-cell" }, appIcon(a.id, a.has_icon, a.name),
        el("div", { style: { minWidth: 0 } }, el("div", { class: "app-name", title: a.name }, a.name,
          a.running ? el("span", { class: "badge good" }, a.service ? " service running" : " running") : null),
          el("details", { class: "app-more" }, el("summary", { class: "muted" }, a.comment || a.package),
            el("div", { class: "muted" }, `Package: ${a.package}${a.version ? ` · ${a.version}` : ""}`,
              a.install_dir ? ` · ${a.install_dir}` : ""),
            [...a.cache.map((c) => ["Cache", c]), ...a.data.map((d) => ["Data", d])].map(([k, d]) =>
              el("div", { class: "muted" }, `${k}: `, el("button", { class: "link", onclick: () => openFolder(d.path) }, d.path),
                d.size != null ? ` · ${fmtBytes(d.size)}` : "", d.shared ? " · shared" : "")),
            a.old_revisions?.length ? el("div", { class: "muted" }, `${a.old_revisions.length} old snap version(s): ${fmtBytes(a.old_revisions.reduce((x, o) => x + o.size, 0))}`) : null))) },
      { label: "Source", width: "150px", render: (a) => el("span", { class: "badge" }, SOURCE_LABEL[a.source] || a.source) },
      { label: "Last opened", width: "120px", render: (a) => lastOpened(a, r.usage_known ?? true) },
      { label: "Program", cls: "num", width: "90px", render: (a) => fmtBytes(a.size) },
      { label: "Cache", cls: "num", width: "90px", render: (a) => (a.cache_size ? fmtBytes(a.cache_size) : el("span", { class: "muted" }, "–")) },
      { label: "Data", cls: "num", width: "90px", render: (a) => (a.data_size ? fmtBytes(a.data_size) : el("span", { class: "muted" }, "–")) },
      { label: "Total", cls: "num", width: "100px", render: (a) => sizeCell(total(a), max) },
    ], rows, { actionsWidth: "200px", empty: "No apps match.", actions: (a) => [
      el("button", { class: "btn small", disabled: !a.cache_size, onclick: () => clearCacheModal(a) }, "Clear cache"), " ",
      el("button", { class: "btn small danger-outline", disabled: !!a.blocked && !a.id.startsWith("manual:"),
        title: a.blocked || "Uninstall", onclick: () => uninstallModal(a) }, "Uninstall")] }));
  };
  search.oninput = draw;
  source.onchange = draw;
  sort.onchange = draw;
  draw();
  return el("div", {}, head, el("div", { class: "toolbar" }, search, source, sort), el("div", { class: "card" }, box));
}

async function renderPackages(source, apps) {
  const { items } = await api(`/api/apps/packages?source=${source}`);
  const appIds = new Set(apps.map((a) => a.id));
  const search = el("input", { type: "search", placeholder: `Search ${items.length} packages` });
  const onlyMine = source === "apt" ? el("input", { type: "checkbox" }) : null;
  const box = el("div");
  const info = (p) => source === "apt" ? [p.auto ? el("span", { class: "badge" }, "dependency") : el("span", { class: "badge good" }, "installed by you"), " ", el("span", { class: "muted" }, p.summary)]
    : source === "snap" ? [p.blocked ? el("span", { class: "badge" }, "system") : null, p.notes?.length ? ` ${p.notes.join(", ")}` : "",
      p.old?.length ? el("span", { class: "muted" }, ` · ${p.old.length} old version(s) ${fmtBytes(p.old.reduce((a, o) => a + o.size, 0))}`) : ""]
      : [el("span", { class: "badge" }, p.kind), ` ${p.installation} · ${p.appid}`];
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const rows = items.filter((p) => (!q || `${p.name} ${p.summary || ""} ${p.appid || ""}`.toLowerCase().includes(q)) &&
      (!onlyMine || !onlyMine.checked || !p.auto));
    const max = Math.max(1, ...rows.map((p) => p.size));
    box.replaceChildren(table([
      { label: "Package", cls: "name", width: "26%", render: (p) => el("span", { title: p.name }, p.name, appIds.has(p.id) ? el("span", { class: "badge" }, " app") : null) },
      { label: "Version", width: "150px", cls: "name", render: (p) => el("span", { title: p.version }, p.version) },
      { label: "About", cls: "name", render: info },
      { label: "Size", cls: "num", width: "110px", render: (p) => sizeCell(p.size, max) },
    ], rows.slice(0, 400), { empty: "No packages match.", actions: (p) => el("button", {
      class: "btn small danger-outline", disabled: !!p.blocked, title: p.blocked || "Remove",
      onclick: () => uninstallModal({ id: p.id, name: p.name, running: false }) }, "Remove") }),
    ...(rows.length > 400 ? [el("div", { class: "more muted" }, `Showing 400 of ${fmtNum(rows.length)}; search to narrow down.`)] : []));
  };
  search.oninput = draw;
  if (onlyMine) onlyMine.onchange = draw;
  draw();
  return el("div", {}, el("div", { class: "toolbar" }, search,
    onlyMine ? el("label", {}, onlyMine, " Only packages installed by you") : null), el("div", { class: "card" }, box));
}

// ---------------------------------------------------------------- Your Files
const QUICK_FILTERS = {
  images: [["JPEG", "jpg,jpeg,jpe,jfif"], ["PNG", "png"], ["RAW", "cr2,cr3,nef,arw,dng,orf,rw2,raf,raw"]],
  datasets: [["CSV", "csv"], ["Parquet", "parquet"], ["Pickle", "pkl,pickle"], ["NumPy", "npy,npz"], ["Excel", "xlsx,xls"]],
  archives: [["tar", "tar"], ["tar.gz / tgz", "tar.gz,tgz"], ["zip", "zip"], ["7z / rar", "7z,rar"]],
  documents: [["Slides", "ppt,pptx,odp,key"], ["Word", "doc,docx,odt"], ["Text", "txt,md"]],
  videos: [["MP4", "mp4,m4v"], ["MKV", "mkv"], ["MOV", "mov"]],
};
async function renderFiles(params) {
  const p = { category: "", ext: "", q: "", sort: "size", offset: 0, min_size: "", older: "", ...params };
  const qs = new URLSearchParams({ category: p.category, ext: p.ext, q: p.q, sort: p.sort, offset: p.offset,
    limit: 200, min_size: p.min_size, older_than_days: p.older });
  const r = await api("/api/files?" + qs);
  const set = (changes) => go("files", { ...p, offset: 0, ...changes });

  const tabs = el("div", { class: "tabs", role: "tablist" },
    el("button", { role: "tab", "aria-selected": !p.category, onclick: () => set({ category: "", ext: "" }) }, "All"),
    r.categories.map((c) => el("button", { role: "tab", "aria-selected": p.category === c.key,
      onclick: () => set({ category: c.key, ext: "" }) }, `${c.label} · ${fmtBytes(c.bytes)}`)));
  const quick = (QUICK_FILTERS[p.category] || []);
  const search = el("input", { type: "search", placeholder: "Search in path…", value: p.q,
    onkeydown: (e) => { if (e.key === "Enter") set({ q: e.target.value }); } });
  const extSel = el("select", { "aria-label": "Extension", onchange: (e) => set({ ext: e.target.value }) },
    el("option", { value: "" }, "All extensions"),
    quick.map(([label, v]) => el("option", { value: v, selected: p.ext === v }, label)),
    r.exts.filter((e) => e.ext).map((e) => el("option", { value: e.ext, selected: p.ext === e.ext },
      `.${e.ext} (${fmtNum(e.n)} · ${fmtBytes(e.b)})`)));
  const sortSel = el("select", { "aria-label": "Sort", onchange: (e) => set({ sort: e.target.value }) },
    [["size", "Largest first"], ["mtime", "Oldest first"], ["newest", "Newest first"], ["name", "Name"]]
      .map(([v, l]) => el("option", { value: v, selected: p.sort === v }, l)));
  const sizeSel = el("select", { "aria-label": "Minimum size", onchange: (e) => set({ min_size: e.target.value }) },
    [["", "Any size"], [1024 ** 2, "≥ 1 MB"], [10 * 1024 ** 2, "≥ 10 MB"], [100 * 1024 ** 2, "≥ 100 MB"], [1024 ** 3, "≥ 1 GB"]]
      .map(([v, l]) => el("option", { value: v, selected: String(p.min_size) === String(v) }, l)));
  const ageSel = el("select", { "aria-label": "Age", onchange: (e) => set({ older: e.target.value }) },
    [["", "Any age"], ["90", "Not changed in 3 months"], ["365", "Not changed in a year"], ["730", "Not changed in 2 years"]]
      .map(([v, l]) => el("option", { value: v, selected: p.older === v }, l)));
  const max = r.rows[0]?.size || 1;
  const pageInfo = `${fmtNum(p.offset + 1)}–${fmtNum(p.offset + r.rows.length)} of ${fmtNum(r.count)}`;
  const selectPage = el("button", { class: "btn small", onclick: () => {
    r.rows.forEach((row) => selection.set(row.path, { path: row.path, size: row.size }));
    renderSelbar(); render();
  } }, "Select all on this page");

  return el("div", {},
    el("h1", {}, "Your Files"),
    el("p", { class: "sub" }, "Your own files by type. Files inside libraries, environments, apps and caches are not listed here — they are counted as one item on the other screens."),
    tabs,
    quick.length ? el("div", { class: "toolbar" }, el("span", { class: "muted" }, "Quick filter:"),
      el("button", { class: "btn small" + (p.ext ? "" : " primary"), onclick: () => set({ ext: "" }) }, "All"),
      quick.map(([label, v]) => el("button", { class: "btn small" + (p.ext === v ? " primary" : ""), onclick: () => set({ ext: v }) }, label))) : null,
    el("div", { class: "toolbar" }, search, extSel, sizeSel, ageSel, sortSel),
    el("div", { class: "toolbar" }, el("strong", {}, `${fmtNum(r.count)} files · ${fmtBytes(r.bytes)}`),
      el("span", { style: { flex: 1 } }), r.rows.length ? selectPage : null),
    el("div", { class: "card" },
      table([
        { label: "Name", cls: "name", width: "26%", render: (row) => el("span", { title: row.name }, row.name) },
        { label: "Folder", cls: "path", render: (row) => pathCell(row.path.slice(0, row.path.length - row.name.length - 1)) },
        { label: "Modified", width: "110px", render: (row) => fmtDate(row.mtime) },
        { label: "Size", cls: "num", width: "110px", render: (row) => sizeCell(row.size, max) },
      ], r.rows, { select: (row) => ({ path: row.path, size: row.size }),
        actions: (row) => rowActions(row.path, row.size, row.name), empty: "No files match." }),
      r.count > r.limit ? el("div", { class: "toolbar more" },
        el("button", { class: "btn small", disabled: p.offset === 0, onclick: () => go("files", { ...p, offset: Math.max(0, p.offset - r.limit) }) }, "← Previous"),
        el("span", { class: "muted" }, pageInfo),
        el("button", { class: "btn small", disabled: p.offset + r.limit >= r.count, onclick: () => go("files", { ...p, offset: p.offset + r.limit }) }, "Next →")) : null));
}

// ---------------------------------------------------------------- Duplicates
const KEEP_RULES = {
  oldest: ["Keep the oldest copy", (ms) => [...ms].sort((a, b) => a.mtime - b.mtime)[0]],
  newest: ["Keep the newest copy", (ms) => [...ms].sort((a, b) => b.mtime - a.mtime)[0]],
  shortest: ["Keep the one with the shortest path", (ms) => [...ms].sort((a, b) => a.path.length - b.path.length)[0]],
  downloads: ["Keep the one outside Downloads", (ms) => ms.find((m) => !m.path.includes("/Downloads/")) || ms[0]],
};
async function renderDups(params) {
  const p = { offset: 0, min_size: "", ...params };
  const r = await api(`/api/duplicates?offset=${p.offset}&limit=100&min_size=${p.min_size}`);
  if (r.running) {
    const pr = r.progress;
    setTimeout(() => state.screen === "dups" && render(), 1000);
    return el("div", {}, el("h1", {}, "Duplicates"),
      el("div", { class: "card" }, el("h2", {}, { collecting: "Collecting files…", sampling: "Comparing file samples…",
        hashing: "Comparing full contents…", saving: "Saving…" }[pr.phase] || "Working…"),
        el("div", { class: "bar" }, el("span", { style: { width: `${pr.total ? (pr.done / pr.total) * 100 : 0}%` } })),
        el("p", { class: "muted progress-text" }, `${fmtNum(pr.done)} / ${fmtNum(pr.total)} files · ${fmtBytes(pr.bytes)} read`),
        el("button", { class: "btn", onclick: () => api("/api/duplicates/cancel", {}).then(render) }, "Cancel")));
  }
  const start = (min) => api("/api/duplicates/start", min ? { min_size: min } : {}).then(render).catch((e) => toast(e.message));
  const keep = {};  // group id -> kept path
  const applyRule = (rule) => {
    for (const g of r.groups) {
      // Always keep the copy the desktop is using (e.g. the wallpaper), whatever the rule says.
      const k = g.members.find((m) => m.in_use) || KEEP_RULES[rule][1](g.members);
      keep[g.id] = k.path;
      for (const m of g.members) {
        if (m.path === k.path) selection.delete(m.path);
        else selection.set(m.path, { path: m.path, size: g.size });
      }
    }
    renderSelbar();
    render();
  };
  const sizeSel = el("select", { "aria-label": "Minimum size", onchange: (e) => go("dups", { min_size: e.target.value }) },
    [["", "All sizes (≥ 1 KB)"], [1024 ** 2, "≥ 1 MB"], [10 * 1024 ** 2, "≥ 10 MB"], [100 * 1024 ** 2, "≥ 100 MB"]]
      .map(([v, l]) => el("option", { value: v, selected: String(p.min_size) === String(v) }, l)));
  return el("div", {},
    el("h1", {}, "Duplicates"),
    el("p", { class: "sub" }, "Files with exactly the same contents (compared byte for byte by hash), ≥ 1 KB. ",
      "Only your own files and model files are compared — identical files inside libraries are normal."),
    el("div", { class: "toolbar" },
      el("button", { class: "btn primary", onclick: () => start() }, r.finished ? "Search again" : "Find duplicates"),
      r.finished ? el("span", { class: "muted" }, `Last search ${fmtAge(r.finished)} · ${fmtNum(r.group_count)} groups · `,
        el("strong", {}, `${fmtBytes(r.wasted)} wasted`)) : null,
      r.progress.error ? el("span", { class: "notice" }, r.progress.error) : null),
    r.groups.length ? el("div", { class: "toolbar" }, el("span", { class: "muted" }, "Select the extra copies automatically:"),
      Object.entries(KEEP_RULES).map(([k, [label]]) => el("button", { class: "btn small", onclick: () => applyRule(k) }, label)),
      el("span", { style: { flex: 1 } }), sizeSel) : null,
    r.groups.map((g) => el("details", { class: "group", open: g.size > 50 * 1024 ** 2 },
      el("summary", {}, el("strong", { style: { flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" } },
        g.members[0].path.split("/").pop()),
        el("span", { class: "badge" }, `${g.count} copies × ${fmtBytes(g.size)}`),
        el("span", { class: "num", style: { width: "130px" } }, `${fmtBytes(g.wasted)} wasted`)),
      el("div", {}, table([
        { label: "Copy", cls: "path", render: (m) => pathCell(m.path) },
        { label: "Modified", width: "120px", render: (m) => fmtDate(m.mtime) },
        { label: "", width: "170px", render: (m) => [keep[g.id] === m.path ? el("span", { class: "badge" }, "keep") : "",
          m.in_use ? el("span", { class: "badge warn", title: "The desktop uses this file; it can't be deleted" }, ` ${m.in_use}`) : ""] },
      ], g.members, { select: (m) => (m.in_use ? null : { path: m.path, size: g.size }),
        actions: (m) => (m.in_use ? el("button", { class: "btn small", onclick: () => openFolder(m.path) }, "Open") : rowActions(m.path, g.size)) })))),
    !r.groups.length && r.finished ? el("div", { class: "card empty" }, "No duplicates found.") : null,
    !r.finished ? el("div", { class: "card empty" }, "Click “Find duplicates” to compare files. The first search takes about a minute.") : null,
    r.group_count > 100 ? el("div", { class: "toolbar more" },
      el("button", { class: "btn small", disabled: p.offset === 0, onclick: () => go("dups", { ...p, offset: Math.max(0, p.offset - 100) }) }, "← Previous"),
      el("span", { class: "muted" }, `groups ${p.offset + 1}–${Math.min(p.offset + 100, r.group_count)} of ${fmtNum(r.group_count)}`),
      el("button", { class: "btn small", disabled: p.offset + 100 >= r.group_count, onclick: () => go("dups", { ...p, offset: p.offset + 100 }) }, "Next →")) : null);
}

// ---------------------------------------------------------------- Environments
async function renderEnvs(params) {
  const r = await api("/api/envs");
  const kind = params.kind || "venv";
  const items = r.items.filter((i) => (kind === "venv" ? i.kind === "venv" || i.kind === "conda_env" : i.kind === kind));
  const max = items[0]?.size || 1;
  const tabs = el("div", { class: "tabs", role: "tablist" },
    el("button", { role: "tab", "aria-selected": kind === "venv", onclick: () => go("envs", { kind: "venv" }) },
      `Python envs · ${r.counts.venv + r.counts.conda_env} · ${fmtBytes(r.sizes.venv + r.sizes.conda_env)}`),
    el("button", { role: "tab", "aria-selected": kind === "node_modules", onclick: () => go("envs", { kind: "node_modules" }) },
      `node_modules · ${r.counts.node_modules} · ${fmtBytes(r.sizes.node_modules)}`));
  const stale = items.filter((i) => i.stale);
  return el("div", {},
    el("h1", {}, "Environments"),
    el("p", { class: "sub" }, kind === "node_modules"
      ? "Each node_modules folder can be recreated with npm install / pnpm install in its project."
      : "Python virtual environments and conda envs. A venv can be recreated from the project's requirements, so deleting an unused one is usually safe."),
    tabs,
    stale.length ? el("div", { class: "toolbar" }, el("span", { class: "muted" },
      `${stale.length} not changed in 3+ months (${fmtBytes(stale.reduce((a, i) => a + i.size, 0))})`),
      el("button", { class: "btn small", onclick: () => { stale.forEach((i) => selection.set(i.path, { path: i.path, size: i.size })); renderSelbar(); render(); } },
        "Select all unused")) : null,
    el("div", { class: "card" }, table([
      { label: "Project", cls: "name", width: "22%", render: (i) => el("span", { title: i.project }, i.label) },
      { label: "Location", cls: "path", render: (i) => pathCell(i.path) },
      { label: "Info", width: "210px", render: (i) => [
        i.detail ? el("span", { class: "badge" }, i.detail) : null, " ",
        i.broken ? el("span", { class: "badge warn", title: `Base Python missing: ${i.base_python}` }, "Broken") : null,
        i.stale ? el("span", { class: "badge" }, "Unused 3+ months") : null] },
      { label: "Last change", width: "120px", render: (i) => fmtAge(i.newest) },
      { label: "Size", cls: "num", width: "110px", render: (i) => sizeCell(i.size, max) },
    ], items, { select: (i) => ({ path: i.path, size: i.size }), actions: (i) => rowActions(i.path, i.size, i.label),
      empty: "None found." })));
}

// ---------------------------------------------------------------- Libraries
async function renderLibs(params) {
  const r = await api("/api/libs");
  const q = (params.q || "").toLowerCase();
  const pk = r.packages.filter((g) => !q || g.name.includes(q));
  const max = pk[0]?.size || 1;
  const search = el("input", { type: "search", placeholder: "Find a package…", value: params.q || "",
    onkeydown: (e) => { if (e.key === "Enter") go("libs", { q: e.target.value }); } });
  const multi = r.packages.filter((g) => g.copies > 1);
  return el("div", {},
    el("h1", {}, "Libraries"),
    el("p", { class: "sub" }, `${fmtNum(r.package_count)} Python packages using ${fmtBytes(r.total)} across all environments. `,
      `${multi.length} are installed in more than one place.`),
    el("div", { class: "toolbar" }, search),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      el("h2", {}, "Python packages (all environments combined)"),
      pk.slice(0, 300).map((g) => el("details", { class: "group" },
        el("summary", {}, el("strong", { style: { flex: 1 } }, g.name),
          el("span", { class: "badge" }, `${g.copies} ${g.copies > 1 ? "copies" : "copy"}`),
          el("span", { class: "num", style: { width: "110px" } }, sizeCell(g.size, max))),
        el("div", {}, table([
          { label: "Environment", width: "28%", cls: "name", render: (l) => l.env ? [l.env, " ", el("span", { class: "badge" }, l.env_kind)] : el("span", { class: "muted" }, l.env_kind) },
          { label: "site-packages", cls: "path", render: (l) => pathCell(l.site) },
          { label: "Size", cls: "num", width: "100px", render: (l) => fmtBytes(l.size) },
        ], g.locations, {
          select: (l) => ({ path: l.paths[0], size: l.size, warn: "Removes a package from an environment; prefer pip uninstall" }),
          actions: (l) => el("button", { class: "btn small", onclick: () => openFolder(l.paths[0]) }, "Open") }))))),
    el("div", { class: "card" }, el("h2", {}, "Other libraries & SDK package stores"),
      table([
        { label: "Name", cls: "name", render: (i) => i.label },
        { label: "Location", cls: "path", render: (i) => pathCell(i.path) },
        { label: "Size", cls: "num", width: "110px", render: (i) => fmtBytes(i.size) },
      ], r.other, { select: (i) => ({ path: i.path, size: i.size }), actions: (i) => rowActions(i.path, i.size, i.label) })));
}

// ---------------------------------------------------------------- Toolchains
async function renderToolchains() {
  const r = await api("/api/toolchains");
  const top = r.items.filter((i) => !i.parent);
  const kids = (p) => r.items.filter((i) => i.parent === p);
  const max = top[0]?.size || 1;
  const rows = [];
  const add = (i, depth) => { rows.push({ ...i, depth }); kids(i.path).forEach((k) => add(k, depth + 1)); };
  top.forEach((i) => add(i, 0));
  return el("div", {},
    el("h1", {}, "Compilers & Interpreters"),
    el("p", { class: "sub" }, "Python, Java, Node, Go, Rust, GCC/LLVM, CUDA and other toolchains found on this system. ",
      "Removing one can break programs that use it — system ones (/usr) should be removed with apt."),
    el("div", { class: "card" }, table([
      { label: "Toolchain", cls: "name", render: (i) => el("span", { style: { paddingLeft: `${i.depth * 22}px` }, title: i.path },
        i.depth ? "↳ " : "", i.label) },
      { label: "Location", cls: "path", render: (i) => pathCell(i.path) },
      { label: "Last change", width: "120px", render: (i) => fmtAge(i.newest) },
      { label: "Size", cls: "num", width: "110px", render: (i) => sizeCell(i.size, max) },
    ], rows, { select: (i) => ({ path: i.path, size: i.size, warn: "Compiler/interpreter: programs using it will break" }),
      actions: (i) => rowActions(i.path, i.size, i.label, { warn: "Compiler/interpreter: programs using it will break" }),
      empty: "None found." })));
}

// ---------------------------------------------------------------- AI models
async function renderModels() {
  const r = await api("/api/models");
  const max = Math.max(1, ...r.groups.flatMap((g) => g.items.map((i) => i.size)));
  const ollamaDelete = (m) => {
    const close = modal(el("h2", {}, `Remove Ollama model ${m.name}?`),
      el("div", {}, `Frees about ${fmtBytes(m.freed_if_deleted)}`, m.freed_if_deleted < m.size ? " (some layers are shared with other models and are kept)." : "."),
      el("div", { class: "muted" }, "Runs \u201collama rm\u201d. Ollama models don't go to the Trash; you can download it again with ollama pull."),
      el("div", { class: "buttons" }, el("button", { class: "btn", onclick: () => close() }, "Cancel"),
        el("button", { class: "btn danger", onclick: async (e) => {
          e.target.disabled = true;
          try { await api("/api/models/ollama/delete", { name: m.delete.id, root: m.delete.root }); close(); toast(`Removed ${m.name}`); render(); }
          catch (err) { close(); toast(err.message, 8000); }
        } }, "Remove model")));
  };
  return el("div", {},
    el("h1", {}, "AI Models"),
    el("p", { class: "sub" }, `${fmtBytes(r.total)} of locally stored models: Hugging Face, Ollama, LM Studio, model caches and model files anywhere on disk.`),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      donut(r.groups.map((g) => ({ key: g.source, label: g.source, value: g.size, sub: `${g.items.length} items` })), { centerLabel: "models" })),
    r.groups.filter((g) => g.items.length).map((g) => el("div", { class: "card", style: { marginBottom: "16px" } },
      el("h2", {}, `${g.source} · ${fmtBytes(g.size)}`),
      table([
        { label: "Model", cls: "name", width: "30%", render: (m) => el("span", { title: m.path }, m.name) },
        { label: "Details", cls: "path", render: (m) => pathCell(m.detail || m.path) },
        { label: "Last change", width: "120px", render: (m) => fmtAge(m.mtime) },
        { label: "Size", cls: "num", width: "110px", render: (m) => sizeCell(m.size, max) },
      ], g.items, {
        select: (m) => (m.delete.kind === "path" ? { path: m.path, size: m.size } : null),
        actions: (m) => m.delete.kind === "ollama"
          ? el("button", { class: "btn small", onclick: () => ollamaDelete(m) }, "Remove")
          : rowActions(m.path, m.size, m.name),
      }))));
}

// ---------------------------------------------------------------- Caches & junk
async function renderCaches() {
  const r = await api("/api/caches");
  const max = r.caches[0]?.size || 1;
  const selectGroup = (items) => { items.forEach((i) => selection.set(i.path, { path: i.path, size: i.size })); renderSelbar(); render(); };
  return el("div", {},
    el("h1", {}, "Caches & Junk"),
    el("p", { class: "sub" }, "Caches are re-created automatically when needed, so they are usually the safest space to free. ",
      "Close the app that owns a cache before deleting it."),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      el("div", { class: "toolbar" }, el("h2", { style: { margin: 0, flex: 1 } }, `Caches · ${fmtBytes(r.cache_total)}`),
        el("button", { class: "btn small", onclick: () => selectGroup(r.caches) }, "Select all caches")),
      table([
        { label: "Cache", cls: "name", width: "26%", render: (i) => i.label },
        { label: "Location", cls: "path", render: (i) => pathCell(i.path) },
        { label: "Last change", width: "120px", render: (i) => fmtAge(i.newest) },
        { label: "Size", cls: "num", width: "110px", render: (i) => sizeCell(i.size, max) },
      ], r.caches, { select: (i) => ({ path: i.path, size: i.size }), actions: (i) => rowActions(i.path, i.size, i.label) })),
    el("div", { class: "card", style: { marginBottom: "16px" } }, el("h2", {}, "Build output & bytecode"),
      r.build_groups.map((g) => el("details", { class: "group" },
        el("summary", {}, el("strong", { style: { flex: 1 } }, g.label), el("span", { class: "badge" }, `${fmtNum(g.items.length)} folders`),
          el("span", { class: "num", style: { width: "90px" } }, fmtBytes(g.size)),
          el("button", { class: "btn small", onclick: (e) => { e.preventDefault(); selectGroup(g.items); } }, "Select all")),
        el("div", {}, table([
          { label: "Folder", cls: "path", render: (i) => pathCell(i.path) },
          { label: "Size", cls: "num", width: "100px", render: (i) => fmtBytes(i.size) },
        ], g.items.slice(0, 500), { select: (i) => ({ path: i.path, size: i.size }), actions: (i) => rowActions(i.path, i.size) }))))),
    el("div", { class: "card" }, el("h2", {}, "Logs & temporary files"),
      el("p", { class: "muted" }, "System logs need administrator rights; use: sudo journalctl --vacuum-size=200M"),
      table([
        { label: "Folder", cls: "name", render: (i) => i.label },
        { label: "Type", width: "160px", render: (i) => el("span", { class: "badge" }, i.kind_label) },
        { label: "Size", cls: "num", width: "110px", render: (i) => fmtBytes(i.size) },
      ], r.logs, { actions: (i) => el("button", { class: "btn small", onclick: () => openFolder(i.path) }, "Open") })));
}

// ---------------------------------------------------------------- Trash
async function renderTrash() {
  const t = await api("/api/trash");
  const chosen = new Set();
  const status = el("strong", {}, "");
  const restoreBtn = el("button", { class: "btn primary", disabled: true }, "Restore");
  const delBtn = el("button", { class: "btn danger", disabled: true }, "Delete permanently");
  const update = () => {
    const size = t.items.filter((i) => chosen.has(i.id)).reduce((a, i) => a + i.size, 0);
    status.textContent = chosen.size ? `${chosen.size} selected · ${fmtBytes(size)}` : "";
    restoreBtn.disabled = delBtn.disabled = !chosen.size;
  };
  const report = (res, verb) => {
    const failed = res.results.filter((r) => !r.ok);
    toast(failed.length ? `${failed.length} could not be ${verb}: ${failed[0].error}` : `${res.results.length} item(s) ${verb}`, 6000);
    render();
  };
  restoreBtn.onclick = async () => {
    try {
      let res = await api("/api/trash/restore", { ids: [...chosen] });
      const conflicts = res.results.filter((r) => !r.ok && r.error.startsWith("Something already exists"));
      if (conflicts.length && confirm(`${conflicts.length} item(s) can't go back because something new is at the original place. Restore them with "(restored)" added to the name?`)) {
        const again = await api("/api/trash/restore", { ids: conflicts.map((c) => c.id), rename: true });
        res = { results: [...res.results.filter((r) => r.ok), ...again.results] };
      }
      report(res, "restored");
    } catch (e) { toast(e.message); }
  };
  delBtn.onclick = () => {
    const close = modal(el("h2", {}, "Delete permanently?"),
      el("div", { class: "notice" }, `${chosen.size} item(s) will be removed for good. This cannot be undone.`),
      el("div", { class: "buttons" }, el("button", { class: "btn", onclick: () => close() }, "Cancel"),
        el("button", { class: "btn danger", onclick: async () => {
          close();
          try { report(await api("/api/trash/delete", { ids: [...chosen] }), "deleted"); } catch (e) { toast(e.message); }
        } }, "Delete permanently")));
  };
  const emptyBtn = el("button", { class: "btn danger", disabled: !t.items.length, onclick: () => {
    const close = modal(el("h2", {}, "Empty Trash?"),
      el("div", { class: "notice" }, `All ${fmtNum(t.items.length)} items (${fmtBytes(t.total)}) will be deleted for good. This cannot be undone.`),
      el("div", { class: "buttons" }, el("button", { class: "btn", onclick: () => close() }, "Cancel"),
        el("button", { class: "btn danger", onclick: async (e) => {
          e.target.disabled = true;
          try {
            const r = await api("/api/trash/empty", {});
            close();
            toast(`Trash emptied · ${fmtBytes(r.freed)} freed${r.errors.length ? ` · ${r.errors.length} errors` : ""}`, 6000);
            render();
          } catch (err) { close(); toast(err.message); }
        } }, "Empty Trash")));
  } }, "Empty Trash");

  const max = Math.max(1, ...t.items.map((i) => i.size));
  const rows = el("tbody", {}, t.items.map((i) => el("tr", {},
    el("td", { class: "check" }, el("input", { type: "checkbox", "aria-label": "Select",
      onchange: (e) => { e.target.checked ? chosen.add(i.id) : chosen.delete(i.id); update(); } })),
    el("td", { class: "name", title: i.name }, i.name, i.is_dir ? "/" : ""),
    el("td", { class: "path" }, pathCell(i.original)),
    el("td", {}, i.source === "Trash" ? el("span", { class: "muted" }, "Trash") : el("span", { class: "badge" }, i.source)),
    el("td", {}, i.deleted ? i.deleted.replace("T", " ") : "–"),
    el("td", { class: "num" }, sizeCell(i.size, max)))));
  const selectAll = el("input", { type: "checkbox", "aria-label": "Select all", onchange: (e) => {
    rows.querySelectorAll("input").forEach((c) => (c.checked = e.target.checked));
    t.items.forEach((i) => (e.target.checked ? chosen.add(i.id) : chosen.delete(i.id)));
    update();
  } });
  return el("div", {},
    el("h1", {}, "Trash"),
    el("p", { class: "sub" }, `${fmtNum(t.items.length)} items · ${fmtBytes(t.total)}. `,
      "Items in the Trash still use disk space until you empty it."),
    el("div", { class: "toolbar" }, restoreBtn, delBtn, status, el("span", { style: { flex: 1 } }), emptyBtn),
    el("div", { class: "card" }, t.items.length
      ? el("table", {}, el("thead", {}, el("tr", {}, el("th", { class: "check" }, selectAll),
          el("th", { style: { width: "22%" } }, "Name"), el("th", {}, "Original location"),
          el("th", { style: { width: "190px" } }, "Where"),
          el("th", { style: { width: "170px" } }, "Deleted"), el("th", { class: "num", style: { width: "110px" } }, "Size"))), rows)
      : el("div", { class: "empty" }, "The Trash is empty.")));
}

// ---------------------------------------------------------------- History
async function renderHistory() {
  const h = await api("/api/history");
  const labels = { trash: "Moved to Trash", permanent: "Deleted permanently", restore: "Restored",
    delete_from_trash: "Deleted from Trash", empty_trash: "Emptied Trash", uninstall: "Uninstalled",
    system_apt_clean: "Cleaned APT cache", system_autoremove: "Removed unused packages", system_snap_old: "Removed old snap versions",
    ollama_rm: "Removed Ollama model" };
  return el("div", {}, el("h1", {}, "History"), el("p", { class: "sub" }, "Everything this app has deleted or restored."),
    el("div", { class: "card" }, table([
      { label: "When", width: "170px", render: (r) => new Date(r.time * 1000).toLocaleString() },
      { label: "Action", width: "180px", render: (r) => labels[r.action] || r.action },
      { label: "What", cls: "path", render: (r) => pathCell(r.path || r.item || "") },
      { label: "Size", cls: "num", width: "100px", render: (r) => (r.size ? fmtBytes(r.size) : "") },
    ], h.items, { empty: "Nothing yet." })));
}

// ---------------------------------------------------------------- Settings
async function renderSettings() {
  const { settings: st, service: svc } = await api("/api/settings");
  const ai = await api("/api/ai/status");
  const adminSt = await api("/api/admin");
  const aiOn = el("input", { type: "checkbox", checked: ai.settings.enabled });
  const aiDaily = el("input", { type: "checkbox", checked: ai.settings.auto_review });
  const aiNotify = el("input", { type: "checkbox", checked: ai.settings.notify });
  const aiModel = el("input", { value: ai.settings.model, style: { padding: "6px 10px", border: "1px solid var(--border)", borderRadius: "8px", background: "var(--surface-2)", width: "280px" } });
  const aiCap = el("select", {}, [3, 5, 10, 15, 18, 20].map((n) => el("option", { value: n, selected: ai.settings.daily_cap === n }, `${n} requests / day`)));
  const auto = el("input", { type: "checkbox", id: "auto", checked: st.auto_scan });
  const hours = el("select", { id: "hours" }, [6, 12, 24, 48, 72, 168].map((h) =>
    el("option", { value: h, selected: st.interval_hours === h }, h < 48 ? `Every ${h} hours` : `Every ${h / 24} days`)));
  const adminStart = el("input", { type: "checkbox", checked: st.admin_at_start !== false });
  const dup = el("select", { id: "dup" }, [[1024, "1 KB"], [100 * 1024, "100 KB"], [1024 ** 2, "1 MB"], [10 * 1024 ** 2, "10 MB"]]
    .map(([v, l]) => el("option", { value: v, selected: st.dup_min_size === v }, l)));
  const excl = el("textarea", { rows: 4, style: { width: "100%", padding: "8px", borderRadius: "8px", border: "1px solid var(--border)", background: "var(--surface-2)" },
    placeholder: "One folder per line, e.g. /mnt/backup" }, (st.exclude || []).join("\n"));
  const save = async (extra = {}) => {
    try {
      await api("/api/settings", { auto_scan: auto.checked, interval_hours: +hours.value, dup_min_size: +dup.value,
        exclude: excl.value.split("\n"), admin_at_start: adminStart.checked, ...extra });
      await api("/api/ai/settings", { enabled: aiOn.checked, auto_review: aiDaily.checked, notify: aiNotify.checked,
        model: aiModel.value, daily_cap: +aiCap.value });
      toast("Settings saved");
      render();
    } catch (e) { toast(e.message, 8000); }
  };
  const fmtSys = (v) => (v && v !== "n/a" ? v : "–");
  const row = (label, control, hint) => el("div", { style: { display: "grid", gridTemplateColumns: "260px 1fr", gap: "12px", alignItems: "start", marginBottom: "14px" } },
    el("label", {}, el("strong", {}, label), hint ? el("div", { class: "muted", style: { fontSize: "12px" } }, hint) : null), control);
  return el("div", {},
    el("h1", {}, "Settings"),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      el("h2", {}, "Automatic scanning"),
      row("Scan automatically", el("label", {}, auto, " Rescan in the background and when files change"),
        "Uses a systemd user timer when the app is closed"),
      row("Background scan interval", hours),
      row("Background service", svc.installed
        ? el("div", {}, el("div", {}, svc.enabled ? "Installed and enabled" : "Installed, disabled"),
          el("div", { class: "muted" }, `Next run: ${fmtSys(svc.next_run)}`),
          el("div", { class: "muted" }, `Last run: ${fmtSys(svc.last_run)}${svc.last_result ? ` · result: ${svc.last_result}` : ""}`),
          el("div", { class: "muted" }, "Log: ", el("code", {}, svc.log_command)),
          el("div", { class: "toolbar", style: { marginTop: "8px" } },
            el("button", { class: "btn small", onclick: () => api("/api/service/run", {}).then(() => toast("Background scan started")).catch((e) => toast(e.message)) }, "Run background scan now"),
            el("button", { class: "btn small", onclick: () => save({ install_service: true }) }, "Repair service")))
        : el("div", {}, el("div", { class: "muted" }, "Not installed yet."),
          el("button", { class: "btn small primary", onclick: () => save({ install_service: true }) }, "Install background service")))),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      el("h2", {}, "Scanning & duplicates"),
      row("Scanned folders", el("div", {}, (st.roots || ["/"]).join(", "), el("div", { class: "muted" }, "The whole system; virtual filesystems are skipped.")) ),
      row("Folders to skip", excl, "e.g. a backup drive you never want to clean"),
      row("Smallest file checked for duplicates", dup)),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      el("h2", {}, "Administrator password"),
      row("Unlock when the app opens", el("label", {}, adminStart, " Ask for the password once when Disk Cleaner opens"),
        "Uninstalling apps and system clean-up then need no password until you close the window. Off: asked at the first such action instead — still once per session."),
      row("This session", el("div", {}, adminBadgeSimple(adminSt)))),
    el("div", { class: "card", style: { marginBottom: "16px" } },
      el("h2", {}, "AI Advisor (Gemini)"),
      row("API key", ai.key_found ? el("div", {}, "Found", el("div", { class: "muted" }, ai.key_source))
        : el("div", { class: "notice" }, "Missing: add GEMINI_API_KEY=… to the .env file in the app folder.")),
      row("AI Advisor", el("label", {}, aiOn, " Turn on AI suggestions"), "Sends file names, sizes and dates to Google — never contents"),
      row("Daily review", el("label", {}, aiDaily, " Review after the daily background scan"), "Uses 1–3 requests per day"),
      row("Notification", el("label", {}, aiNotify, " Show a desktop notification after the daily review")),
      row("Model", aiModel, "Default gemini-3.5-flash-lite"),
      row("Daily request limit", aiCap, `Free tier allows 20/day · used today: ${ai.budget.used}`)),
    el("button", { class: "btn primary", onclick: () => save() }, "Save settings"));
}

const OWNER_SCREEN = { model: "models", trash: "trash", venv: "envs", conda_env: "envs", node_modules: "envs", pylib: "libs",
  lang_lib: "libs", toolchain: "toolchains", cache: "caches", build: "caches", logs: "caches", temp: "caches", user: "files" };
const RENDERERS = { overview: renderOverview, advisor: renderAdvisor, apps: renderApps, explorer: renderExplorer, files: renderFiles, dups: renderDups, envs: renderEnvs, libs: renderLibs,
  toolchains: renderToolchains, models: renderModels, caches: renderCaches, trash: renderTrash, history: renderHistory,
  settings: renderSettings };

// ---------------------------------------------------------------- start
renderNav();
pollStatus();
