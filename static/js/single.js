// "Single resume": the original one-resume analysis, with the prepared demo cases.
import { el, svgIcon, ICONS, api, fmtMs, reducedMotion } from "./util.js";
import { reportBody, reportActions } from "./report.js";

const CASE_TONE = { strong: "good", weak: "bad", injected: "inj" };
let built = false, samples = new Map(), current = null, limits = null, mode = "text", picked = null;

export function setLimits(l) {
  limits = l;
  const out = document.getElementById("single-limits");
  if (out && l) out.textContent = `PDF or .txt, up to ${(l.max_upload_bytes / 1e6).toFixed(0)} MB and ${l.max_pages} pages`;
}

export function showSingle(root, params) {
  if (!built) build(root);
  const wanted = params.get("sample");
  if (wanted) loadSamples().then(() => samples.has(wanted) && runSample(samples.get(wanted)));
}

let samplesPromise = null;
function loadSamples() {
  samplesPromise ??= api("/api/samples").then((list) => {
    const box = document.getElementById("cases");
    for (const s of list) {
      samples.set(s.id, s);
      box.append(el("button", { type: "button", class: "case", "aria-pressed": "false", "data-id": s.id, onclick: () => runSample(s) },
        el("span", { class: `case-dot ${CASE_TONE[s.id] || ""}`, "aria-hidden": "true" }),
        el("span", { class: "case-name" }, s.label),
        el("span", { class: "case-desc" }, s.description)));
    }
  }).catch(() => {});
  return samplesPromise;
}

function build(root) {
  built = true;
  const job = el("textarea", { id: "s-job", class: "input", rows: 12, placeholder: "Paste the job description…", "aria-label": "Job description" });
  const resume = el("textarea", { id: "s-resume", class: "input", rows: 12, placeholder: "Paste the resume text…", "aria-label": "Resume text" });
  const fileInput = el("input", { type: "file", id: "s-file", class: "visually-hidden", accept: "application/pdf,.pdf,text/plain,.txt" });
  const fileName = el("span", { class: "file-name", id: "s-file-name" });
  const drop = el("label", { class: "dropzone compact", for: "s-file" },
    svgIcon(ICONS.upload, 22),
    el("span", {}, el("strong", {}, "Drop a PDF here"), " or click to choose"),
    el("span", { class: "muted small", id: "single-limits" }, "PDF or .txt, up to 2 MB"),
    fileName);
  const tabText = el("button", { type: "button", role: "tab", id: "s-tab-text", "aria-selected": "true", "aria-controls": "s-pane-text" }, "Paste text");
  const tabFile = el("button", { type: "button", role: "tab", id: "s-tab-file", "aria-selected": "false", "aria-controls": "s-pane-file", tabindex: "-1" }, "Upload PDF");
  const paneText = el("div", { id: "s-pane-text", role: "tabpanel", "aria-labelledby": "s-tab-text" }, resume);
  const paneFile = el("div", { id: "s-pane-file", role: "tabpanel", "aria-labelledby": "s-tab-file", hidden: true }, drop, fileInput);
  const go = el("button", { type: "submit", class: "btn primary", id: "s-go" }, "Analyze");
  const status = el("span", { class: "status", id: "s-status", role: "status" });
  const results = el("section", { class: "report", id: "s-results", hidden: true, "aria-labelledby": "s-report-title" });

  const tabs = [tabText, tabFile];
  const select = (tab) => {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", on);
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    }
    mode = tab === tabFile ? "file" : "text";
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => select(t));
    t.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const next = tabs[(i + 1) % 2];
      select(next);
      next.focus();
    });
  });
  const setFile = (f) => { picked = f || null; fileName.textContent = f ? `${f.name} · ${(f.size / 1024).toFixed(0)} KB` : ""; };
  fileInput.addEventListener("change", () => setFile(fileInput.files[0]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => e.dataTransfer.files[0] && setFile(e.dataTransfer.files[0]));

  const form = el("form", { class: "single-form", novalidate: true },
    el("div", { class: "card field" }, el("label", { class: "field-label", for: "s-job" }, "Job description"), job),
    el("div", { class: "card field" },
      el("div", { class: "field-head" }, el("span", { class: "field-label", id: "s-resume-label" }, "Resume"), el("div", { class: "segmented", role: "tablist", "aria-labelledby": "s-resume-label" }, tabs)),
      paneText, paneFile),
    el("div", { class: "form-actions" }, go, status));
  for (const t of [job, resume]) t.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); form.requestSubmit(); } });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const jt = job.value.trim();
    if (jt.length < 40) return setStatus("Paste a job description first (at least a few lines).", true);
    const fd = new FormData();
    fd.append("job_text", jt);
    if (mode === "file") {
      if (!picked) return setStatus("Choose a PDF or .txt file, or switch to “Paste text”.", true);
      if (limits && picked.size > limits.max_upload_bytes) return setStatus("That file is too large.", true);
      fd.append("resume_file", picked);
    } else {
      const rt = resume.value.trim();
      if (rt.length < 40) return setStatus("Paste a resume first, or upload a PDF.", true);
      fd.append("resume_text", rt);
    }
    current = null;
    markCase(null);
    setUrlSample(null);
    submit(api("/api/analyze", { method: "POST", body: fd }));
  });

  root.replaceChildren(
    el("div", { class: "container page" },
      el("header", { class: "page-head" },
        el("div", {},
          el("p", { class: "kicker" }, "One resume, full report"),
          el("h1", {}, "Single resume"),
          el("p", { class: "lead" }, "Check one resume against one job, with the full report: score, evidence, the injection check and what an undefended screener would have said. Nothing is stored."))),
      el("section", { "aria-labelledby": "cases-title" },
        el("h2", { class: "section-label", id: "cases-title" }, "Prepared cases"),
        el("div", { class: "cases", id: "cases" })),
      form,
      results));
  window.__single = { select, tabFile, tabText, setFile, job, resume, fileName };
  loadSamples();
}

function markCase(id) {
  for (const b of document.querySelectorAll(".case")) b.setAttribute("aria-pressed", String(b.dataset.id === id));
}
function setUrlSample(id) {
  const url = new URL(location.href);
  url.search = "";
  url.hash = id ? `#/single?sample=${id}` : "#/single";
  history.replaceState(null, "", url);
}

function runSample(s) {
  const w = window.__single;
  current = s;
  markCase(s.id);
  setUrlSample(s.id);
  w.job.value = s.job;
  if (s.is_pdf) {
    w.select(w.tabFile);
    w.setFile(null);
    w.fileName.append("Sample PDF (", el("a", { href: `/api/samples/${s.id}/resume.pdf`, target: "_blank", rel: "noopener" }, "open it"), ": it looks clean)");
    w.resume.value = "";
  } else {
    w.select(w.tabText);
    w.resume.value = s.resume;
  }
  submit(api(`/api/analyze/sample/${s.id}`, { method: "POST" }), s.label);
}

function setStatus(msg, isError, busy) {
  const s = document.getElementById("s-status");
  s.replaceChildren(busy ? el("span", { class: "spinner", "aria-hidden": "true" }) : "", msg);
  s.className = "status" + (isError ? " error" : "");
}

async function submit(request, label) {
  const btn = document.getElementById("s-go");
  btn.disabled = true;
  setStatus(label ? `Analyzing “${label}”…` : "Analyzing…", false, true);
  try {
    const d = await request;
    render(d);
    setStatus(d.from_cache ? "Loaded the saved report for this case." : `Done in ${fmtMs(d.trace.totals.latency_ms)}.`);
    document.getElementById("s-results").scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "start" });
  } catch (err) {
    setStatus(err.message || String(err), true);
  } finally {
    btn.disabled = false;
  }
}

function render(d) {
  const out = document.getElementById("s-results");
  const when = new Date().toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  out.replaceChildren(
    el("header", { class: "report-head" },
      el("div", {},
        el("p", { class: "eyebrow" }, "Screening report"),
        el("h2", { id: "s-report-title" }, d.job.title || "Untitled role"),
        el("p", { class: "muted" }, `${current ? `Prepared case: ${current.label}` : "Your documents"} · ${when}`)),
      reportActions(d, { link: current ? location.href : null })),
    ...reportBody(d));
  out.hidden = false;
}
