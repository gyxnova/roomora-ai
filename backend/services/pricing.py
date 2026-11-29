"""Pricing service for Roomora AI.

PRICING_MODE=mock (default):
    Returns catalog estimates with price_source="mock" and zero cost_usd.
    No network, no key needed.

PRICING_MODE=telegraph (Phase 2):
    price_item(item_id, live=True) buys a live price through Telegraph
    (services/telegraph_client.py), saves a receipt, and returns it.
    If the purchase fails for any reason, the catalog estimate is returned
    with price_source="estimate_fallback" and a fallback_reason. An estimate
    is NEVER labelled as a live price.
    price_item(item_id) with live=False (the default) never spends money.

Shape of every returned price dict (section 7 rule 6):
    {
        "id":           str,
        "name":         str,
        "price_inr":    int,
        "price_source": "mock" | "telegraph_live" | "estimate_fallback",
        "receipt_id":   int | None,
        "cost_usd":     float,
        "cached":       bool,
        # telegraph mode only:
        "fallback_reason": str,                    (estimate_fallback)
        "store": str | None, "search_term": str,   (telegraph_live)
    }

Note on what "live" means: catalog names such as "Luna 3-Seater Sofa" are
invented, so we ask Telegraph for the price of the ITEM TYPE using the
catalog's optional "search_term" (for example "3-seater fabric sofa"), and
fall back to the name when there is no search_term. A live price is a market
reference for that type of item, not the price of one exact product.
"""
from config import PRICING_MODE
from data.catalog import find_item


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


def _estimate_dict(item: dict, reason: str, receipt_id=None, cost_usd=None) -> dict:
    """Catalog estimate that is honestly labelled as a fallback."""
    return {
        "id":              item["id"],
        "name":            item["name"],
        "price_inr":       item["price_inr"],
        "price_source":    "estimate_fallback",
        "receipt_id":      receipt_id,
        "cost_usd":        float(cost_usd or 0.0),
        "cached":          False,
        "fallback_reason": reason,
    }


def price_item(item_id: str, live: bool = False) -> dict | None:
    """Return enriched pricing for one catalog item, or None if not found.

    Mock mode      - catalog estimate labelled "mock".
    Telegraph mode - live=False: estimate, no spend.
                     live=True : one Telegraph purchase (or a 24 h cache hit).
    """
    item = find_item(item_id)
    if not item:
        return None

    if PRICING_MODE != "telegraph":
        return _mock_dict(item)

    if not live:
        return _estimate_dict(item, "not priced live (live lookups are limited per design)")

    # Imported here so mock mode works even without this file present.
    from services import telegraph_client

    query = item.get("search_term") or item["name"]
    result = telegraph_client.get_live_price(query)
    if result["ok"]:
        return {
            "id":           item["id"],
            "name":         item["name"],
            "price_inr":    int(round(result["price_inr"])),
            "price_source": "telegraph_live",
            "receipt_id":   result["receipt_id"],
            "cost_usd":     float(result["cost_usd"] or 0.0),
            "cached":       bool(result["cached"]),
            "store":        result.get("store"),
            "search_term":  query,
        }
    return _estimate_dict(item, result["fallback_reason"],
                          result.get("receipt_id"), result.get("cost_usd"))


def price_items(item_ids: list[str]) -> list[dict]:
    """Return enriched pricing for a list of item ids (skips missing ones)."""
    return [p for pid in item_ids if (p := price_item(pid)) is not None]
