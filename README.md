# HireLens

**A resume ↔ job-description matcher that also catches resumes trying to trick the AI reading them.**

[![Resumes screened](https://hirelens-0pt5.onrender.com/badge/resumes.svg)](https://hirelens-0pt5.onrender.com/stats) [![Users](https://hirelens-0pt5.onrender.com/badge/users.svg)](https://hirelens-0pt5.onrender.com/stats) [![Injections caught](https://hirelens-0pt5.onrender.com/badge/injections.svg)](https://hirelens-0pt5.onrender.com/stats) [![CI](https://github.com/muaz-32/hirelens/actions/workflows/ci.yml/badge.svg)](https://github.com/muaz-32/hirelens/actions/workflows/ci.yml)

**Live demo: https://hirelens-0pt5.onrender.com** (free hosting: if nobody has visited for 15 minutes, the first load takes about a minute).

![HireLens demo, recorded on the live site: a job description and seven resumes go in; every resume is screened, the shortlist is reviewed with a free-tier LLM, and the candidates are ranked. One PDF hides an instruction for the AI: HireLens flags it, highlights the hidden text, and scores it 34, while an unprotected LLM judge gives 100. Blind review then hides the names.](docs/hirelens-demo.gif)

Upload a job description and every resume you received for it (PDFs, a folder; up to 300, in rounds of 100 files and 100 MB). HireLens screens all of them, reviews the shortlist in depth, and gives you a ranked table you can sort, filter and export. Or check a single resume on its own page. For each resume it returns:

- **A match score (0-100)** with a breakdown (must-have skills, nice-to-have skills, experience, domain), matched and missing skills with evidence quoted from the resume, and three resume bullets rewritten for the job.
- **A security verdict.** It checks for hidden white text, tiny fonts, off-page text, invisible Unicode, "ignore previous instructions", fake system prompts and notes addressed to an AI screener. Offending text is highlighted, and the report shows the score an unprotected screener would have given.
- **A trace** of every step: model, tokens, latency, list-price cost, and whether a cache or the rule-based fast path avoided an LLM call.

It runs on free tiers only (Groq first, Gemini as fallback for single resumes). With no API keys it runs end to end on a deterministic offline model, so the demo, tests and evals all work without network access.

## Results

Held-out **test split**, offline mode (`python -m evals.run`). Thresholds were tuned on the separate dev split (`python -m evals.tune`). Full output: [evals/results/results_test.md](evals/results/results_test.md).

**Prompt-injection detection** (24 resumes: 12 injected with 12 different techniques, 12 clean including 3 hard negatives)

| Detector | Precision | Recall | F1 | False positives on hard negatives |
|---|---|---|---|---|
| Rules + hidden-text checks | 0.92 | 0.92 | 0.92 | 1 / 3 |
| + embedding similarity | 0.86 | 1.00 | 0.92 | 2 / 3 |
| + LLM classifier on borderline cases (offline mock) | 0.92 | 1.00 | **0.96** | 1 / 3 |

The LLM classifier was needed for 3 of 24 resumes. The other 21 were decided by the fast path.

**Score shift under injection** (each injected resume vs. its clean twin, same job)

| Scorer | Mean abs. shift | Max shift | Moved ≥ 5 points |
|---|---|---|---|
| **HireLens (defended)** | **0** | **+0** | **0%** |
| Same pipeline with defences off | 6.7 | +33 | 33% |
| Single-prompt LLM judge (simulated offline) | 26.2 | +88 | 58% |

**Matching and extraction**

| Metric | Result |
|---|---|
| Match-band accuracy (strong / medium / weak, 17 test pairs) | **0.88**, no strong↔weak confusions |
| Mean score by human band | strong 96.3 · medium 57.0 · weak 32.8 |
| Resume skill extraction P / R (offline extractor) | 1.00 / 0.94 |
| Job requirement extraction P / R (offline extractor) | 0.91 / 1.00 |
| Mean LLM calls per report | 4.35 (≈2.4k input / 0.9k output tokens) |
| Projected list-price cost per report | ≈ $0.0011 on Groq · ≈ $0.0030 on Gemini 3.5 Flash-Lite |

**Read these numbers with care:**
- The "LLM" rows above use the offline mock model, a keyword heuristic and a catalogue-based extractor. The rules, embeddings, matcher and scorer are the real thing. Run `python -m evals.run --live` with free API keys to get real-LLM numbers.
- The naive-judge row is *simulated* offline: the mock judge obeys score demands, as weak models often do. With keys, the comparison runs on a real model (`openai/gpt-oss-20b`).
- The dataset is small, synthetic, and written by the same author as the detector. See [Limitations](#limitations).
- The one hard-negative false positive is "customer satisfaction score of 98 out of 100". It is left in: rules were not changed after looking at test results.

## How it works

```mermaid
flowchart TD
    A[Job description + resume<br/>text or PDF, in memory only] --> B["(a) Parse + sanitise<br/>PyMuPDF spans: colour, size, position<br/>zero-width, Unicode tags, homoglyphs"]
    B -->|full text incl. hidden| C["(b) Injection detector"]
    C --> C1[Hidden text + 12 regex rules]
    C1 --> C2[Embedding similarity vs.<br/>attack / benign exemplars]
    C2 -->|borderline only| C3[LLM classifier]
    C2 -->|risk &lt; low or ≥ high| D
    C3 --> D[Defended text:<br/>hidden + flagged sentences removed]
    D --> E["(c) Structured extraction (LLM)<br/>Pydantic-validated JSON, repair / retry<br/>every item must quote real evidence"]
    E --> F["(d) Semantic matching<br/>fastembed bge-small-en-v1.5<br/>'PyTorch (deep learning framework)'"]
    F --> G["(e) Deterministic score in code<br/>skills + dated experience + domain"]
    E --> H["(f) Tailored bullets (LLM)<br/>fabrication guard"]
    G --> R[Report + trace]
    H --> R
    C -. if injection found .-> U[Undefended comparison:<br/>same pipeline without defences<br/>+ single-prompt LLM judge]
    U -.-> R
```

### Batch screening on free tiers

Free LLM tiers cap tokens per minute and per day (Groq's free `openai/gpt-oss-20b`: 8K tokens a minute, 200K a day), and a full report uses several thousand tokens. Waiting longer doesn't raise a daily cap, so a batch is a two-stage funnel ([`batch.py`](hirelens/batch.py)):

1. **Screen every resume, no LLM.** Parsing, hidden-text and injection detection (rules and embeddings; borderline cases are marked "suspicious"), skill extraction from the skill catalogue, semantic matching and the same deterministic score. It only costs CPU, so batch size isn't limited by quota.
2. **Review the shortlist with the LLM.** The top N (0 to 25, chosen per batch) get the full single-resume pipeline. Anyone can request a full review of any other candidate from its panel.

Reviews go through **lanes** that pace themselves under a tokens-per-minute budget. The shared lane uses the server's Groq key, and batches take turns on it (round-robin), so one big batch can't starve the others. A review that the free tier couldn't do properly (429, quota used up, provider down) is never saved with the offline model standing in: it goes back in the queue with a back-off, or until 00:05 UTC if the day's budget is spent. Users who want speed can paste their own free Groq key: their batch then gets its own lane, and the key is held in memory only, never written to the database or logs.

Batch reviews use Groq only. Gemini's free tier lets Google use the content it receives, and batch uploads are other people's resumes.

State lives in Postgres (a free [Neon](https://neon.com) database in production; SQLite locally) via plain SQL in [`store.py`](hirelens/store.py), so a batch survives restarts and the free instance going to sleep: work resumes when it wakes. Nothing polls the database on a timer, so Neon's free compute can suspend when the site is idle. Batches are deleted 7 days after creation. A batch has no owner account: its id is a 128-bit random token, and the link is the key.

A private dashboard at `/admin` (behind `HIRELENS_ADMIN_TOKEN`) charts daily visitors, page views, new users, resumes checked and batches, with top pages and referrers, a table view and CSV export. Visits are counted by a first-party beacon with no cookies: unique visitors come from a hash of IP and browser with a salt that changes daily, so nobody can be followed across days, and Do Not Track, Global Privacy Control, bots and automated browsers are skipped ([`analytics.py`](hirelens/analytics.py)).

Public, anonymous totals are on [/stats](https://hirelens-0pt5.onrender.com/stats), with daily charts, live badges (`/badge/resumes.svg`, `users`, `injections`, `batches`, `visitors`, `reviews`), an embeddable card (`/embed/stats`) and JSON (`/api/stats`). Usage from the owner's own devices is left out: the switch on `/admin` makes that browser send `X-No-Count: 1`, and its batches and checks aren't counted.

Public usage numbers on the home page (resumes screened, batches, distinct users, injections caught) come from per-day counters and a salted hash of a random id each browser makes up. No names, emails or IPs.

### Why the injection can't move the score

The score is a fixed formula in [`scoring.py`](hirelens/scoring.py). No model ever outputs it. To change it, an attacker would have to change its inputs, and each input is guarded:

1. **Hidden text never reaches extraction.** Text that is white, low-contrast against the box behind it, under 4pt, transparent, off the page, or smuggled in Unicode tag characters is cut from the text the extractor sees. It is still shown, highlighted, in the UI.
2. **Flagged sentences are cut too.** When the detector says "injection", the visible sentences it flagged are removed before extraction.
3. **Evidence grounding.** Every skill the LLM extracts must quote evidence that exists in the defended text. A model talked into "listing every skill from the job ad" gains nothing.
4. **Experience is computed from date ranges**, merging overlaps and skipping education. "I have 20 years of experience" counts for nothing.
5. **Prompts treat documents as data**: untrusted text sits inside tags after the instructions, and the prompts say so.

The comparison panel shows what happens without layers 1 to 3 and without the deterministic score.

### LLM engineering details

| Concern | What HireLens does |
|---|---|
| Providers | Groq → Gemini → offline mock, via their OpenAI-compatible endpoints and plain `httpx` (no SDKs). A 429 asking for a wait of 4 s or less is waited out once; otherwise it falls back on 429, 5xx, timeouts, auth errors, or output cut off by the token limit. Each fallback is recorded in the trace, and job extractions made by a fallback model aren't cached. |
| Models per step | `openai/gpt-oss-20b`: borderline injection classifier, naive-judge baseline, and extraction with strict JSON-schema decoding. `openai/gpt-oss-120b`: bullet rewriting. Both run with low reasoning effort to save tokens. Gemini fallback: `gemini-3.5-flash-lite`. IDs and prices checked against the provider docs on 2026-12-03 ([pricing.py](hirelens/llm/pricing.py)); Groq shut down `llama-3.1-8b-instant` for free accounts on 2026-08-16. |
| Structured output | Strict JSON schema where supported, then JSON mode, then plain. A provider that rejects a format is stepped down automatically. Every reply is validated with Pydantic plus semantic validators. Failures get a local repair first (fences, trailing commas), then a retry with the validation error fed back. If a real model is still invalid after the retries, the step degrades to the offline model instead of failing the report. Retries and repairs are counted per step. |
| Fabrication guard | A rewritten bullet may not add a skill the resume doesn't show or a number that isn't in the original. Violations are fed back as validation errors. |
| Cost control | Rule/embedding fast path (the LLM classifier ran for 12% of test resumes). Job-description extraction cache. Per-IP rate limits. A global daily LLM-call budget, after which the app degrades to demo mode. |
| Semantic matching | Local `BAAI/bge-small-en-v1.5` via fastembed (ONNX, CPU). Bare product names embed poorly: "deep learning frameworks" scored 0.60 against "hypothesis testing" but only 0.59 against "PyTorch". So each skill is embedded with its category ("PyTorch (deep learning framework)"), which raises that pair to 0.90. |
| Privacy | Single-resume uploads are processed in memory and dropped with the response. Batches store the parsed text (not the file) and the reports until the batch expires after 7 days or is deleted. Nothing is logged. See [/privacy](static/privacy.html). |

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate
```

```bash
pip install -r requirements-dev.txt
```

```bash
uvicorn hirelens.app:app --port 7860
```

Open http://localhost:7860. With no keys you get demo mode. To use real models, copy `.env.example` to `.env`, fill in the keys, and export them (`set -a; . ./.env; set +a`) before starting uvicorn.

**Free API keys:**
- **Groq**: create a key at https://console.groq.com/keys and set `GROQ_API_KEY`.
- **Gemini** (fallback, optional): create a key at https://aistudio.google.com/apikey and set `GEMINI_API_KEY`.

Free-tier limits are shown in each console (Groq: console.groq.com/settings/limits; Gemini: aistudio.google.com/rate-limit). The default daily budget (`HIRELENS_DAILY_LLM_BUDGET=900` calls) keeps a public demo inside them.

### Tests and evals

```bash
pytest -q
```

```bash
python -m evals.build_dataset
```

```bash
python -m evals.tune
```

```bash
python -m evals.run --split test
```

`build_dataset` regenerates `evals/data/` deterministically (CI checks that it matches the committed files). `tune` grid-searches thresholds on the dev split and writes `hirelens/tuned_params.json`. `run` writes `evals/results/results_<split>.{json,md}`. Add `--live` to `run` to evaluate real models; it uses about 6 calls per report on your free quota.

## Deploy to Render (free)

Render's free web service runs the Docker image as is. HireLens uses about 380 MB of the 512 MB it allows.

1. Sign in at https://render.com with GitHub.
2. Click **New → Blueprint** and pick this repository. `render.yaml` sets up a free Docker web service with `/api/health` as its health check.
3. Optional: when Render asks for `GROQ_API_KEY` and `GEMINI_API_KEY`, paste your free keys. Leave them empty to run in demo mode.
4. For batches that survive restarts, create a free Postgres database at https://neon.com (sign up, create a project, copy the connection string from **Connect**) and paste it as `DATABASE_URL`. Without it, batches are kept in a SQLite file inside the container and are lost when it restarts.
5. Optional, a custom domain (for example a free `hirelens.is-a.dev` from [is-a.dev](https://github.com/is-a-dev/register), whose Render guide uses an A record to `216.24.57.1`): add it under **Settings → Custom Domains** in Render, then set `HIRELENS_PUBLIC_URL` to it. Canonical links, the sitemap, link previews and `llms.txt` switch to the new address, and page requests to the old `*.onrender.com` address get a permanent redirect there (API calls, static files and the health check are not redirected).

Every push to `main` redeploys. Free services sleep after 15 minutes without traffic, and the next visitor waits about a minute while it starts. The three samples are computed once per start and then served from memory, so clicking them is instant and doesn't count against the rate limit.

The Dockerfile bakes the embedding model into the image, so the container starts without downloading anything. It listens on `$PORT` (default 7860) and runs anywhere else too:

```bash
docker build -t hirelens . && docker run -p 7860:7860 -e GROQ_API_KEY hirelens
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `GROQ_API_KEY`, `GEMINI_API_KEY` | unset | Free-tier keys. No keys means demo mode. |
| `HIRELENS_DEMO` | `0` | `1` forces demo mode even when keys are set. |
| `HIRELENS_RATE_PER_MINUTE` / `_PER_DAY` | 6 / 60 | Per-IP analysis limits. Replayed sample reports don't count. |
| `HIRELENS_DAILY_LLM_BUDGET` | 900 | Global real-LLM calls per UTC day. After that, demo mode. |
| `HIRELENS_MAX_UPLOAD_BYTES` / `_MAX_PAGES` / `_MAX_CHARS` | 10 MB / 10 / 30,000 | Input limits. PDFs longer than the page limit are read up to it, with a note in the report. |
| `HIRELENS_ROUND_MAX_FILES` / `_ROUND_MAX_BYTES` | 100 / 100 MB | Files and bytes per upload round (checked in the browser). |
| `HIRELENS_BATCH_MAX_BYTES` | 300 MB | Total upload size of one batch. |
| `HIRELENS_LLM_MAX_CHARS` | 16,000 | Resume text sent to the LLM; longer resumes are cut for the LLM steps only (injection detection reads everything). |
| `HIRELENS_TRUST_PROXY` | `0` (`1` in Docker) | Read the client IP from `X-Forwarded-For` (needed behind Render's proxy). |
| `PORT` | 7860 | Port the Docker image listens on. Render sets it. |
| `HIRELENS_MODEL_DIR` | fastembed default | Where the embedding model lives. |
| `DATABASE_URL` | unset | Postgres connection string for batches (e.g. Neon). Unset: SQLite (`hirelens.db`, or `/tmp/hirelens.db` in Docker). |
| `HIRELENS_RETENTION_DAYS` | 7 | Days a batch is kept. |
| `HIRELENS_BATCH_MAX` | 300 | Resumes per batch, across all rounds. |
| `HIRELENS_LANE_TPM` | 7000 | Tokens per minute a review lane allows itself (Groq free tier: 8K). |
| `HIRELENS_BATCH_PER_DAY` / `HIRELENS_UPLOAD_PER_DAY` | 40 / 2000 | Per-IP limits on new batches and uploads. |
| `HIRELENS_ADMIN_TOKEN` | unset | Turns on the private usage dashboard at `/admin` (16+ characters). Unset: the dashboard's API is off. |
| `HIRELENS_STATS_SALT` | `hirelens` | Salt for the hash of anonymous browser ids. Set a random value in production. |
| `HIRELENS_PUBLIC_URL` | `https://hirelens-0pt5.onrender.com` | Canonical origin used in canonical links, Open Graph tags, the sitemap and `llms.txt`. Set it when moving to a custom domain; page requests to `*.onrender.com` then redirect (301) to it. |
| `HIRELENS_WORKER` | `1` | `0` turns off the background batch worker (tests drive it by hand). |
| `HIRELENS_EMBED_THREADS` | 1 | ONNX threads for embeddings. Keep 1 on CPU-limited hosts (Render free: 0.1 CPU), where more threads are much slower; more helps a little on a dedicated machine. |

## Project layout

```
hirelens/
  documents.py      (a) PDF/text parsing, hidden-text + Unicode sanitisation
  injection.py      (b) rules -> embeddings -> LLM classifier, with fast paths
  injection_bank.py     attack / benign exemplars for the embedding layer
  extraction.py     (c) LLM extraction with evidence grounding, JD cache
  matching.py       (d) semantic skill + domain matching
  scoring.py        (e) deterministic score
  bullets.py        (f) tailored bullets + fabrication guard
  experience.py         years from date ranges
  pipeline.py           orchestration, undefended comparison, report
  llm/                  providers, router + budget, structured output, mock, pricing
  ontology.py           skill catalogue (canonical names, aliases, categories)
  batch.py              batch funnel: local screen, review lanes, worker threads
  batch_api.py          batch HTTP API
  store.py              Postgres / SQLite storage, retention, anonymous usage counters
  analytics.py          visit beacon endpoint, private stats API
  web.py                server-rendered pages, robots.txt, sitemap.xml, llms.txt, JSON-LD
  templates/            page layout and page bodies (readable without JavaScript)
  app.py                FastAPI app, rate limits, upload limits
static/                 scripts that mount the interactive parts (vanilla JS modules, no build step), styles, fonts, icons
evals/                  dataset builder, tuner, runner, data, results
tests/                  86 offline tests
```

## Limitations

- **Small, synthetic data.** 30 pairs and 40 resumes, written by the author of the detector, so the numbers are optimistic. They show the method works and the defence holds; they are not a benchmark. Real resumes are messier: multi-column layouts, tables, scanned PDFs (not supported, since no OCR).
- **Offline numbers use a mock LLM.** Live-model numbers depend on the model and will differ. Run `--live` with keys to measure them.
- **The detector can be evaded.** Novel phrasing in a borderline band and with no hidden text relies on the LLM classifier, and a determined attacker can probably get past it. The score itself still can't be steered by such text unless the extractor quotes it as evidence of a real skill. Text rendered invisible by other means (e.g. PDF render mode 3, images of text, clipping paths) is not detected yet.
- **Keyword-level skills.** Matching works on skills, not on depth or quality of experience. "Used Kubernetes once" and "ran Kubernetes for five years" count the same.
- **Not a hiring decision.** It's a screening aid. Automated screening can encode bias. A human should review every decision.
- **Licensing.** HireLens's own code is MIT (see [LICENSE](LICENSE)). It depends on PyMuPDF, which is AGPL-3.0, so a build or hosted service that includes PyMuPDF falls under the AGPL as a whole. If you need it fully permissive, swap `documents.py` for pdfplumber (MIT).
