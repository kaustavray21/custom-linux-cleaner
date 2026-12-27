"use strict";

// ---------------------------------------------------------------- Environments
async function renderEnvs(params) {
  const r = await api("/api/envs");
  const kind = params.kind || "venv";
  const items = r.items.filter((i) => (kind === "venv" ? i.kind === "venv" || i.kind === "conda_env" : i.kind === kind));
  const max = items[0]?.size || 1;
  const tabs = chips([
    ["venv", `Python envs · ${r.counts.venv + r.counts.conda_env} · ${fmtBytes(r.sizes.venv + r.sizes.conda_env)}`],
    ["node_modules", `node_modules · ${r.counts.node_modules} · ${fmtBytes(r.sizes.node_modules)}`],
  ], kind, (k) => go("envs", { kind: k }), "Environment type");
  const stale = items.filter((i) => i.stale);
  return el("div", {},
    el("h1", {}, "Environments"),
    el("p", { class: "sub" }, kind === "node_modules"
      ? "Each node_modules folder can be recreated with npm install / pnpm install in its project."
      : "Python virtual environments and conda envs. A venv can be recreated from the project's requirements, so deleting an unused one is usually safe."),
    tabs,
    stale.length ? el("div", { class: "toolbar" }, el("span", { class: "muted" },
      `${stale.length} not changed in 3+ months (${fmtBytes(stale.reduce((a, i) => a + i.size, 0))})`),
      button({ variant: "small", onclick: () => { selectItems(stale.map((i) => ({ path: i.path, size: i.size }))); render(); } },
        "Select all unused")) : null,
    card(list([
      { label: "Project", cls: "name", width: "22%", render: (i) => el("span", { title: i.project }, i.label) },
      { label: "Location", cls: "path", render: (i) => pathCell(i.path) },
      { label: "Info", width: "210px", render: (i) => [
        i.detail ? badge(i.detail) : null, " ",
        i.broken ? badge("Broken", "warn", { title: `Base Python missing: ${i.base_python}` }) : null,
        i.stale ? badge("Unused 3+ months") : null] },
      { label: "Last change", caption: true, width: "120px", render: (i) => fmtAge(i.newest) },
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
    section({ title: "Python packages (all environments combined)" },
      pk.slice(0, 300).map((g) => group({},
        [el("strong", { class: "clip" }, g.name), badge(`${g.copies} ${g.copies > 1 ? "copies" : "copy"}`),
          el("span", { class: "num", style: { width: "110px" } }, sizeCell(g.size, max))],
        list([
          { label: "Environment", width: "28%", cls: "name", render: (l) => l.env ? [l.env, " ", badge(l.env_kind)] : el("span", { class: "muted" }, l.env_kind) },
          { label: "site-packages", cls: "path", render: (l) => pathCell(l.site) },
          { label: "Size", cls: "num", width: "100px", render: (l) => fmtBytes(l.size) },
        ], g.locations, {
          select: (l) => ({ path: l.paths[0], size: l.size, warn: "Removes a package from an environment; prefer pip uninstall" }),
          actions: (l) => button({ variant: "small", onclick: () => openFolder(l.paths[0]) }, "Open") })))),
    section({ title: "Other libraries & SDK package stores" },
      list([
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
    card(list([
      { label: "Toolchain", cls: "name", render: (i) => el("span", { style: { paddingLeft: `${i.depth * 22}px` }, title: i.path },
        i.depth ? "↳ " : "", i.label) },
      { label: "Location", cls: "path", render: (i) => pathCell(i.path) },
      { label: "Last change", caption: true, width: "120px", render: (i) => fmtAge(i.newest) },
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
    dialog({
      title: `Remove Ollama model ${m.name}?`, confirmLabel: "Remove model", variant: "danger",
      body: [
        el("div", {}, `Frees about ${fmtBytes(m.freed_if_deleted)}`, m.freed_if_deleted < m.size ? " (some layers are shared with other models and are kept)." : "."),
        el("div", { class: "muted" }, "Runs \u201collama rm\u201d. Ollama models don't go to the Trash; you can download it again with ollama pull."),
      ],
      onConfirm: async () => {
        await api("/api/models/ollama/delete", { name: m.delete.id, root: m.delete.root });
        toast(`Removed ${m.name}`);
        render();
      },
    });
  };
  return el("div", {},
    el("h1", {}, "AI Models"),
    el("p", { class: "sub" }, `${fmtBytes(r.total)} of locally stored models: Hugging Face, Ollama, LM Studio, model caches and model files anywhere on disk.`),
    card(
      donut(r.groups.map((g) => ({ key: g.source, label: g.source, value: g.size, sub: `${g.items.length} items` })), { centerLabel: "models" })),
    r.groups.filter((g) => g.items.length).map((g) => section({ title: `${g.source} · ${fmtBytes(g.size)}` },
      list([
        { label: "Model", cls: "name", width: "30%", render: (m) => el("span", { title: m.path }, m.name) },
        { label: "Details", cls: "path", render: (m) => pathCell(m.detail || m.path) },
        { label: "Last change", caption: true, width: "120px", render: (m) => fmtAge(m.mtime) },
        { label: "Size", cls: "num", width: "110px", render: (m) => sizeCell(m.size, max) },
      ], g.items, {
        select: (m) => (m.delete.kind === "path" ? { path: m.path, size: m.size } : null),
        actions: (m) => m.delete.kind === "ollama"
          ? button({ variant: "small", onclick: () => ollamaDelete(m) }, "Remove")
          : rowActions(m.path, m.size, m.name),
      }))));
}
