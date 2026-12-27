"use strict";

// [label, owner kinds, screen it opens, colour]
const STORAGE_GROUPS = [
  ["Your files", ["user"], "files", 1],
  ["Developer", ["venv", "conda_env", "node_modules", "pylib", "lang_lib", "toolchain", "build", "git"], "envs", 4],
  ["AI models", ["model"], "models", 3],
  ["Apps & system", ["system", "app_data"], "apps", 7],
  ["Caches & temp", ["cache", "logs", "temp"], "caches", 2],
  ["Trash", ["trash"], "trash", 8],
];
/** The main disk as one coloured bar; other disks as plain bars below it. */
function storageCard(s) {
  const [main, ...others] = s.mounts;
  if (!main) return null;
  const owned = Object.fromEntries(s.by_owner.map((o) => [o.key, o.bytes]));
  const parts = STORAGE_GROUPS.map(([label, kinds, screen, colour]) =>
    ({ label, screen, color: `var(--series-${colour})`, bytes: kinds.reduce((a, k) => a + (owned[k] || 0), 0) }));
  const known = parts.reduce((a, p) => a + p.bytes, 0);
  if (main.used > known) parts.push({ label: "Other", screen: "explorer", color: "var(--other)", bytes: main.used - known });
  const shown = parts.filter((p) => p.bytes > 0);
  const scale = Math.max(main.total, known);
  const open = (p) => () => go(p.screen);
  return card(
    el("div", { class: "storage-head" },
      el("div", {}, el("span", { class: "big" }, fmtBytes(main.free)), el("span", { class: "muted" }, ` free of ${fmtBytes(main.total)} on ${main.path}`)),
      badge(`${fmtPct(main.used / main.total)} used`, main.used / main.total > 0.85 ? "warn" : "")),
    el("div", { class: "storage" }, shown.map((p) => el("button", { type: "button", title: `${p.label}: ${fmtBytes(p.bytes)}`,
      "aria-label": `${p.label} ${fmtBytes(p.bytes)}`, style: { width: `${(p.bytes / scale) * 100}%`, background: p.color }, onclick: open(p) }))),
    el("div", { class: "chips" }, shown.map((p) => el("button", { type: "button", class: "chip", onclick: open(p) },
      el("span", { class: "sw", style: { background: p.color } }), `${p.label} · ${fmtBytes(p.bytes)}`))),
    others.map((m) => el("div", { class: "disk" },
      el("div", { class: "disk-row" }, el("strong", {}, m.path), el("span", { class: "muted" }, `${fmtBytes(m.free)} free of ${fmtBytes(m.total)}`)),
      el("div", { class: `bar ${m.used / m.total > 0.85 ? "warn" : ""}` }, el("span", { style: { width: `${(m.used / m.total) * 100}%` } })))));
}

// ---------------------------------------------------------------- Overview
async function renderOverview() {
  const s = await api("/api/summary");
  state.summary = s;
  const mounts = storageCard(s);
  const q = s.quick;
  const tiles = [
    ["Caches", q.cache, "caches", "Safe to clear; apps re-download what they need"],
    ["Build output & bytecode", q.build, "caches", "__pycache__, build folders, tool caches"],
    ["Trash", q.trash, "trash", "Freed only when emptied"],
    [`Virtual envs (${q.venvs.count})`, q.venvs.bytes, "envs", "Python venvs and conda envs"],
    ["node_modules", q.node_modules, "envs", "Reinstallable with npm install"],
    ["Logs", q.logs, "caches", "/var/log and similar"],
  ].map(([label, value, screen, hint]) => statTile({ value: fmtBytes(value), label, hint, onclick: () => go(screen) }));

  const maxItem = s.top_items[0]?.size || 1;
  const maxFile = s.top_files[0]?.size || 1;
  return el("div", {},
    el("h1", {}, "Overview"),
    el("p", { class: "sub" }, `Scanned ${fmtNum(s.scan.file_count)} files in ${fmtNum(s.scan.dir_count)} folders · `,
      `${fmtBytes(s.scan.total_size)} counted · last scan ${fmtAge(s.scan.finished)}`,
      s.scan.freed ? ` · ${fmtBytes(s.scan.freed)} cleaned since` : "",
      s.scan.unreadable_count ? ` · ${fmtNum(s.scan.unreadable_count)} folders need administrator access` : ""),
    mounts,
    section({ title: "Your files by type" },
      donut(s.by_type.map((t) => ({ key: t.key, label: t.label, value: t.bytes, sub: `${fmtNum(t.count)} files` })),
        { centerLabel: "your files", onSelect: (sl) => go("files", { category: sl.key === "__other" ? "" : sl.key }) })),
    el("div", { class: "grid four" }, tiles),
    el("div", { class: "grid" },
      section({ title: "Biggest folders & libraries" },
        list([
          { label: "Name", width: "28%", cls: "name", render: (r) => el("span", { title: r.path }, r.label) },
          { label: "Location", cls: "path", render: (r) => pathCell(r.path) },
          { label: "Type", width: "190px", render: (r) => badge(r.kind_label) },
          { label: "Size", cls: "num", width: "100px", render: (r) => sizeCell(r.size, maxItem) },
        ], s.top_items, { select: (r) => ({ path: r.path, size: r.size, label: r.label }),
          actions: (r) => rowActions(r.path, r.size, r.label) })),
      section({ title: "Biggest files" },
        list([
          { label: "File", cls: "path", render: (r) => pathCell(r.path) },
          { label: "Type", width: "190px", render: (r) => badge(r.owner === "user" ? r.category_label : r.owner_label) },
          { label: "Size", cls: "num", width: "100px", render: (r) => sizeCell(r.size, maxFile) },
        ], s.top_files, { select: (r) => ({ path: r.path, size: r.size }), actions: (r) => rowActions(r.path, r.size) }))));
}
