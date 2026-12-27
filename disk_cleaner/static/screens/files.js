"use strict";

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

  const tabs = chips([["", "All"], ...r.categories.map((c) => [c.key, `${c.label} · ${fmtBytes(c.bytes)}`])],
    p.category, (category) => set({ category, ext: "" }), "File type");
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
  const selectPage = button({ variant: "small", onclick: () => {
    selectItems(r.rows.map((row) => ({ path: row.path, size: row.size })));
    render();
  } }, "Select all on this page");

  return el("div", {},
    el("h1", {}, "Your Files"),
    el("p", { class: "sub" }, "Your own files by type. Files inside libraries, environments, apps and caches are not listed here — they are counted as one item on the other screens."),
    tabs,
    quick.length ? el("div", { class: "toolbar" }, el("span", { class: "muted" }, "Quick filter:"),
      chips([["", "All"], ...quick.map(([label, v]) => [v, label])], p.ext, (ext) => set({ ext }), "Quick filter")) : null,
    el("div", { class: "toolbar" }, search, extSel, sizeSel, ageSel, sortSel),
    el("div", { class: "toolbar" }, el("strong", {}, `${fmtNum(r.count)} files · ${fmtBytes(r.bytes)}`),
      el("span", { style: { flex: 1 } }), r.rows.length ? selectPage : null),
    card(
      list([
        { label: "Name", cls: "name", width: "26%", render: (row) => el("span", { title: row.name }, row.name) },
        { label: "Folder", cls: "path", render: (row) => pathCell(row.path.slice(0, row.path.length - row.name.length - 1)) },
        { label: "Modified", caption: true, width: "110px", render: (row) => fmtDate(row.mtime) },
        { label: "Size", cls: "num", width: "110px", render: (row) => sizeCell(row.size, max) },
      ], r.rows, { select: (row) => ({ path: row.path, size: row.size }),
        actions: (row) => rowActions(row.path, row.size, row.name), empty: "No files match." }),
      r.count > r.limit ? pager(p.offset, r.limit, r.count, (offset) => go("files", { ...p, offset }), pageInfo) : null));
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
      card(el("h2", {}, { collecting: "Collecting files…", sampling: "Comparing file samples…",
        hashing: "Comparing full contents…", saving: "Saving…" }[pr.phase] || "Working…"),
        el("div", { class: "bar" }, el("span", { style: { width: `${pr.total ? (pr.done / pr.total) * 100 : 0}%` } })),
        el("p", { class: "muted progress-text" }, `${fmtNum(pr.done)} / ${fmtNum(pr.total)} files · ${fmtBytes(pr.bytes)} read`),
        button({ onclick: () => api("/api/duplicates/cancel", {}).then(render) }, "Cancel")));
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
      button({ variant: "primary", onclick: () => start() }, r.finished ? "Search again" : "Find duplicates"),
      r.finished ? el("span", { class: "muted" }, `Last search ${fmtAge(r.finished)} · ${fmtNum(r.group_count)} groups · `,
        el("strong", {}, `${fmtBytes(r.wasted)} wasted`)) : null,
      r.progress.error ? el("span", { class: "notice" }, r.progress.error) : null),
    r.groups.length ? el("div", { class: "toolbar" }, el("span", { class: "muted" }, "Select the extra copies automatically:"),
      Object.entries(KEEP_RULES).map(([k, [label]]) => button({ variant: "small", onclick: () => applyRule(k) }, label)),
      el("span", { style: { flex: 1 } }), sizeSel) : null,
    r.groups.map((g) => group({ open: g.size > 50 * 1024 ** 2 },
      [el("strong", { class: "clip" }, g.members[0].path.split("/").pop()),
        badge(`${g.count} copies × ${fmtBytes(g.size)}`),
        el("span", { class: "num", style: { width: "130px" } }, `${fmtBytes(g.wasted)} wasted`)],
      list([
        { label: "Copy", cls: "path", render: (m) => pathCell(m.path) },
        { label: "Modified", caption: true, width: "120px", render: (m) => fmtDate(m.mtime) },
        { label: "", width: "170px", render: (m) => [keep[g.id] === m.path ? badge("keep") : "",
          m.in_use ? badge(` ${m.in_use}`, "warn", { title: "The desktop uses this file; it can't be deleted" }) : ""] },
      ], g.members, { select: (m) => (m.in_use ? null : { path: m.path, size: g.size }),
        actions: (m) => (m.in_use ? button({ variant: "small", onclick: () => openFolder(m.path) }, "Open") : rowActions(m.path, g.size)) }))),
    !r.groups.length && r.finished ? el("div", { class: "card empty" }, "No duplicates found.") : null,
    !r.finished ? el("div", { class: "card empty" }, "Click “Find duplicates” to compare files. The first search takes about a minute.") : null,
    r.group_count > 100 ? pager(p.offset, 100, r.group_count, (offset) => go("dups", { ...p, offset }),
      `groups ${p.offset + 1}–${Math.min(p.offset + 100, r.group_count)} of ${fmtNum(r.group_count)}`) : null);
}
