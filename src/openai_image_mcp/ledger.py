"""Transactional budget admission, settlement, and owner reconciliation."""

import json
import sqlite3
import os
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from .policy import CLIENTS, Policy, PolicyError, canonical_client, data_dir, usd
from .pricing import CATALOG, Quote

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests(
    request_id TEXT PRIMARY KEY, created TEXT NOT NULL, client TEXT,
    operation TEXT NOT NULL, model TEXT NOT NULL, size TEXT, quality TEXT, n INTEGER,
    price_date TEXT, estimate INTEGER, reserved INTEGER NOT NULL DEFAULT 0, held INTEGER NOT NULL, usage TEXT,
    calculated INTEGER, reconciled INTEGER, status TEXT NOT NULL, error TEXT, provider_id TEXT,
    delivery TEXT, confidence TEXT NOT NULL, key_source TEXT
)
"""


@contextmanager
def connection_slot(root, filename="usage.lock"):
    # Older bundled SQLite builds can race during WAL reset. Serialize short DB
    # connections (including close/checkpoint) across every version of this server.
    with (root / filename).open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield  # closing the file releases the OS lock, including on process termination


@contextmanager
def database(write=False):
    root = data_dir()
    root.mkdir(parents=True, exist_ok=True)
    with connection_slot(root), closing(sqlite3.connect(root / "usage.sqlite3", timeout=15, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise PolicyError("SQLite WAL is required on a local drive.")
        db.execute("PRAGMA synchronous=FULL")
        db.execute(SCHEMA)
        if "key_source" not in {row[1] for row in db.execute("PRAGMA table_info(requests)")}:
            db.execute("ALTER TABLE requests ADD COLUMN key_source TEXT")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()  # closing on error rolls back



def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def totals(db, now, client=None):
    # Outstanding holds are charged to available capacity even across a period boundary.
    row = db.execute("""
        SELECT COALESCE(SUM(held),0) held,
          COALESCE(SUM(CASE WHEN substr(created,1,10)=? THEN COALESCE(reconciled,calculated,0) END),0) day,
          COALESCE(SUM(CASE WHEN substr(created,1,7)=? THEN COALESCE(reconciled,calculated,0) END),0) month,
          COUNT(CASE WHEN substr(created,1,10)=? AND operation IN ('generate','edit') THEN 1 END) calls,
          COUNT(CASE WHEN status='overrun' THEN 1 END) overruns
        FROM requests WHERE ? IS NULL OR client=? OR (?='amazon_quick' AND client='amazon-quick')
    """, (now[:10], now[:7], now[:10], client, client, client)).fetchone()
    return dict(row)


def denial(policy, totals, model, n, quote, reservation):
    if model not in policy.models:
        return "Model is outside the owner allowlist."
    if quote.planning is None:
        return quote.reason
    if quote.total is None and not policy.allow_unpriced_inputs:
        return "Reference input cost is unknown; owner policy blocks this edit."
    if totals["overruns"]:
        return "A prior call exceeded its reservation. Owner reconciliation is required."
    return limit_denial(policy, totals, n, quote.planning, reservation)


def limit_denial(limits, totals, n, planning, reservation):
    if n < 1 or n > limits.max_images:
        return "Image count exceeds the per-call limit."
    if not limits.per_call or planning > limits.per_call:
        return "Per-call USD limit exceeded or disabled."
    if totals["calls"] >= limits.daily_calls:
        return "Daily call limit reached."
    if totals["day"] + totals["held"] + reservation > limits.daily:
        return "Daily USD limit reached."
    if totals["month"] + totals["held"] + reservation > limits.monthly:
        return "Monthly USD limit reached."
    return None


def admit(operation, model, size, quality, n, quote: Quote, client, *, dry_run=False, retry_id=None, key_source=None):
    client = canonical_client(client)
    with database(write=not dry_run) as db:
        policy = Policy.load()
        now = utc_now()
        if retry_id and db.execute("SELECT 1 FROM requests WHERE request_id=?", (retry_id,)).fetchone():
            raise PolicyError(f"Request {retry_id} already exists. Read get_usage before retrying.")
        limits = policy.limits_for(client)
        reservation = limits.per_call
        reason = denial(policy, totals(db, now), model, n, quote, reservation)
        if not reason and policy.client_limits and client not in CLIENTS:
            reason = "Client budgets require a recognized --client launcher label."
        if not reason and client in policy.client_limits:
            local_reason = limit_denial(limits, totals(db, now, client), n, quote.planning, reservation)
            if local_reason:
                reason = f"{client}: {local_reason}"
        if dry_run:
            return {"allowed": reason is None, "budget_reason": reason, "reservation_usd": usd(reservation)}
        if reason:
            raise PolicyError(reason)
        request_id = retry_id or str(uuid.uuid4())
        db.execute("""INSERT INTO requests
            (request_id,created,client,operation,model,size,quality,n,price_date,estimate,reserved,held,key_source,status,confidence)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'pending','unknown')""",
                   (request_id, now, client, operation, model, size, quality, n, CATALOG["verified_on"],
                    quote.total, reservation, reservation, key_source))
        return request_id


def received(request_id, usage, calculated, provider_id):
    with database(True) as db:
        db.execute("""UPDATE requests SET usage=?, calculated=?, provider_id=?, delivery='received',
            status=CASE WHEN ? IS NULL THEN 'review' WHEN ?>held THEN 'overrun' ELSE 'settled' END,
            held=CASE WHEN ? IS NULL THEN held ELSE 0 END,
            confidence=CASE WHEN ? IS NOT NULL THEN 'usage_based' WHEN estimate IS NOT NULL THEN 'estimated' ELSE 'unknown' END
            WHERE request_id=? AND status='pending'""",
                   (json.dumps(usage) if usage is not None else None, calculated, provider_id,
                    calculated, calculated, calculated, calculated, request_id))


def failed(request_id, reason, provider_id, *, rejected):
    """Record the failure and its budget decision in the same transaction."""
    with database(True) as db:
        updated = db.execute("""UPDATE requests SET error=?, provider_id=?, delivery=?,
            status=CASE WHEN ? THEN 'rejected' ELSE status END,
            held=CASE WHEN ? THEN 0 ELSE held END,
            confidence=CASE WHEN ? THEN 'parameter_rejected' ELSE confidence END
            WHERE request_id=? AND status='pending' AND delivery IS NULL""",
            (reason, provider_id, "rejected" if rejected else "unconfirmed",
             rejected, rejected, rejected, request_id))
        if not updated.rowcount:
            raise PolicyError(f"Request {request_id} changed. Check get_usage before retrying.")


def outcome(request_id, *, error=None, delivery=None):
    with database(True) as db:
        db.execute("""UPDATE requests SET error=COALESCE(?,error), delivery=COALESCE(?,delivery)
                      WHERE request_id=?""", (error, delivery, request_id))


_UNRESOLVED = """SELECT request_id, created, client, operation, model, size, quality, n,
    held, reserved, calculated, status, delivery, error, provider_id
    FROM requests WHERE status IN ('pending','review','overrun')"""


def unresolved():
    """List all unresolved rows, including holds older than the usage page."""
    root = data_dir()
    path = root / "usage.sqlite3"
    if not path.is_file():
        return []
    with connection_slot(root), closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(_UNRESOLVED + " ORDER BY created DESC, request_id")]


def can_review(row):
    # A bare pending row could be in flight. A clock-based expiry cannot prove completion.
    return row["status"] in ("review", "overrun") or (
        row["status"] == "pending" and row["delivery"] == "unconfirmed")


def reconcile(request_id, amount, *, expected=None):
    with database(True) as db:
        if expected is not None:
            row = db.execute(_UNRESOLVED + " AND request_id=?", (request_id,)).fetchone()
            if row is None or dict(row) != expected or not can_review(row):
                raise PolicyError("记录仍在处理或已发生变化，请刷新列表后重新核对。")
        updated = db.execute("""UPDATE requests SET reconciled=?, held=0, status='reconciled',
            confidence='owner_verified' WHERE request_id=? AND status IN ('pending','review','overrun')""",
                             (amount, request_id))
        if not updated.rowcount:
            raise PolicyError("No unresolved request with this ID.")


def usage(request_id=None, limit=20):
    if not 1 <= limit <= 100:
        raise PolicyError("limit must be between 1 and 100.")
    with database() as db:
        rows = db.execute("""SELECT * FROM requests WHERE (? IS NULL OR request_id=?)
                             ORDER BY created DESC LIMIT ?""", (request_id, request_id, limit))
        result = []
        for row in rows:
            record = dict(row)
            for key in ("estimate", "reserved", "held", "calculated", "reconciled"):
                record[key + "_usd"] = usd(record.pop(key))
            record["usage"] = json.loads(record["usage"]) if record["usage"] else None
            result.append(record)
        return result


def summary():
    with database() as db:
        rows = db.execute("""SELECT model, status, count(*) calls, sum(held) held,
            sum(calculated) calculated, sum(reconciled) reconciled,
            sum(coalesce(reconciled,calculated)) accounted FROM requests
            GROUP BY model,status ORDER BY model,status""")
        return [{"model": r["model"], "status": r["status"], "calls": r["calls"],
                 **{k + "_usd": usd(r[k]) for k in ("calculated","reconciled","accounted","held")}} for r in rows]


def _budget_view(limits, t):
    return {"per_call_usd": usd(limits.per_call), "daily_usd": usd(limits.daily),
            "monthly_usd": usd(limits.monthly), "daily_calls": limits.daily_calls, "max_images": limits.max_images,
            "held_usd": usd(t["held"]), "daily_used_usd": usd(t["day"]), "monthly_used_usd": usd(t["month"]),
            "daily_available_usd": usd(max(0, limits.daily - t["day"] - t["held"])),
            "monthly_available_usd": usd(max(0, limits.monthly - t["month"] - t["held"])),
            "calls_today": t["calls"], "unresolved_overruns": t["overruns"]}


def budget(client=None):
    with database() as db:
        now = utc_now()
        p = Policy.load()
        shared = _budget_view(p, totals(db, now))
        client = canonical_client(client)
        result = {"as_of_utc": now, **shared, "allowed_models": list(p.models),
                  "allow_unpriced_inputs": p.allow_unpriced_inputs}
        if client in CLIENTS:
            result["client_budget"] = {"client": client, "has_overrides": client in p.client_limits,
                                       **_budget_view(p.limits_for(client), totals(db, now, client))}
        return result


def start_lookup(source, key_source=None):
    request_id = str(uuid.uuid4())
    with database(True) as db:
        db.execute("""INSERT INTO requests(request_id,created,client,key_source,operation,model,held,status,confidence)
                      VALUES(?,?,?,?,'models','catalog',0,'lookup_pending','metadata')""", (request_id, utc_now(), source, key_source))
    return request_id


def end_lookup(request_id, status):
    with database(True) as db:
        db.execute("UPDATE requests SET status=?,error=? WHERE request_id=?",
                   ("lookup_ok" if status < 300 else "lookup_failed",
                    None if status < 300 else f"HTTP {status}", request_id))
