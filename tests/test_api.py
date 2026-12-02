import pytest
from fastapi.testclient import TestClient

from hirelens import app as app_module
from hirelens.limits import RateLimiter
from hirelens.pdfgen import render_pdf
from hirelens.samples import JD_ML, RESUME_STRONG


@pytest.fixture(scope="module")
def client():
    with TestClient(app_module.app) as c:
        yield c


def test_health_and_samples(client):
    h = client.get("/api/health").json()
    assert h["mode"] == "demo" and h["providers"] == ["mock"]
    ids = [s["id"] for s in client.get("/api/samples").json()]
    assert ids == ["strong", "weak", "injected"]
    pdf = client.get("/api/samples/injected/resume.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_index_has_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "HireLens" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_analyze_text_and_pdf_upload(client):
    r = client.post("/api/analyze", data={"job_text": JD_ML, "resume_text": RESUME_STRONG})
    assert r.status_code == 200, r.text
    assert r.json()["score"]["band"] == "strong"
    files = {"resume_file": ("cv.pdf", render_pdf(RESUME_STRONG), "application/pdf")}
    r = client.post("/api/analyze", data={"job_text": JD_ML}, files=files)
    assert r.status_code == 200 and r.json()["score"]["overall"] > 60


def test_sample_endpoint_flags_injection(client):
    r = client.post("/api/analyze/sample/injected").json()
    assert r["security"]["verdict"] == "injection"


def test_input_validation(client):
    assert client.post("/api/analyze", data={"job_text": JD_ML}).status_code == 422
    assert client.post("/api/analyze", data={"job_text": "short", "resume_text": RESUME_STRONG}).status_code == 422
    big = {"resume_file": ("cv.pdf", b"%PDF-" + b"0" * 2_100_000, "application/pdf")}
    assert client.post("/api/analyze", data={"job_text": JD_ML}, files=big).status_code == 413
    exe = {"resume_file": ("cv.exe", b"MZ" + b"0" * 100, "application/octet-stream")}
    assert client.post("/api/analyze", data={"job_text": JD_ML}, files=exe).status_code == 415


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(app_module, "limiter", RateLimiter(per_minute=2, per_day=100))
    headers = {"x-forwarded-for": "203.0.113.9"}
    codes = [client.post("/api/analyze/sample/weak", headers=headers).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert client.post("/api/analyze/sample/weak", headers={"x-forwarded-for": "203.0.113.10"}).status_code == 200
