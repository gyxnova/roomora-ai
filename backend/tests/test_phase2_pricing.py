"""Phase 2 integration tests: pricing.py + designer.py with Telegraph purchases.
Put in: backend/tests/test_phase2_pricing.py (replaces the older version).
No real network and no real money: telegraph_client purchases are replaced by fakes."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from data.catalog import items_for_style  # noqa: E402
from services import designer, pricing, telegraph_client  # noqa: E402

BUDGET = 150_000
STYLE = "modern"


def fake_fx(rate=90.0, ok=True, calls=None):
    def _fx(*a, **k):
        if calls is not None:
            calls.append("fx")
        if ok:
            return {"ok": True, "value": rate, "rate": rate, "receipt_id": 7,
                    "receipt_hash": "0xabc", "intent": "CURRENCY_EXCHANGE_CONVERT",
                    "cost_usd": 0.01, "cached": False, "answer": "x", "fallback_reason": None}
        return {"ok": False, "value": None, "rate": None, "receipt_id": 7,
                "receipt_hash": None, "intent": None, "cost_usd": 0.0, "cached": False,
                "answer": "", "fallback_reason": "Telegraph status 'partial': no live data"}
    return _fx


def fake_temp(temp=30.0, ok=True, calls=None):
    def _t(city, *a, **k):
        if calls is not None:
            calls.append(city)
        if ok:
            return {"ok": True, "value": temp, "receipt_id": 8, "receipt_hash": "0xdef",
                    "intent": "WEATHER_CHECK_TEMPERATURE", "cost_usd": 0.01, "cached": False,
                    "answer": "x", "fallback_reason": None}
        return {"ok": False, "value": None, "receipt_id": 8, "receipt_hash": None,
                "intent": None, "cost_usd": 0.0, "cached": False, "answer": "",
                "fallback_reason": "network error: ReadTimeout"}
    return _t


@pytest.fixture
def telegraph_mode(monkeypatch):
    monkeypatch.setattr(pricing, "PRICING_MODE", "telegraph")


def first_item():
    return items_for_style(STYLE)[0]


def test_mock_mode_never_calls_telegraph(monkeypatch):
    monkeypatch.setattr(pricing, "PRICING_MODE", "mock")

    def boom(*a, **k):
        raise AssertionError("Telegraph must not be called in mock mode")
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", boom)
    monkeypatch.setattr(telegraph_client, "get_temperature_c", boom)
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    assert plan["items"] and all(p["price_source"] == "mock" for p in plan["items"])
    assert "telegraph" not in plan


def test_live_rate_reprices_item_and_is_labelled_estimate(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", fake_fx(rate=90.0))
    item = first_item()
    r = pricing.price_item(item["id"], live=True)
    expected_usd = item["price_inr"] / pricing.CATALOG_REFERENCE_USD_INR
    assert r["price_source"] == "estimate_live_fx"          # never "telegraph_live"
    assert r["price_inr"] == int(round(expected_usd * 90.0))
    assert isinstance(r["price_inr"], int)
    assert r["receipt_id"] == 7 and r["fx_rate"] == 90.0 and r["fx_receipt_hash"] == "0xabc"


def test_explicit_usd_price_is_used(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", fake_fx(rate=100.0))
    item = dict(first_item(), usd_price=500)
    monkeypatch.setattr(pricing, "find_item", lambda _id: item)
    assert pricing.price_item(item["id"], live=True)["price_inr"] == 50_000


def test_failed_rate_is_labelled_fallback(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", fake_fx(ok=False))
    item = first_item()
    r = pricing.price_item(item["id"], live=True)
    assert r["price_source"] == "estimate_fallback"
    assert r["price_inr"] == item["price_inr"]
    assert "no live data" in r["fallback_reason"]


def test_default_is_free_in_telegraph_mode(telegraph_mode, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("live=False must not spend money")
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", boom)
    r = pricing.price_item(first_item()["id"])
    assert r["price_source"] == "estimate_fallback" and r["cost_usd"] == 0.0


def test_missing_item_returns_none(telegraph_mode):
    assert pricing.price_item("no-such-item", live=True) is None


def test_designer_buys_one_rate_and_one_temperature_per_design(telegraph_mode, monkeypatch):
    fx_calls, temp_calls = [], []
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", fake_fx(90.0, calls=fx_calls))
    monkeypatch.setattr(telegraph_client, "get_temperature_c", fake_temp(30.0, calls=temp_calls))
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    assert len(fx_calls) == 1 and len(temp_calls) == 1          # not one per item
    assert plan["items"] and all(p["price_source"] == "estimate_live_fx" for p in plan["items"])
    assert plan["within_budget"] is True
    assert plan["total_inr"] == sum(p["price_inr"] for p in plan["items"])
    tg = plan["telegraph"]
    assert tg["fx_ok"] and tg["fx_rate"] == 90.0 and tg["fx_receipt_hash"] == "0xabc"
    assert tg["climate"]["ok"] and tg["climate"]["temp_c"] == 30.0
    assert "Live retail shelf prices are not available" in plan["notes"]   # honest wording
    assert "breathable" in plan["notes"]                                    # hot-climate tip


def test_rate_failure_keeps_the_mock_plan(telegraph_mode, monkeypatch):
    monkeypatch.setattr(pricing, "PRICING_MODE", "mock")
    baseline = designer.build_design_plan(BUDGET, STYLE, "x")["total_inr"]
    monkeypatch.setattr(pricing, "PRICING_MODE", "telegraph")
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", fake_fx(ok=False))
    monkeypatch.setattr(telegraph_client, "get_temperature_c", fake_temp(ok=False))
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    assert plan["total_inr"] == baseline and plan["within_budget"] is True
    assert all(p["price_source"] == "estimate_fallback" for p in plan["items"])
    assert plan["telegraph"]["fx_ok"] is False
    assert "unavailable" in plan["notes"]
    assert plan["telegraph"]["climate"]["ok"] is False and "breathable" not in plan["notes"]


def test_high_rate_is_trimmed_to_budget(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", fake_fx(rate=300.0))
    monkeypatch.setattr(telegraph_client, "get_temperature_c", fake_temp(ok=False))
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    assert plan["within_budget"] is True and plan["total_inr"] <= BUDGET
    assert plan["total_inr"] == sum(p["price_inr"] for p in plan["items"])
    assert "Removed" in plan["notes"]


def test_cool_weather_gives_warm_tip(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_usd_inr_rate", fake_fx(90.0))
    monkeypatch.setattr(telegraph_client, "get_temperature_c", fake_temp(12.0))
    assert "wool" in designer.build_design_plan(BUDGET, STYLE, "x")["notes"]
