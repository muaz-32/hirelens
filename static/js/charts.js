// Charts shared by the private dashboard (/admin) and the public stats page (/stats): inline SVG,
// one y-axis each, thin marks, a hover and keyboard readout, and a table view kept elsewhere.
import { el, svg } from "./util.js";

export const nf = new Intl.NumberFormat();
export const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
export const fmt = (n) => (n >= 10000 ? compact.format(n) : nf.format(n));
export const dayLabel = (iso, opts = { day: "numeric", month: "short" }) => new Date(iso + "T00:00:00Z").toLocaleDateString(undefined, { ...opts, timeZone: "UTC" });

// ---------- column chart (single or stacked), one y-axis ----------
function niceStep(raw) {
  const p = 10 ** Math.floor(Math.log10(raw || 1));
  for (const m of [1, 2, 5, 10]) if (raw <= m * p) return m * p;
  return 10 * p;
}

export function columnChart(title, note, rows, series) {
  const legend = series.length > 1
    ? el("ul", { class: "legend-row", "aria-label": "Legend" }, series.map((s) => el("li", {}, el("span", { class: `swatch ${s.cls}` }), s.label)))
    : null;
  const plot = el("div", { class: "plot" });
  const tip = el("div", { class: "chart-tip", hidden: true });
  const cardEl = el("section", { class: "card chart-card" },
    el("header", { class: "card-head" }, el("h3", {}, title), el("p", {}, note)), legend, el("div", { class: "plot-wrap" }, plot, tip));
  const totals = rows.map((r) => series.reduce((a, s) => a + (r[s.key] || 0), 0));
  if (!totals.some(Boolean)) {
    plot.append(el("p", { class: "muted small empty-plot" }, "Nothing yet in this period."));
    return cardEl;
  }
  const draw = () => drawColumns(plot, tip, rows, series, totals);
  new ResizeObserver(() => draw()).observe(plot);
  return cardEl;
}

function barPath(x, y, w, h, r) {
  r = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function drawColumns(plot, tip, rows, series, totals) {
  const W = Math.max(240, plot.clientWidth), H = 190, left = 38, right = 6, top = 10, bottom = 24;
  const pw = W - left - right, ph = H - top - bottom, n = rows.length;
  const max = Math.max(...totals);
  const step = Math.max(1, niceStep(max / 3)), yMax = Math.max(step, Math.ceil(max / step) * step); // counts: whole-number ticks
  const y = (v) => top + ph - (v / yMax) * ph;
  const slot = pw / n, bw = Math.min(24, Math.max(1.5, slot - 2));
  const root = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", tabindex: "0",
    "aria-label": `${series.map((s) => s.label).join(" and ")} per day. Highest day: ${fmt(max)}. Use the left and right arrow keys to read each day.` });
  const grid = svg("g", { class: "grid" });
  for (let v = 0; v <= yMax; v += step) {
    grid.append(svg("line", { x1: left, x2: W - right, y1: y(v), y2: y(v) }));
    const label = svg("text", { x: left - 6, y: y(v) + 4, "text-anchor": "end", class: "tick" });
    label.textContent = fmt(v);
    grid.append(label);
  }
  root.append(grid);
  const bars = svg("g", {});
  rows.forEach((r, i) => {
    const g = svg("g", { class: "col", "data-i": i });
    const x = left + i * slot + (slot - bw) / 2;
    let base = top + ph;
    const parts = series.map((s) => ({ s, v: r[s.key] || 0 })).filter((p) => p.v > 0);
    parts.forEach((p, j) => {
      const h = Math.max(1, (p.v / yMax) * ph);
      const gap = j > 0 ? 2 : 0; // 2px surface gap between stacked segments
      const isTop = j === parts.length - 1;
      const yTop = base - gap - h;
      g.append(svg("path", { class: p.s.cls, d: isTop ? barPath(x, yTop, bw, h, 4) : `M${x},${yTop}h${bw}v${h}h${-bw}Z` }));
      base = yTop;
    });
    bars.append(g);
  });
  root.append(bars);
  const idx = [0, Math.floor((n - 1) / 2), n - 1].filter((v, i, a) => a.indexOf(v) === i);
  for (const i of idx) {
    const t = svg("text", { x: left + i * slot + slot / 2, y: H - 6, "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle", class: "tick" });
    if (i === 0) t.setAttribute("x", left);
    if (i === n - 1) t.setAttribute("x", W - right);
    t.textContent = dayLabel(rows[i].day);
    root.append(t);
  }
  root.append(svg("line", { x1: left, x2: W - right, y1: top + ph, y2: top + ph, class: "baseline" }));
  const hit = svg("rect", { x: left, y: top, width: pw, height: ph, fill: "transparent" });
  root.append(hit);

  let active = -1;
  const show = (i) => {
    active = Math.max(0, Math.min(n - 1, i));
    bars.querySelectorAll(".col").forEach((g) => g.classList.toggle("dim", Number(g.dataset.i) !== active));
    const r = rows[active];
    tip.replaceChildren(
      el("p", { class: "tip-day" }, dayLabel(r.day, { weekday: "short", day: "numeric", month: "short" })),
      ...series.slice().reverse().map((s) => el("p", { class: "tip-row" }, el("span", { class: `key ${s.cls}` }), el("strong", {}, fmt(r[s.key] || 0)), " ", el("span", { class: "muted" }, s.label))));
    tip.hidden = false;
    const cx = left + active * slot + slot / 2;
    tip.style.left = `${Math.min(Math.max(cx - tip.offsetWidth / 2, 0), W - tip.offsetWidth)}px`;
  };
  const hide = () => { active = -1; tip.hidden = true; bars.querySelectorAll(".col").forEach((g) => g.classList.remove("dim")); };
  root.addEventListener("pointermove", (e) => {
    const bx = e.clientX - root.getBoundingClientRect().left;
    if (bx < left || bx > W - right) return hide();
    show(Math.floor((bx - left) / slot));
  });
  root.addEventListener("pointerleave", hide);
  root.addEventListener("focus", () => show(active < 0 ? n - 1 : active));
  root.addEventListener("blur", hide);
  root.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { e.preventDefault(); show(active - 1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); show(active + 1); }
    else if (e.key === "Escape") hide();
  });
  plot.replaceChildren(root);
}

// ---------- ranked bars (one hue, largest first) ----------
export function rankedList(title, note, items, empty) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return el("section", { class: "card chart-card" },
    el("header", { class: "card-head" }, el("h3", {}, title), el("p", {}, note)),
    items.length
      ? el("ol", { class: "ranked" }, items.map((i) => el("li", {},
          el("span", { class: "ranked-name", title: i.detail || i.name }, i.name),
          el("span", { class: "ranked-bar" }, el("i", { class: "s1-bg", style: `width:${(i.value / max) * 100}%` })),
          el("span", { class: "ranked-value" }, fmt(i.value)))))
      : el("p", { class: "muted small" }, empty));
}

