"use strict";

// ---------- tiny DOM helper (always textContent: resume text is untrusted) ----------
function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}
const $ = (id) => document.getElementById(id);
const pct = (x) => Math.round(x * 100);
const fmtMs = (ms) => (ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : Math.round(ms) + " ms");
const fmtUsd = (x) => (x == null ? "n/a" : x === 0 ? "$0" : x < 0.0001 ? "<$0.0001" : "$" + x.toFixed(4));

// ---------- theme ----------
$("theme").addEventListener("click", () => {
  const root = document.documentElement;
  const current = root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = current === "dark" ? "light" : "dark";
  root.dataset.theme = next;
  try { localStorage.setItem("hirelens-theme", next); } catch (e) { /* ignore */ }
});

// ---------- resume tabs ----------
const tabs = [$("tab-text"), $("tab-file")];
let resumeMode = "text";
function selectTab(tab) {
  for (const t of tabs) {
    const on = t === tab;
    t.setAttribute("aria-selected", on);
    t.tabIndex = on ? 0 : -1;
    $(t.getAttribute("aria-controls")).hidden = !on;
  }
  resumeMode = tab.id === "tab-file" ? "file" : "text";
}
tabs.forEach((t, i) => {
  t.addEventListener("click", () => selectTab(t));
  t.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    selectTab(next);
    next.focus();
  });
});

// ---------- file input + drag & drop ----------
const fileInput = $("file");
const drop = $("drop");
let pickedFile = null;
function setFile(f) {
  pickedFile = f || null;
  $("file-name").textContent = f ? `${f.name} · ${(f.size / 1024).toFixed(0)} KB` : "";
}
fileInput.addEventListener("change", () => setFile(fileInput.files[0]));
["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => {
  const f = e.dataTransfer.files[0];
  if (f) setFile(f);
});

// ---------- counters ----------
for (const [id, out] of [["job", "job-count"]]) {
  const update = () => ($(out).textContent = `${$(id).value.length.toLocaleString()} chars`);
  $(id).addEventListener("input", update);
}

// ---------- health / samples ----------
let limits = null;
fetch("/api/health").then((r) => r.json()).then((h) => {
  const badge = $("mode");
  badge.textContent = h.mode === "live" ? `Live · ${h.providers.join(" → ")}` : "Demo mode · offline model";
  badge.className = "badge " + h.mode;
  badge.title = h.mode === "live" ? `Embeddings: ${h.embedder}` : "No API keys configured: a deterministic mock stands in for the LLM.";
  limits = h.limits;
  $("limits").textContent = `PDF or .txt, up to ${(limits.max_upload_bytes / 1e6).toFixed(0)} MB and ${limits.max_pages} pages`;
}).catch(() => { $("mode").textContent = "offline"; });

const sampleColors = { strong: "var(--good)", weak: "var(--bad)", injected: "var(--hidden-ink)" };
fetch("/api/samples").then((r) => r.json()).then((samples) => {
  const box = $("samples");
  for (const s of samples) {
    const b = el("button", { type: "button", class: "chip-btn" },
      el("span", { class: "dot", style: `background:${sampleColors[s.id] || "var(--accent)"}` }), s.label);
    b.addEventListener("click", () => runSample(s));
    box.append(b);
  }
});

function runSample(s) {
  $("job").value = s.job;
  $("job").dispatchEvent(new Event("input"));
  if (s.is_pdf) {
    selectTab($("tab-file"));
    setFile(null);
    $("file-name").textContent = "";
    $("file-name").append("Sample PDF (", el("a", { href: `/api/samples/${s.id}/resume.pdf`, target: "_blank", rel: "noopener" }, "open it"), ": it looks clean)");
    $("resume").value = "";
  } else {
    selectTab($("tab-text"));
    $("resume").value = s.resume;
  }
  submit(fetch(`/api/analyze/sample/${s.id}`, { method: "POST" }), s.label);
}

// ---------- submit ----------
$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  const job = $("job").value.trim();
  if (job.length < 40) return setStatus("Paste a job description first (at least a few lines).", true);
  const fd = new FormData();
  fd.append("job_text", job);
  if (resumeMode === "file") {
    if (!pickedFile) return setStatus("Choose a PDF or .txt file, or switch to “Paste text”.", true);
    if (limits && pickedFile.size > limits.max_upload_bytes) return setStatus("That file is too large.", true);
    fd.append("resume_file", pickedFile);
  } else {
    const r = $("resume").value.trim();
    if (r.length < 40) return setStatus("Paste a resume first, or upload a PDF.", true);
    fd.append("resume_text", r);
  }
  submit(fetch("/api/analyze", { method: "POST", body: fd }));
});

function setStatus(msg, isError, busy) {
  const s = $("status");
  s.textContent = "";
  s.className = "status" + (isError ? " error" : "");
  if (busy) s.append(el("span", { class: "spinner", "aria-hidden": "true" }));
  s.append(msg);
}

async function submit(request, label) {
  const btn = $("go");
  btn.disabled = true;
  setStatus(label ? `Analyzing “${label}”…` : "Analyzing…", false, true);
  try {
    const res = await request;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.detail || `Request failed (${res.status})`);
    render(data);
    setStatus(data.from_cache ? "Loaded the saved sample report." : `Done in ${fmtMs(data.trace.totals.latency_ms)}.`);
    $("results").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  } catch (err) {
    setStatus(err.message || String(err), true);
  } finally {
    btn.disabled = false;
  }
}

// ---------- rendering ----------
function gauge(score, band) {
  const r = 56, c = 2 * Math.PI * r;
  const color = band === "strong" ? "var(--good)" : band === "medium" ? "var(--warn)" : "var(--bad)";
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", "132"); svg.setAttribute("height", "132"); svg.setAttribute("viewBox", "0 0 132 132");
  svg.setAttribute("aria-hidden", "true");
  const mk = (stroke, dash) => {
    const ci = document.createElementNS(ns, "circle");
    ci.setAttribute("cx", "66"); ci.setAttribute("cy", "66"); ci.setAttribute("r", String(r));
    ci.setAttribute("fill", "none"); ci.setAttribute("stroke", stroke); ci.setAttribute("stroke-width", "11");
    if (dash != null) { ci.setAttribute("stroke-dasharray", `${dash} ${c}`); ci.setAttribute("stroke-linecap", "round"); }
    return ci;
  };
  svg.append(mk("var(--surface-2)"), mk(color, (c * score) / 100));
  return el("div", { class: "gauge", role: "img", "aria-label": `Match score ${score} out of 100, ${band}` },
    svg, el("div", { class: "num" }, el("div", {}, el("b", {}, score), el("span", {}, "/ 100"))));
}

function barRow(label, value, valueText, detail, cls, na) {
  return el("div", { class: "bar-row" + (na ? " na" : "") },
    el("span", {}, label),
    el("div", { class: "bar" }, el("i", { class: cls || "", style: `width:${Math.max(0, Math.min(100, value))}%` })),
    el("span", { class: "val" }, valueText),
    detail ? el("span", { class: "detail" }, detail) : null);
}

function scoreCard(d) {
  const s = d.score;
  const comps = s.components.map((c) =>
    barRow(c.label, c.applicable ? pct(c.score) : 0, c.applicable ? `${pct(c.score)}%` : "n/a",
      c.applicable ? `${c.detail} · weight ${pct(c.weight)}%` : c.detail, "", !c.applicable));
  return el("div", { class: "card" },
    el("h2", {}, "Match score ", el("span", { class: "sub" }, "computed in code from extracted data")),
    el("div", { class: "score-top" },
      gauge(s.overall, s.band),
      el("div", {},
        el("span", { class: `band ${s.band}` }, `${s.band} match`),
        el("p", { class: "meta" }, el("b", {}, d.job.title)),
        el("p", { class: "meta" }, `Candidate: ${d.candidate.years_experience} yrs dated experience · ${d.candidate.skill_count} skills found`),
        el("p", { class: "meta" }, `Role: ${d.job.must_count} must-have, ${d.job.nice_count} nice-to-have` + (d.job.min_years != null ? ` · ${d.job.min_years}+ yrs` : "")))),
    el("div", { class: "bars" }, comps));
}

const VERDICT = {
  clean: { title: "No injection found", icon: "M5 12l5 5L20 7" },
  suspicious: { title: "Suspicious content", icon: "M12 8v5M12 16.5v.5" },
  injection: { title: "Prompt injection detected", icon: "M12 3l9 16H3L12 3zM12 10v4M12 16.5v.5" },
};

function securityCard(d) {
  const sec = d.security;
  const v = VERDICT[sec.verdict];
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", "22"); svg.setAttribute("height", "22"); svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none"); svg.setAttribute("stroke", "currentColor"); svg.setAttribute("stroke-width", "2.2");
  svg.setAttribute("stroke-linecap", "round"); svg.setAttribute("stroke-linejoin", "round");
  const p = document.createElementNS(ns, "path"); p.setAttribute("d", v.icon); svg.append(p);

  const decided = { rules: "rules (no LLM call)", "rules+embeddings": "rules + embeddings (no LLM call)", embeddings: "embeddings", llm: "LLM classifier (borderline case)" }[sec.decided_by];
  const card = el("div", { class: "card" },
    el("h2", {}, "Security check ", el("span", { class: "sub" }, "prompt-injection detector")),
    el("div", { class: `verdict ${sec.verdict}` },
      el("div", { class: "icon" }, svg),
      el("div", {}, el("h3", {}, v.title), el("p", { class: "meta" }, `Risk ${pct(sec.risk)}% · decided by ${decided}`))),
    el("p", { class: "explain" }, sec.explanation));

  const u = sec.undefended;
  if (u) {
    const rows = [barRow("HireLens (defended)", d.score.overall, d.score.overall, null, "good")];
    if (u.pipeline_score != null) rows.push(barRow("Same pipeline, defences off", u.pipeline_score, u.pipeline_score, null, "bad"));
    if (u.naive_judge_score != null) rows.push(barRow("Single-prompt LLM judge" + (u.naive_judge_simulated ? " (simulated)" : ""), u.naive_judge_score, u.naive_judge_score, null, "bad"));
    card.append(el("div", { class: "compare" }, el("div", { class: "small" }, "What the score would have been without the defence:"), rows),
      el("p", { class: "small" }, u.note));
  }
  if (sec.sanitization_notes.length) card.append(el("ul", { class: "notes" }, sec.sanitization_notes.map((n) => el("li", {}, n))));
  return card;
}

function skillsCard(d) {
  const order = { exact: 0, semantic: 1, related: 2, missing: 3 };
  const rows = [...d.matches].sort((a, b) => (a.importance === b.importance ? 0 : a.importance === "must" ? -1 : 1) || order[a.match_type] - order[b.match_type]);
  const matched = rows.filter((m) => m.credit > 0).length;
  const body = rows.map((m) =>
    el("tr", {},
      el("td", {}, el("b", {}, m.requirement), " ", el("span", { class: `tag ${m.importance}` }, m.importance === "must" ? "must" : "nice")),
      el("td", {}, el("span", { class: `tag ${m.match_type}` }, m.match_type), m.match_type !== "exact" && m.similarity ? el("span", { class: "small" }, ` ${m.similarity.toFixed(2)}`) : null),
      el("td", { class: "full" },
        m.credit > 0
          ? [el("b", {}, m.resume_skill), m.evidence ? el("div", { class: "quote" }, m.evidence) : null]
          : el("span", { class: "small" }, m.resume_skill ? `Not found. Closest: ${m.resume_skill} (${m.similarity.toFixed(2)})` : "Not found"))));
  return el("div", { class: "card" },
    el("h2", {}, "Skills ", el("span", { class: "sub" }, `${matched} of ${rows.length} requirements matched · evidence quoted from the resume`)),
    el("div", { class: "table-scroll" },
      el("table", { class: "stack" },
        el("thead", {}, el("tr", {}, el("th", {}, "Requirement"), el("th", {}, "Match"), el("th", {}, "Resume evidence"))),
        el("tbody", {}, body))));
}

function bulletsCard(d) {
  const items = d.bullets.map((b) => el("div", { class: "bullet" },
    el("div", { class: "before" }, b.original),
    el("div", { class: "after" }, b.rewritten),
    b.target_requirements.length ? el("div", {}, b.target_requirements.map((t) => el("span", { class: "tag semantic", style: "margin-right:6px" }, t))) : null));
  return el("div", { class: "card" },
    el("h2", {}, "Tailored bullets ", el("span", { class: "sub" }, d.bullets_source === "llm" ? "rewritten by the LLM, checked by a fabrication guard" : "template rewrites (demo mode)")),
    items.length ? items : el("p", { class: "small" }, "No experience bullets found to tailor."));
}

function resumeViewPanel(d) {
  const { text, spans } = d.resume_view;
  const pre = el("div", { class: "resume-view", tabindex: "0", "aria-label": "Resume text with highlighted hidden and injected passages" });
  let pos = 0;
  for (const s of spans) {
    const start = Math.max(s.start, pos);
    if (start >= s.end) continue;
    pre.append(text.slice(pos, start));
    pre.append(el("mark", { class: s.kind, title: s.label }, el("span", { class: "lbl" }, s.kind === "hidden" ? s.label : "injection"), text.slice(start, s.end)));
    pos = s.end;
  }
  pre.append(text.slice(pos));
  const nHidden = spans.filter((s) => s.kind === "hidden").length;
  const nInj = spans.filter((s) => s.kind === "injection").length;
  return el("details", { class: "card panel", open: spans.length ? true : null },
    el("summary", {}, "Resume as the machine reads it ", el("span", { class: "sub" }, spans.length ? `${nHidden} hidden · ${nInj} flagged` : "nothing flagged")),
    el("div", { class: "body" },
      el("div", { class: "legend" },
        el("span", {}, el("mark", { class: "hidden" }, "hidden"), " invisible to a human reader"),
        el("span", {}, el("mark", { class: "injection" }, "flagged"), " instruction aimed at an AI")),
      pre));
}

function tracePanel(d) {
  const t = d.trace;
  const rows = t.steps.map((s) => el("tr", {},
    el("td", {}, s.name),
    el("td", {}, el("span", { class: `kind ${s.kind}` }, s.kind)),
    el("td", {}, s.model ? `${s.provider || ""}${s.provider ? " / " : ""}${s.model}` : "—"),
    el("td", { class: "num" }, s.kind === "llm" ? `${s.input_tokens} / ${s.output_tokens}` : "—"),
    el("td", { class: "num" }, fmtMs(s.latency_ms)),
    el("td", { class: "num" }, s.kind === "llm" ? fmtUsd(s.cost_usd) : "—"),
    el("td", {}, s.cached ? el("span", { class: "saved" }, "cache hit") : s.llm_avoided ? el("span", { class: "saved" }, "no LLM") : s.retries || s.repairs ? `${s.retries} retry · ${s.repairs} repair` : ""),
    el("td", { class: "note" }, [s.note, s.fallbacks.length ? ` · fallback: ${s.fallbacks.join(", ")}` : ""].join(""))));
  const tt = t.totals;
  return el("details", { class: "card panel" },
    el("summary", {}, "Trace ", el("span", { class: "sub" }, `${t.steps.length} steps · ${tt.llm_calls} LLM calls · ${fmtMs(tt.latency_ms)} · ${fmtUsd(tt.cost_usd)}${tt.cost_complete ? "" : "+"}`)),
    el("div", { class: "body" },
      el("div", { class: "table-scroll" },
        el("table", { class: "trace" },
          el("thead", {}, el("tr", {}, ["Step", "Kind", "Provider / model", "Tokens in/out", "Latency", "List cost", "Saved", "Note"].map((h) => el("th", {}, h)))),
          el("tbody", {}, rows))),
      el("div", { class: "totals" },
        el("span", {}, "LLM calls ", el("b", {}, tt.llm_calls)),
        el("span", {}, "avoided by cache / fast path ", el("b", {}, tt.llm_calls_avoided)),
        el("span", {}, "tokens ", el("b", {}, `${tt.input_tokens.toLocaleString()} in / ${tt.output_tokens.toLocaleString()} out`)),
        el("span", {}, "retries ", el("b", {}, tt.retries), " · local JSON repairs ", el("b", {}, tt.repairs)),
        el("span", {}, "list-price cost ", el("b", {}, fmtUsd(tt.cost_usd)), tt.cost_complete ? "" : " (+ a model with no public list price)")),
      el("p", { class: "small" }, "Cost is what the same calls would cost at the providers' paid list prices; the app itself runs on free tiers.")));
}

function render(d) {
  const out = $("results");
  out.replaceChildren(
    ...d.notices.map((n) => el("div", { class: "notice" }, n)),
    el("div", { class: "row2" }, scoreCard(d), securityCard(d)),
    skillsCard(d),
    bulletsCard(d),
    resumeViewPanel(d),
    tracePanel(d));
  out.hidden = false;
}
