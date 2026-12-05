"""Visit counting and the private stats API.

Visits: each page sends a small beacon on load (see static/js/main.js). It's skipped for
bots, automated browsers, Do Not Track / Global Privacy Control, and on devices where the
owner turned counting off. The server keeps per-day totals only; unique visitors are counted
with a salted hash of IP and browser that rotates daily (store.record_visit). No cookies,
nothing stored in the visitor's browser, no third-party scripts.

Stats: GET /api/admin/stats needs `Authorization: Bearer <HIRELENS_ADMIN_TOKEN>`. Without
that variable set, the admin API is off. Wrong tokens are rate-limited per IP.
"""

from __future__ import annotations

import hmac
import html
import logging
import os
import re
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .limits import RateLimiter
from .store import Store

log = logging.getLogger("hirelens.analytics")

# Pages a beacon may report (anything else is ignored, so the table can't be spammed).
TRACKED_PATHS = {"/", "/single", "/how-it-works", "/resume-prompt-injection", "/privacy", "/stats", "/batch", "/404"}
BOT_UA = re.compile(
    r"bot|crawl|spider|slurp|preview|headless|lighthouse|python|curl|wget|httpx|go-http|java/|okhttp|"
    r"facebookexternalhit|embedly|monitor|uptime|pingdom|scan|fetch",
    re.I,
)
# Referrers that are the same network under another host.
SOURCE_ALIASES = {
    "lnkd.in": "linkedin.com", "linkedin.com": "linkedin.com", "t.co": "x.com", "twitter.com": "x.com",
    "news.ycombinator.com": "news.ycombinator.com", "out.reddit.com": "reddit.com", "old.reddit.com": "reddit.com",
    "l.facebook.com": "facebook.com", "lm.facebook.com": "facebook.com", "m.facebook.com": "facebook.com",
    "l.instagram.com": "instagram.com", "com.google.android.gm": "gmail",
}


class Visit(BaseModel):
    path: str = Field(max_length=200)
    referrer: str = Field(default="", max_length=500)
    utm: str = Field(default="", max_length=60)


def admin_token() -> str | None:
    token = os.environ.get("HIRELENS_ADMIN_TOKEN") or ""
    return token if len(token) >= 16 else None


def referrer_source(referrer: str, utm: str, own_hosts: set[str]) -> str | None:
    if utm:
        clean = re.sub(r"[^\w.\- ]", "", utm).strip().lower()[:40]
        if clean:
            return f"utm: {clean}"
    if not referrer:
        return None
    try:
        host = (urlsplit(referrer).hostname or "").lower()
    except ValueError:
        return None
    if not host or host in own_hosts:
        return None
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix) and host.count(".") >= 2:
            host = host[len(prefix) :]
    if host in SOURCE_ALIASES:
        return SOURCE_ALIASES[host]
    if host.startswith("google.") or ".google." in host:
        return "google"
    if host.endswith("bing.com"):
        return "bing"
    if host.endswith("duckduckgo.com"):
        return "duckduckgo"
    if host.endswith(("chatgpt.com", "openai.com")):
        return "chatgpt"
    if host.endswith("perplexity.ai"):
        return "perplexity"
    if host.endswith(("claude.ai", "anthropic.com")):
        return "claude"
    if host.endswith("github.com"):
        return "github.com"
    return host[:80]


# ---------------------------------------------------------------------------------------
# public numbers: badges and an embeddable card for a README or a portfolio site
# ---------------------------------------------------------------------------------------

BADGES = {
    "resumes": ("resumes screened", lambda t: t["resumes"] + t["singles"]),
    "batches": ("batches", lambda t: t["batches"]),
    "users": ("users", lambda t: t["users"]),
    "injections": ("injections caught", lambda t: t["injections"]),
    "visitors": ("visitors", lambda t: t["visitors"]),
    "reviews": ("deep reviews", lambda t: t["reviews"]),
}


def compact(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 10_000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{n:,}"


def _text_width(text: str) -> float:
    """Rough width of 11px Verdana, enough to size a badge."""
    w = 0.0
    for ch in text:
        if ch in "il.,:;|!' ":
            w += 3.6
        elif ch in "fjrt()-":
            w += 4.6
        elif ch in "mwMW":
            w += 10.2
        elif ch.isupper() or ch.isdigit():
            w += 7.2
        else:
            w += 6.6
    return w


def badge_svg(label: str, value: str) -> str:
    lw, vw = round(_text_width(label) + 14), round(_text_width(value) + 14)
    w = lw + vw
    lab, val = html.escape(label), html.escape(value)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" role="img" aria-label="{lab}: {val}">'
        f"<title>{lab}: {val}</title>"
        f'<clipPath id="r"><rect width="{w}" height="20" rx="3"/></clipPath>'
        f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#17160f"/><rect x="{lw}" width="{vw}" height="20" fill="#ffd84a"/></g>'
        f'<g font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11" text-anchor="middle">'
        f'<text x="{lw / 2}" y="14" fill="#fffefa">{lab}</text>'
        f'<text x="{lw + vw / 2}" y="14" fill="#17160f" font-weight="bold">{val}</text></g></svg>'
    )


def embed_card(totals: dict, site: str) -> str:
    since = totals.get("since") or ""
    items = [
        (compact(totals["resumes"] + totals["singles"]), "resumes screened"),
        (compact(totals["batches"]), "batches"),
        (compact(totals["users"]), "people used it"),
        (compact(totals["injections"]), "injections caught"),
    ]
    cells = "".join(f'<div><b>{html.escape(v)}</b><span>{html.escape(k)}</span></div>' for v, k in items)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><meta name="color-scheme" content="light dark"><title>HireLens usage</title>
<style>
@font-face {{ font-family: B; src: url("/static/fonts/bricolage-grotesque-latin-opsz-normal.woff2") format("woff2"); font-weight: 200 800; }}
@font-face {{ font-family: I; src: url("/static/fonts/instrument-sans-latin-wght-normal.woff2") format("woff2"); font-weight: 400 700; }}
:root {{ color-scheme: light dark; --bg: light-dark(#fffefa, #191915); --ink: light-dark(#17160f, #f1efe7); --muted: light-dark(#7a776c, #8f8c81); --line: light-dark(#e2dfd5, #2e2e27); --hl: #ffd84a; }}
* {{ box-sizing: border-box; }} body {{ margin: 0; font: 14px/1.4 I, system-ui, sans-serif; color: var(--ink); background: var(--bg); }}
a {{ color: inherit; text-decoration: none; display: block; padding: 16px 18px; border: 1px solid var(--line); border-radius: 8px; min-height: 100vh; }}
header {{ display: flex; align-items: center; gap: 8px; font: 700 15px B, sans-serif; letter-spacing: -.02em; }}
header small {{ margin-left: auto; font: 500 11px ui-monospace, monospace; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 12px; margin-top: 14px; }}
.grid div {{ display: grid; gap: 2px; }} .grid b {{ font: 700 26px/1 B, sans-serif; letter-spacing: -.04em; }}
.grid span {{ color: var(--muted); font-size: 12px; }}
footer {{ margin-top: 12px; color: var(--muted); font-size: 12px; }} footer u {{ text-decoration-color: var(--hl); text-decoration-thickness: 2px; }}
</style></head><body><a href="{html.escape(site)}/stats" target="_blank" rel="noopener">
<header><svg width="20" height="20" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="6" fill="#17160f"/><rect x="7" y="12.3" width="14" height="4.4" fill="#ffd84a"/><circle cx="14" cy="14.5" r="7" fill="none" stroke="#fffefa" stroke-width="2.4"/><path d="M19.2 19.7l5.4 5.4" stroke="#fffefa" stroke-width="2.7" stroke-linecap="round"/></svg>HireLens<small>live usage</small></header>
<div class="grid">{cells}</div>
<footer>{"Counted since " + html.escape(since) + ". " if since else ""}Anonymous counts · <u>open metrics</u></footer>
</a></body></html>"""


def make_analytics_router(
    store: Store, client_ip: Callable[[Request], str], public_host: Callable[[], str], site_url: Callable[[], str] = lambda: ""
) -> APIRouter:
    r = APIRouter()
    cache: dict = {}

    def cached(key: str, fn: Callable[[], object], ttl: int = 300):  # noqa: ANN202
        hit = cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        value = fn()
        cache[key] = (time.time(), value)
        return value

    @r.get("/api/stats/public")
    async def public_stats(days: int = 30) -> dict:
        """Anonymous daily totals for the public /stats page (no pages, referrers or anything per visitor)."""
        days = 90 if days > 30 else 30

        def build() -> dict:
            data = store.admin_stats(days)
            return {"days": days, "series": data["series"], "totals": data["totals"]}

        try:
            return await run_in_threadpool(cached, f"public:{days}", build)
        except Exception as exc:  # noqa: BLE001
            log.warning("public stats unavailable", exc_info=True)
            raise HTTPException(503, "Usage numbers are unavailable right now.") from exc

    @r.get("/badge/{metric}.svg", include_in_schema=False)
    async def badge(metric: str) -> Response:
        if metric not in BADGES:
            raise HTTPException(404, f"Unknown badge. Try one of: {', '.join(BADGES)}.")
        label, pick = BADGES[metric]
        try:
            totals = await run_in_threadpool(cached, "totals", store.stats)
            value = compact(int(pick(totals)))
        except Exception:  # noqa: BLE001
            value = "n/a"
        return Response(badge_svg(label, value), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=900"})

    @r.get("/embed/stats", include_in_schema=False)
    async def embed() -> HTMLResponse:
        totals = await run_in_threadpool(cached, "totals", store.stats)
        return HTMLResponse(embed_card(totals, site_url()), headers={"Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex"})
    visit_limiter = RateLimiter(120, 5000)
    admin_failures = RateLimiter(5, 30)  # wrong tokens per IP: 5 a minute, 30 a day

    @r.post("/api/visit", status_code=204, include_in_schema=False)
    async def visit(body: Visit, request: Request) -> Response:
        ua = request.headers.get("user-agent", "")
        ip = client_ip(request)
        if body.path in TRACKED_PATHS and ua and not BOT_UA.search(ua) and visit_limiter.check(ip)[0]:
            own = {public_host(), (request.url.hostname or "").lower()}
            source = referrer_source(body.referrer, body.utm, own)
            try:
                await run_in_threadpool(store.record_visit, body.path, source, ip, ua)
            except Exception:  # noqa: BLE001 - counting must never break a page
                log.warning("visit not recorded", exc_info=True)
        return Response(status_code=204)

    @r.get("/api/admin/stats", include_in_schema=False)
    async def admin_stats(request: Request, days: int = 30) -> dict:
        token = admin_token()
        if token is None:
            raise HTTPException(404, "The stats dashboard is off. Set HIRELENS_ADMIN_TOKEN (16+ characters) on the server to turn it on.")
        ip = client_ip(request)
        if wait := admin_failures.blocked(ip):
            raise HTTPException(429, f"Too many wrong tokens. Try again in {wait} seconds.", headers={"Retry-After": str(wait)})
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), token.encode()):
            admin_failures.check(ip)
            raise HTTPException(401, "Wrong token.")
        days = min(max(days, 7), 180)
        return await run_in_threadpool(store.admin_stats, days)

    return r
