"use strict";

// ---------------------------------------------------------------- AI Advisor
async function askAi(folder) {
  try {
    await api("/api/ai/review", folder ? { folder } : {});
    toast(folder ? "Asking the AI about this folder…" : "AI review started…");
    go("advisor");
  } catch (e) { toast(e.message, 8000); }
}
const fmtTime = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

// The conversation lives here, not on disk: it is gone when the app closes.
const chat = { turns: [], busy: false, draft: "" };
const STARTERS = ["What is using the most space?", "What can I safely delete?", "Which old projects can go?",
  "Why is my disk so full?"];

function chatCard(st) {
  const log = el("div", { class: "chat-log", role: "log", "aria-live": "polite" });
  const suggest = el("div", { class: "chips" });
  const note = el("div", { class: "muted chat-note" });
  const why = !st.key_found ? "Add a Gemini API key to use the chat." : !st.settings.enabled ? "The AI Advisor is turned off in Settings."
    : st.budget.left <= 0 ? "Today's AI requests are used up." : "";
  let left = st.budget.left;
  const input = el("textarea", { rows: 2, maxlength: 1000, placeholder: why || "Ask about your disk… (Enter to send)",
    "aria-label": "Question for the AI Advisor", disabled: !!why,
    oninput: (e) => (chat.draft = e.target.value),
    onkeydown: (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); } } });
  input.value = chat.draft;
  const sendBtn = button({ variant: "primary", onclick: () => send(input.value) }, "Send");

  const bubble = (t) => el("div", { class: `bubble ${t.role}${t.error ? " error" : ""}` },
    el("div", {}, t.text),
    t.redacted ? el("div", { class: "caption" }, "Something that looked like a secret was blanked before sending.") : null,
    (t.items || []).map((i) => el("div", { class: "chat-item" },
      el("span", { class: "clip", title: i.path }, i.path), el("strong", {}, fmtBytes(i.size)),
      button({ variant: "small", onclick: () => openFolder(i.path) }, "Open"),
      i.is_dir ? button({ variant: "small", onclick: () => go("explorer", { path: i.path }) }, "Look inside") : null,
      button({ variant: "small", onclick: () => confirmDelete([{ path: i.path, size: i.size }], "trash") }, "Trash"))));

  function draw() {
    const out = [...chat.turns.map(bubble)];
    if (chat.busy) out.push(el("div", { class: "bubble model typing" }, "Thinking…"));
    if (!out.length) out.push(el("div", { class: "empty" }, "Ask a question, or pick one below."));
    log.replaceChildren(...out);
    log.scrollTop = log.scrollHeight;
    const last = chat.turns[chat.turns.length - 1];
    const ideas = !chat.turns.length ? STARTERS : last?.followups || [];
    suggest.replaceChildren(...ideas.map((text) =>
      el("button", { type: "button", class: "chip", disabled: !!why || chat.busy, onclick: () => send(text) }, text)));
    sendBtn.disabled = !!why || chat.busy;
    note.textContent = `${left} AI request(s) left today. File names, sizes and ages are sent to Google, never file contents.`;
  }
  async function send(text) {
    text = text.trim();
    if (!text || chat.busy || why) return;
    const history = chat.turns.filter((t) => !t.error).map((t) => ({ role: t.role, text: t.text }));
    chat.turns.push({ role: "user", text });
    chat.busy = true;
    chat.draft = input.value = "";
    draw();
    try {
      const r = await api("/api/ai/chat", { message: text, history });
      left = r.budget.left;
      chat.turns.push({ role: "model", text: r.answer, items: r.items, followups: r.followups, redacted: r.redacted });
    } catch (e) {
      chat.turns.push({ role: "model", text: e.message, error: true });
    }
    chat.busy = false;
    if (log.isConnected) draw();
    else if (state.screen === "advisor") render();  // the screen was rebuilt while waiting
  }
  const showSent = async () => {
    try {
      const { text } = await api("/api/ai/context");
      const close = modal(el("h2", {}, "What a question sends about your disk"),
        el("div", { class: "muted" }, "Plus your question and this conversation, with secret-looking values blanked."),
        el("pre", { class: "sent" }, text),
        el("div", { class: "buttons" }, button({ onclick: () => close() }, "Close")));
    } catch (e) { toast(e.message); }
  };
  draw();
  return section({ title: "Ask the AI Advisor", actions: [
    button({ variant: "small", onclick: showSent }, "What gets sent?"),
    button({ variant: "small", onclick: () => { if (!chat.busy) { chat.turns = []; draw(); } } }, "Clear chat")] },
  log, suggest, el("div", { class: "chat-input" }, input, sendBtn), note);
}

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
      button({ variant: "primary", disabled: !canAsk, onclick: () => askAi(), title: "Uses 1–3 requests" },
        st.running ? "Reviewing…" : "Ask again"),
      picker, el("span", { style: { flex: 1 } }),
      report ? el("span", { class: "muted" }, `Report from ${fmtTime(report.created)}`) : null),
    notices.length ? el("div", { style: { display: "grid", gap: "8px", marginBottom: "16px" } }, notices) : null);

  if (st.running) {
    head.append(card(
      el("strong", {}, st.focus ? `Reviewing ${st.focus}…` : "Reviewing the whole system…"),
      el("div", { class: "muted" }, "Checking candidates locally, then asking Gemini. This takes 10–60 seconds.")));
  }
  if (!report) {
    return el("div", {}, head, chatCard(st), card(el("div", { class: "empty" },
      "No AI review yet. Press “Ask again” to get your first summary and suggestions.")));
  }

  const keepBtn = (s) => button({ variant: "small", title: "Don't suggest this again",
    onclick: async () => { await api("/api/ai/keep", { path: s.path, keep: true }); toast("Won't suggest it again"); render(); } }, "Keep");
  const badges = (s) => el("div", {},
    badge(s.risk === "safe" ? "safe" : "caution", s.risk === "safe" ? "good" : "warn"), " ", badge(`${s.confidence} confidence`));
  const cols = (max) => [
    { label: "Item", render: (s) => el("div", {}, el("div", { class: "pathline", title: s.path }, el("span", {}, s.path + (s.is_dir ? "/" : ""))),
      el("div", { class: "muted reason", title: s.signals.join("\n") }, s.reason)) },
    { label: "Type", width: "170px", render: (s) => badge(s.kind) },
    { label: "Assessment", width: "130px", render: badges },
    { label: "Size", cls: "num", width: "100px", render: (s) => sizeCell(s.size, max) },
  ];
  const toTrash = report.suggestions.filter((s) => s.action === "trash");
  const toReview = report.suggestions.filter((s) => s.action === "review");
  const max = Math.max(1, ...report.suggestions.map((s) => s.size));
  const opts = { select: (s) => ({ path: s.path, size: s.size, warn: s.warn }), actionsWidth: "190px",
    actions: (s) => [button({ variant: "small", onclick: () => openFolder(s.path) }, "Open"), " ", keepBtn(s), " ",
      button({ variant: "small", onclick: () => confirmDelete([{ path: s.path, size: s.size, warn: s.warn }], "trash") }, "Trash")] };
  const selectAll = () => { selectItems(toTrash.map((s) => ({ path: s.path, size: s.size, warn: s.warn }))); render(); };

  return el("div", {}, head, chatCard(st),
    el("div", { class: "card ai-summary" },
      el("h2", {}, report.focus ? `About ${report.focus}` : "Today's summary"),
      el("p", {}, report.summary || "No summary."),
      report.highlights.length ? el("ul", {}, report.highlights.map((h) => el("li", {}, h))) : null,
      report.growth?.length ? el("div", {}, el("strong", {}, "Grew since the last review"),
        el("ul", {}, report.growth.map((g) => el("li", {}, `${g.path}: +${fmtBytes(g.grew_by)} (now ${fmtBytes(g.now)})${g.new ? " · new" : ""}`)))) : null),
    section({ title: `Suggested to move to Trash · ${fmtBytes(report.trash_bytes)}`,
      actions: toTrash.length ? button({ variant: "small", onclick: selectAll }, "Select all") : null },
    list(cols(max), toTrash, { ...opts, empty: "Nothing the AI is confident about." })),
    section({ title: "Worth a look", hint: "Possibly deletable, but check first: personal files, things in use or with unsaved git work." },
      list(cols(max), toReview, { ...opts, empty: "Nothing to review." })),
    report.apps?.length ? section({ title: "Applications",
      hint: "Based on when each app was last opened. Removal is only suggested for apps unused for 2+ months." },
      list([
        { label: "App", cls: "name", render: (a) => el("div", { class: "app-cell" }, appIcon(a.app_id, a.has_icon, a.name),
          el("div", { style: { minWidth: 0 } }, el("div", { class: "app-name" }, a.name, " ",
            el("span", { class: `badge ${a.action === "keep" ? "good" : "warn"}` }, a.action === "keep" ? "keep" : "remove")),
            el("div", { class: "muted reason" }, a.reason))) },
        { label: "Source", width: "110px", render: (a) => badge(SOURCE_LABEL[a.source] || a.source) },
        { label: "Last opened", caption: true, width: "120px", render: (a) => (a.last_opened ? fmtAge(a.last_opened) : el("span", { class: "muted", title: "The desktop has no record of opening it" }, "No record")) },
        { label: "Space", cls: "num", width: "100px", render: (a) => fmtBytes(a.size + a.cache_size + a.data_size) },
      ], report.apps, { actionsWidth: "170px", actions: (a) => [
        a.action === "remove" ? button({ variant: "small danger-outline", onclick: () => uninstallModal({ id: a.app_id, name: a.name }) }, "Uninstall") : null, " ",
        button({ variant: "small", title: "Don't suggest this app again", onclick: async () => {
          await api("/api/ai/keep", { app_id: a.app_id, keep: true }); toast("Won't suggest it again"); } }, "Keep")] })) : null,
    report.gone ? el("p", { class: "muted" }, `${report.gone} suggestion(s) hidden: already deleted or uninstalled.`) : null,
    el("p", { class: "muted" }, `${report.candidates} candidates checked locally · ${report.requests} AI request(s)`,
      report.dropped ? ` · ${report.dropped} suggestion(s) dropped by safety checks` : ""),
    st.keep.length ? group({}, el("strong", {}, `Never suggest (${st.keep.length})`),
      list([{ label: "Path", cls: "path", render: (p) => pathCell(p) }], st.keep, {
        actions: (p) => button({ variant: "small", onclick: async () => {
          await api("/api/ai/keep", { path: p, keep: false }); render(); } }, "Remove") })) : null);
}
