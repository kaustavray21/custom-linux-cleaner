"use strict";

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
      button({ variant: "small", onclick: () => open(c.path) }, c.name)])),
    el("p", { class: "sub" }, `${fmtBytes(node.size)} · ${fmtNum(node.count)} files · `,
      node.unit ? badge(node.unit.kind_label) : badge(node.owner_label),
      node.unit?.detail ? ` ${node.unit.detail}` : "",
      ` · newest change ${fmtAge(node.newest)} · `,
      button({ variant: "small", title: "Uses 1–2 of today's AI requests",
        onclick: () => askAi(node.path) }, "Ask AI about this folder")),
    card(
      slices.length ? treemap(slices, { label: node.name, onSelect: (sl) => sl.dir && open(sl.dir.path) })
        : el("div", { class: "empty" }, "Empty folder")),
    card(
      list([
        { label: "Name", cls: "name", render: (r) => r.isDir
          ? linkButton({ title: r.path, onclick: () => open(r.path) }, `${r.name}/`)
          : el("span", { title: r.path }, r.name) },
        { label: "Kind", width: "240px", render: (r) => r.isDir
          ? (r.unit ? badge(r.unit.kind_label, r.unit.detail ? ` · ${r.unit.detail}` : "")
            : r.unreadable ? badge("Needs administrator", "warn") : el("span", { class: "muted" }, `${fmtNum(r.count)} files`))
          : badge(r.owner === "user" ? r.category_label : "file") },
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
