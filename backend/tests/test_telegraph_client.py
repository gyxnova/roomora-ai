"""Tests for services/telegraph_client.py. Put in: backend/tests/test_telegraph_client.py
No real network calls and no real money: the HTTP functions are replaced by fakes."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services import telegraph_client as tc  # noqa: E402

FAKE_KEY = "anjoman_test_key_123"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAPH_API_KEY", FAKE_KEY)
    monkeypatch.setenv("TELEGRAPH_DB_PATH", str(tmp_path / "receipts.db"))
    monkeypatch.setenv("TELEGRAPH_MAX_SPEND_USD_PER_CALL", "0.05")
    monkeypatch.setenv("TELEGRAPH_SESSION_CAP_USD", "0.50")
    return tmp_path


def make_post(status=200, body=None, calls=None, raises=None):
    def _post(url, headers, payload, timeout):
        if calls is not None:
            calls.append((url, headers, payload))
        if raises:
            raise raises
        return status, body
    return _post


GOOD = {"status": "completed", "answer": "price_inr=4,999; store=IKEA India",
        "costUsd": 0.003, "sources": []}


def test_success_saves_receipt_and_sends_cap(env):
    calls = []
    r = tc.get_live_price("IKEA KALLAX shelf unit", post=make_post(200, GOOD, calls))
    assert r["ok"] and r["price_source"] == "telegraph_live"
    assert r["price_inr"] == 4999.0 and r["store"] == "IKEA India"
    assert r["cost_usd"] == 0.003 and r["receipt_id"] == 1 and r["cached"] is False
    url, headers, payload = calls[0]
    assert url.endswith("/agent/chat")
    assert payload["maxSpendUsd"] == 0.05 and payload["stream"] is False
    assert headers["Authorization"] == f"Bearer {FAKE_KEY}"
    # the key must never be written to the receipts database
    db_bytes = (env / "receipts.db").read_bytes()
    assert FAKE_KEY.encode() not in db_bytes


def test_failed_status_falls_back_and_is_recorded():
    body = {"status": "failed", "answer": "wallet provisioning issue", "costUsd": None}
    r = tc.get_live_price("sofa", post=make_post(200, body))
    assert not r["ok"] and r["price_source"] == "estimate_fallback"
    assert "wallet provisioning" in r["fallback_reason"]
    rows = tc.list_receipts()
    assert len(rows) == 1 and rows[0]["status"] == "failed"


def test_unparsable_answer_falls_back():
    body = {"status": "completed", "answer": "I could not find a price.", "costUsd": 0.002}
    r = tc.get_live_price("sofa", post=make_post(200, body))
    assert not r["ok"] and "believable price" in r["fallback_reason"]


def test_implausible_price_is_rejected():
    body = {"status": "completed", "answer": "price_inr=3; store=X", "costUsd": 0.002}
    assert not tc.get_live_price("sofa", post=make_post(200, body))["ok"]


def test_rupee_sign_backup_parser():
    body = {"status": "completed", "answer": "It costs \u20b912,500 at Urban Ladder.", "costUsd": 0.002}
    r = tc.get_live_price("sofa", post=make_post(200, body))
    assert r["ok"] and r["price_inr"] == 12500.0


def test_spend_cap_blocks_the_call(monkeypatch):
    monkeypatch.setenv("TELEGRAPH_SESSION_CAP_USD", "0.04")  # below one call's max
    calls = []
    r = tc.get_live_price("sofa", post=make_post(200, GOOD, calls))
    assert not r["ok"] and "cap" in r["fallback_reason"]
    assert calls == []  # no request was sent, so no money spent


def test_cache_hit_does_not_pay_twice():
    calls = []
    first = tc.get_live_price("Sofa", post=make_post(200, GOOD, calls))
    second = tc.get_live_price("sofa", post=make_post(200, GOOD, calls))
    assert first["ok"] and second["ok"] and second["cached"] is True
    assert second["receipt_id"] == first["receipt_id"]
    assert len(calls) == 1


def test_missing_key_falls_back_without_calling(monkeypatch):
    monkeypatch.setenv("TELEGRAPH_API_KEY", "")
    calls = []
    r = tc.get_live_price("sofa", post=make_post(200, GOOD, calls))
    assert not r["ok"] and "not set" in r["fallback_reason"] and calls == []


def test_network_error_falls_back_and_is_recorded():
    r = tc.get_live_price("sofa", post=make_post(raises=TimeoutError("slow")))
    assert not r["ok"] and "TimeoutError" in r["fallback_reason"]
    assert tc.list_receipts()[0]["status"] == "network_error"


def test_job_polling_for_202():
    polls = iter([(200, {"status": "running"}),
                  (200, {"status": "completed", "answer": "price_inr=12000; store=X",
                         "costUsd": 0.01})])

    def fake_get(url, headers, timeout):
        return next(polls)

    r = tc.get_live_price("sofa", post=make_post(202, {"jobId": "abc"}),
                          get=fake_get, sleep=lambda s: None)
    assert r["ok"] and r["price_inr"] == 12000.0
    assert tc.list_receipts()[0]["job_id"] == "abc"


def test_list_receipts_newest_first():
    tc.get_live_price("a", post=make_post(200, GOOD))
    tc.get_live_price("b", post=make_post(200, GOOD))
    ids = [row["id"] for row in tc.list_receipts()]
    assert ids == sorted(ids, reverse=True) and len(ids) == 2
