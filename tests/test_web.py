import json
import re

import pytest
from fastapi.testclient import TestClient

from hirelens import app as app_module
from hirelens import web

PUBLIC = ["/", "/single", "/how-it-works", "/resume-prompt-injection", "/privacy", "/stats"]


@pytest.fixture(scope="module")
def client():
    with TestClient(app_module.app) as c:
        yield c


def jsonld(page_html: str) -> dict:
    m = re.search(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', page_html, re.S)
    assert m, "no JSON-LD"
    return json.loads(m.group(1))


@pytest.mark.parametrize("path", PUBLIC)
def test_public_pages_are_readable_without_javascript(client, path):
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    html = r.text
    site = web.site_url()
    canonical = site + (path if path != "/" else "/")
    assert f'<link rel="canonical" href="{canonical}">' in html
    assert '<meta name="robots" content="index, follow' in html
    assert f'<meta property="og:image" content="{site}/static/og.png">' in html
    assert html.count("<h1") == 1
    assert "{{" not in html  # every placeholder filled
    text = re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style|svg|head)[^>]*>.*?</\1>", "", html))
    assert len(text.split()) > 120, "page should carry real content in the HTML"
    data = jsonld(html)
    assert data["@context"] == "https://schema.org" and data["@graph"]


def test_home_structured_data_matches_visible_faq(client):
    html = client.get("/").text
    graph = jsonld(html)["@graph"]
    types = {item["@type"] for item in graph}
    assert {"WebSite", "WebApplication", "FAQPage"} <= types
    faq = next(i for i in graph if i["@type"] == "FAQPage")
    for q in faq["mainEntity"]:
        assert q["name"].replace("’", "'") in html.replace("&#x27;", "'").replace("’", "'")
    app = next(i for i in graph if i["@type"] == "WebApplication")
    assert app["offers"]["price"] == "0" and app["isAccessibleForFree"] is True


def test_batch_page_is_not_indexed(client):
    r = client.get("/batch")
    assert r.status_code == 200 and r.headers["x-robots-tag"].startswith("noindex")
    assert '<meta name="robots" content="noindex, nofollow">' in r.text
    assert client.get("/api/health").headers["x-robots-tag"] == "noindex"


def test_robots_sitemap_llms(client):
    robots = client.get("/robots.txt").text
    assert "Disallow: /api/" in robots and "Disallow: /batch" in robots
    assert f"Sitemap: {web.site_url()}/sitemap.xml" in robots
    sitemap = client.get("/sitemap.xml")
    assert sitemap.headers["content-type"].startswith("application/xml")
    locs = re.findall(r"<loc>(.*?)</loc>", sitemap.text)
    assert locs == [web.site_url() + (p if p != "/" else "/") for p in PUBLIC]
    llms = client.get("/llms.txt").text
    assert llms.startswith("# HireLens") and "/resume-prompt-injection" in llms


def test_redirects_and_404(client):
    r = client.get("/?sample=injected", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/single?sample=injected"
    assert client.get("/how", follow_redirects=False).headers["location"] == "/how-it-works"
    missing = client.get("/no-such-page")
    assert missing.status_code == 404 and "Page not found" in missing.text and "noindex" in missing.headers["x-robots-tag"]
    api_missing = client.get("/api/nope")
    assert api_missing.status_code == 404 and api_missing.json() == {"error": "Not Found"}


def test_icons_and_preview_image(client):
    for path, kind in [("/favicon.svg", "image/svg+xml"), ("/favicon.ico", "image/png"), ("/static/og.png", "image/png"), ("/site.webmanifest", "application/manifest+json")]:
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind), path


def test_public_url_is_configurable(monkeypatch):
    monkeypatch.setenv("HIRELENS_PUBLIC_URL", "https://hirelens.example.dev/")
    html = web.render(web.BY_PATH["/how-it-works"], web.site_url())
    assert '<link rel="canonical" href="https://hirelens.example.dev/how-it-works">' in html


OLD_HOST = {"host": "hirelens-0pt5.onrender.com"}


def test_old_render_address_redirects_to_the_custom_domain(client, monkeypatch):
    monkeypatch.setenv("HIRELENS_PUBLIC_URL", "https://hirelens.is-a.dev")
    r = client.get("/how-it-works?utm_source=resume", headers=OLD_HOST, follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "https://hirelens.is-a.dev/how-it-works?utm_source=resume"
    assert client.get("/batch", headers=OLD_HOST, follow_redirects=False).headers["location"] == "https://hirelens.is-a.dev/batch"
    # left alone: the API (incl. Render's health check), static files, non-GET requests, the new host itself
    assert client.get("/api/health", headers=OLD_HOST).status_code == 200
    assert client.get("/static/styles.css", headers=OLD_HOST).status_code == 200
    assert client.post("/api/visit", json={"path": "/"}, headers=OLD_HOST).status_code == 204
    assert client.get("/", headers={"host": "hirelens.is-a.dev"}, follow_redirects=False).status_code == 200
    assert client.get("/", follow_redirects=False).status_code == 200  # local / test host


def test_no_redirect_while_render_is_the_public_address(client, monkeypatch):
    monkeypatch.delenv("HIRELENS_PUBLIC_URL", raising=False)  # default: the onrender.com address
    assert client.get("/", headers=OLD_HOST, follow_redirects=False).status_code == 200


def test_public_stats_badges_and_embed(client):
    page = client.get("/stats").text
    assert "Resumes screened" in page and "{{live}}" not in page and "{{site}}" not in page
    data = client.get("/api/stats/public?days=30")
    assert data.status_code == 200 and data.headers["access-control-allow-origin"] == "*"
    body = data.json()
    assert body["days"] == 30 and len(body["series"]) == 60 and "referrers" not in body and "pages" not in body
    badge = client.get("/badge/resumes.svg")
    assert badge.status_code == 200 and badge.headers["content-type"].startswith("image/svg+xml")
    assert "resumes screened" in badge.text and badge.headers["access-control-allow-origin"] == "*"
    assert client.get("/badge/nope.svg").status_code == 404
    card = client.get("/embed/stats")
    assert card.status_code == 200 and "live usage" in card.text and "noindex" in card.headers["x-robots-tag"]
    assert client.get("/api/stats").headers["access-control-allow-origin"] == "*"


def test_scripts_revalidate_and_fonts_cache(client):
    assert client.get("/static/js/main.js").headers["cache-control"] == "no-cache"
    assert client.get("/static/styles.css").headers["cache-control"] == "no-cache"
    assert "immutable" in client.get("/static/fonts/instrument-sans-latin-wght-normal.woff2").headers["cache-control"]
