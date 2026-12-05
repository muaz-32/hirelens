// Private usage dashboard (/admin). Needs the server's HIRELENS_ADMIN_TOKEN; the token is kept in
// sessionStorage for this tab only. Charts are inline SVG: one axis each, thin marks, a hover/keyboard
// readout, and a table view with every number.
import { el, svgIcon, ICONS, store, downloadFile } from "./util.js";
import { nf, fmt, dayLabel, columnChart, rankedList } from "./charts.js";

const TOKEN_KEY = "hirelens-admin";
const NO_TRACK_KEY = "hirelens-no-track";
const PAGE_NAMES = {
  "/": "Home (batch screening)", "/single": "Single resume", "/how-it-works": "How it works",
  "/resume-prompt-injection": "Article: prompt injection", "/privacy": "Privacy", "/stats": "Usage stats", "/batch": "Batch dashboards", "/404": "Not found (404)",
};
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
    el("label", { class: "switch-row", for: "count-own" }, own, el("span", {}, "Count my visits and usage on this device")),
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
