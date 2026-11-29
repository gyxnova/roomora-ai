"""Pricing service for Roomora AI.

PRICING_MODE=mock (default)
    Catalog estimates, price_source="mock", no network, no key needed.

PRICING_MODE=telegraph
    What Telegraph miners could really serve in our live tests (2026-11-29):
      - live USD->INR exchange rate   (CURRENCY_EXCHANGE_CONVERT)  works
      - live temperature for a city   (WEATHER_CHECK_TEMPERATURE)  works
      - live retail shelf prices      (LIVE_SHELF_PRICE_GENERAL)   returned no data
    So furniture prices are catalog ESTIMATES (a USD reference price per item)
    re-priced at the live USD/INR rate bought through Telegraph. They are labelled
    price_source="estimate_live_fx". They are never labelled as live shelf prices.
    If the rate purchase fails, items keep their catalog INR price and are labelled
    price_source="estimate_fallback" with a fallback_reason.

Shape of every returned price dict:
    id, name, price_inr (int), price_source, receipt_id, cost_usd, cached
    plus, for estimate_live_fx: usd_price, fx_rate, fx_receipt_hash
    plus, for estimate_fallback: fallback_reason

cost_usd on an item is 0.0 on purpose: the single rate purchase is shared by all
items, so its cost and receipt are reported once, in plan["telegraph"].
"""
from config import PRICING_MODE
from data.catalog import find_item

# Catalog INR prices were written at roughly this rate. It is used only to derive a
# USD reference price for items that have no explicit "usd_price" field.
CATALOG_REFERENCE_USD_INR = 83.0


def _mock_dict(item: dict) -> dict:
    return {
        "id":           item["id"],
        "name":         item["name"],
        "price_inr":    item["price_inr"],
        "price_source": "mock",
        "receipt_id":   None,   # no Telegraph receipt in mock mode
        "cost_usd":     0.0,
        "cached":       False,
    }


def _estimate_dict(item: dict, reason: str, receipt_id=None) -> dict:
    """Catalog estimate honestly labelled as a fallback."""
    return {
        "id":              item["id"],
        "name":            item["name"],
        "price_inr":       item["price_inr"],
        "price_source":    "estimate_fallback",
        "receipt_id":      receipt_id,
        "cost_usd":        0.0,
        "cached":          False,
        "fallback_reason": reason,
    }


def usd_reference(item: dict) -> float:
    """USD reference price of a catalog item (explicit usd_price, else derived)."""
    explicit = item.get("usd_price")
    if explicit:
        return float(explicit)
    return item["price_inr"] / CATALOG_REFERENCE_USD_INR


def get_fx() -> dict:
    """Buy (or reuse a cached) live USD->INR rate through Telegraph. Never raises."""
    from services import telegraph_client  # lazy: mock mode works without it
    return telegraph_client.get_usd_inr_rate()


def price_item(item_id: str, live: bool = False, fx: dict | None = None) -> dict | None:
    """Return enriched pricing for one catalog item, or None if not found.

    Mock mode      - catalog estimate labelled "mock".
    Telegraph mode - live=False: catalog estimate, no spend.
                     live=True : re-priced at the live USD/INR rate. Pass fx (the
                                 dict from get_fx) to reuse one purchase for many items.
    """
    item = find_item(item_id)
    if not item:
        return None

    if PRICING_MODE != "telegraph":
        return _mock_dict(item)

    if not live:
        return _estimate_dict(item, "not re-priced at the live rate")

    fx = fx if fx is not None else get_fx()
    if not fx.get("ok"):
        return _estimate_dict(item, fx.get("fallback_reason") or "live rate unavailable",
                              fx.get("receipt_id"))

    usd = usd_reference(item)
    rate = float(fx["value"])
    return {
        "id":              item["id"],
        "name":            item["name"],
        "price_inr":       int(round(usd * rate)),
        "price_source":    "estimate_live_fx",
        "receipt_id":      fx.get("receipt_id"),
        "cost_usd":        0.0,
        "cached":          bool(fx.get("cached")),
        "usd_price":       round(usd, 2),
        "fx_rate":         round(rate, 4),
        "fx_receipt_hash": fx.get("receipt_hash"),
    }


def price_items(item_ids: list[str]) -> list[dict]:
    """Return enriched pricing for a list of item ids (skips missing ones)."""
    return [p for pid in item_ids if (p := price_item(pid)) is not None]
