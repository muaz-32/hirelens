import pytest
from fastapi.testclient import TestClient

from hirelens import app as app_module
from hirelens.analytics import referrer_source
from hirelens.store import Store

BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
TOKEN = "test-admin-token-0123456789"


@pytest.fixture(scope="module")
def client():
    with TestClient(app_module.app) as c:
        yield c


def visit(client, path="/", referrer="", ip="192.0.2.10", ua=BROWSER, utm=""):
    return client.post("/api/visit", json={"path": path, "referrer": referrer, "utm": utm}, headers={"user-agent": ua, "x-forwarded-for": ip})


def test_visits_and_admin_stats(client, monkeypatch):
    monkeypatch.setenv("HIRELENS_ADMIN_TOKEN", TOKEN)
    before = client.get("/api/admin/stats?days=7", headers={"authorization": f"Bearer {TOKEN}"}).json()["series"][-1]

    assert visit(client, "/", "https://www.linkedin.com/feed/").status_code == 204
    visit(client, "/how-it-works")  # same visitor, second page
    visit(client, "/", ip="192.0.2.11")  # a second visitor
    visit(client, "/", ua="Googlebot/2.1 (+http://www.google.com/bot.html)")  # bots aren't counted
    visit(client, "/not-a-page")  # unknown paths aren't counted

    stats = client.get("/api/admin/stats?days=7", headers={"authorization": f"Bearer {TOKEN}"}).json()
    today = stats["series"][-1]
    assert len(stats["series"]) == 14  # this period and the previous one, for comparison
    assert today["pageviews"] - before["pageviews"] == 3
    assert today["visitors"] - before["visitors"] == 2
    assert {"source": "linkedin.com", "visits": 1}.items() <= next(r for r in stats["referrers"] if r["source"] == "linkedin.com").items()
    assert any(p["path"] == "/how-it-works" for p in stats["pages"])
    assert "totals" in stats and "now" in stats


def test_admin_api_needs_the_token(client, monkeypatch):
    monkeypatch.delenv("HIRELENS_ADMIN_TOKEN", raising=False)
    assert client.get("/api/admin/stats").status_code == 404  # off without a token configured
    monkeypatch.setenv("HIRELENS_ADMIN_TOKEN", "short")
    assert client.get("/api/admin/stats").status_code == 404  # too short to count as configured
    monkeypatch.setenv("HIRELENS_ADMIN_TOKEN", TOKEN)
    headers = {"x-forwarded-for": "198.51.100.99", "authorization": "Bearer wrong-token-value"}
    codes = [client.get("/api/admin/stats", headers=headers).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]  # wrong tokens are rate-limited
    # the right token from another address still works
    ok = client.get("/api/admin/stats", headers={"x-forwarded-for": "198.51.100.100", "authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200


def test_admin_page_is_private(client):
    r = client.get("/admin")
    assert r.status_code == 200 and "noindex" in r.headers["x-robots-tag"]
    assert "Disallow: /admin" in client.get("/robots.txt").text
    assert "/admin" not in client.get("/sitemap.xml").text


def test_referrer_sources():
    own = {"hirelens.example.dev"}
    assert referrer_source("https://lnkd.in/abc", "", own) == "linkedin.com"
    assert referrer_source("https://www.google.co.uk/", "", own) == "google"
    assert referrer_source("https://chatgpt.com/c/123", "", own) == "chatgpt"
    assert referrer_source("https://hirelens.example.dev/how-it-works", "", own) is None
    assert referrer_source("", "", own) is None
    assert referrer_source("https://x.example.org/", "Resume PDF!", own) == "utm: resume pdf"
    assert referrer_source("https://blog.example.org/post", "", own) == "blog.example.org"


def test_unique_visitors_reset_daily(tmp_path, monkeypatch):
    store = Store(f"sqlite:///{tmp_path}/v.db")
    assert store.record_visit("/", None, "203.0.113.5", BROWSER) is True
    assert store.record_visit("/single", None, "203.0.113.5", BROWSER) is False
    monkeypatch.setattr("hirelens.store.today", lambda: "2099-01-01")  # the next day: a fresh salt
    assert store.record_visit("/", None, "203.0.113.5", BROWSER) is True
    rows = store._rows("SELECT day FROM visitor_today")
    assert {r.day for r in rows} == {"2099-01-01"}  # yesterday's codes are gone
