"""Telegraph client - buys LIVE retail prices through Telegraph (Phase 2).

Put this file in:  backend/services/telegraph_client.py

What it does, in plain English:
1. Checks we have not spent too much already (spend cap).
2. Reuses a price we already bought in the last 24 hours (cache).
3. Sends ONE paid request to Telegraph asking for the item's price.
4. Saves every attempt in its own small SQLite file (our hackathon evidence).
5. If anything goes wrong, returns a clearly labelled fallback. It never
   pretends an estimate is a live price.

Settings are read from environment variables at call time, so you can set
them in the terminal (the API key never has to live in a file):
  TELEGRAPH_API_KEY                  (required for live calls)
  TELEGRAPH_MAX_SPEND_USD_PER_CALL   (default 0.05)
  TELEGRAPH_SESSION_CAP_USD          (default 0.50, counts ALL rows in the receipts DB)
  TELEGRAPH_TIMEOUT_S                (default 60)
  TELEGRAPH_DB_PATH                  (default backend/data/telegraph_receipts.db)
"""
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_URL = "https://backend.telegraphprotocol.com"
# Label used in receipts. Confirm the exact network in your Anjoman dashboard.
NETWORK_LABEL = "sepolia-testnet"
MIN_PLAUSIBLE_INR = 100
MAX_PLAUSIBLE_INR = 5_000_000
CACHE_HOURS = 24
POLL_TRIES = 5
POLL_SLEEP_S = 3
FAILED_STATUSES = {"failed", "error", "cancelled", "canceled"}
RUNNING_STATUSES = {"pending", "running", "queued", "processing", "in_progress"}

# Preferred format: we ask Telegraph to reply "price_inr=<number>; store=<name>".
_PRICE_TAG = re.compile(r"price_inr\s*[=:]\s*(\d[\d,]*(?:\.\d+)?)", re.I)
# Backup: any amount written with a rupee sign, Rs or INR.
_PRICE_RUPEE = re.compile(r"(?:\u20b9|Rs\.?|INR)\s*(\d[\d,]*(?:\.\d+)?)", re.I)
_STORE = re.compile(r"store\s*[=:]\s*([^;\n]+)", re.I)

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS telegraph_receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    item_name TEXT NOT NULL,
    message TEXT,
    http_status INTEGER,
    status TEXT,
    cost_usd REAL,
    job_id TEXT,
    price_inr REAL,
    store TEXT,
    answer TEXT,
    raw_json TEXT,
    network TEXT
)
"""


def _settings():
    default_db = Path(__file__).resolve().parent.parent / "data" / "telegraph_receipts.db"
    return {
        "api_key": os.getenv("TELEGRAPH_API_KEY", "").strip(),
        "max_per_call": float(os.getenv("TELEGRAPH_MAX_SPEND_USD_PER_CALL", "0.05")),
        "session_cap": float(os.getenv("TELEGRAPH_SESSION_CAP_USD", "0.50")),
        "timeout": float(os.getenv("TELEGRAPH_TIMEOUT_S", "60")),
        "db_path": os.getenv("TELEGRAPH_DB_PATH", str(default_db)),
    }


def _connect(db_path):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute(_CREATE_TABLE)
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _save(conn, **f):
    """Insert one receipt row and return its id. The API key is never stored."""
    cur = conn.execute(
        """INSERT INTO telegraph_receipts
           (created_at, item_name, message, http_status, status, cost_usd, job_id,
            price_inr, store, answer, raw_json, network)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            _now(), f.get("item_name"), f.get("message"), f.get("http_status"),
            f.get("status"), f.get("cost_usd"), f.get("job_id"), f.get("price_inr"),
            f.get("store"), f.get("answer"), f.get("raw_json"), NETWORK_LABEL,
        ),
    )
    conn.commit()
    return cur.lastrowid


def session_spend(conn):
    row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM telegraph_receipts").fetchone()
    return float(row["s"])


def _find_cached(conn, item_name):
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=CACHE_HOURS)).isoformat(timespec="seconds")
    return conn.execute(
        """SELECT * FROM telegraph_receipts
           WHERE lower(item_name) = lower(?) AND status = 'success'
             AND price_inr IS NOT NULL AND created_at >= ?
           ORDER BY id DESC LIMIT 1""",
        (item_name, cutoff),
    ).fetchone()


def parse_answer(answer):
    """Return (price_inr, store, method). price is None if nothing believable found."""
    text = answer or ""
    price, method = None, None
    m = _PRICE_TAG.search(text)
    if m:
        price, method = m.group(1), "tag"
    else:
        m = _PRICE_RUPEE.search(text)
        if m:
            price, method = m.group(1), "rupee_sign"
    if price is not None:
        try:
            price = float(price.replace(",", ""))
        except ValueError:
            price = None
    if price is not None and not (MIN_PLAUSIBLE_INR <= price <= MAX_PLAUSIBLE_INR):
        price = None  # e.g. "3" is not a believable shelf price
    s = _STORE.search(text)
    store = s.group(1).strip() if s else None
    return price, store, (method if price is not None else None)


def _safe_body(response):
    try:
        body = response.json()
    except ValueError:
        return {"_raw_text": response.text[:500]}
    return body if isinstance(body, dict) else {"_raw": body}


def _default_post(url, headers, payload, timeout):
    import httpx
    r = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    return r.status_code, _safe_body(r)


def _default_get(url, headers, timeout):
    import httpx
    r = httpx.get(url, headers=headers, timeout=timeout)
    return r.status_code, _safe_body(r)


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _result(ok, price=None, store=None, receipt_id=None, cost=None, cached=False, reason=None):
    return {
        "ok": ok,
        "price_inr": price,
        "store": store,
        "price_source": "telegraph_live" if ok else "estimate_fallback",
        "receipt_id": receipt_id,
        "cost_usd": cost,
        "cached": cached,
        "fallback_reason": reason,
    }


def get_live_price(item_name, post=None, get=None, sleep=time.sleep):
    """Buy a live price for item_name. Never raises; returns a result dict.

    post/get/sleep can be replaced in tests so no real network call is made.
    """
    cfg = _settings()
    post = post or _default_post
    get = get or _default_get
    if not cfg["api_key"]:
        return _result(False, reason="TELEGRAPH_API_KEY is not set")

    conn = _connect(cfg["db_path"])
    try:
        cached = _find_cached(conn, item_name)
        if cached:
            return _result(True, cached["price_inr"], cached["store"], cached["id"],
                           cached["cost_usd"], cached=True)

        spent = session_spend(conn)
        if spent + cfg["max_per_call"] > cfg["session_cap"]:
            rid = _save(conn, item_name=item_name, status="skipped_cap", cost_usd=0.0,
                        answer="Not sent: spend cap reached")
            return _result(False, receipt_id=rid, reason=(
                f"spend cap reached (${spent:.3f} used of ${cfg['session_cap']:.2f})"))

        message = (f"What is the current retail price in INR of {item_name}? "
                   "Reply in one line: price_inr=<number>; store=<name>.")
        headers = {"Authorization": f"Bearer {cfg['api_key']}",
                   "Content-Type": "application/json"}
        payload = {"message": message, "stream": False, "maxSpendUsd": cfg["max_per_call"]}

        try:
            http_status, body = post(f"{BASE_URL}/agent/chat", headers, payload, cfg["timeout"])
        except Exception as exc:  # network down, timeout, DNS, ...
            rid = _save(conn, item_name=item_name, message=message, status="network_error",
                        cost_usd=0.0, answer=f"{type(exc).__name__}")
            return _result(False, receipt_id=rid, reason=f"network error: {type(exc).__name__}")

        job_id = body.get("jobId")
        if http_status == 202 and job_id:
            for _ in range(POLL_TRIES):
                sleep(POLL_SLEEP_S)
                try:
                    _, polled = get(f"{BASE_URL}/agent/jobs/{job_id}", headers, cfg["timeout"])
                except Exception:
                    continue
                body = polled
                if str(polled.get("status", "")).lower() not in RUNNING_STATUSES:
                    break

        status = str(body.get("status", "")).lower()
        answer = body.get("answer") if isinstance(body.get("answer"), str) else ""
        cost = _to_float(body.get("costUsd"))
        raw = json.dumps(body, default=str)[:20000]
        price, store, _method = parse_answer(answer)
        http_ok = 200 <= http_status < 300 or http_status == 202

        if not http_ok or status in FAILED_STATUSES:
            rid = _save(conn, item_name=item_name, message=message, http_status=http_status,
                        status=status or "failed", cost_usd=cost or 0.0, job_id=job_id,
                        answer=answer, raw_json=raw)
            return _result(False, receipt_id=rid, cost=cost, reason=(
                f"Telegraph status '{status or http_status}': {answer[:120]}"))

        if price is None:
            rid = _save(conn, item_name=item_name, message=message, http_status=http_status,
                        status="unparsable", cost_usd=cost or 0.0, job_id=job_id,
                        answer=answer, raw_json=raw)
            return _result(False, receipt_id=rid, cost=cost,
                           reason="could not read a believable price from the answer")

        rid = _save(conn, item_name=item_name, message=message, http_status=http_status,
                    status="success", cost_usd=cost, job_id=job_id, price_inr=price,
                    store=store, answer=answer, raw_json=raw)
        return _result(True, price, store, rid, cost)
    finally:
        conn.close()


def list_receipts(limit=50):
    """Newest first. Used by GET /api/receipts. raw_json is left out to keep it small."""
    cfg = _settings()
    conn = _connect(cfg["db_path"])
    try:
        rows = conn.execute(
            """SELECT id, created_at, item_name, http_status, status, cost_usd, job_id,
                      price_inr, store, answer, network
               FROM telegraph_receipts ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
