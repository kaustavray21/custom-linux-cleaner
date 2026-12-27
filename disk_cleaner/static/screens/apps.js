"use strict";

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
  let removeData = false, plan = null;
  const d = dialog({
    title: `Uninstall ${app.name}?`, confirmLabel: "Uninstall", variant: "danger",
    body: el("div", { class: "muted" }, "Checking what will be removed…"),
    onConfirm: (confirm) => runAppsAction(app.id, removeData, confirm),
  });
  d.ready(false);
  const load = async () => {
    d.ready(false);
    try {
      plan = await api("/api/apps/plan", { id: app.id, remove_data: removeData });
    } catch (e) {
      d.body.replaceChildren(el("div", { class: "notice" }, e.message));
      return;
    }
    const dataBox = el("input", { type: "checkbox", checked: removeData, onchange: (e) => { removeData = e.target.checked; load(); } });
    d.body.replaceChildren(...[
      el("div", {}, el("strong", {}, plan.source === "apt" ? "Packages removed by apt:" : "Removes:"),
        el("ul", {}, plan.packages.slice(0, 40).map((p) => el("li", {}, p)),
          plan.packages.length > 40 ? el("li", {}, `…and ${plan.packages.length - 40} more`) : null)),
      el("label", {}, dataBox, app.id === "script:ollama" ? " Also delete downloaded models, settings and the 'ollama' system user" : " Also delete its settings and data",
        removeData && plan.data_bytes ? ` (${fmtBytes(plan.data_bytes)}, moved to Trash)` : ""),
      removeData && plan.trash_paths.length ? el("ul", { class: "muted" }, plan.trash_paths.map((p) => el("li", {}, p))) : null,
      ...plan.warnings.map((w) => el("div", { class: "notice" }, w)),
      app.running ? el("div", { class: "notice" }, `${app.name} is running. Close it first.`) : null,
      plan.needs_password ? el("div", { class: "muted" }, "You'll be asked for your password once; no more passwords until you close the app.")
        : plan.needs_admin ? el("div", { class: "muted" }, "🔓 No password needed: admin actions are unlocked for this session.") : null,
    ].filter(Boolean));
    d.requireDelete(!!plan.confirm);
    d.ready(true);
  };
  load();
}

function clearCacheModal(app) {
  const items = app.cache.filter((c) => c.size !== 0);
  const total = items.reduce((a, c) => a + (c.size || 0), 0);
  dialog({
    title: `Clear ${app.name}'s cache?`, confirmLabel: "Clear cache",
    body: [
      el("div", {}, `${items.length} folder${items.length > 1 ? "s" : ""} · ${fmtBytes(total)}`),
      el("ul", {}, items.map((c) => el("li", {}, c.path, c.shared ? badge(" shared with another app", "warn") : null))),
      el("div", { class: "muted" }, "Caches are re-created when the app needs them. They are deleted right away (not moved to Trash), so the space is freed now."),
      app.running ? el("div", { class: "notice" }, `${app.name} is running. Close it first, or it may misbehave.`) : null,
    ],
    onConfirm: async () => {
      const res = await api("/api/delete", { paths: items.map((c) => c.path), mode: "permanent", confirm: "DELETE" });
      const failed = res.results.filter((r) => !r.ok);
      toast(failed.length ? `${failed.length} failed: ${failed[0].error}` : `Cache cleared · ${fmtBytes(res.freed)} freed`, 6000);
      await api("/api/apps?refresh=1");
      render();
    },
  });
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
  if (admin.unlocking) { poll(); return badge("Waiting for your password…"); }
  if (admin.active) {
    return el("span", { class: "admin-badge on", title: `Unlocked ${fmtAge(admin.since)}` }, "🔓 Admin unlocked for this session ",
      linkButton({ onclick: async () => {
        try { await api("/api/admin/lock", {}); toast("Locked: the next admin action will ask for your password"); render(); }
        catch (e) { toast(e.message); }
      } }, "Lock"));
  }
  return el("span", { class: "admin-badge" }, "🔒 Admin actions locked ",
    linkButton({ onclick: async () => { await api("/api/admin/unlock", {}); render(); } }, "Unlock"),
    admin.error ? el("span", { class: "muted" }, ` · ${admin.error}`) : null);
}

function systemTile(label, value, sub, action, verb, hint, admin) {
  const ask = () => dialog({
    title: `${verb}?`, confirmLabel: verb,
    body: [el("div", {}, hint), el("div", { class: "muted" }, adminNote(admin))],
    onConfirm: () => runAppsAction(`system:${action}`, false),
  });
  return statTile({ value: fmtBytes(value), label, sub, hint },
    el("div", {}, button({ variant: "small", disabled: !value, onclick: ask }, verb)));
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
      linkButton({ onclick: () => go("apps", { ...params, refresh: 1 }) }, "Refresh"), " · ", adminBadge(r.admin)),
    el("div", { id: "apps-job", class: "card job", hidden: !r.job.running }),
    el("div", { class: "grid four" },
      systemTile("Old snap versions", sys.snap_old_size, `${sys.snap_old.length} old revisions`, "snap_old", "Remove old versions",
        "Snap keeps the previous version of every snap. Removing them frees space; the current versions stay.", r.admin),
      systemTile("APT download cache", sys.apt_cache, "downloaded .deb files", "apt_clean", "Clean APT cache",
        "Deletes downloaded package files in /var/cache/apt. Installed software is not affected.", r.admin),
      systemTile("Unused packages", sys.autoremove_size, `${sys.autoremove.length} packages`, "autoremove", "Remove unused packages",
        `Packages installed as dependencies that nothing needs any more: ${sys.autoremove.map((p) => p.name).join(", ") || "none"}.`, r.admin)),
    chips([["apps", `Your apps (${r.apps.length})`], ["apt", `APT packages (${fmtNum(r.counts.apt)})`],
      ["snap", `Snaps (${r.counts.snap})`], ["flatpak", `Flatpak (${r.counts.flatpak})`]], tab, (k) => go("apps", { tab: k }), "Package source"));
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
    box.replaceChildren(list([
      { label: "App", cls: "name", render: (a) => el("div", { class: "app-cell" }, appIcon(a.id, a.has_icon, a.name),
        el("div", { style: { minWidth: 0 } }, el("div", { class: "app-name", title: a.name }, a.name,
          a.running ? badge(a.service ? " service running" : " running", "good") : null),
          el("details", { class: "app-more" }, el("summary", { class: "muted" }, a.comment || a.package),
            el("div", { class: "muted" }, `Package: ${a.package}${a.version ? ` · ${a.version}` : ""}`,
              a.install_dir ? ` · ${a.install_dir}` : ""),
            [...a.cache.map((c) => ["Cache", c]), ...a.data.map((d) => ["Data", d])].map(([k, d]) =>
              el("div", { class: "muted" }, `${k}: `, linkButton({ onclick: () => openFolder(d.path) }, d.path),
                d.size != null ? ` · ${fmtBytes(d.size)}` : "", d.shared ? " · shared" : "")),
            a.old_revisions?.length ? el("div", { class: "muted" }, `${a.old_revisions.length} old snap version(s): ${fmtBytes(a.old_revisions.reduce((x, o) => x + o.size, 0))}`) : null))) },
      { label: "Source", width: "150px", render: (a) => badge(SOURCE_LABEL[a.source] || a.source) },
      { label: "Last opened", caption: true, width: "120px", render: (a) => lastOpened(a, r.usage_known ?? true) },
      { label: "Program", cls: "num", width: "90px", render: (a) => fmtBytes(a.size) },
      { label: "Cache", cls: "num", width: "90px", render: (a) => (a.cache_size ? fmtBytes(a.cache_size) : el("span", { class: "muted" }, "–")) },
      { label: "Data", cls: "num", width: "90px", render: (a) => (a.data_size ? fmtBytes(a.data_size) : el("span", { class: "muted" }, "–")) },
      { label: "Total", cls: "num", width: "100px", render: (a) => sizeCell(total(a), max) },
    ], rows, { actionsWidth: "200px", empty: "No apps match.", actions: (a) => [
      button({ variant: "small", disabled: !a.cache_size, onclick: () => clearCacheModal(a) }, "Clear cache"), " ",
      button({ variant: "small danger-outline", disabled: !!a.blocked && !a.id.startsWith("manual:"),
        title: a.blocked || "Uninstall", onclick: () => uninstallModal(a) }, "Uninstall")] }));
  };
  search.oninput = draw;
  source.onchange = draw;
  sort.onchange = draw;
  draw();
  return el("div", {}, head, el("div", { class: "toolbar" }, search, source, sort), card(box));
}

async function renderPackages(source, apps) {
  const { items } = await api(`/api/apps/packages?source=${source}`);
  const appIds = new Set(apps.map((a) => a.id));
  const search = el("input", { type: "search", placeholder: `Search ${items.length} packages` });
  const onlyMine = source === "apt" ? el("input", { type: "checkbox" }) : null;
  const box = el("div");
  const info = (p) => source === "apt" ? [p.auto ? badge("dependency") : badge("installed by you", "good"), " ", el("span", { class: "muted" }, p.summary)]
    : source === "snap" ? [p.blocked ? badge("system") : null, p.notes?.length ? ` ${p.notes.join(", ")}` : "",
      p.old?.length ? el("span", { class: "muted" }, ` · ${p.old.length} old version(s) ${fmtBytes(p.old.reduce((a, o) => a + o.size, 0))}`) : ""]
      : [badge(p.kind), ` ${p.installation} · ${p.appid}`];
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const rows = items.filter((p) => (!q || `${p.name} ${p.summary || ""} ${p.appid || ""}`.toLowerCase().includes(q)) &&
      (!onlyMine || !onlyMine.checked || !p.auto));
    const max = Math.max(1, ...rows.map((p) => p.size));
    box.replaceChildren(list([
      { label: "Package", cls: "name", width: "26%", render: (p) => el("span", { title: p.name }, p.name, appIds.has(p.id) ? badge(" app") : null) },
      { label: "Version", width: "150px", cls: "name", render: (p) => el("span", { title: p.version }, p.version) },
      { label: "About", cls: "name", render: info },
      { label: "Size", cls: "num", width: "110px", render: (p) => sizeCell(p.size, max) },
    ], rows.slice(0, 400), { empty: "No packages match.", actions: (p) => button({
      variant: "small danger-outline", disabled: !!p.blocked, title: p.blocked || "Remove",
      onclick: () => uninstallModal({ id: p.id, name: p.name, running: false }) }, "Remove") }),
    ...(rows.length > 400 ? [el("div", { class: "more muted" }, `Showing 400 of ${fmtNum(rows.length)}; search to narrow down.`)] : []));
  };
  search.oninput = draw;
  if (onlyMine) onlyMine.onchange = draw;
  draw();
  return el("div", {}, el("div", { class: "toolbar" }, search,
    onlyMine ? el("label", {}, onlyMine, " Only packages installed by you") : null), card(box));
}
