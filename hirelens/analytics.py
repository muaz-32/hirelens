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
import logging
import os
import re
from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .limits import RateLimiter
from .store import Store

log = logging.getLogger("hirelens.analytics")

# Pages a beacon may report (anything else is ignored, so the table can't be spammed).
TRACKED_PATHS = {"/", "/single", "/how-it-works", "/resume-prompt-injection", "/privacy", "/batch", "/404"}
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


def make_analytics_router(store: Store, client_ip: Callable[[Request], str], public_host: Callable[[], str]) -> APIRouter:
    r = APIRouter(prefix="/api")
    visit_limiter = RateLimiter(120, 5000)
    admin_failures = RateLimiter(5, 30)  # wrong tokens per IP: 5 a minute, 30 a day

    @r.post("/visit", status_code=204, include_in_schema=False)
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

    @r.get("/admin/stats", include_in_schema=False)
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
