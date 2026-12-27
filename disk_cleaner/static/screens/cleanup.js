"use strict";

// ---------------------------------------------------------------- Caches & junk
async function renderCaches() {
  const r = await api("/api/caches");
  const max = r.caches[0]?.size || 1;
  const selectGroup = (items) => { selectItems(items.map((i) => ({ path: i.path, size: i.size }))); render(); };
  return el("div", {},
    el("h1", {}, "Caches & Junk"),
    el("p", { class: "sub" }, "Caches are re-created automatically when needed, so they are usually the safest space to free. ",
      "Close the app that owns a cache before deleting it."),
    section({ title: `Caches · ${fmtBytes(r.cache_total)}`,
      actions: button({ variant: "small", onclick: () => selectGroup(r.caches) }, "Select all caches") },
      list([
        { label: "Cache", cls: "name", width: "26%", render: (i) => i.label },
        { label: "Location", cls: "path", render: (i) => pathCell(i.path) },
        { label: "Last change", caption: true, width: "120px", render: (i) => fmtAge(i.newest) },
        { label: "Size", cls: "num", width: "110px", render: (i) => sizeCell(i.size, max) },
      ], r.caches, { select: (i) => ({ path: i.path, size: i.size }), actions: (i) => rowActions(i.path, i.size, i.label) })),
    section({ title: "Build output & bytecode" },
      r.build_groups.map((g) => group({},
        [el("strong", { class: "clip" }, g.label), badge(`${fmtNum(g.items.length)} folders`),
          el("span", { class: "num", style: { width: "90px" } }, fmtBytes(g.size)),
          button({ variant: "small", onclick: (e) => { e.preventDefault(); selectGroup(g.items); } }, "Select all")],
        list([
          { label: "Folder", cls: "path", render: (i) => pathCell(i.path) },
          { label: "Size", cls: "num", width: "100px", render: (i) => fmtBytes(i.size) },
        ], g.items.slice(0, 500), { select: (i) => ({ path: i.path, size: i.size }), actions: (i) => rowActions(i.path, i.size) })))),
    section({ title: "Logs & temporary files", hint: "System logs need administrator rights; use: sudo journalctl --vacuum-size=200M" },
      list([
        { label: "Folder", cls: "name", render: (i) => i.label },
        { label: "Type", width: "160px", render: (i) => badge(i.kind_label) },
        { label: "Size", cls: "num", width: "110px", render: (i) => fmtBytes(i.size) },
      ], r.logs, { actions: (i) => button({ variant: "small", onclick: () => openFolder(i.path) }, "Open") })));
}

// ---------------------------------------------------------------- Trash
async function renderTrash() {
  const t = await api("/api/trash");
  const chosen = new Set();
  const status = el("strong", {}, "");
  const report = (res, verb) => {
    const failed = res.results.filter((r) => !r.ok);
    toast(failed.length ? `${failed.length} could not be ${verb}: ${failed[0].error}` : `${res.results.length} item(s) ${verb}`, 6000);
    render();
  };
  const restoreBtn = button({ variant: "primary", disabled: true, onclick: async () => {
    try {
      const res = await api("/api/trash/restore", { ids: [...chosen] });
      const conflicts = res.results.filter((r) => !r.ok && r.error.startsWith("Something already exists"));
      if (!conflicts.length) return report(res, "restored");
      render();  // show what did go back before asking about the rest
      dialog({
        title: "Restore with a new name?", confirmLabel: "Restore renamed",
        body: el("div", {}, `${conflicts.length} item(s) can't go back because something new is at the original place. They can be restored with "(restored)" added to the name.`),
        onConfirm: async () => {
          const again = await api("/api/trash/restore", { ids: conflicts.map((c) => c.id), rename: true });
          report({ results: [...res.results.filter((r) => r.ok), ...again.results] }, "restored");
        },
      });
    } catch (e) { toast(e.message); }
  } }, "Restore");
  const delBtn = button({ variant: "danger-outline", disabled: true, onclick: () => dialog({
    title: "Delete permanently?", confirmLabel: "Delete permanently", variant: "danger",
    body: el("div", { class: "notice" }, `${chosen.size} item(s) will be removed for good. This cannot be undone.`),
    onConfirm: async () => report(await api("/api/trash/delete", { ids: [...chosen] }), "deleted"),
  }) }, "Delete permanently");
  const emptyBtn = button({ variant: "danger", disabled: !t.items.length, onclick: () => dialog({
    title: "Empty Trash?", confirmLabel: "Empty Trash", variant: "danger",
    body: el("div", { class: "notice" }, `All ${fmtNum(t.items.length)} items (${fmtBytes(t.total)}) will be deleted for good. This cannot be undone.`),
    onConfirm: async () => {
      const r = await api("/api/trash/empty", {});
      toast(`Trash emptied · ${fmtBytes(r.freed)} freed${r.errors.length ? ` · ${r.errors.length} errors` : ""}`, 6000);
      render();
    },
  }) }, "Empty Trash");
  const update = () => {
    const size = t.items.filter((i) => chosen.has(i.id)).reduce((a, i) => a + i.size, 0);
    status.textContent = chosen.size ? `${chosen.size} selected · ${fmtBytes(size)}` : "";
    restoreBtn.disabled = delBtn.disabled = !chosen.size;
  };
  const tick = (i, on) => (on ? chosen.add(i.id) : chosen.delete(i.id));

  const max = Math.max(1, ...t.items.map((i) => i.size));
  return el("div", {},
    el("h1", {}, "Trash"),
    el("p", { class: "sub" }, `${fmtNum(t.items.length)} items · ${fmtBytes(t.total)}. `,
      "Items in the Trash still use disk space until you empty it."),
    el("div", { class: "toolbar" }, restoreBtn, delBtn, status, el("span", { style: { flex: 1 } }), emptyBtn),
    card(list([
      { label: "Name", render: (i) => el("span", { title: i.name }, i.name, i.is_dir ? "/" : "") },
      { label: "Original location", cls: "path", render: (i) => pathCell(i.original) },
      { label: "Where", width: "150px", render: (i) => (i.source === "Trash" ? el("span", { class: "muted" }, "Trash") : badge(i.source)) },
      { label: "Deleted", caption: true, width: "150px", render: (i) => (i.deleted ? i.deleted.replace("T", " ") : "–") },
      { label: "Size", cls: "num", render: (i) => sizeCell(i.size, max) },
    ], t.items, { empty: "The Trash is empty.", check: {
      has: (i) => chosen.has(i.id),
      set: (i, on) => { tick(i, on); update(); },
      all: (on) => { t.items.forEach((i) => tick(i, on)); update(); },
    } })));
}

// ---------------------------------------------------------------- History
async function renderHistory() {
  const h = await api("/api/history");
  const labels = { trash: "Moved to Trash", permanent: "Deleted permanently", restore: "Restored",
    delete_from_trash: "Deleted from Trash", empty_trash: "Emptied Trash", uninstall: "Uninstalled",
    system_apt_clean: "Cleaned APT cache", system_autoremove: "Removed unused packages", system_snap_old: "Removed old snap versions",
    ollama_rm: "Removed Ollama model" };
  return el("div", {}, el("h1", {}, "History"), el("p", { class: "sub" }, "Everything this app has deleted or restored."),
    card(list([
      { label: "Action", render: (r) => labels[r.action] || r.action },
      { label: "What", cls: "path", render: (r) => pathCell(r.path || r.item || "") },
      { label: "When", width: "170px", render: (r) => new Date(r.time * 1000).toLocaleString() },
      { label: "Size", cls: "num", render: (r) => (r.size ? fmtBytes(r.size) : "") },
    ], h.items, { empty: "Nothing yet." })));
}

// ---------------------------------------------------------------- Smart Clean
/** Caches and build output in one ticked list. Nothing moves until the usual confirmation. */
async function renderSmartClean() {
  const r = await api("/api/caches");
  const rows = [
    ...r.caches.filter((i) => i.size > 0).map((i) => ({ name: i.label, where: i.path, size: i.size, kind: "Cache", paths: [i] })),
    ...r.build_groups.filter((g) => g.size > 0).map((g) => ({ name: g.label, where: `${fmtNum(g.items.length)} folders`,
      size: g.size, kind: "Build output", paths: g.items })),
  ].sort((a, b) => b.size - a.size);
  const chosen = new Set(rows);
  const total = el("div", { class: "big" });
  const count = el("div", { class: "muted" });
  const go_ = button({ variant: "primary", onclick: () =>
    confirmDelete([...chosen].flatMap((row) => row.paths.map((p) => ({ path: p.path, size: p.size }))), "trash") }, "Review and move to Trash");
  const update = () => {
    total.textContent = fmtBytes([...chosen].reduce((a, row) => a + row.size, 0));
    count.textContent = `${chosen.size} of ${rows.length} groups ticked`;
    go_.disabled = !chosen.size;
  };
  const tick = (row, on) => (on ? chosen.add(row) : chosen.delete(row));
  const listing = list([
    { label: "Item", render: (row) => row.name },
    { label: "Where", cls: "path", render: (row) => pathCell(row.where) },
    { label: "Kind", width: "110px", render: (row) => badge(row.kind) },
    { label: "Size", cls: "num", render: (row) => fmtBytes(row.size) },
  ], rows, { empty: "Nothing to clean: no caches or build output found.", check: {
    has: (row) => chosen.has(row),
    set: (row, on) => { tick(row, on); update(); },
    all: (on) => { rows.forEach((row) => tick(row, on)); update(); },
  } });
  const all = listing.querySelector(".list-head input");
  if (all) all.checked = true;
  update();
  return el("div", {},
    el("h1", {}, "Smart Clean"),
    el("p", { class: "sub" }, "Caches and build output are re-created when needed. Close apps before cleaning their cache. ",
      "Personal files are never included."),
    card(el("div", { class: "storage-head" }, el("div", {}, total, count), go_),
      el("p", { class: "muted" }, "Space is freed once you empty the Trash. ", linkButton({ onclick: () => go("trash") }, "Open Trash"))),
    card(listing));
}
