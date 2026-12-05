// Shared helpers. Everything that puts text on the page goes through textContent:
// resume text and file names are untrusted.

export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

const SVG_NS = "http://www.w3.org/2000/svg";
export function svgIcon(paths, size = 16, cls) {
  const svg = document.createElementNS(SVG_NS, "svg");
  for (const [k, v] of Object.entries({ width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "1.9", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
  if (cls) svg.setAttribute("class", cls);
  for (const d of [].concat(paths)) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    svg.append(p);
  }
  return svg;
}
export function svg(tag, attrs, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
  node.append(...children);
  return node;
}

export const ICONS = {
  copy: ["M9 9h10v12H9z", "M5 15V3h10"],
  check: "M5 12.5l4.5 4.5L19 7.5",
  link: ["M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1 1", "M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1-1"],
  download: ["M12 4v11", "M7 10.5l5 5 5-5", "M5 20h14"],
  print: ["M7 9V3h10v6", "M7 17H4V10h16v7h-3", "M7 14h10v7H7z"],
  upload: ["M12 16V4", "M7 8.5l5-5 5 5", "M5 20h14"],
  folder: "M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2.5h8.5A1.5 1.5 0 0 1 21 9v9.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z",
  file: ["M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z", "M14 3v5h5"],
  x: ["M6 6l12 12", "M18 6L6 18"],
  trash: ["M4 7h16", "M9 7V4h6v3", "M6 7l1 13h10l1-13"],
  arrowRight: ["M5 12h14", "M13 6l6 6-6 6"],
  arrowLeft: ["M19 12H5", "M11 6l-6 6 6 6"],
  shield: "M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z",
  alert: ["M12 3l9 16H3L12 3z", "M12 10v4", "M12 16.5v.5"],
  key: ["M14.5 9.5a4 4 0 1 1-1.2-2.8", "M13.5 10.5L21 18v3h-3v-2h-2v-2h-2l-1.6-1.6"],
  github: "M9 19c-4.3 1.4-4.3-2.5-6-3m12 5v-3.5c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6a4.6 4.6 0 0 0-1.3-3.2 4.2 4.2 0 0 0-.1-3.2s-1.1-.3-3.5 1.3a12.3 12.3 0 0 0-6.2 0C6.5 2.8 5.4 3.1 5.4 3.1a4.2 4.2 0 0 0-.1 3.2A4.6 4.6 0 0 0 4 9.5c0 4.6 2.7 5.7 5.5 6-.6.6-.6 1.2-.5 2V21",
  globe: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M3.6 9h16.8", "M3.6 15h16.8", "M12 3a14 14 0 0 1 0 18", "M12 3a14 14 0 0 0 0 18"],
  linkedin: ["M4 9h3v11H4z", "M5.5 4.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3z", "M10 9h3v1.6c.5-1 1.7-1.8 3.2-1.8 2.6 0 3.8 1.6 3.8 4.4V20h-3v-6.2c0-1.4-.5-2.2-1.7-2.2s-2.3.9-2.3 2.4V20h-3z"],
  play: "M7 5l12 7-12 7z",
  sparkle: ["M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"],
  clock: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7v5l3 2"],
  eyeOff: ["M3 3l18 18", "M10.6 6.1A9.8 9.8 0 0 1 12 6c5 0 9 6 9 6a17 17 0 0 1-2.6 3.1", "M6.3 7.8C4.2 9.4 3 12 3 12s4 6 9 6c1.4 0 2.7-.4 3.8-1"],
  search: ["M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z", "M20 20l-4-4"],
};

export const $ = (id) => document.getElementById(id);
export const pct = (x) => Math.round(x * 100);
export const fmtMs = (ms) => (ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : Math.round(ms) + " ms");
export const fmtUsd = (x) => (x == null ? "n/a" : x === 0 ? "$0" : x < 0.0001 ? "<$0.0001" : "$" + x.toFixed(4));
export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
export const plural = (n, one, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;

export function fmtDuration(s) {
  if (s == null) return "";
  if (s < 60) return "under a minute";
  const m = Math.round(s / 60);
  if (m < 60) return `about ${m} min`;
  const h = Math.floor(m / 60), r = m % 60;
  return `about ${h} h${r ? ` ${r} min` : ""}`;
}
export function fmtWhen(epochS) {
  return new Date(epochS * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
export function relTime(epochS) {
  const diff = epochS * 1000 - Date.now();
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  const abs = Math.abs(diff);
  if (abs < 3600e3) return rtf.format(Math.round(diff / 60e3), "minute");
  if (abs < 86400e3) return rtf.format(Math.round(diff / 3600e3), "hour");
  return rtf.format(Math.round(diff / 86400e3), "day");
}

// ---------- storage (each access can throw when site data is blocked) ----------
export const store = {
  get(key, fallback = null) {
    try { const v = localStorage.getItem(key); return v == null ? fallback : JSON.parse(v); } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* not persisted */ }
  },
  remove(key) {
    try { localStorage.removeItem(key); } catch { /* ignore */ }
  },
};

// A random id for this browser, sent with batch and analysis requests so the public usage numbers
// can count distinct (anonymous) users. The server only keeps a salted hash of it.
export function clientId() {
  let id = store.get("hirelens-client");
  if (!id) {
    id = crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now();
    store.set("hirelens-client", id);
  }
  return id;
}

export async function api(path, { method = "GET", json, body, headers = {}, signal } = {}) {
  const opts = { method, headers: { "X-Client-Id": clientId(), ...headers }, signal };
  // The site owner can switch off counting for their own devices (on /admin): their batches and
  // checks then stay out of the public usage numbers.
  if (store.get("hirelens-no-track")) opts.headers["X-No-Count"] = "1";
  if (json !== undefined) {
    opts.body = JSON.stringify(json);
    opts.headers["Content-Type"] = "application/json";
  } else if (body !== undefined) opts.body = body;
  const res = await fetch(path, opts);
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || (typeof data.detail === "string" ? data.detail : null) || `Request failed (${res.status})`);
    err.status = res.status;
    err.retryAfter = Number(res.headers.get("Retry-After")) || null;
    throw err;
  }
  return data;
}

// ---------- announcements and toasts ----------
export function announce(text) {
  if (typeof document.ariaNotify === "function") document.ariaNotify(text);
  else {
    const box = $("announce");
    box.textContent = "";
    requestAnimationFrame(() => (box.textContent = text));
  }
}

// Toasts: popover="manual" so they stay until closed; the same messages also appear inline
// where the action happened, so nothing is only in a toast.
export function toast(text, { kind = "info", timeout = 6000 } = {}) {
  const box = $("toasts");
  const close = el("button", { type: "button", class: "icon-btn sm", "aria-label": "Dismiss notification" }, svgIcon(ICONS.x, 14));
  const t = el("div", { class: `toast ${kind}`, popover: "manual" }, el("p", {}, text), close);
  box.append(t);
  if (typeof t.showPopover === "function") t.showPopover();
  else t.classList.add("shown");
  announce(text);
  let timer;
  const remove = () => {
    clearTimeout(timer);
    if (t.contains(document.activeElement)) {
      const next = [...box.children].find((x) => x !== t);
      (next?.querySelector("button") || document.body).focus?.();
    }
    try { t.hidePopover?.(); } catch { /* already hidden */ }
    t.remove();
  };
  close.addEventListener("click", remove);
  const arm = () => { timer = setTimeout(() => (t.contains(document.activeElement) ? arm() : remove()), timeout); };
  if (timeout) arm();
  return remove;
}

// ---------- copy to clipboard ----------
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { return false; }
}

export function downloadFile(name, content, type) {
  const blob = content instanceof Blob ? content : new Blob([content], { type });
  const a = el("a", { href: URL.createObjectURL(blob), download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export const hasInvokers = "commandForElement" in HTMLButtonElement.prototype;
