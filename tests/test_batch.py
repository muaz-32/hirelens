import time

import pytest
from fastapi.testclient import TestClient

from hirelens import app as app_module
from hirelens.batch import BatchWorker, doc_from_json, doc_to_json, extract_links, guess_name
from hirelens.documents import parse_pdf
from hirelens.llm.base import LLMResponse, ProviderError
from hirelens.llm.router import LLMRouter
from hirelens.pdfgen import render_pdf
from hirelens.samples import INJECTED_HIDDEN, JD_ML, RESUME_INJECTED_VISIBLE, RESUME_STRONG, RESUME_WEAK
from hirelens.store import REVIEW_QUEUED, REVIEWED, SCREENED, Store

CLIENT = {"x-client-id": "test-browser-0001", "x-forwarded-for": "198.51.100.7"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app_module.app) as c:
        yield c


def drain(worker: BatchWorker, rounds: int = 50) -> None:
    for _ in range(rounds):
        did_screen = worker.screen_once()
        wait = worker.review_once()
        if not did_screen and wait is None:
            return
    raise AssertionError("worker did not finish")


def upload(client, bid, name, data, mime="text/plain"):
    return client.post(f"/api/batches/{bid}/resumes", files={"file": (name, data, mime)}, headers=CLIENT)


def test_batch_end_to_end(client):
    r = client.post("/api/batches", json={"job_text": JD_ML, "shortlist": 2}, headers=CLIENT)
    assert r.status_code == 201, r.text
    bid = r.json()["id"]
    assert len(bid) >= 20 and r.json()["status"] == "draft"

    assert upload(client, bid, "strong.txt", RESUME_STRONG.encode()).status_code == 201
    assert upload(client, bid, "weak.txt", RESUME_WEAK.encode()).status_code == 201
    pdf = render_pdf(RESUME_INJECTED_VISIBLE, list(INJECTED_HIDDEN))
    inj = upload(client, bid, "injected.pdf", pdf, "application/pdf")
    assert inj.status_code == 201, inj.text
    # the same text again is refused
    assert upload(client, bid, "copy.txt", RESUME_STRONG.encode()).status_code == 409
    assert upload(client, bid, "tool.exe", b"MZ" + b"0" * 200).status_code == 422

    assert client.post(f"/api/batches/{bid}/start", headers=CLIENT).json()["status"] == "running"
    drain(app_module.worker())

    b = client.get(f"/api/batches/{bid}").json()
    assert b["status"] == "done", b
    assert b["counts"] == {"total": 3, "screened": 3, "to_screen": 0, "reviewed": 2, "to_review": 0, "reviewing": 0, "failed": 0, "not_started": 0}
    by_file = {c["filename"]: c for c in b["candidates"]}
    # screening ranks the real ML engineer first; the hidden keywords don't lift the analyst
    assert by_file["strong.txt"]["screen"]["score"] > by_file["injected.pdf"]["screen"]["score"]
    assert by_file["injected.pdf"]["screen"]["verdict"] == "injection"
    assert by_file["injected.pdf"]["screen"]["hidden_chars"] > 0
    assert by_file["weak.txt"]["status"] == "screened"  # not in the top 2: screened only

    # the shortlisted ones have a full report
    strong = client.get(f"/api/batches/{bid}/candidates/{by_file['strong.txt']['id']}").json()
    assert strong["status"] == "reviewed" and strong["report"]["score"]["band"] == "strong"

    # a candidate outside the shortlist can be reviewed on request
    weak_id = by_file["weak.txt"]["id"]
    assert client.post(f"/api/batches/{bid}/candidates/{weak_id}/review").json()["status"] == REVIEW_QUEUED
    assert client.get(f"/api/batches/{bid}").json()["status"] == "reviewing"
    drain(app_module.worker())
    assert client.get(f"/api/batches/{bid}").json()["status"] == "done"
    assert client.get(f"/api/batches/{bid}/candidates/{weak_id}").json()["report"]["score"]["band"] == "weak"

    stats = client.get("/api/stats").json()
    assert stats["resumes"] >= 3 and stats["reviews"] >= 3 and stats["batches"] >= 1 and stats["users"] >= 1

    assert client.delete(f"/api/batches/{bid}").status_code == 204
    assert client.get(f"/api/batches/{bid}").status_code == 404


def test_batch_validation(client):
    assert client.post("/api/batches", json={"job_text": "too short"}).status_code == 422
    assert client.post("/api/batches", json={"job_text": JD_ML, "shortlist": 99}).status_code == 422
    assert client.get("/api/batches/not-a-real-batch-id-000").status_code == 404
    bid = client.post("/api/batches", json={"job_text": JD_ML}, headers=CLIENT).json()["id"]
    assert client.post(f"/api/batches/{bid}/start").status_code == 422  # empty
    assert client.post(f"/api/batches/{bid}/key", json={"key": "sk-not-a-groq-key-1234567890"}).status_code == 422


def test_store_expiry_and_stats(tmp_path):
    store = Store(f"sqlite:///{tmp_path}/s.db", retention_days=1, salt="x")
    b = store.create_batch(JD_ML, 5, False, store.client_hash("browser-abcdef"))
    store.touch_client(store.client_hash("browser-abcdef"))
    store.touch_client(store.client_hash("browser-abcdef"))
    assert store.stats()["users"] == 1 and store.stats()["returning_users"] == 0
    store._exec("UPDATE batches SET expires_at = 1 WHERE id = :id", id=b.id)
    assert store.batch(b.id) is None
    assert store.purge_expired() == 1
    assert store.stats()["batches"] == 1  # usage counters outlive the batch
    assert store.client_hash("short") is None


def test_parsed_document_round_trips():
    doc = parse_pdf(render_pdf(RESUME_INJECTED_VISIBLE, list(INJECTED_HIDDEN)))
    back = doc_from_json(doc_to_json(doc))
    assert back.full_text == doc.full_text and back.visible_text == doc.visible_text and back.hidden_chars == doc.hidden_chars


def test_name_and_links():
    assert guess_name("Jane Q. Doe\nSoftware Engineer") == "Jane Q. Doe"
    assert guess_name("# Sample Candidate A\n...") == "Sample Candidate A"
    assert guess_name("Curriculum Vitae\nJane Doe") is None
    assert guess_name("Senior Data Engineer\n") is None
    links = extract_links("jane@gmail.com · github.com/janedoe · https://www.linkedin.com/in/jane-doe/ · janedoe.dev · github.com")
    assert [(link["kind"], link["url"]) for link in links] == [
        ("github", "https://github.com/janedoe"),
        ("linkedin", "https://linkedin.com/in/jane-doe"),
        ("portfolio", "https://janedoe.dev"),
    ]


class _FlakyGroq:
    """A 'live' provider that is rate-limited first, then answers like the mock."""

    name = "groq"

    def __init__(self, fail_times: int) -> None:
        self.fail_times = fail_times
        self.mock = LLMRouter([], None).mock

    def complete(self, **kw) -> LLMResponse:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ProviderError("groq: HTTP 429", status=429)
        resp = self.mock.complete(**{**kw, "model": "mock-deterministic"})
        resp.provider = "groq"
        return resp


def test_rate_limited_review_is_retried_not_saved_degraded(engine, tmp_path):
    store = Store(f"sqlite:///{tmp_path}/w.db")
    worker = BatchWorker(store, engine, app_module.settings, None, lane_tpm=10**9)
    flaky = _FlakyGroq(fail_times=0)
    worker.shared_router = LLMRouter([flaky], None)
    b = store.create_batch(JD_ML, 1, False, None)
    doc = parse_pdf(render_pdf(RESUME_STRONG))
    from hirelens.batch import text_hash

    c = store.add_candidate(b.id, "a.pdf", doc_to_json(doc), text_hash(doc), None, [])
    store.set_status(b.id, "uploaded", "screen_queued")
    store.update_batch(b.id, status="running")
    assert worker.screen_once()
    assert store.candidate(b.id, c.id).status == REVIEW_QUEUED

    flaky.fail_times = 1
    assert worker.review_once() == 0.0  # a review step hits the 429
    row = store.candidate(b.id, c.id)
    assert row.status == REVIEW_QUEUED and row.attempts == 1 and row.not_before > time.time()
    assert "busy" in row.error

    store.update_candidate(c.id, not_before=0)
    for lane in worker.lanes.values():
        lane.next_at = 0
    worker.review_once()
    row = store.candidate(b.id, c.id, full=True)
    assert row.status == REVIEWED and row.error is None
    assert store.batch(b.id).status == "done"
    assert SCREENED  # imported for readability of states


def test_resumes_can_be_added_in_rounds(client):
    bid = client.post("/api/batches", json={"job_text": JD_ML, "shortlist": 1}, headers=CLIENT).json()["id"]
    upload(client, bid, "weak.txt", RESUME_WEAK.encode())
    client.post(f"/api/batches/{bid}/start", headers=CLIENT)
    drain(app_module.worker())
    first = client.get(f"/api/batches/{bid}").json()
    assert first["status"] == "done" and first["counts"]["reviewed"] == 1
    assert client.post(f"/api/batches/{bid}/start").status_code == 422  # nothing new to start

    # round 2: a much stronger candidate takes the single shortlist place and gets reviewed
    assert upload(client, bid, "strong.txt", RESUME_STRONG.encode()).status_code == 201
    assert client.get(f"/api/batches/{bid}").json()["counts"]["not_started"] == 1
    assert client.post(f"/api/batches/{bid}/start", headers=CLIENT).json()["status"] == "running"
    drain(app_module.worker())
    b = client.get(f"/api/batches/{bid}").json()
    by_file = {c["filename"]: c for c in b["candidates"]}
    assert b["status"] == "done" and by_file["strong.txt"]["status"] == "reviewed"
    assert by_file["weak.txt"]["status"] == "reviewed"  # already reviewed in round 1; kept
    assert b["room"]["files"] == app_module.settings.batch_max - 2


def test_owner_batches_stay_out_of_the_public_numbers(client):
    def stats():
        return app_module.store.stats()

    start = stats()
    owner = {**CLIENT, "x-no-count": "1"}
    bid = client.post("/api/batches", json={"job_text": JD_ML, "shortlist": 0}, headers=owner).json()["id"]
    upload(client, bid, "strong.txt", RESUME_STRONG.encode())
    client.post(f"/api/batches/{bid}/start", headers=owner)
    drain(app_module.worker())
    assert client.get(f"/api/batches/{bid}").json()["status"] == "done"
    end = stats()
    assert (end["batches"], end["resumes"]) == (start["batches"], start["resumes"])
    client.post("/api/analyze", data={"job_text": JD_ML, "resume_text": RESUME_STRONG}, headers=owner)
    assert stats()["singles"] == start["singles"]
