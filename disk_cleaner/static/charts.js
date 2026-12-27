"use strict";
/* Tooltip and donut chart. Uses the helpers in ui.js. */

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

// ---------------------------------------------------------------- treemap
/** Squarified layout: rectangles (in %) whose areas match the values, as close to square as possible. */
function squarify(values, width, height) {
  const out = [];
  const total = values.reduce((a, v) => a + v, 0);
  let x = 0, y = 0, w = width, h = height, i = 0;
  const areas = values.map((v) => (v / total) * width * height);
  const worst = (row, side) => {
    const sum = row.reduce((a, v) => a + v, 0);
    return Math.max((side * side * Math.max(...row)) / (sum * sum), (sum * sum) / (side * side * Math.min(...row)));
  };
  while (i < areas.length) {
    const side = Math.min(w, h);
    const row = [areas[i++]];
    while (i < areas.length && worst([...row, areas[i]], side) <= worst(row, side)) row.push(areas[i++]);
    const thick = row.reduce((a, v) => a + v, 0) / side;
    let off = 0;
    for (const area of row) {
      const len = area / thick;
      out.push(w >= h ? { x, y: y + off, w: thick, h: len } : { x: x + off, y, w: len, h: thick });
      off += len;
    }
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
  }
  return out.map((r) => ({ x: (r.x / width) * 100, y: (r.y / height) * 100, w: (r.w / width) * 100, h: (r.h / height) * 100 }));
}
/** slices: [{label, value, sub, dir?}] biggest first. Bigger block, more space; click a folder to go in. */
function treemap(slices, opts = {}) {
  const MAX = 24;
  let shown = slices.filter((s) => s.value > 0);
  if (!shown.length) return el("div", { class: "empty" }, "Nothing with a size here.");
  if (shown.length > MAX) {
    const rest = shown.slice(MAX - 1);
    shown = [...shown.slice(0, MAX - 1), { label: `${rest.length} smaller items`, value: rest.reduce((a, s) => a + s.value, 0) }];
  }
  const total = shown.reduce((a, s) => a + s.value, 0);
  const rects = squarify(shown.map((s) => s.value), 1000, 360);
  return el("div", { class: "treemap", role: "group", "aria-label": `Space used in ${opts.label}` }, shown.map((s, i) => {
    const r = rects[i];
    const roomy = r.w > 9 && r.h > 13;
    return el("button", { type: "button", class: `block${s.dir ? "" : " flat"}`,
      "aria-label": `${s.label}, ${fmtBytes(s.value)}`,
      style: { left: `${r.x}%`, top: `${r.y}%`, width: `${r.w}%`, height: `${r.h}%`, "--c": `var(--series-${(i % 8) + 1})` },
      onmouseenter: (e) => tip.show(e, [el("b", {}, s.label), `${fmtBytes(s.value)} · ${fmtPct(s.value / total)}`,
        s.sub ? el("div", { class: "muted" }, s.sub) : null]),
      onmousemove: (e) => tip.move(e), onmouseleave: () => tip.hide(),
      onclick: () => opts.onSelect && opts.onSelect(s) },
    roomy ? [el("span", { class: "clip-line" }, s.label), el("strong", {}, fmtBytes(s.value))] : null);
  }));
}
