"""Storage for batch screening: Postgres in production (e.g. Neon's free plan), SQLite otherwise.

Plain SQL through SQLAlchemy Core, written so the same statements run on both databases
(INSERT ... ON CONFLICT works on SQLite >= 3.24 and on Postgres). Times are UTC epoch seconds.

What is stored, and for how long:
  * batches and their resumes (the parsed text, not the uploaded file) until the batch expires,
    HIRELENS_RETENTION_DAYS after it was created (7 by default), or until its owner deletes it;
  * anonymous usage counters that outlive the batches: per-day totals, and one row per browser
    holding a salted hash of a random id the browser made up. No names, emails or IP addresses.

Idle behaviour matters on free plans: Neon suspends a database after 5 idle minutes and bills
compute hours while it runs. Nothing here polls the database on a timer; the worker only queries
when there is work, and the health check never touches it.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS batches (
        id TEXT PRIMARY KEY,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        status TEXT NOT NULL,
        title TEXT,
        job_text TEXT NOT NULL,
        job_json TEXT,
        shortlist INTEGER NOT NULL,
        blind INTEGER NOT NULL DEFAULT 0,
        client_hash TEXT,
        note TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS candidates (
        id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        filename TEXT NOT NULL,
        text_hash TEXT NOT NULL,
        doc_json TEXT NOT NULL,
        name TEXT,
        links_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL,
        screen_json TEXT,
        report_json TEXT,
        screen_score INTEGER,
        review_score INTEGER,
        verdict TEXT,
        error TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        not_before BIGINT NOT NULL DEFAULT 0,
        queued_at BIGINT,
        claimed_at BIGINT,
        updated_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS candidates_batch ON candidates (batch_id, seq)",
    "CREATE INDEX IF NOT EXISTS candidates_status ON candidates (status, not_before)",
    """CREATE TABLE IF NOT EXISTS daily_stats (
        day TEXT PRIMARY KEY,
        batches INTEGER NOT NULL DEFAULT 0,
        resumes INTEGER NOT NULL DEFAULT 0,
        reviews INTEGER NOT NULL DEFAULT 0,
        singles INTEGER NOT NULL DEFAULT 0,
        injections INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS clients (
        hash TEXT PRIMARY KEY,
        first_seen BIGINT NOT NULL,
        last_seen BIGINT NOT NULL,
        last_day TEXT NOT NULL,
        active_days INTEGER NOT NULL DEFAULT 1,
        batches INTEGER NOT NULL DEFAULT 0
    )""",
    # Visits. Unique visitors are counted per day from a salted hash of IP and browser, with a
    # random salt that is replaced every day (and the day's hashes deleted), so a visitor can't
    # be followed across days and nothing is stored on their device.
    """CREATE TABLE IF NOT EXISTS traffic_daily (
        day TEXT PRIMARY KEY,
        pageviews INTEGER NOT NULL DEFAULT 0,
        visitors INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS page_daily (
        day TEXT NOT NULL,
        path TEXT NOT NULL,
        views INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, path)
    )""",
    """CREATE TABLE IF NOT EXISTS referrer_daily (
        day TEXT NOT NULL,
        source TEXT NOT NULL,
        visits INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, source)
    )""",
    """CREATE TABLE IF NOT EXISTS visitor_today (
        day TEXT NOT NULL,
        hash TEXT NOT NULL,
        PRIMARY KEY (day, hash)
    )""",
    "CREATE TABLE IF NOT EXISTS daily_salt (day TEXT PRIMARY KEY, salt TEXT NOT NULL)",
]

# Columns added after the first release. ALTER TABLE ... ADD COLUMN has no portable IF NOT EXISTS,
# so each runs on its own and an "already exists" error is ignored.
MIGRATIONS = [
    "ALTER TABLE batches ADD COLUMN upload_bytes BIGINT NOT NULL DEFAULT 0",
    # 0 = the site owner's own batch: left out of the public usage numbers
    "ALTER TABLE batches ADD COLUMN counted INTEGER NOT NULL DEFAULT 1",
]

# Candidate states. Screening is local (no LLM); review is the full pipeline with the LLM.
UPLOADED, SCREEN_QUEUED, SCREENING, SCREENED = "uploaded", "screen_queued", "screening", "screened"
REVIEW_QUEUED, REVIEWING, REVIEWED, FAILED = "review_queued", "reviewing", "reviewed", "failed"
# Batch states
DRAFT, RUNNING, DONE = "draft", "running", "done"

COUNTERS = ("batches", "resumes", "reviews", "singles", "injections")


def now() -> int:
    return int(time.time())


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def new_id(nbytes: int = 16) -> str:
    """URL-safe random id. Batch ids are 128-bit: knowing one is what grants access to a batch."""
    return secrets.token_urlsafe(nbytes)


def _normalise_url(url: str) -> str:
    # Neon and most hosts give postgres:// or postgresql://; SQLAlchemy needs the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


@dataclass
class Row:
    """A tiny attribute view over a result row (keeps call sites readable)."""

    data: dict[str, Any]

    def __getattr__(self, key: str) -> Any:
        try:
            return self.data[key]
        except KeyError as exc:
            raise AttributeError(key) from exc

    def json(self, key: str) -> Any:
        raw = self.data.get(key)
        return json.loads(raw) if raw else None


class Store:
    def __init__(self, url: str, retention_days: int = 7, salt: str = "") -> None:
        self.url = _normalise_url(url)
        self.kind = "postgres" if self.url.startswith("postgresql") else "sqlite"
        self.retention_s = retention_days * 86_400
        self.salt = salt
        kwargs: dict[str, Any] = {"future": True}
        if self.kind == "postgres":
            # Neon suspends idle databases: test connections before use and recycle them often.
            kwargs.update(pool_pre_ping=True, pool_recycle=240, pool_size=3, max_overflow=2)
        else:
            kwargs.update(connect_args={"check_same_thread": False, "timeout": 30})
        self.engine: Engine = create_engine(self.url, **kwargs)
        if self.kind == "sqlite":
            event.listen(self.engine, "connect", _sqlite_pragmas)
        self._init_lock = threading.Lock()
        self._ready = False

    # -- plumbing ---------------------------------------------------------------------------
    def init(self) -> None:
        with self._init_lock:
            if self._ready:
                return
            with self.engine.begin() as c:
                for stmt in SCHEMA:
                    c.execute(text(stmt))
            for stmt in MIGRATIONS:
                try:
                    with self.engine.begin() as c:
                        c.execute(text(stmt))
                except Exception as exc:  # noqa: BLE001
                    if "duplicate" not in str(exc).lower() and "already exists" not in str(exc).lower():
                        raise
            self._ready = True

    def _rows(self, sql: str, **params: Any) -> list[Row]:
        self.init()
        with self.engine.connect() as c:
            return [Row(dict(r._mapping)) for r in c.execute(text(sql), params)]

    def _one(self, sql: str, **params: Any) -> Row | None:
        rows = self._rows(sql, **params)
        return rows[0] if rows else None

    def _exec(self, sql: str, **params: Any) -> int:
        self.init()
        with self.engine.begin() as c:
            return c.execute(text(sql), params).rowcount

    # -- batches ----------------------------------------------------------------------------
    def create_batch(self, job_text: str, shortlist: int, blind: bool, client_hash: str | None, counted: bool = True) -> Row:
        bid, t = new_id(), now()
        self._exec(
            "INSERT INTO batches (id, created_at, updated_at, expires_at, status, job_text, shortlist, blind, client_hash, counted) "
            "VALUES (:id, :t, :t, :exp, :st, :job, :sl, :blind, :ch, :counted)",
            id=bid, t=t, exp=t + self.retention_s, st=DRAFT, job=job_text, sl=shortlist, blind=int(blind), ch=client_hash, counted=int(counted),
        )
        if counted:
            self.bump("batches")
        if client_hash and counted:
            self._exec("UPDATE clients SET batches = batches + 1 WHERE hash = :h", h=client_hash)
        return self.batch(bid)  # type: ignore[return-value]

    def batch(self, bid: str) -> Row | None:
        return self._one("SELECT * FROM batches WHERE id = :id AND expires_at > :t", id=bid, t=now())

    def update_batch(self, bid: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        self._exec(f"UPDATE batches SET {sets} WHERE id = :bid", bid=bid, **fields)  # noqa: S608 - keys are ours

    def delete_batch(self, bid: str) -> None:
        with self.engine.begin() as c:
            c.execute(text("DELETE FROM candidates WHERE batch_id = :id"), {"id": bid})
            c.execute(text("DELETE FROM batches WHERE id = :id"), {"id": bid})

    def purge_expired(self) -> int:
        t = now()
        with self.engine.begin() as c:
            c.execute(text("DELETE FROM candidates WHERE batch_id IN (SELECT id FROM batches WHERE expires_at <= :t)"), {"t": t})
            return c.execute(text("DELETE FROM batches WHERE expires_at <= :t"), {"t": t}).rowcount

    # -- candidates -------------------------------------------------------------------------
    def add_candidate(self, bid: str, filename: str, doc_json: str, text_hash: str, name: str | None, links: list[dict], size: int = 0) -> Row:
        cid, t = new_id(9), now()
        with self.engine.begin() as c:
            c.execute(text("UPDATE batches SET upload_bytes = upload_bytes + :n WHERE id = :b"), {"n": size, "b": bid})
            seq = c.execute(text("SELECT COALESCE(MAX(seq), 0) + 1 FROM candidates WHERE batch_id = :b"), {"b": bid}).scalar_one()
            c.execute(
                text(
                    "INSERT INTO candidates (id, batch_id, seq, filename, text_hash, doc_json, name, links_json, status, updated_at) "
                    "VALUES (:id, :b, :seq, :fn, :h, :doc, :name, :links, :st, :t)"
                ),
                {"id": cid, "b": bid, "seq": seq, "fn": filename, "h": text_hash, "doc": doc_json, "name": name,
                 "links": json.dumps(links), "st": UPLOADED, "t": t},
            )
        return self.candidate(bid, cid)  # type: ignore[return-value]

    def candidate(self, bid: str, cid: str, *, full: bool = False) -> Row | None:
        cols = "*" if full else _LIGHT
        return self._one(f"SELECT {cols} FROM candidates WHERE batch_id = :b AND id = :c", b=bid, c=cid)  # noqa: S608

    def candidates(self, bid: str, *, full: bool = False) -> list[Row]:
        cols = "*" if full else _LIGHT
        return self._rows(f"SELECT {cols} FROM candidates WHERE batch_id = :b ORDER BY seq", b=bid)  # noqa: S608

    def find_duplicate(self, bid: str, text_hash: str) -> Row | None:
        return self._one("SELECT id, filename FROM candidates WHERE batch_id = :b AND text_hash = :h", b=bid, h=text_hash)

    def count(self, bid: str) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM candidates WHERE batch_id = :b", b=bid)
        return int(row.n) if row else 0

    def remove_candidate(self, bid: str, cid: str) -> int:
        return self._exec("DELETE FROM candidates WHERE batch_id = :b AND id = :c AND status = :st", b=bid, c=cid, st=UPLOADED)

    def set_status(self, bid: str, from_status: str, to_status: str) -> int:
        t = now()
        return self._exec(
            "UPDATE candidates SET status = :to, queued_at = :t, not_before = 0, updated_at = :t WHERE batch_id = :b AND status = :fr",
            b=bid, fr=from_status, to=to_status, t=t,
        )

    def queue_review(self, bid: str, cids: list[str]) -> int:
        n, t = 0, now()
        for cid in cids:
            n += self._exec(
                "UPDATE candidates SET status = :to, queued_at = :t, not_before = 0, attempts = 0, error = NULL, updated_at = :t "
                "WHERE batch_id = :b AND id = :c AND status IN (:s1, :s2)",
                b=bid, c=cid, to=REVIEW_QUEUED, t=t, s1=SCREENED, s2=FAILED,
            )
        return n

    def claim(self, cid: str, from_status: str, to_status: str) -> bool:
        """Atomically move one candidate between states; False if someone else got there first."""
        t = now()
        return self._exec(
            "UPDATE candidates SET status = :to, claimed_at = :t, updated_at = :t WHERE id = :c AND status = :fr",
            c=cid, fr=from_status, to=to_status, t=t,
        ) == 1

    def update_candidate(self, cid: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        self._exec(f"UPDATE candidates SET {sets} WHERE id = :cid", cid=cid, **fields)  # noqa: S608 - keys are ours

    def next_work(self, status: str, limit: int = 200) -> list[Row]:
        """Runnable candidates in a state, oldest first, with their batch's id (cheap columns only)."""
        return self._rows(
            "SELECT c.id, c.batch_id, c.queued_at, c.attempts, c.not_before FROM candidates c JOIN batches b ON b.id = c.batch_id "
            "WHERE c.status = :st AND b.expires_at > :t ORDER BY c.queued_at, c.seq LIMIT :lim",
            st=status, t=now(), lim=limit,
        )

    def requeue_stale(self, older_than_s: int = 600) -> int:
        """Put work that was running when the process died back in the queue."""
        cutoff, n = now() - older_than_s, 0
        for running, queued in ((SCREENING, SCREEN_QUEUED), (REVIEWING, REVIEW_QUEUED)):
            n += self._exec(
                "UPDATE candidates SET status = :q WHERE status = :r AND (claimed_at IS NULL OR claimed_at < :cut)", q=queued, r=running, cut=cutoff
            )
        return n

    def pending_counts(self, bid: str) -> dict[str, int]:
        rows = self._rows("SELECT status, COUNT(*) AS n FROM candidates WHERE batch_id = :b GROUP BY status", b=bid)
        return {r.status: int(r.n) for r in rows}

    def queued_reviews_by_batch(self) -> dict[str, int]:
        rows = self._rows(
            "SELECT c.batch_id, COUNT(*) AS n FROM candidates c JOIN batches b ON b.id = c.batch_id "
            "WHERE c.status IN (:q, :r) AND b.expires_at > :t GROUP BY c.batch_id",
            q=REVIEW_QUEUED, r=REVIEWING, t=now(),
        )
        return {r.batch_id: int(r.n) for r in rows}

    # -- anonymous usage stats --------------------------------------------------------------
    def client_hash(self, client_id: str | None) -> str | None:
        if not client_id or not (8 <= len(client_id) <= 64):
            return None
        return hashlib.sha256(f"{self.salt}:{client_id}".encode()).hexdigest()[:32]

    def touch_client(self, h: str | None) -> None:
        if not h:
            return
        t, day = now(), today()
        self._exec(
            "INSERT INTO clients (hash, first_seen, last_seen, last_day, active_days) VALUES (:h, :t, :t, :d, 1) "
            "ON CONFLICT (hash) DO UPDATE SET last_seen = :t, "
            "active_days = clients.active_days + CASE WHEN clients.last_day = :d THEN 0 ELSE 1 END, last_day = :d",
            h=h, t=t, d=day,
        )

    def bump(self, counter: str, n: int = 1) -> None:
        if counter not in COUNTERS or n <= 0:
            return
        self._exec(
            f"INSERT INTO daily_stats (day, {counter}) VALUES (:d, :n) "  # noqa: S608 - counter is whitelisted
            f"ON CONFLICT (day) DO UPDATE SET {counter} = daily_stats.{counter} + :n",
            d=today(), n=n,
        )

    def stats(self) -> dict[str, Any]:
        totals = self._one(
            "SELECT COALESCE(SUM(batches),0) AS batches, COALESCE(SUM(resumes),0) AS resumes, COALESCE(SUM(reviews),0) AS reviews, "
            "COALESCE(SUM(singles),0) AS singles, COALESCE(SUM(injections),0) AS injections, MIN(day) AS since FROM daily_stats"
        )
        users = self._one(
            "SELECT COUNT(*) AS users, COALESCE(SUM(CASE WHEN active_days > 1 THEN 1 ELSE 0 END),0) AS repeat_users, "
            "COALESCE(SUM(CASE WHEN last_seen > :wk THEN 1 ELSE 0 END),0) AS active_week FROM clients",
            wk=now() - 7 * 86_400,
        )
        out = {k: int(getattr(totals, k) or 0) for k in COUNTERS} if totals else dict.fromkeys(COUNTERS, 0)
        out["since"] = totals.since if totals else None
        out["users"] = int(users.users) if users else 0
        out["returning_users"] = int(users.repeat_users) if users else 0
        out["active_this_week"] = int(users.active_week) if users else 0
        traffic = self._one(
            "SELECT COALESCE(SUM(pageviews),0) AS pageviews, COALESCE(SUM(visitors),0) AS visitors, MIN(day) AS since FROM traffic_daily"
        )
        out["pageviews"] = int(traffic.pageviews) if traffic else 0
        out["visitors"] = int(traffic.visitors) if traffic else 0  # unique per day, summed over days
        if traffic and traffic.since and (not out["since"] or traffic.since < out["since"]):
            out["since"] = traffic.since
        return out


    # -- visits -----------------------------------------------------------------------------
    def _salt(self) -> str:
        day = today()
        cached = getattr(self, "_salt_cache", None)
        if cached and cached[0] == day:
            return cached[1]
        with self.engine.begin() as c:
            c.execute(text("DELETE FROM daily_salt WHERE day < :d"), {"d": day})
            c.execute(text("DELETE FROM visitor_today WHERE day < :d"), {"d": day})
            c.execute(text("INSERT INTO daily_salt (day, salt) VALUES (:d, :s) ON CONFLICT (day) DO NOTHING"), {"d": day, "s": secrets.token_hex(16)})
            salt = c.execute(text("SELECT salt FROM daily_salt WHERE day = :d"), {"d": day}).scalar_one()
        self._salt_cache = (day, salt)
        return salt

    def record_visit(self, path: str, source: str | None, ip: str, user_agent: str) -> bool:
        """Count a page view; returns True if it was this visitor's first view today."""
        self.init()
        day = today()
        visitor = hashlib.sha256(f"{self._salt()}|{ip}|{user_agent}".encode()).hexdigest()[:32]
        with self.engine.begin() as c:
            new = c.execute(
                text("INSERT INTO visitor_today (day, hash) VALUES (:d, :h) ON CONFLICT (day, hash) DO NOTHING"), {"d": day, "h": visitor}
            ).rowcount == 1
            c.execute(
                text(
                    "INSERT INTO traffic_daily (day, pageviews, visitors) VALUES (:d, 1, :v) "
                    "ON CONFLICT (day) DO UPDATE SET pageviews = traffic_daily.pageviews + 1, visitors = traffic_daily.visitors + :v"
                ),
                {"d": day, "v": int(new)},
            )
            c.execute(
                text("INSERT INTO page_daily (day, path, views) VALUES (:d, :p, 1) ON CONFLICT (day, path) DO UPDATE SET views = page_daily.views + 1"),
                {"d": day, "p": path},
            )
            if source:
                c.execute(
                    text(
                        "INSERT INTO referrer_daily (day, source, visits) VALUES (:d, :s, 1) "
                        "ON CONFLICT (day, source) DO UPDATE SET visits = referrer_daily.visits + 1"
                    ),
                    {"d": day, "s": source},
                )
        return new

    def admin_stats(self, days: int) -> dict[str, Any]:
        """Daily series for the last 2*days days (so the page can compare with the previous period),
        top pages and referrers for the last `days`, and all-time totals."""
        import datetime as _dt

        end = _dt.datetime.now(_dt.UTC).date()
        span = [end - _dt.timedelta(days=i) for i in range(2 * days - 1, -1, -1)]
        first, recent_from = span[0].isoformat(), span[-days].isoformat()
        rows: dict[str, dict[str, int]] = {d.isoformat(): {} for d in span}
        for r in self._rows("SELECT * FROM daily_stats WHERE day >= :f", f=first):
            if r.day in rows:
                rows[r.day].update({k: int(getattr(r, k) or 0) for k in COUNTERS})
        for r in self._rows("SELECT * FROM traffic_daily WHERE day >= :f", f=first):
            if r.day in rows:
                rows[r.day].update(pageviews=int(r.pageviews), visitors=int(r.visitors))
        start_epoch = int(_dt.datetime.combine(span[0], _dt.time(), tzinfo=_dt.UTC).timestamp())
        for r in self._rows("SELECT first_seen FROM clients WHERE first_seen >= :s", s=start_epoch):
            day = _dt.datetime.fromtimestamp(int(r.first_seen), _dt.UTC).date().isoformat()
            if day in rows:
                rows[day]["new_users"] = rows[day].get("new_users", 0) + 1
        keys = ("visitors", "pageviews", *COUNTERS, "new_users")
        series = [{"day": d, **{k: v.get(k, 0) for k in keys}} for d, v in rows.items()]
        pages = self._rows(
            "SELECT path, SUM(views) AS n FROM page_daily WHERE day >= :f GROUP BY path ORDER BY n DESC LIMIT 12", f=recent_from
        )
        refs = self._rows(
            "SELECT source, SUM(visits) AS n FROM referrer_daily WHERE day >= :f GROUP BY source ORDER BY n DESC LIMIT 12", f=recent_from
        )
        live = self._one(
            "SELECT (SELECT COUNT(*) FROM batches WHERE expires_at > :t) AS batches_stored, "
            "(SELECT COUNT(*) FROM candidates WHERE status IN ('review_queued', 'reviewing')) AS reviews_queued",
            t=now(),
        )
        return {
            "days": days,
            "series": series,
            "pages": [{"path": r.path, "views": int(r.n)} for r in pages],
            "referrers": [{"source": r.source, "visits": int(r.n)} for r in refs],
            "totals": self.stats(),
            "now": {"batches_stored": int(live.batches_stored), "reviews_queued": int(live.reviews_queued)} if live else {},
            "storage": self.kind,
        }

# Everything but the heavy text columns (the parsed resume and the full report).
_LIGHT = (
    "id, batch_id, seq, filename, name, links_json, status, screen_json, screen_score, review_score, verdict, "
    "error, attempts, not_before, queued_at, updated_at"
)


def _sqlite_pragmas(dbapi_conn, _record) -> None:  # noqa: ANN001
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


def store_from_env() -> Store:
    url = os.environ.get("DATABASE_URL") or os.environ.get("HIRELENS_DB_URL") or "sqlite:///hirelens.db"
    try:
        days = int(os.environ.get("HIRELENS_RETENTION_DAYS", "7"))
    except ValueError:
        days = 7
    return Store(url, retention_days=max(1, days), salt=os.environ.get("HIRELENS_STATS_SALT", "hirelens"))
