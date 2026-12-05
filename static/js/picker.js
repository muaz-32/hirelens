// A drop zone + file list for resumes, used by the new-batch form and the "Add resumes" dialog.
// Enforces the per-round limits (files and total size) in the browser; the server enforces the
// per-file size and the per-batch totals.
import { el, svgIcon, ICONS, api, toast, plural } from "./util.js";

const ACCEPT = [".pdf", ".txt"];
const mb = (n) => `${Math.round(n / 1e6)} MB`;
const size = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`);

async function filesFromDrop(dt) {
  const items = [...(dt.items || [])].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
  if (!items.length) return [...dt.files];
  const out = [];
  const walk = async (entry) => {
    if (entry.isFile) out.push(await new Promise((res, rej) => entry.file(res, rej)).catch(() => null));
    else if (entry.isDirectory) {
      const reader = entry.createReader();
      let batch;
      do {
        batch = await new Promise((res) => reader.readEntries(res, () => res([])));
        for (const e of batch) await walk(e);
      } while (batch.length);
    }
  };
  for (const e of items) await walk(e);
  return out.filter(Boolean);
}

export class FilePicker {
  /** limits: { maxFiles, maxBytes, maxFileBytes }  onChange(picker) is called after every change. */
  constructor(prefix, limits, onChange = () => {}) {
    this.prefix = prefix;
    this.limits = limits;
    this.onChange = onChange;
    this.files = []; // { file, status: ready|uploading|done|error, note }
    const pick = el("input", { type: "file", id: `${prefix}-files`, class: "visually-hidden", multiple: true, accept: "application/pdf,.pdf,text/plain,.txt" });
    const pickDir = el("input", { type: "file", id: `${prefix}-dir`, class: "visually-hidden", multiple: true, webkitdirectory: true });
    pick.addEventListener("change", () => { this.add([...pick.files]); pick.value = ""; });
    pickDir.addEventListener("change", () => { this.add([...pickDir.files]); pickDir.value = ""; });
    this.hint = el("p", { class: "muted small" });
    this.drop = el("div", { class: "dropzone", id: `${prefix}-drop` },
      el("span", { class: "drop-icon" }, svgIcon(ICONS.upload, 22)),
      el("p", {}, el("strong", {}, "Drop resumes or a folder here")),
      this.hint,
      el("div", { class: "drop-actions" },
        el("label", { class: "btn secondary sm", for: `${prefix}-files` }, svgIcon(ICONS.file, 14), "Choose files"),
        el("label", { class: "btn secondary sm", for: `${prefix}-dir` }, svgIcon(ICONS.folder, 14), "Choose folder")),
      pick, pickDir);
    ["dragenter", "dragover"].forEach((ev) => this.drop.addEventListener(ev, (e) => { e.preventDefault(); this.drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => this.drop.addEventListener(ev, (e) => {
      e.preventDefault();
      if (ev === "drop" || !this.drop.contains(e.relatedTarget)) this.drop.classList.remove("over");
    }));
    this.drop.addEventListener("drop", async (e) => this.add(await filesFromDrop(e.dataTransfer)));
    this.summary = el("p", { class: "muted small", id: `${prefix}-file-summary` });
    this.list = el("ul", { class: "file-list", id: `${prefix}-file-list`, "aria-label": "Resumes to upload" });
    this.clearButton = el("button", { type: "button", class: "btn ghost sm", hidden: true, onclick: () => this.clear() }, "Clear all");
    this.render();
  }

  setLimits(limits) {
    this.limits = { ...this.limits, ...limits };
    this.render();
  }

  get queued() { return this.files.filter((f) => f.status === "ready"); }
  get bytes() { return this.files.filter((f) => f.status !== "error").reduce((a, f) => a + f.file.size, 0); }

  clear() {
    this.files = [];
    this.render();
  }

  add(list) {
    const { maxFiles, maxBytes, maxFileBytes } = this.limits;
    let skipped = 0, over = 0;
    for (const f of list) {
      const name = f.name.toLowerCase();
      if (!ACCEPT.some((ext) => name.endsWith(ext)) || name.startsWith(".")) { skipped++; continue; }
      if (this.files.some((x) => x.file.name === f.name && x.file.size === f.size)) continue;
      const tooBig = f.size > maxFileBytes;
      const usable = this.files.filter((x) => x.status !== "error");
      if (!tooBig && (usable.length >= maxFiles || this.bytes + f.size > maxBytes)) { over++; continue; }
      this.files.push({ file: f, status: tooBig ? "error" : "ready", note: tooBig ? `larger than ${mb(maxFileBytes)}` : "" });
    }
    if (skipped) toast(`${plural(skipped, "file")} skipped: only PDF and .txt resumes are read.`, { kind: "warn" });
    if (over) toast(`${plural(over, "file")} left out: one round takes up to ${maxFiles} files and ${mb(maxBytes)}. Add the rest in another round from the batch page.`, { kind: "warn", timeout: 12000 });
    this.render();
  }

  render() {
    const { maxFiles, maxBytes, maxFileBytes } = this.limits;
    this.hint.textContent = `PDF or .txt · up to ${maxFiles} files and ${mb(maxBytes)} per round · ${mb(maxFileBytes)} per file`;
    this.list.replaceChildren(...this.files.map((f, i) => el("li", { class: `file ${f.status}` },
      svgIcon(ICONS.file, 15),
      el("span", { class: "file-name" }, f.file.name),
      el("span", { class: "muted small mono" }, size(f.file.size)),
      el("span", { class: "file-state small" }, f.status === "uploading" ? el("span", { class: "spinner" }) : f.status === "done" ? "Uploaded" : f.status === "error" ? f.note : ""),
      f.status === "ready" || f.status === "error"
        ? el("button", { type: "button", class: "icon-btn sm", "aria-label": `Remove ${f.file.name}`, onclick: () => { this.files.splice(i, 1); this.render(); } }, svgIcon(ICONS.x, 13))
        : el("span"))));
    const ok = this.files.filter((f) => f.status !== "error").length;
    this.summary.textContent = this.files.length
      ? `${plural(ok, "resume")} · ${size(this.bytes)} of ${mb(maxBytes)}${this.files.length > ok ? ` · ${this.files.length - ok} with problems` : ""}`
      : "No resumes added yet.";
    this.clearButton.hidden = !this.files.length;
    this.onChange(this);
  }

  /** Upload every queued file to a batch, three at a time. Returns the number uploaded. */
  async upload(batchId, progress = () => {}) {
    const ready = this.queued;
    let done = 0;
    const queue = [...ready];
    const worker = async () => {
      while (queue.length) {
        const f = queue.shift();
        f.status = "uploading";
        this.render();
        const fd = new FormData();
        fd.append("file", f.file, f.file.name);
        for (let attempt = 0; ; attempt++) {
          try {
            await api(`/api/batches/${batchId}/resumes`, { method: "POST", body: fd });
            f.status = "done";
            break;
          } catch (err) {
            if (err.status === 429 && attempt < 5) { await new Promise((r) => setTimeout(r, (err.retryAfter || 5) * 1000)); continue; }
            f.status = "error";
            f.note = err.message.replace(`${f.file.name}: `, "");
            break;
          }
        }
        done++;
        progress(done, ready.length);
        this.render();
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    return ready.filter((f) => f.status === "done").length;
  }
}
