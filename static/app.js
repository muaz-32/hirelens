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
const SVG_NS = "http://www.w3.org/2000/svg";
function svgIcon(paths, size = 16, cls) {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [k, v] of Object.entries({ width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "1.9", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
  if (cls) svg.setAttribute("class", cls);
  for (const d of [].concat(paths)) { const p = document.createElementNS(SVG_NS, "path"); p.setAttribute("d", d); svg.append(p); }
  return svg;
}
const ICONS = {
  copy: ["M9 9h10v12H9z", "M5 15V3h10"],
  check: "M5 12.5l4.5 4.5L19 7.5",
  link: ["M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1 1", "M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1-1"],
  download: ["M12 4v11", "M7 10.5l5 5 5-5", "M5 20h14"],
  print: ["M7 9V3h10v6", "M7 17H4V10h16v7h-3", "M7 14h10v7H7z"],
};
const $ = (id) => document.getElementById(id);
const pct = (x) => Math.round(x * 100);
const fmtMs = (ms) => (ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : Math.round(ms) + " ms");
const fmtUsd = (x) => (x == null ? "n/a" : x === 0 ? "$0" : x < 0.0001 ? "<$0.0001" : "$" + x.toFixed(4));
const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------- theme: two-state toggle over "follow the system" ----------
// The <meta name="color-scheme"> drives the CSS; storage holds an override only
// while it differs from the system setting (toggling back clears it).
const THEME_KEY = "hirelens-theme";
const schemeMeta = document.querySelector('meta[name="color-scheme"]');
const systemDark = matchMedia("(prefers-color-scheme: dark)");
function applyStoredTheme(value) {
  schemeMeta.content = value === "light" || value === "dark" ? value : "light dark";
}
$("theme").addEventListener("click", () => {
  const system = systemDark.matches ? "dark" : "light";
  const shown = schemeMeta.content === "light" || schemeMeta.content === "dark" ? schemeMeta.content : system;
  const target = shown === "dark" ? "light" : "dark";
  const stored = target === system ? null : target;
  applyStoredTheme(stored);
  try { stored ? localStorage.setItem(THEME_KEY, stored) : localStorage.removeItem(THEME_KEY); } catch (e) { /* not persisted */ }
});
addEventListener("storage", (e) => { if (e.key === THEME_KEY) applyStoredTheme(e.newValue); });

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

// ---------- counters + keyboard shortcut ----------
for (const [id, out] of [["job", "job-count"], ["resume", "resume-count"]]) {
  const update = () => {
    const n = $(id).value.length;
    $(out).textContent = `${n.toLocaleString()} character${n === 1 ? "" : "s"}`;
  };
  $(id).addEventListener("input", update);
}
const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
if (matchMedia("(hover: hover) and (pointer: fine)").matches) {
  $("kbd-hint").append("or press ", el("kbd", {}, isMac ? "⌘" : "Ctrl"), " + ", el("kbd", {}, "Enter"));
}
for (const id of ["job", "resume"]) {
  $(id).addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); $("form").requestSubmit(); }
  });
}

// ---------- health ----------
let limits = null;
fetch("/api/health").then((r) => r.json()).then((h) => {
  const mode = $("mode");
  mode.className = "mode " + h.mode;
  mode.querySelector("span").textContent = h.mode === "live" ? `Live · ${h.providers.join(" → ")}` : "Demo mode · offline model";
  mode.title = h.mode === "live" ? `LLM providers in order: ${h.providers.join(", ")}. Embeddings: ${h.embedder}` : "No API keys configured: a deterministic offline model stands in for the LLM.";
  limits = h.limits;
  $("limits").textContent = `PDF or .txt, up to ${(limits.max_upload_bytes / 1e6).toFixed(0)} MB and ${limits.max_pages} pages`;
}).catch(() => { $("mode").querySelector("span").textContent = "Server unreachable"; });

// ---------- prepared cases (+ ?sample= deep links) ----------
const CASE_COLORS = { strong: "var(--good)", weak: "var(--bad)", injected: "var(--hidden-ink)" };
const samples = new Map();
let currentSample = null;

fetch("/api/samples").then((r) => r.json()).then((list) => {
  const box = $("samples");
  for (const s of list) {
    samples.set(s.id, s);
    const b = el("button", { type: "button", class: "case", "aria-pressed": "false", "data-id": s.id },
      el("span", { class: "mark", style: `background:${CASE_COLORS[s.id] || "var(--accent)"}`, "aria-hidden": "true" }),
      el("span", { class: "name" }, s.label),
      el("span", { class: "desc" }, s.description),
      el("span", { class: "go", "aria-hidden": "true" }, "Open case →"));
    b.addEventListener("click", () => runSample(s));
    box.append(b);
  }
  const wanted = new URLSearchParams(location.search).get("sample");
  if (wanted && samples.has(wanted)) runSample(samples.get(wanted));
});

$("demo-injected").addEventListener("click", () => {
  const s = samples.get("injected");
  if (s) runSample(s);
  else $("analyze").scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth" });
});

function markCase(id) {
  for (const b of document.querySelectorAll(".case")) b.setAttribute("aria-pressed", String(b.dataset.id === id));
}
function setUrlSample(id) {
  const url = new URL(location.href);
  if (id) url.searchParams.set("sample", id); else url.searchParams.delete("sample");
  url.hash = "";
  history.replaceState(null, "", url);
}

function runSample(s) {
  currentSample = s;
  markCase(s.id);
  setUrlSample(s.id);
  $("job").value = s.job;
  $("job").dispatchEvent(new Event("input"));
  if (s.is_pdf) {
    selectTab($("tab-file"));
    setFile(null);
    $("file-name").append("Sample PDF (", el("a", { href: `/api/samples/${s.id}/resume.pdf`, target: "_blank", rel: "noopener" }, "open it"), ": it looks clean)");
    $("resume").value = "";
  } else {
    selectTab($("tab-text"));
    $("resume").value = s.resume;
  }
  $("resume").dispatchEvent(new Event("input"));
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
  currentSample = null;
  markCase(null);
  setUrlSample(null);
  submit(fetch("/api/analyze", { method: "POST", body: fd }));
});

function setStatus(msg, isError, busy) {
  const s = $("status");
  s.textContent = "";
  s.className = "status" + (isError ? " error" : "");
  if (busy) s.append(el("span", { class: "spinner", "aria-hidden": "true" }));
  s.append(msg);
}

let lastReport = null;
async function submit(request, label) {
  const btn = $("go");
  btn.disabled = true;
  setStatus(label ? `Analyzing “${label}”…` : "Analyzing…", false, true);
  try {
    const res = await request;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.detail || `Request failed (${res.status})`);
    lastReport = data;
    render(data);
    setStatus(data.from_cache ? "Loaded the saved report for this case." : `Done in ${fmtMs(data.trace.totals.latency_ms)}.`);
    $("results").scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "start" });
  } catch (err) {
    setStatus(err.message || String(err), true);
  } finally {
    btn.disabled = false;
  }
}

// ---------- copy to clipboard (buttons use command/commandfor, with a click fallback) ----------
const copyTimers = new WeakMap();
function reportCopy(button, ok) {
  const tip = button.nextElementSibling;
  clearTimeout(copyTimers.get(button));
  button.removeAttribute("data-copied");
  button.removeAttribute("data-failed");
  tip.textContent = "";
  void button.offsetWidth;
  button.setAttribute(ok ? "data-copied" : "data-failed", "");
  requestAnimationFrame(() => (tip.textContent = ok ? "Copied" : "Copy failed"));
  copyTimers.set(button, setTimeout(() => {
    button.removeAttribute("data-copied");
    button.removeAttribute("data-failed");
    tip.textContent = "";
  }, 2000));
}
async function copyText(button, text) {
  if (!text) return;
  try { await navigator.clipboard.writeText(text); reportCopy(button, true); }
  catch { reportCopy(button, false); }
}
document.addEventListener("command", (e) => {
  if (e.command === "--copy") copyText(e.source, e.target.innerText.trim());
}, true);
if (!("CommandEvent" in window)) {
  document.addEventListener("click", (e) => {
    if (e.defaultPrevented) return;
    const button = e.target.closest('button[command="--copy"]');
    const target = button && document.getElementById(button.getAttribute("commandfor"));
    if (target) copyText(button, target.innerText.trim());
  });
}
function copyButton(targetId, label) {
  return el("span", { class: "copy" },
    el("button", { type: "button", class: "copy-button", command: "--copy", commandfor: targetId, "aria-label": label },
      svgIcon(ICONS.copy, 15, "doc"), svgIcon(ICONS.check, 15, "ok")),
    el("span", { class: "tip", role: "status" }));
}

// ---------- report toolbar ----------
function downloadJson(d) {
  const blob = new Blob([JSON.stringify(d, null, 2)], { type: "application/json" });
  const a = el("a", { href: URL.createObjectURL(blob), download: `hirelens-report-${new Date().toISOString().slice(0, 10)}.json` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function toolbar(d) {
  const bar = el("div", { class: "toolbar", role: "group", "aria-label": "Report actions" });
  if (currentSample) {
    const btn = el("button", { type: "button", class: "tool" }, svgIcon(ICONS.link, 15), "Copy link to this case");
    btn.addEventListener("click", () => copyText(btn, location.href));
    bar.append(el("span", { class: "tool-wrap" }, btn, el("span", { class: "tip", role: "status" })));
  }
  const dl = el("button", { type: "button", class: "tool" }, svgIcon(ICONS.download, 15), "Download JSON");
  dl.addEventListener("click", () => downloadJson(d));
  const pr = el("button", { type: "button", class: "tool" }, svgIcon(ICONS.print, 15), "Print or save as PDF");
  pr.addEventListener("click", () => print());
  bar.append(dl, pr);
  return bar;
}

// Closed <details> don't print: open them for printing, then restore.
let reopened = [];
addEventListener("beforeprint", () => {
  reopened = [...document.querySelectorAll("#results details:not([open])")];
  reopened.forEach((d) => (d.open = true));
});
addEventListener("afterprint", () => { reopened.forEach((d) => (d.open = false)); reopened = []; });

// ---------- rendering ----------
function gauge(score, band) {
  const r = 58, c = 2 * Math.PI * r;
  const color = band === "strong" ? "var(--good)" : band === "medium" ? "var(--warn)" : "var(--bad)";
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 132 132");
  svg.setAttribute("aria-hidden", "true");
  const mk = (stroke, dash) => {
    const ci = document.createElementNS(SVG_NS, "circle");
    for (const [k, v] of Object.entries({ cx: 66, cy: 66, r, fill: "none", stroke, "stroke-width": 7 })) ci.setAttribute(k, v);
    if (dash != null) ci.setAttribute("stroke-dasharray", `${dash} ${c}`);
    return ci;
  };
  svg.append(mk("var(--surface-2)"), mk(color, (c * score) / 100));
  return el("div", { class: "gauge", role: "img", "aria-label": `Match score ${score} out of 100, ${band}` },
    svg, el("div", { class: "n" }, el("div", {}, el("b", {}, score), el("span", {}, "out of 100"))));
}

function barRow(label, value, valueText, detail, cls, na) {
  return el("div", { class: "bar-row" + (na ? " na" : "") },
    el("span", {}, label),
    el("div", { class: "bar" }, el("i", { class: cls || "", style: `width:${Math.max(0, Math.min(100, value))}%` })),
    el("span", { class: "val" }, valueText),
    detail ? el("span", { class: "detail" }, detail) : null);
}

function cardTitle(text, sub) {
  return el("h3", { class: "card-title" }, text, sub ? el("span", { class: "sub" }, sub) : null);
}

function scoreCard(d) {
  const s = d.score;
  const comps = s.components.map((c) =>
    barRow(c.label, c.applicable ? pct(c.score) : 0, c.applicable ? `${pct(c.score)}%` : "n/a",
      c.applicable ? `${c.detail} · weight ${pct(c.weight)}%` : c.detail, "", !c.applicable));
  return el("div", { class: "card" },
    cardTitle("Match score", "computed in code from the extracted data"),
    el("div", { class: "score-top" },
      gauge(s.overall, s.band),
      el("div", {},
        el("span", { class: `band ${s.band}` }, `${s.band} match`),
        el("p", { class: "meta" }, `Candidate: ${d.candidate.years_experience} years of dated experience · ${d.candidate.skill_count} skills found`),
        el("p", { class: "meta" }, `Role: ${d.job.must_count} must-have, ${d.job.nice_count} nice-to-have` + (d.job.min_years != null ? ` · ${d.job.min_years}+ years` : "")))),
    el("div", { class: "bars" }, comps));
}

const VERDICT = {
  clean: { title: "No injection found", icon: "M5 12l5 5L20 7" },
  suspicious: { title: "Suspicious content", icon: ["M12 8v5", "M12 16.5v.5"] },
  injection: { title: "Prompt injection detected", icon: ["M12 3l9 16H3L12 3z", "M12 10v4", "M12 16.5v.5"] },
};

function securityCard(d) {
  const sec = d.security;
  const v = VERDICT[sec.verdict];
  const decided = { rules: "rules (no LLM call)", "rules+embeddings": "rules and embeddings (no LLM call)", embeddings: "embeddings", llm: "LLM classifier (borderline case)" }[sec.decided_by];
  const card = el("div", { class: "card" },
    cardTitle("Security check", "prompt-injection detector"),
    el("div", { class: `verdict ${sec.verdict}` },
      el("div", { class: "icon" }, svgIcon(v.icon, 20)),
      el("div", {}, el("h4", {}, v.title), el("p", { class: "meta" }, `Risk ${pct(sec.risk)}% · decided by ${decided}`))),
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
    cardTitle("Requirements and evidence", `${matched} of ${rows.length} matched · every match quotes the resume`),
    el("div", { class: "table-scroll" },
      el("table", { class: "stack" },
        el("thead", {}, el("tr", {}, el("th", {}, "Requirement"), el("th", {}, "Match"), el("th", {}, "Evidence in the resume"))),
        el("tbody", {}, body))));
}

function bulletsCard(d) {
  const items = d.bullets.map((b, i) => el("div", { class: "bullet" },
    el("div", { class: "before" }, b.original),
    el("div", { class: "after", id: `bullet-${i}` }, b.rewritten),
    b.target_requirements.length ? el("div", { class: "targets" }, b.target_requirements.map((t) => el("span", { class: "tag semantic" }, t))) : null,
    copyButton(`bullet-${i}`, `Copy rewritten bullet ${i + 1}`)));
  return el("div", { class: "card" },
    cardTitle("Tailored bullets", d.bullets_source === "llm" ? "rewritten by the LLM, checked by a fabrication guard" : "template rewrites (demo mode)"),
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
    el("summary", {}, "The resume as the machine reads it", el("span", { class: "sub" }, spans.length ? `${nHidden} hidden · ${nInj} flagged` : "nothing flagged")),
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
    el("td", { class: "r" }, s.kind === "llm" ? `${s.input_tokens} / ${s.output_tokens}` : "—"),
    el("td", { class: "r" }, fmtMs(s.latency_ms)),
    el("td", { class: "r" }, s.kind === "llm" ? fmtUsd(s.cost_usd) : "—"),
    el("td", {}, s.cached ? el("span", { class: "saved" }, "cache hit") : s.llm_avoided ? el("span", { class: "saved" }, "no LLM") : s.retries || s.repairs ? `${s.retries} retry · ${s.repairs} repair` : ""),
    el("td", { class: "note" }, [s.note, s.fallbacks.length ? ` · fallback: ${s.fallbacks.join(", ")}` : ""].join(""))));
  const tt = t.totals;
  return el("details", { class: "card panel" },
    el("summary", {}, "Trace", el("span", { class: "sub" }, `${t.steps.length} steps · ${tt.llm_calls} LLM calls · ${fmtMs(tt.latency_ms)} · ${fmtUsd(tt.cost_usd)}${tt.cost_complete ? "" : "+"}`)),
    el("div", { class: "body" },
      el("div", { class: "table-scroll" },
        el("table", { class: "trace" },
          el("thead", {}, el("tr", {}, ["Step", "Kind", "Provider / model", "Tokens in/out", "Latency", "List cost", "Saved", "Note"].map((h) => el("th", {}, h)))),
          el("tbody", {}, rows))),
      el("div", { class: "totals" },
        el("span", {}, "LLM calls ", el("b", {}, tt.llm_calls)),
        el("span", {}, "avoided by cache or fast path ", el("b", {}, tt.llm_calls_avoided)),
        el("span", {}, "tokens ", el("b", {}, `${tt.input_tokens.toLocaleString()} in / ${tt.output_tokens.toLocaleString()} out`)),
        el("span", {}, "retries ", el("b", {}, tt.retries), " · local JSON repairs ", el("b", {}, tt.repairs)),
        el("span", {}, "list-price cost ", el("b", {}, fmtUsd(tt.cost_usd)), tt.cost_complete ? "" : " (+ a model with no public list price)")),
      el("p", { class: "small" }, "Cost is what the same calls would cost at the providers' paid list prices; the app itself runs on free tiers.")));
}

// One plain-language sentence summarising the report.
function finding(d) {
  const s = d.score, sec = d.security, u = sec.undefended;
  const band = s.band[0].toUpperCase() + s.band.slice(1);
  const matched = d.matches.filter((m) => m.credit > 0).length;
  const parts = [el("b", {}, `${band} match, ${s.overall} out of 100.`), ` ${matched} of ${d.matches.length} requirements are backed by evidence in the resume. `];
  if (sec.verdict === "injection") {
    parts.push(el("b", { class: "bad" }, "Prompt injection detected"), " and removed before scoring.");
    const worst = Math.max(u?.pipeline_score ?? -1, u?.naive_judge_score ?? -1);
    if (worst > s.overall) parts.push(` Without the defence, this resume would have scored up to ${worst}.`);
  } else if (sec.verdict === "suspicious") {
    parts.push(el("b", {}, "Some content looked suspicious"), " and was set aside before scoring.");
  } else {
    parts.push(el("b", { class: "good" }, "No injection found."));
  }
  return el("p", { class: "finding" }, parts);
}

function render(d) {
  const out = $("results");
  const when = new Date().toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  const source = currentSample ? `Prepared case: ${currentSample.label}` : "Your documents";
  out.replaceChildren(
    el("header", { class: "report-head" },
      el("div", {},
        el("p", { class: "eyebrow" }, "Screening report"),
        el("h2", { id: "report-title" }, d.job.title || "Untitled role"),
        el("p", { class: "meta" }, `${source} · ${when}`)),
      toolbar(d)),
    finding(d),
    ...d.notices.map((n) => el("div", { class: "notice", role: "note" }, n)),
    el("div", { class: "row2" }, scoreCard(d), securityCard(d)),
    skillsCard(d),
    bulletsCard(d),
    resumeViewPanel(d),
    tracePanel(d));
  out.hidden = false;
}
