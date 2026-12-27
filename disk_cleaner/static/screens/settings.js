"use strict";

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
      toast("Saved", 1500);
      render();
    } catch (e) { toast(e.message, 8000); }
  };
  const fmtSys = (v) => (v && v !== "n/a" ? v : "–");
  const row = (label, control, hint) => el("div", { style: { display: "grid", gridTemplateColumns: "260px 1fr", gap: "12px", alignItems: "start", marginBottom: "14px" } },
    el("label", {}, el("strong", {}, label), hint ? el("div", { class: "muted", style: { fontSize: "12px" } }, hint) : null), control);
  const page = el("div", {},
    el("h1", {}, "Settings"),
    el("p", { class: "sub" }, "Changes are saved as you make them."),
    section({ title: "Automatic scanning" },
      row("Scan automatically", el("label", {}, auto, " Rescan in the background and when files change"),
        "Uses a systemd user timer when the app is closed"),
      row("Background scan interval", hours),
      row("Background service", svc.installed
        ? el("div", {}, el("div", {}, svc.enabled ? "Installed and enabled" : "Installed, disabled"),
          el("div", { class: "muted" }, `Next run: ${fmtSys(svc.next_run)}`),
          el("div", { class: "muted" }, `Last run: ${fmtSys(svc.last_run)}${svc.last_result ? ` · result: ${svc.last_result}` : ""}`),
          el("div", { class: "muted" }, "Log: ", el("code", {}, svc.log_command)),
          el("div", { class: "toolbar", style: { marginTop: "8px" } },
            button({ variant: "small", onclick: () => api("/api/service/run", {}).then(() => toast("Background scan started")).catch((e) => toast(e.message)) }, "Run background scan now"),
            button({ variant: "small", onclick: () => save({ install_service: true }) }, "Repair service")))
        : el("div", {}, el("div", { class: "muted" }, "Not installed yet."),
          button({ variant: "small primary", onclick: () => save({ install_service: true }) }, "Install background service")))),
    section({ title: "Scanning & duplicates" },
      row("Scanned folders", el("div", {}, (st.roots || ["/"]).join(", "), el("div", { class: "muted" }, "The whole system; virtual filesystems are skipped.")) ),
      row("Folders to skip", excl, "e.g. a backup drive you never want to clean"),
      row("Smallest file checked for duplicates", dup)),
    section({ title: "Administrator password" },
      row("Unlock when the app opens", el("label", {}, adminStart, " Ask for the password once when Disk Cleaner opens"),
        "Uninstalling apps and system clean-up then need no password until you close the window. Off: asked at the first such action instead — still once per session."),
      row("This session", el("div", {}, adminBadgeSimple(adminSt)))),
    section({ title: "AI Advisor (Gemini)" },
      row("API key", ai.key_found ? el("div", {}, "Found", el("div", { class: "muted" }, ai.key_source))
        : el("div", { class: "notice" }, "Missing: add GEMINI_API_KEY=… to the .env file in the app folder.")),
      row("AI Advisor", el("label", {}, aiOn, " Turn on AI suggestions"), "Sends file names, sizes and dates to Google — never contents"),
      row("Daily review", el("label", {}, aiDaily, " Review after the daily background scan"), "Uses 1–3 requests per day"),
      row("Notification", el("label", {}, aiNotify, " Show a desktop notification after the daily review")),
      row("Model", aiModel, "Default gemini-3.5-flash-lite"),
      row("Daily request limit", aiCap, `Free tier allows 20/day · used today: ${ai.budget.used}`)));
  // Every control saves as soon as it changes.
  [aiOn, aiDaily, aiNotify, aiModel, aiCap, auto, hours, adminStart, dup, excl].forEach((c) => (c.onchange = () => save()));
  return page;
}
