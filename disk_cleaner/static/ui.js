"use strict";
/* Shared components. Screens build their UI from these, not from raw buttons or tables. */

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
    else if (k === "style" && typeof v === "object") {
      for (const [prop, val] of Object.entries(v)) prop.startsWith("--") ? node.style.setProperty(prop, val) : (node.style[prop] = val);
    }
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}
const svg = (tag, attrs = {}, ...children) => el(tag, { ...attrs, svg: true }, ...children);

// ---------------------------------------------------------------- buttons, chips, badges
/** variant: "", "primary", "danger", "danger-outline", optionally with "small". */
function button({ variant = "", ...attrs }, ...children) {
  return el("button", { type: "button", class: `btn ${variant}`.trim(), ...attrs }, ...children);
}
const linkButton = (attrs, ...children) => el("button", { type: "button", class: "link", ...attrs }, ...children);
const badge = (text, tone = "", attrs = {}) => el("span", { class: `badge ${tone}`.trim(), ...attrs }, text);

/** A row of pills, one of them on. options: [[value, label]] */
function chips(options, current, onPick, label) {
  return el("div", { class: "chips", role: "group", "aria-label": label }, options.map(([value, text]) =>
    el("button", { type: "button", class: "chip", "aria-pressed": value === current ? "true" : "false",
      onclick: () => onPick(value) }, text)));
}

// ---------------------------------------------------------------- cards
const card = (...children) => el("div", { class: "card" }, ...children);
/** A card with a heading; `actions` sit on the right of it. */
function section({ title, hint, actions }, ...body) {
  return el("section", { class: "card" },
    el("div", { class: "card-head" }, el("h2", {}, title), actions),
    hint ? el("p", { class: "muted" }, hint) : null, ...body);
}
/** A clickable (onclick) or plain number card. */
function statTile({ value, label, sub, hint, onclick }, ...extra) {
  return el(onclick ? "button" : "div", { class: `card tile${onclick ? "" : " static"}`, title: hint, onclick },
    el("span", { class: "value" }, value), el("span", { class: "label" }, label),
    sub ? el("span", { class: "label" }, sub) : null, ...extra);
}
/** A collapsible block: `head` is shown, `body` opens under it. */
function group({ open = false } = {}, head, ...body) {
  return el("details", { class: "group", open }, el("summary", {}, head), el("div", {}, ...body));
}

// ---------------------------------------------------------------- list rows
/**
 * columns: [{key, label, render(row), cls, width, caption}]. The first column is the row's title;
 * a "path" column sits under it, "num" columns line up on the right, the rest are side notes.
 * opts: {select: row => item|null, check: {has(row), set(row, on), all(on)}, actions(row),
 *        actionsWidth, empty}
 */
function list(columns, rows, opts = {}) {
  if (!rows.length) return el("div", { class: "empty" }, opts.empty || "Nothing here.");
  const content = (c, row) => (c.render ? c.render(row) : row[c.key]);
  const [main, ...rest] = columns;
  const paths = rest.filter((c) => c.cls === "path");
  const nums = rest.filter((c) => c.cls === "num");
  const notes = rest.filter((c) => c.cls !== "path" && c.cls !== "num");
  const selectable = opts.select || opts.check;

  const checkbox = (row) => {
    if (opts.check) {
      return el("input", { type: "checkbox", "aria-label": "Select", checked: opts.check.has(row),
        onchange: (e) => opts.check.set(row, e.target.checked) });
    }
    const item = opts.select(row);
    return item ? el("input", { type: "checkbox", class: "sel", "aria-label": "Select", "data-path": item.path,
      checked: selection.has(item.path), onchange: (e) => toggleSelect(item, e.target.checked) }) : null;
  };
  const items = rows.map((row) => el("li", { class: "row" },
    selectable ? el("div", { class: "row-check" }, checkbox(row)) : null,
    el("div", { class: "row-main" },
      el("div", { class: `row-title ${main.cls === "path" ? "pathline" : ""}` }, content(main, row)),
      paths.map((c) => el("div", { class: "row-sub pathline" }, content(c, row)))),
    notes.map((c) => el("div", { class: "row-note", style: c.width ? { width: `min(${c.width}, 150px)` } : null },
      c.caption ? el("span", { class: "caption" }, c.label) : null, el("div", {}, content(c, row)))),
    nums.length ? el("div", { class: "row-nums" }, nums.map((c) => el("div", { class: "row-num" },
      nums.length > 1 ? el("span", { class: "caption" }, c.label) : null, el("div", {}, content(c, row))))) : null,
    opts.actions ? el("div", { class: "row-actions", style: { minWidth: opts.actionsWidth || "150px" } }, opts.actions(row)) : null));

  return el("div", {},
    opts.check?.all ? el("label", { class: "list-head" },
      el("input", { type: "checkbox", onchange: (e) => {
        e.target.closest("label").parentNode.querySelectorAll(".row-check input").forEach((c) => (c.checked = e.target.checked));
        opts.check.all(e.target.checked);
      } }), "Select all") : null,
    el("ul", { class: "list" }, items));
}
/** Previous / Next under a long list. */
function pager(offset, limit, count, onGo, info) {
  return el("div", { class: "toolbar more" },
    button({ variant: "small", disabled: offset === 0, onclick: () => onGo(Math.max(0, offset - limit)) }, "← Previous"),
    el("span", { class: "muted" }, info),
    button({ variant: "small", disabled: offset + limit >= count, onclick: () => onGo(offset + limit) }, "Next →"));
}

// ---------------------------------------------------------------- selection bar
const selection = new Map(); // path -> {path, size, label, warn}

function toggleSelect(item, on) {
  if (on) selection.set(item.path, item);
  else selection.delete(item.path);
  // The same item can be listed twice (e.g. Overview), so keep its boxes in step.
  document.querySelectorAll("input.sel").forEach((c) => { if (c.dataset.path === item.path) c.checked = on; });
  renderSelbar();
}
function selectItems(items) {
  items.forEach((i) => selection.set(i.path, i));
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
    el("div", { class: "grow" }, el("strong", {}, `${selection.size} selected · ${fmtBytes(total)}`),
      el("div", { class: "muted" }, "Moved items free their space once the Trash is emptied.")),
    button({ onclick: clearSelection }, "Clear"),
    button({ variant: "primary", onclick: () => confirmDelete([...selection.values()], "trash") }, "Move to Trash"),
    button({ variant: "danger-outline", onclick: () => confirmDelete([...selection.values()], "permanent") }, "Delete permanently"));
}

// ---------------------------------------------------------------- dialog
let dialogClose = null;
function modal(...content) {
  dialogClose?.();
  const back = $("#modal");
  const before = document.activeElement;
  const box = el("div", { class: "modal", role: "dialog", "aria-modal": "true" }, ...content);
  back.replaceChildren(box);
  back.hidden = false;
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const close = () => {
    if (dialogClose !== close) return;
    dialogClose = null;
    removeEventListener("keydown", onKey);
    back.hidden = true;
    back.replaceChildren();
    before?.focus?.();
  };
  addEventListener("keydown", onKey);
  back.onclick = (e) => { if (e.target === back) close(); };
  dialogClose = close;
  return close;
}

/**
 * The one confirmation dialog.
 * {title, body, confirmLabel, variant, typeDelete, onConfirm(typed)}; onConfirm may be async:
 * the dialog closes when it succeeds and shows the error (and stays open) when it throws.
 * Returns {close, body, ready(bool), requireDelete(bool)} for dialogs that load their contents.
 */
function dialog({ title, body = [], confirmLabel, variant = "primary", typeDelete = false, onConfirm }) {
  let input = null;
  const content = el("div", { class: "modal-body" }, body);
  const typing = el("div");
  const ok = button({ variant, onclick: async () => {
    if (input && input.value.trim() !== "DELETE") { input.focus(); return; }
    ok.disabled = true;
    try {
      await onConfirm(input ? "DELETE" : "");
      close();
    } catch (e) { ok.disabled = false; toast(e.message, 8000); }
  } }, confirmLabel);
  const cancel = button({ onclick: () => close() }, "Cancel");
  const close = modal(el("h2", {}, title), content, typing, el("div", { class: "buttons" }, cancel, ok));
  const requireDelete = (on) => {
    input = on ? el("input", { placeholder: "Type DELETE to confirm", "aria-label": "Type DELETE to confirm",
      onkeydown: (e) => { if (e.key === "Enter") ok.click(); } }) : null;
    typing.replaceChildren(...(input ? [input] : []));
    (input || cancel).focus();
  };
  requireDelete(typeDelete);
  return { close, body: content, requireDelete, ready: (on) => (ok.disabled = !on) };
}

// ---------------------------------------------------------------- messages
/** toast("Saved"), toast("Failed", 8000), toast("Moved", {ms, action: {label, run}}) */
function toast(msg, opts = {}) {
  const { ms = 3500, action } = typeof opts === "number" ? { ms: opts } : opts;
  const t = $("#toast");
  const hide = () => { clearTimeout(toast.timer); t.hidden = true; };
  t.replaceChildren(el("span", {}, msg),
    ...(action ? [el("button", { type: "button", class: "toast-action", onclick: () => { hide(); action.run(); } }, action.label)] : []),
    el("button", { type: "button", class: "toast-x", "aria-label": "Dismiss message", onclick: hide }, "×"));
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(hide, ms);
}
