"""Tests for the miner-served purchases in services/telegraph_client.py
(USD->INR rate and temperature). Put in: backend/tests/test_telegraph_intel.py
No real network and no real money: HTTP is replaced by fakes.
The sample answers below are real replies Telegraph returned on 2026-11-29."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services import telegraph_client as tc  # noqa: E402

FAKE_KEY = "anjoman_test_key_123"

FX_OK = {
    "status": "complete", "costUsd": 0.01, "jobId": "d519f34e",
    "answer": "1000 USD is 93,003.56 INR, based on the European Central Bank's daily "
              "reference rate from 2026-11-27. This is a derived reference conversion.",
    "sources": [{"intent": "CURRENCY_EXCHANGE_CONVERT", "kind": "miner",
                 "receiptHash": "0x49b765b4"}],
}
TEMP_OK = {
    "status": "complete", "costUsd": 0.01, "jobId": "bcf004ab",
    "answer": "The current temperature in Mumbai, Maharashtra, India is 30°C. It is cloudy.",
    "sources": [{"intent": "WEATHER_CHECK_TEMPERATURE", "kind": "miner",
                 "receiptHash": "0xe6956223"}],
}
FX_FALLBACK = {   # what the router returned when no miner was used
    "status": "partial", "costUsd": 0,
    "answer": "The current USD/INR exchange rate could not be retrieved. approximately 83.25",
    "sources": [{"intent": "WEB_SEARCH_GENERAL", "kind": "miner", "delivery": "node_fallback"}],
}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAPH_API_KEY", FAKE_KEY)
    monkeypatch.setenv("TELEGRAPH_DB_PATH", str(tmp_path / "receipts.db"))
    monkeypatch.delenv("TELEGRAPH_MAX_SPEND_USD_PER_CALL", raising=False)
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


def test_parsers_read_real_answers():
    assert tc.parse_fx_rate(FX_OK["answer"]) == pytest.approx(93.00356)
    assert tc.parse_temperature_c(TEMP_OK["answer"]) == 30.0
    assert tc.parse_fx_rate("no number here") is None
    assert tc.parse_fx_rate("1000 USD is 5 INR") is None          # implausible rate
    assert tc.parse_temperature_c("It is 400°C") is None      # implausible temperature


def test_fx_purchase_success_saves_receipt_hash(env):
    calls = []
    r = tc.get_usd_inr_rate(post=make_post(200, FX_OK, calls))
    assert r["ok"] and r["rate"] == pytest.approx(93.00356)
    assert r["receipt_hash"] == "0x49b765b4" and r["intent"] == "CURRENCY_EXCHANGE_CONVERT"
    assert r["cost_usd"] == 0.01 and r["cached"] is False and r["receipt_id"] == 1
    url, headers, payload = calls[0]
    assert url.endswith("/agent/chat") and payload["stream"] is False
    assert "maxSpendUsd" not in payload                 # not sent unless the user sets it
    assert payload["message"] == "How much is 1000 USD in INR right now?"
    row = tc.list_receipts()[0]
    assert row["status"] == "success" and row["receipt_hash"] == "0x49b765b4"
    assert FAKE_KEY.encode() not in (env / "receipts.db").read_bytes()


def test_cap_is_sent_only_when_user_sets_it(monkeypatch):
    monkeypatch.setenv("TELEGRAPH_MAX_SPEND_USD_PER_CALL", "0.07")
    calls = []
    tc.get_usd_inr_rate(post=make_post(200, FX_OK, calls))
    assert calls[0][2]["maxSpendUsd"] == 0.07


def test_second_call_uses_cache_and_costs_nothing():
    calls = []
    tc.get_usd_inr_rate(post=make_post(200, FX_OK, calls))
    r = tc.get_usd_inr_rate(post=make_post(200, FX_OK, calls))
    assert len(calls) == 1 and r["ok"] and r["cached"] is True and r["receipt_id"] == 1


def test_temperature_success_and_per_city_cache():
    calls = []
    r = tc.get_temperature_c("Mumbai", post=make_post(200, TEMP_OK, calls))
    assert r["ok"] and r["value"] == 30.0 and r["intent"] == "WEATHER_CHECK_TEMPERATURE"
    assert calls[0][2]["message"] == "What is the temperature in Mumbai right now?"
    tc.get_temperature_c("mumbai", post=make_post(200, TEMP_OK, calls))
    assert len(calls) == 1                               # same city, cached
    tc.get_temperature_c("Delhi", post=make_post(200, TEMP_OK, calls))
    assert len(calls) == 2                               # different city, new purchase


def test_partial_status_is_a_fallback_not_a_live_value():
    r = tc.get_usd_inr_rate(post=make_post(200, FX_FALLBACK))
    assert not r["ok"] and r["value"] is None
    assert "partial" in r["fallback_reason"]
    assert tc.list_receipts()[0]["status"] == "partial"


def test_complete_without_receipt_hash_is_rejected():
    body = dict(FX_OK, sources=[{"intent": "WEB_SEARCH_GENERAL", "delivery": "node_fallback"}])
    r = tc.get_usd_inr_rate(post=make_post(200, body))
    assert not r["ok"] and "receipt" in r["fallback_reason"]
    assert tc.list_receipts()[0]["status"] == "no_miner_receipt"


def test_unparsable_answer_is_a_fallback():
    body = dict(FX_OK, answer="Done, it is expensive.")
    r = tc.get_usd_inr_rate(post=make_post(200, body))
    assert not r["ok"] and "believable" in r["fallback_reason"]


def test_gateway_timeout_error_is_recorded_and_never_raises():
    r = tc.get_usd_inr_rate(post=make_post(raises=TimeoutError("504")))
    assert not r["ok"] and "network error" in r["fallback_reason"]
    assert tc.list_receipts()[0]["status"] == "network_error"


def test_no_key_means_no_call(monkeypatch):
    monkeypatch.setenv("TELEGRAPH_API_KEY", "")
    calls = []
    r = tc.get_usd_inr_rate(post=make_post(200, FX_OK, calls))
    assert not r["ok"] and calls == [] and "not set" in r["fallback_reason"]


def test_session_cap_blocks_spending(monkeypatch):
    monkeypatch.setenv("TELEGRAPH_SESSION_CAP_USD", "0.02")
    calls = []
    r = tc.get_usd_inr_rate(post=make_post(200, FX_OK, calls))
    assert not r["ok"] and calls == [] and "cap" in r["fallback_reason"]


def test_old_receipt_database_is_upgraded(env):
    import sqlite3
    path = env / "receipts.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE telegraph_receipts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "created_at TEXT NOT NULL, item_name TEXT NOT NULL, message TEXT, "
                 "http_status INTEGER, status TEXT, cost_usd REAL, job_id TEXT, "
                 "price_inr REAL, store TEXT, answer TEXT, raw_json TEXT, network TEXT)")
    conn.execute("INSERT INTO telegraph_receipts (created_at,item_name,status,cost_usd) "
                 "VALUES ('2026-11-25T11:53:07+00:00','IKEA KALLAX','network_error',0.0)")
    conn.commit()
    conn.close()
    r = tc.get_usd_inr_rate(post=make_post(200, FX_OK))
    assert r["ok"]
    assert len(tc.list_receipts()) == 2                  # old row kept, new row added
