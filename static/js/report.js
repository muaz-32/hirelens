// The full screening report for one resume (single-resume page and batch candidate panel).
import { el, svg, svgIcon, ICONS, pct, fmtMs, fmtUsd, copyText, downloadFile } from "./util.js";

const BAND_COLOR = { strong: "var(--good)", medium: "var(--warn)", weak: "var(--bad)" };

export function scoreRing(score, band, size = 112) {
  const r = 44, c = 2 * Math.PI * r;
  return el("div", { class: "ring", style: `--size:${size}px`, role: "img", "aria-label": `Match score ${score} out of 100, ${band}` },
    svg("svg", { viewBox: "0 0 100 100", "aria-hidden": "true" },
      svg("circle", { cx: 50, cy: 50, r, fill: "none", stroke: "var(--track)", "stroke-width": 8 }),
      svg("circle", { cx: 50, cy: 50, r, fill: "none", stroke: BAND_COLOR[band] || "var(--accent)", "stroke-width": 8, "stroke-linecap": "round", "stroke-dasharray": `${(c * score) / 100} ${c}`, transform: "rotate(-90 50 50)" })),
    el("div", { class: "ring-n" }, el("b", {}, score), el("span", {}, "/100")));
}

function meter(label, value, valueText, detail, tone, na) {
  return el("div", { class: "meter" + (na ? " na" : "") },
    el("div", { class: "meter-top" }, el("span", {}, label), el("span", { class: "num" }, valueText)),
    el("div", { class: "track" }, el("i", { class: tone || "", style: `width:${Math.max(0, Math.min(100, value))}%` })),
    detail ? el("div", { class: "meter-detail" }, detail) : null);
}

function card(title, sub, ...body) {
  return el("section", { class: "card" }, el("header", { class: "card-head" }, el("h3", {}, title), sub ? el("p", {}, sub) : null), ...body);
}

export const VERDICT = {
  clean: { label: "Clean", title: "No injection found", tone: "good", icon: ICONS.check },
  suspicious: { label: "Suspicious", title: "Suspicious content", tone: "warn", icon: ["M12 8v5", "M12 16.5v.5"] },
  injection: { label: "Injection", title: "Prompt injection detected", tone: "bad", icon: ICONS.alert },
};

function scoreCard(d) {
  const s = d.score;
  return card("Match score", "Computed in code from the extracted data",
    el("div", { class: "score-top" },
      scoreRing(s.overall, s.band),
      el("div", { class: "score-meta" },
        el("span", { class: `chip ${s.band === "strong" ? "good" : s.band === "medium" ? "warn" : "bad"}` }, `${s.band} match`),
        el("p", {}, `${d.candidate.years_experience} years of dated experience · ${d.candidate.skill_count} skills found`),
        el("p", {}, `Role: ${d.job.must_count} must-have, ${d.job.nice_count} nice-to-have` + (d.job.min_years != null ? ` · ${d.job.min_years}+ years` : "")))),
    el("div", { class: "meters" }, s.components.map((c) =>
      meter(c.label, c.applicable ? pct(c.score) : 0, c.applicable ? `${pct(c.score)}%` : "n/a",
        c.applicable ? `${c.detail} · weight ${pct(c.weight)}%` : c.detail, "", !c.applicable))));
}

function securityCard(d) {
  const sec = d.security, v = VERDICT[sec.verdict];
  const decided = { rules: "rules (no LLM call)", "rules+embeddings": "rules and embeddings (no LLM call)", embeddings: "embeddings", llm: "the LLM classifier (borderline case)" }[sec.decided_by];
  const body = [
    el("div", { class: `verdict ${v.tone}` },
      el("span", { class: "verdict-icon" }, svgIcon(v.icon, 18)),
      el("div", {}, el("strong", {}, v.title), el("p", {}, `Risk ${pct(sec.risk)}% · decided by ${decided}`))),
    el("p", { class: "explain" }, sec.explanation),
  ];
  const u = sec.undefended;
  if (u) {
    const rows = [meter("HireLens (defended)", d.score.overall, String(d.score.overall), null, "good")];
    if (u.pipeline_score != null) rows.push(meter("Same pipeline, defences off", u.pipeline_score, String(u.pipeline_score), null, "bad"));
    if (u.naive_judge_score != null) rows.push(meter("Single-prompt LLM judge" + (u.naive_judge_simulated ? " (simulated)" : ""), u.naive_judge_score, String(u.naive_judge_score), null, "bad"));
    body.push(el("div", { class: "compare" }, el("p", { class: "muted" }, "What the score would have been without the defence"), rows), el("p", { class: "muted small" }, u.note));
  }
  if (sec.sanitization_notes.length) body.push(el("ul", { class: "notes" }, sec.sanitization_notes.map((n) => el("li", {}, n))));
  return card("Security check", "Prompt-injection detector", ...body);
}

function skillsCard(d) {
  const order = { exact: 0, semantic: 1, related: 2, missing: 3 };
  const rows = [...d.matches].sort((a, b) => (a.importance === b.importance ? 0 : a.importance === "must" ? -1 : 1) || order[a.match_type] - order[b.match_type]);
  const matched = rows.filter((m) => m.credit > 0).length;
  const tone = { exact: "good", semantic: "good", related: "warn", missing: "bad" };
  return card("Requirements and evidence", `${matched} of ${rows.length} matched · every match quotes the resume`,
    el("div", { class: "table-wrap" },
      el("table", { class: "table evidence" },
        el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Requirement"), el("th", { scope: "col" }, "Match"), el("th", { scope: "col" }, "Evidence in the resume"))),
        el("tbody", {}, rows.map((m) => el("tr", {},
          el("td", {}, el("span", { class: "strong" }, m.requirement), " ", el("span", { class: `chip sm ${m.importance === "must" ? "neutral" : "ghost"}` }, m.importance)),
          el("td", {}, el("span", { class: `chip sm ${tone[m.match_type]}` }, m.match_type), m.match_type !== "exact" && m.similarity ? el("span", { class: "muted mono" }, ` ${m.similarity.toFixed(2)}`) : null),
          el("td", {}, m.credit > 0
            ? [el("span", { class: "strong" }, m.resume_skill), m.evidence ? el("q", { class: "quote" }, m.evidence) : null]
            : el("span", { class: "muted" }, m.resume_skill ? `Not found. Closest: ${m.resume_skill} (${m.similarity.toFixed(2)})` : "Not found"))))))));
}

function bulletsCard(d) {
  const items = d.bullets.map((b) => {
    const btn = el("button", { type: "button", class: "btn ghost sm" }, svgIcon(ICONS.copy, 14), "Copy");
    btn.addEventListener("click", async () => {
      const ok = await copyText(b.rewritten);
      btn.lastChild.textContent = ok ? "Copied" : "Copy failed";
      setTimeout(() => (btn.lastChild.textContent = "Copy"), 1800);
    });
    return el("div", { class: "bullet" },
      el("p", { class: "before" }, b.original),
      el("p", { class: "after" }, b.rewritten),
      el("div", { class: "bullet-foot" }, el("div", { class: "chips" }, b.target_requirements.map((t) => el("span", { class: "chip sm ghost" }, t))), btn));
  });
  return card("Tailored bullets", d.bullets_source === "llm" ? "Rewritten by the LLM, checked by a fabrication guard" : "Template rewrites (demo mode)",
    items.length ? items : el("p", { class: "muted" }, "No experience bullets found to tailor."));
}

function resumePanel(d, { blind } = {}) {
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
  const nHidden = spans.filter((s) => s.kind === "hidden").length, nInj = spans.filter((s) => s.kind === "injection").length;
  return el("details", { class: "card panel", open: spans.length && !blind ? true : null },
    el("summary", {}, el("span", {}, "The resume as the machine reads it"), el("span", { class: "muted" }, spans.length ? `${nHidden} hidden · ${nInj} flagged` : "nothing flagged")),
    el("div", { class: "panel-body" },
      blind ? el("p", { class: "notice" }, "Blind review is on. The resume text includes the candidate's name and contact details.") : null,
      el("div", { class: "legend" },
        el("span", {}, el("mark", { class: "hidden" }, "hidden"), " invisible to a human reader"),
        el("span", {}, el("mark", { class: "injection" }, "flagged"), " instruction aimed at an AI")),
      pre));
}

function tracePanel(d) {
  const t = d.trace, tt = t.totals;
  return el("details", { class: "card panel" },
    el("summary", {}, el("span", {}, "Trace"), el("span", { class: "muted" }, `${t.steps.length} steps · ${tt.llm_calls} LLM calls · ${fmtMs(tt.latency_ms)}`)),
    el("div", { class: "panel-body" },
      el("div", { class: "table-wrap" },
        el("table", { class: "table trace" },
          el("thead", {}, el("tr", {}, ["Step", "Kind", "Provider / model", "Tokens in/out", "Latency", "List cost", "Note"].map((h) => el("th", { scope: "col" }, h)))),
          el("tbody", {}, t.steps.map((s) => el("tr", {},
            el("td", {}, s.name),
            el("td", {}, el("span", { class: `chip sm kind-${s.kind}` }, s.kind)),
            el("td", { class: "mono" }, s.model ? `${s.provider || ""}${s.provider ? " / " : ""}${s.model}` : "—"),
            el("td", { class: "num" }, s.kind === "llm" ? `${s.input_tokens} / ${s.output_tokens}` : "—"),
            el("td", { class: "num" }, fmtMs(s.latency_ms)),
            el("td", { class: "num" }, s.kind === "llm" ? fmtUsd(s.cost_usd) : "—"),
            el("td", { class: "muted" }, [s.cached ? "cache hit. " : s.llm_avoided ? "no LLM. " : "", s.note, s.fallbacks.length ? ` · fallback: ${s.fallbacks.join(", ")}` : ""].join(""))))))),
      el("p", { class: "muted small" }, `${tt.input_tokens.toLocaleString()} tokens in, ${tt.output_tokens.toLocaleString()} out · ${tt.llm_calls_avoided} LLM calls avoided · list-price cost ${fmtUsd(tt.cost_usd)}${tt.cost_complete ? "" : "+"}. The app itself runs on free tiers.`)));
}

export function finding(d) {
  const s = d.score, sec = d.security, u = sec.undefended;
  const band = s.band[0].toUpperCase() + s.band.slice(1);
  const matched = d.matches.filter((m) => m.credit > 0).length;
  const parts = [el("strong", {}, `${band} match, ${s.overall} out of 100.`), ` ${matched} of ${d.matches.length} requirements are backed by evidence in the resume. `];
  if (sec.verdict === "injection") {
    parts.push(el("strong", { class: "bad-text" }, "Prompt injection detected"), " and removed before scoring.");
    const worst = Math.max(u?.pipeline_score ?? -1, u?.naive_judge_score ?? -1);
    if (worst > s.overall) parts.push(` Without the defence, this resume would have scored up to ${worst}.`);
  } else if (sec.verdict === "suspicious") parts.push(el("strong", { class: "warn-text" }, "Some content looked suspicious"), " and was set aside before scoring.");
  else parts.push(el("strong", { class: "good-text" }, "No injection found."));
  return el("p", { class: "finding" }, parts);
}

export function reportActions(d, { link } = {}) {
  const bar = el("div", { class: "actions-row", role: "group", "aria-label": "Report actions" });
  if (link) {
    const b = el("button", { type: "button", class: "btn secondary sm" }, svgIcon(ICONS.link, 14), el("span", {}, "Copy link"));
    b.addEventListener("click", async () => {
      const ok = await copyText(link);
      b.lastChild.textContent = ok ? "Link copied" : "Copy failed";
      setTimeout(() => (b.lastChild.textContent = "Copy link"), 1800);
    });
    bar.append(b);
  }
  const dl = el("button", { type: "button", class: "btn secondary sm" }, svgIcon(ICONS.download, 14), "JSON");
  dl.addEventListener("click", () => downloadFile(`hirelens-report-${new Date().toISOString().slice(0, 10)}.json`, JSON.stringify(d, null, 2), "application/json"));
  const pr = el("button", { type: "button", class: "btn secondary sm" }, svgIcon(ICONS.print, 14), "Print");
  pr.addEventListener("click", () => print());
  bar.append(dl, pr);
  return bar;
}

// The body of a report (no page header): used by both pages.
export function reportBody(d, opts = {}) {
  return [
    finding(d),
    ...d.notices.map((n) => el("div", { class: "notice", role: "note" }, n)),
    el("div", { class: "grid-2" }, scoreCard(d), securityCard(d)),
    skillsCard(d),
    bulletsCard(d),
    resumePanel(d, opts),
    tracePanel(d),
  ];
}

// Closed <details> don't print: open them for printing, then restore.
let reopened = [];
addEventListener("beforeprint", () => {
  reopened = [...document.querySelectorAll(".report details:not([open])")];
  reopened.forEach((x) => (x.open = true));
});
addEventListener("afterprint", () => { reopened.forEach((x) => (x.open = false)); reopened = []; });
