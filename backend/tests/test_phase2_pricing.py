"""Phase 2 integration tests: pricing.py + designer.py with Telegraph.
Put in: backend/tests/test_phase2_pricing.py
No real network and no real money: telegraph_client.get_live_price is replaced by a fake."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from data.catalog import items_for_style  # noqa: E402
from services import designer, pricing, telegraph_client  # noqa: E402

BUDGET = 150_000
STYLE = "modern"


def make_fake(price=1000.0, ok=True, calls=None):
    state = {"n": 0}

    def _fake(query):
        state["n"] += 1
        if calls is not None:
            calls.append(query)
        if ok:
            return {"ok": True, "price_inr": price, "store": "TestStore",
                    "price_source": "telegraph_live", "receipt_id": state["n"],
                    "cost_usd": 0.004, "cached": False, "fallback_reason": None}
        return {"ok": False, "price_inr": None, "store": None,
                "price_source": "estimate_fallback", "receipt_id": state["n"],
                "cost_usd": 0.0, "cached": False,
                "fallback_reason": "Telegraph status 'failed': wallet provisioning issue"}
    return _fake


@pytest.fixture
def telegraph_mode(monkeypatch):
    monkeypatch.setattr(pricing, "PRICING_MODE", "telegraph")


def first_item_id():
    return items_for_style(STYLE)[0]["id"]


def test_mock_mode_never_calls_telegraph(monkeypatch):
    monkeypatch.setattr(pricing, "PRICING_MODE", "mock")

    def boom(query):
        raise AssertionError("Telegraph must not be called in mock mode")
    monkeypatch.setattr(telegraph_client, "get_live_price", boom)
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    assert plan["items"] and all(p["price_source"] == "mock" for p in plan["items"])


def test_live_item_has_receipt_and_cost(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_live_price", make_fake(price=1234.4))
    r = pricing.price_item(first_item_id(), live=True)
    assert r["price_source"] == "telegraph_live"
    assert r["price_inr"] == 1234 and isinstance(r["price_inr"], int)
    assert r["receipt_id"] == 1 and r["cost_usd"] == 0.004 and r["store"] == "TestStore"


def test_failed_lookup_is_labelled_fallback_not_live(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_live_price", make_fake(ok=False))
    r = pricing.price_item(first_item_id(), live=True)
    assert r["price_source"] == "estimate_fallback"
    assert "wallet provisioning" in r["fallback_reason"]
    assert r["receipt_id"] == 1  # the failed attempt is still a saved receipt


def test_default_is_free_in_telegraph_mode(telegraph_mode, monkeypatch):
    def boom(query):
        raise AssertionError("live=False must not spend money")
    monkeypatch.setattr(telegraph_client, "get_live_price", boom)
    r = pricing.price_item(first_item_id())
    assert r["price_source"] == "estimate_fallback" and r["cost_usd"] == 0.0


def test_missing_item_returns_none(telegraph_mode):
    assert pricing.price_item("no-such-item", live=True) is None


def test_designer_buys_at_most_three_live(telegraph_mode, monkeypatch):
    calls = []
    monkeypatch.setattr(telegraph_client, "get_live_price", make_fake(price=1000.0, calls=calls))
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    live = [p for p in plan["items"] if p["price_source"] == "telegraph_live"]
    assert 1 <= len(calls) <= designer.MAX_LIVE_ITEMS
    assert 1 <= len(live) <= designer.MAX_LIVE_ITEMS
    assert len(plan["items"]) >= len(live)
    assert plan["within_budget"] is True
    assert plan["total_inr"] == sum(p["price_inr"] for p in plan["items"])
    assert "bought live through Telegraph" in plan["notes"]


def test_all_lookups_failing_keeps_the_mock_plan(telegraph_mode, monkeypatch):
    baseline_total = None
    monkeypatch.setattr(pricing, "PRICING_MODE", "mock")
    baseline_total = designer.build_design_plan(BUDGET, STYLE, "x")["total_inr"]
    monkeypatch.setattr(pricing, "PRICING_MODE", "telegraph")
    monkeypatch.setattr(telegraph_client, "get_live_price", make_fake(ok=False))
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    assert plan["total_inr"] == baseline_total
    assert all(p["price_source"] == "estimate_fallback" for p in plan["items"])
    assert plan["within_budget"] is True


def test_expensive_live_prices_are_trimmed_to_budget(telegraph_mode, monkeypatch):
    monkeypatch.setattr(telegraph_client, "get_live_price", make_fake(price=60_000.0))
    plan = designer.build_design_plan(BUDGET, STYLE, "x")
    assert plan["within_budget"] is True
    assert plan["total_inr"] <= BUDGET
    assert plan["total_inr"] == sum(p["price_inr"] for p in plan["items"])
    assert "Removed" in plan["notes"]
