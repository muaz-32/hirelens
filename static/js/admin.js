// Private usage dashboard (/admin). Needs the server's HIRELENS_ADMIN_TOKEN; the token is kept in
// sessionStorage for this tab only. Charts are inline SVG: one axis each, thin marks, a hover/keyboard
// readout, and a table view with every number.
import { el, svg, svgIcon, ICONS, store, downloadFile } from "./util.js";

const TOKEN_KEY = "hirelens-admin";
const NO_TRACK_KEY = "hirelens-no-track";
const PAGE_NAMES = {
  "/": "Home (batch screening)", "/single": "Single resume", "/how-it-works": "How it works",
  "/resume-prompt-injection": "Article: prompt injection", "/privacy": "Privacy", "/batch": "Batch dashboards", "/404": "Not found (404)",
};
const nf = new Intl.NumberFormat();
const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
const fmt = (n) => (n >= 10000 ? compact.format(n) : nf.format(n));
const dayLabel = (iso, opts = { day: "numeric", month: "short" }) => new Date(iso + "T00:00:00Z").toLocaleDateString(undefined, { ...opts, timeZone: "UTC" });

let state = { days: 30, data: null, root: null };

function token() { try { return sessionStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; } }
function setToken(t) { try { t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY); } catch { /* this page only */ } }

export function showAdmin(root) {
  state.root = root;
  if (token()) load();
  else login();
}

// ---------- sign in ----------
function login(message) {
  const input = el("input", { type: "password", id: "admin-token", class: "input", autocomplete: "off", spellcheck: "false", required: true });
  const status = el("p", { class: "status error", role: "status" }, message || "");
  const form = el("form", { class: "card admin-login" },
    el("label", { for: "admin-token", class: "field-label" }, "Admin token"),
    el("p", { class: "muted small" }, "The value of HIRELENS_ADMIN_TOKEN on the server. It's kept for this tab only."),
    input,
    el("div", { class: "form-actions" }, el("button", { type: "submit", class: "btn primary" }, "Open dashboard"), status));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    setToken(input.value.trim());
    load();
  });
  state.root.replaceChildren(form);
  input.focus();
}

// ---------- data ----------
async function load() {
  state.root.classList.add("loading");
  try {
    const res = await fetch(`/api/admin/stats?days=${state.days}`, { headers: { Authorization: `Bearer ${token()}` } });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 || res.status === 429 || res.status === 404) {
      setToken(null);
      return login(data.error || "Couldn't open the dashboard.");
    }
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    state.data = data;
    render();
  } catch (err) {
    state.root.prepend(el("p", { class: "status error" }, err.message));
  } finally {
    state.root.classList.remove("loading");
  }
}

const sum = (rows, key) => rows.reduce((a, r) => a + (r[key] || 0), 0);
const resumesChecked = (r) => (r.resumes || 0) + (r.singles || 0);

// ---------- layout ----------
function render() {
  const d = state.data, days = d.days;
  const recent = d.series.slice(-days), previous = d.series.slice(0, d.series.length - days);
  if (!state.root.querySelector(".admin-filters")) state.root.replaceChildren(filters(), el("div", { id: "admin-body" }));
  state.root.querySelectorAll(".admin-filters [data-days]").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.days) === days)));
  const t = d.totals;
  document.getElementById("admin-body").replaceChildren(
    el("section", { class: "kpis admin-kpis", "aria-label": `Last ${days} days` },
      kpi("Visitors", recent, previous, (r) => r.visitors, "unique per day, summed"),
      kpi("Page views", recent, previous, (r) => r.pageviews),
      kpi("New users", recent, previous, (r) => r.new_users, "ran their first check or batch"),
      kpi("Resumes checked", recent, previous, resumesChecked, "batch screens + single checks"),
      kpi("Batches", recent, previous, (r) => r.batches),
      kpi("Injections caught", recent, previous, (r) => r.injections, null, true)),
    el("p", { class: "muted small all-time" },
      `All time: ${nf.format(t.resumes + t.singles)} resumes checked, ${nf.format(t.batches)} batches, ${nf.format(t.users)} users (${nf.format(t.returning_users)} came back on another day), ${nf.format(t.injections)} injections caught`,
      t.since ? `, since ${dayLabel(t.since, { day: "numeric", month: "short", year: "numeric" })}.` : ".",
      d.now ? ` Right now: ${nf.format(d.now.batches_stored)} batches stored, ${nf.format(d.now.reviews_queued)} reviews queued.` : ""),
    el("div", { class: "chart-grid" },
      columnChart("Visitors per day", "Unique visitors, counted per day", recent, [{ key: "visitors", label: "Visitors", cls: "s1" }]),
      columnChart("Page views per day", "Every page load, bots excluded", recent, [{ key: "pageviews", label: "Page views", cls: "s1" }]),
      columnChart("Resumes checked per day", "Batch screens and single checks", recent, [
        { key: "resumes", label: "In batches", cls: "s1" },
        { key: "singles", label: "Single checks", cls: "s2" }]),
      columnChart("Batches started per day", "New batches created", recent, [{ key: "batches", label: "Batches", cls: "s1" }])),
    el("div", { class: "chart-grid" },
      rankedList("Top pages", `Page views, last ${days} days`, d.pages.map((p) => ({ name: PAGE_NAMES[p.path] || p.path, detail: p.path, value: p.views })),
        "No page views yet."),
      rankedList("Where visitors came from", `Visits with a referrer, last ${days} days`, d.referrers.map((r) => ({ name: r.source, value: r.visits })),
        "No referrers yet. Typed or bookmarked visits, and many apps, send none.")),
    dataTable(recent),
    el("p", { class: "muted small" },
      "How it's counted: each page sends one beacon when it loads, unless the browser sends Do Not Track or Global Privacy Control, is automated, or this device's own visits are switched off above. "
      + "Unique visitors come from a hash of IP address and browser with a salt that changes daily, so the same person on two days counts twice, and nobody can be followed across days. "
      + "Users are browsers that ran a check or a batch. Times are UTC."));
}

function filters() {
  const range = el("div", { class: "segmented", role: "group", "aria-label": "Date range" },
    [7, 30, 90].map((n) => el("button", { type: "button", "data-days": n, "aria-pressed": "false", onclick: () => { state.days = n; load(); } }, `Last ${n} days`)));
  const own = el("input", { type: "checkbox", id: "count-own", switch: true, checked: store.get(NO_TRACK_KEY) ? null : true,
    onchange: (e) => (e.target.checked ? store.remove(NO_TRACK_KEY) : store.set(NO_TRACK_KEY, true)) });
  return el("div", { class: "admin-filters" },
    range,
    el("button", { type: "button", class: "btn secondary sm", onclick: load }, "Refresh"),
    el("label", { class: "switch-row", for: "count-own" }, own, el("span", {}, "Count visits from this device")),
    el("button", { type: "button", class: "btn ghost sm sign-out", onclick: () => { setToken(null); state.root.replaceChildren(); login(); } }, "Sign out"));
}

function kpi(label, recent, previous, pick, sub, neutral) {
  const cur = recent.reduce((a, r) => a + (pick(r) || 0), 0);
  const prev = previous.reduce((a, r) => a + (pick(r) || 0), 0);
  let delta;
  if (!prev && !cur) delta = el("span", { class: "delta" }, "no activity yet");
  else if (!prev) delta = el("span", { class: "delta" }, "new this period");
  else {
    const change = Math.round(((cur - prev) / prev) * 100);
    const up = change > 0, flat = change === 0;
    const tone = flat || neutral ? "" : up ? " up" : " down";
    delta = el("span", { class: "delta" + tone }, flat ? "no change" : `${up ? "▲" : "▼"} ${Math.abs(change)}%`, el("span", { class: "muted" }, ` vs previous ${recent.length} days`));
  }
  return el("div", { class: "kpi" }, el("span", { class: "kpi-label" }, label), el("span", { class: "kpi-value" }, fmt(cur)), delta, sub ? el("span", { class: "muted small" }, sub) : null);
}

// ---------- column chart (single or stacked), one y-axis ----------
function niceStep(raw) {
  const p = 10 ** Math.floor(Math.log10(raw || 1));
  for (const m of [1, 2, 5, 10]) if (raw <= m * p) return m * p;
  return 10 * p;
}

function columnChart(title, note, rows, series) {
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
  const step = niceStep(max / 3), yMax = Math.max(step, Math.ceil(max / step) * step);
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
function rankedList(title, note, items, empty) {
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

// ---------- table view (every number, no hover needed) ----------
const COLS = [
  ["day", "Day"], ["visitors", "Visitors"], ["pageviews", "Page views"], ["new_users", "New users"],
  ["resumes", "Screened in batches"], ["singles", "Single checks"], ["batches", "Batches"], ["reviews", "Deep reviews"], ["injections", "Injections"],
];
function dataTable(rows) {
  const csv = () => {
    const lines = [COLS.map((c) => c[0]).join(","), ...rows.map((r) => COLS.map(([k]) => r[k] ?? 0).join(","))];
    downloadFile(`hirelens-usage-${rows[0].day}-to-${rows[rows.length - 1].day}.csv`, lines.join("\r\n"), "text/csv");
  };
  const totals = Object.fromEntries(COLS.slice(1).map(([k]) => [k, sum(rows, k)]));
  return el("details", { class: "card panel" },
    el("summary", {}, el("span", {}, "Daily numbers"), el("span", { class: "muted" }, "table view of every chart")),
    el("div", { class: "panel-body" },
      el("div", { class: "actions-row" }, el("button", { type: "button", class: "btn secondary sm", onclick: csv }, svgIcon(ICONS.download, 14), "Download CSV")),
      el("div", { class: "table-wrap" },
        el("table", { class: "table usage-table" },
          el("thead", {}, el("tr", {}, COLS.map(([, h]) => el("th", { scope: "col" }, h)))),
          el("tbody", {}, rows.slice().reverse().map((r) => el("tr", {},
            COLS.map(([k], j) => (j === 0 ? el("th", { scope: "row" }, dayLabel(r.day, { weekday: "short", day: "numeric", month: "short" })) : el("td", { class: "num" }, nf.format(r[k] || 0))))))),
          el("tfoot", {}, el("tr", {}, el("th", { scope: "row" }, "Total"), COLS.slice(1).map(([k]) => el("td", { class: "num" }, nf.format(totals[k])))))))));
}
