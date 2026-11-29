"""Designer service for Roomora AI.

Turns a room photo + budget + style into a design plan.

Vision is still mock until Phase 3. Pricing follows PRICING_MODE:
  mock      - every price is a labelled catalog estimate.
  telegraph - the plan is first fitted to the budget with catalog estimates, then
              ONE live USD->INR rate is bought through Telegraph and every item is
              re-priced with it (price_source "estimate_live_fx"). If that pushes the
              total over budget, the cheapest items are dropped until it fits.
              ONE live temperature is also bought to add a climate tip.
              Cached for 24 h / 3 h, so most designs buy nothing new.

Plan response shape (section 9):
    {
        "style":             str,
        "analysis":          str,
        "items":             list[PricedItem],
        "total_inr":         int,
        "budget_inr":        int,
        "within_budget":     bool,
        "alternatives_used": bool,
        "notes":             str,
        "telegraph":         dict,   # telegraph mode only: rate + climate receipts
    }
"""
import os
from datetime import datetime, timezone

from data.catalog import items_for_style
from services import pricing

DEFAULT_CITY = "Mumbai"


def analyze_photo(photo_filename: str, style: str) -> str:
    """Mock vision analysis of an uploaded room photo.

    Phase 3 replaces this with a real OpenRouter call.
    """
    return (
        f"Mock analysis of '{photo_filename}': a {style}-style room with "
        "neutral walls, medium natural light, and space for a refresh. "
        "No real vision model is used in Phase 1."
    )


def _climate(city: str):
    """Buy the current temperature and turn it into a short fabric tip."""
    from services import telegraph_client
    r = telegraph_client.get_temperature_c(city)
    if not r["ok"]:
        return {"ok": False, "city": city, "fallback_reason": r["fallback_reason"]}, None
    t = r["value"]
    if t >= 28:
        tip = (f"It is {t:.0f}°C in {city} right now: favour breathable fabrics "
               "such as cotton and linen and light colours, and avoid heavy velvet.")
    elif t <= 18:
        tip = (f"It is {t:.0f}°C in {city} right now: warm textures such as wool "
               "throws and a thick rug will feel good.")
    else:
        tip = f"It is {t:.0f}°C in {city} right now: any fabric works comfortably."
    info = {"ok": True, "city": city, "temp_c": t, "receipt_id": r["receipt_id"],
            "receipt_hash": r["receipt_hash"], "cost_usd": r["cost_usd"],
            "cached": r["cached"], "tip": tip}
    return info, tip


def _apply_live_prices(chosen: list, budget_inr: int):
    """Re-price the plan at the live USD/INR rate, then re-fit it to the budget.

    Returns (items, total_inr, notes, fx_info).
    """
    notes = []
    fx = pricing.get_fx()
    fx_info = {
        "fx_ok":           bool(fx.get("ok")),
        "fx_rate":         fx.get("value"),
        "fx_receipt_id":   fx.get("receipt_id"),
        "fx_receipt_hash": fx.get("receipt_hash"),
        "fx_cost_usd":     fx.get("cost_usd"),
        "fx_cached":       fx.get("cached"),
        "fx_reason":       fx.get("fallback_reason"),
    }
    if fx.get("ok"):
        chosen = [pricing.price_item(p["id"], live=True, fx=fx) or p for p in chosen]
    else:
        notes.append(f"Live USD/INR rate unavailable ({fx.get('fallback_reason')}); "
                     "showing catalog estimates.")

    total = sum(p["price_inr"] for p in chosen)
    while total > budget_inr and chosen:
        drop = min(range(len(chosen)), key=lambda i: chosen[i]["price_inr"])
        removed = chosen.pop(drop)
        notes.append(f"Removed {removed['name']} to stay within budget after live re-pricing.")
        total = sum(p["price_inr"] for p in chosen)
    return chosen, total, notes, fx_info


def build_design_plan(budget_inr: int, style: str, analysis_summary: str) -> dict:
    """Build a design plan: pick catalog items matching the style within budget."""
    candidates = items_for_style(style)
    chosen = []
    total = 0
    alternatives_used = False

    # Greedy pick (using estimates): add items whose price fits the remaining budget.
    for item in candidates:
        priced = pricing.price_item(item["id"])
        if priced is None:
            continue
        if total + priced["price_inr"] <= budget_inr:
            chosen.append(priced)
            total += priced["price_inr"]

    # If nothing matched the style and budget, try the full catalog as fallback.
    if not chosen:
        from data.catalog import CATALOG
        for item in CATALOG:
            priced = pricing.price_item(item["id"])
            if priced is None:
                continue
            if total + priced["price_inr"] <= budget_inr:
                chosen.append(priced)
                total += priced["price_inr"]
                alternatives_used = True

    telegraph_mode = pricing.PRICING_MODE == "telegraph"
    live_notes = []
    telegraph_info = None
    climate_tip = None
    if telegraph_mode and chosen:
        chosen, total, live_notes, fx_info = _apply_live_prices(chosen, budget_inr)
        climate_info, climate_tip = _climate(os.getenv("ROOMORA_CITY", DEFAULT_CITY))
        telegraph_info = {**fx_info, "climate": climate_info, "network": "sepolia-testnet"}

    within_budget = total <= budget_inr

    if telegraph_mode:
        if telegraph_info and telegraph_info["fx_ok"]:
            notes_parts = [
                "Prices are catalog estimates re-priced at the live USD/INR rate bought "
                f"through Telegraph (Sepolia testnet): 1 USD = ₹{telegraph_info['fx_rate']:.2f}. "
                "Live retail shelf prices are not available from Telegraph miners right now."
            ]
        else:
            notes_parts = ["Prices are catalog estimates (live Telegraph rate unavailable)."]
    else:
        notes_parts = ["Mock plan — prices are placeholder catalog values (Phase 1)."]
    if alternatives_used:
        notes_parts.append(
            f"No items found for style '{style}'; showing alternatives from the full catalog."
        )
    notes_parts.extend(live_notes)
    if climate_tip:
        notes_parts.append(climate_tip)

    plan = {
        "style":             style,
        "analysis":          analysis_summary,
        "items":             chosen,
        "total_inr":         total,
        "budget_inr":        budget_inr,
        "within_budget":     within_budget,
        "alternatives_used": alternatives_used,
        "notes":             " ".join(notes_parts),
    }
    if telegraph_info is not None:
        plan["telegraph"] = telegraph_info
    return plan


def price_items(item_ids: list[str]) -> list[dict]:
    """Return enriched pricing for a list of item ids (delegates to pricing service)."""
    return pricing.price_items(item_ids)


def run_design(photo_filename: str, budget_inr: int, style: str) -> dict:
    """Run the full design pipeline end to end."""
    analysis = analyze_photo(photo_filename, style)
    plan = build_design_plan(budget_inr, style, analysis)
    prices = plan["items"]  # already enriched via pricing.price_item

    return {
        "photo_filename":  photo_filename,
        "budget_inr":      budget_inr,
        "style":           style,
        "analysis_summary": analysis,
        "design_plan":     plan,
        "prices":          prices,
        "created_at":      datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
