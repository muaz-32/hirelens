// Theme toggle, server status, and per-page setup. Pages are server-rendered (see hirelens/web.py);
// this mounts the interactive parts: batch form (home), batch dashboard, single-resume check.
import { $, api, store } from "./util.js";
import { showHome, showBatch, setHealth } from "./batch.js";
import { showSingle, setLimits } from "./single.js";

// ---------- old hash links (#/batch/<id>, #/single, #/how) from before pages had real URLs ----------
const oldHash = location.hash.match(/^#\/(batch\/([\w-]+)|single(\?.*)?|how)\b/);
if (oldHash) {
  if (oldHash[2]) location.replace(`/batch#${oldHash[2]}`);
  else if (oldHash[1].startsWith("single")) location.replace(`/single${oldHash[3] || ""}`);
  else location.replace("/how-it-works");
}

// ---------- theme: two-state toggle over "follow the system" ----------
const THEME_KEY = "hirelens-theme";
const meta = document.querySelector('meta[name="color-scheme"]');
const systemDark = matchMedia("(prefers-color-scheme: dark)");
const apply = (v) => (meta.content = v === "light" || v === "dark" ? v : "light dark");
$("theme").addEventListener("click", () => {
  const system = systemDark.matches ? "dark" : "light";
  const shown = meta.content === "light" || meta.content === "dark" ? meta.content : system;
  const target = shown === "dark" ? "light" : "dark";
  const stored = target === system ? null : target;
  apply(stored);
  try { stored ? localStorage.setItem(THEME_KEY, stored) : localStorage.removeItem(THEME_KEY); } catch { /* not persisted */ }
});
addEventListener("storage", (e) => { if (e.key === THEME_KEY) apply(e.newValue); });

// ---------- server status ----------
const health = api("/api/health").then((h) => {
  const mode = $("mode");
  mode.className = "pill mode " + h.mode;
  mode.querySelector("span").textContent = h.mode === "live" ? "Live" : "Demo mode";
  mode.title = h.mode === "live"
    ? `LLM providers: ${h.providers.join(" → ")} (free tiers). Embeddings run locally. Storage: ${h.storage}.`
    : "No API keys configured: a deterministic offline model stands in for the LLM.";
  setHealth(h);
  setLimits(h.limits);
  return h;
}).catch(() => { $("mode").querySelector("span").textContent = "Offline"; });

// ---------- page setup ----------
const page = document.body.dataset.page;

// ---------- visit count: one beacon per page load (see hirelens/analytics.py) ----------
const PATHS = { home: "/", single: "/single", how: "/how-it-works", article: "/resume-prompt-injection", privacy: "/privacy", stats: "/stats", batch: "/batch", 404: "/404" };
const optedOut = navigator.globalPrivacyControl || navigator.doNotTrack === "1" || navigator.webdriver || store.get("hirelens-no-track");
if (PATHS[page] && !optedOut) {
  const body = JSON.stringify({ path: PATHS[page], referrer: document.referrer || "", utm: new URLSearchParams(location.search).get("utm_source") || "" });
  const sent = navigator.sendBeacon?.("/api/visit", new Blob([body], { type: "application/json" }));
  if (!sent) fetch("/api/visit", { method: "POST", body, headers: { "Content-Type": "application/json" }, keepalive: true }).catch(() => {});
}
if (page === "home") {
  // Limits (batch size, retention) come from the server; build once they're known, or after a short wait.
  Promise.race([health, new Promise((r) => setTimeout(r, 1500))]).then(() => showHome($("home-app")));
} else if (page === "batch") {
  const open = () => showBatch($("batch-app"), location.hash.slice(1));
  open();
  addEventListener("hashchange", open);
} else if (page === "single") {
  showSingle($("single-app"), new URLSearchParams(location.search));
} else if (page === "stats") {
  import("./stats.js").then((m) => m.showStats($("stats-app")));
} else if (page === "admin") {
  import("./admin.js").then((m) => m.showAdmin($("admin-app")));
}
