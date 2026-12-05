// Public usage page (/stats): daily charts from /api/stats/public. The headline totals are
// rendered on the server (hirelens/web.py), so they show without JavaScript.
import { el } from "./util.js";
import { columnChart } from "./charts.js";

let days = 30;

export function showStats(root) {
  load(root);
}

async function load(root) {
  root.classList.add("loading");
  try {
    const res = await fetch(`/api/stats/public?days=${days}`);
    if (!res.ok) throw new Error(`Request failed (${res.status})`);
    const d = await res.json();
    const recent = d.series.slice(-d.days);
    const range = el("div", { class: "segmented", role: "group", "aria-label": "Date range" },
      [30, 90].map((n) => el("button", { type: "button", "aria-pressed": String(n === d.days), onclick: () => { days = n; load(root); } }, `Last ${n} days`)));
    root.replaceChildren(
      el("div", { class: "admin-filters" }, range),
      el("div", { class: "chart-grid" },
        columnChart("Resumes checked per day", "Batch screens and single checks", recent, [
          { key: "resumes", label: "In batches", cls: "s1" },
          { key: "singles", label: "Single checks", cls: "s2" }]),
        columnChart("Visitors per day", "Unique visitors, counted per day", recent, [{ key: "visitors", label: "Visitors", cls: "s1" }]),
        columnChart("Batches started per day", "New batches created", recent, [{ key: "batches", label: "Batches", cls: "s1" }]),
        columnChart("Injections caught per day", "Resumes with hidden or injected instructions", recent, [{ key: "injections", label: "Injections", cls: "s1" }])));
  } catch (err) {
    root.replaceChildren(el("p", { class: "status error" }, `Couldn't load the charts: ${err.message}`));
  } finally {
    root.classList.remove("loading");
  }
}
