// Router, theme toggle, server status. Views live in batch.js and single.js.
import { el, $, api } from "./util.js";
import { showHome, showBatch, stopBatch, setHealth } from "./batch.js";
import { showSingle, setLimits } from "./single.js";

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
api("/api/health").then((h) => {
  const mode = $("mode");
  mode.className = "pill mode " + h.mode;
  mode.querySelector("span").textContent = h.mode === "live" ? "Live" : "Demo mode";
  mode.title = h.mode === "live"
    ? `LLM providers: ${h.providers.join(" → ")} (free tiers). Embeddings run locally. Storage: ${h.storage}.`
    : "No API keys configured: a deterministic offline model stands in for the LLM.";
  setHealth(h);
  setLimits(h.limits);
}).catch(() => { $("mode").querySelector("span").textContent = "Offline"; });

// ---------- "How it works" ----------
function showHow(root) {
  if (root.firstChild) return;
  const step = (n, title, text) => el("li", { class: "card" }, el("span", { class: "step" }, n), el("h3", {}, title), el("p", { class: "muted" }, text));
  const stat = (n, text) => el("div", { class: "kpi" }, el("span", { class: "kpi-value" }, n), el("span", { class: "muted small" }, text));
  root.replaceChildren(el("div", { class: "container page prose-page" },
    el("header", { class: "page-head" }, el("div", {},
      el("p", { class: "kicker" }, "Method"),
      el("h1", {}, "How it works"),
      el("p", { class: "lead" }, "Some resumes now hide instructions for the AI that reads them: white text, one-point type, a fake “system prompt”. HireLens reads with an LLM but never lets it decide. The score is computed in code, so hidden text has nothing to steer."))),
    el("section", { "aria-labelledby": "pipe-title" },
      el("h2", { id: "pipe-title" }, "The pipeline for one resume"),
      el("ol", { class: "steps" },
        step("1", "Inspect the document", "PDF text spans are checked for white, tiny and off-page text. Unicode smuggling, homoglyphs and twelve injection rules run next, then embedding similarity to known attacks. Only borderline cases go to an LLM classifier."),
        step("2", "Extract with evidence", "Hidden and flagged passages are cut before extraction. The LLM returns skills as strict JSON, and every skill must quote evidence that actually appears in the resume."),
        step("3", "Score in code", "Requirements are matched to skills with local embeddings, and a fixed weighted formula produces the score. No model ever sees or writes the number."),
        step("4", "Show the counterfactual", "Flagged resumes also get the score the same pipeline gives with its defences off, and the score a single-prompt LLM judge gives, so you can see what the attack would have done."))),
    el("section", { "aria-labelledby": "batch-title-how" },
      el("h2", { id: "batch-title-how" }, "Batches on free tiers"),
      el("p", {}, "The LLM runs on free API tiers, which allow a limited number of tokens per minute and per day. So a batch is a funnel: every resume gets the local screen (steps 1 and 3, with rule-based extraction instead of the LLM), and only the shortlist gets the full review. Reviews from everyone share the free quota fairly, one turn per batch at a time; if it runs out, reviews wait and resume rather than falling back to a worse model. With your own free Groq key, your batch's reviews use your quota instead."),
      el("p", {}, "Batch reviews use Groq only. The single-resume page may fall back to Gemini, whose free tier allows Google to use the content it receives.")),
    el("section", { "aria-labelledby": "eval-title" },
      el("h2", { id: "eval-title" }, "Results on held-out test data"),
      el("div", { class: "kpis" },
        stat("0", "points of score change across 12 injected resumes. A single-prompt LLM judge moved by up to +88."),
        stat("1.00", "detector recall across 12 attack techniques."),
        stat("88%", "of resumes judged by rules and embeddings alone, without the LLM classifier."),
        stat("0.88", "accuracy on match bands, with no strong ↔ weak confusions.")),
      el("p", { class: "muted small" }, "Synthetic, human-banded dataset; thresholds tuned on a separate dev split. ", el("a", { href: "https://github.com/muaz-32/hirelens/tree/main/evals", rel: "noopener" }, "Read the evals"), ".")),
    el("section", { "aria-labelledby": "limits-title" },
      el("h2", { id: "limits-title" }, "Limits"),
      el("ul", { class: "plain-list" },
        el("li", {}, "Skills are matched as keywords with evidence, not depth: “used Kubernetes once” and “ran it for five years” count the same."),
        el("li", {}, "Scanned PDFs aren't supported (no OCR). Multi-column layouts can confuse the reading order."),
        el("li", {}, "The detector can be evaded by novel phrasing; the score still can't be steered unless the extractor quotes injected text as evidence of a real skill."),
        el("li", {}, "Automated screening can encode bias. Use blind review, and have a person review every decision."))),
    el("p", {}, el("a", { href: "/privacy" }, "What is stored, and for how long →"))));
}

// ---------- router ----------
const views = { home: $("view-home"), batch: $("view-batch"), single: $("view-single"), how: $("view-how") };
const TITLES = { home: "HireLens: screen resumes in bulk, catch prompt injection", single: "Single resume · HireLens", how: "How it works · HireLens" };

function route() {
  // Old links: /?sample=injected opens that case on the single-resume page.
  const legacy = new URLSearchParams(location.search).get("sample");
  if (legacy) {
    history.replaceState(null, "", `/#/single?sample=${encodeURIComponent(legacy)}`);
  }
  const [path, query] = (location.hash.replace(/^#/, "") || "/").split("?");
  const params = new URLSearchParams(query || "");
  const parts = path.split("/").filter(Boolean);
  let name = "home";
  if (parts[0] === "batch" && parts[1]) name = "batch";
  else if (parts[0] === "single") name = "single";
  else if (parts[0] === "how") name = "how";

  if (name !== "batch") stopBatch();
  for (const [k, node] of Object.entries(views)) node.hidden = k !== name;
  for (const a of document.querySelectorAll(".nav a")) {
    const on = a.dataset.route === name || (name === "batch" && a.dataset.route === "home");
    on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  }
  if (TITLES[name]) document.title = TITLES[name];
  if (name === "home") showHome(views.home);
  else if (name === "batch") showBatch(views.batch, parts[1]);
  else if (name === "single") showSingle(views.single, params);
  else showHow(views.how);
}

let lastPath = null;
addEventListener("hashchange", () => {
  const path = location.hash.split("?")[0];
  route();
  if (path !== lastPath) {
    scrollTo({ top: 0 });
    $("main").focus({ preventScroll: true });
  }
  lastPath = path;
});
lastPath = location.hash.split("?")[0];
route();
