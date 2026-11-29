"""Designer service for Roomora AI.

Turns a room photo + budget + style into a design plan.

Vision is still mock until Phase 3. Pricing follows PRICING_MODE:
  mock      - every price is a labelled catalog estimate.
  telegraph - the plan is first fitted to the budget with catalog estimates,
              then the (at most MAX_LIVE_ITEMS) most expensive chosen items are
              priced live through Telegraph. If live prices push the total over
              the budget, the cheapest non-live items are dropped until it fits.

Plan response shape (section 9):
    {
        "style":             str,
        "analysis":          str,
        "items":             list[PricedItem],   # each has section-7 fields
        "total_inr":         int,
        "budget_inr":        int,
        "within_budget":     bool,
        "alternatives_used": bool,
        "notes":             str,
    }

PricedItem (section 7):
    id, name, price_inr, price_source, receipt_id, cost_usd, cached
"""
from datetime import datetime, timezone

from data.catalog import items_for_style
from services import pricing

# Live lookups cost money and take time, so cap them per design.
MAX_LIVE_ITEMS = 3


def analyze_photo(photo_filename: str, style: str) -> str:
    """Mock vision analysis of an uploaded room photo.

    Returns a short plain-English summary of what the 'model' saw.
    Phase 3 replaces this with a real OpenRouter call.
    """
    return (
        f"Mock analysis of '{photo_filename}': a {style}-style room with "
        "neutral walls, medium natural light, and space for a refresh. "
        "No real vision model is used in Phase 1."
    )


def _apply_live_prices(chosen: list, budget_inr: int):
    """Swap live Telegraph prices into the plan, then re-fit it to the budget.

    Returns (items, total_inr, notes).
    """
    notes = []
    # The most expensive items matter most for the budget, so price those live.
    by_price = sorted(range(len(chosen)), key=lambda i: chosen[i]["price_inr"], reverse=True)
    for i in by_price[:MAX_LIVE_ITEMS]:
        live = pricing.price_item(chosen[i]["id"], live=True)
        if live is not None:
            chosen[i] = live

    total = sum(p["price_inr"] for p in chosen)
    while total > budget_inr and chosen:
        # Drop the cheapest item that is not a live price; keep live evidence if possible.
        candidates = [i for i, p in enumerate(chosen)
                      if p.get("price_source") != "telegraph_live"] or list(range(len(chosen)))
        drop = min(candidates, key=lambda i: chosen[i]["price_inr"])
        removed = chosen.pop(drop)
        notes.append(f"Removed {removed['name']} to stay within budget after live prices.")
        total = sum(p["price_inr"] for p in chosen)
    return chosen, total, notes


def build_design_plan(budget_inr: int, style: str, analysis_summary: str) -> dict:
    """Build a design plan: pick catalog items matching the style within budget.

    Items are priced via pricing.price_item so each carries the full section-7
    metadata (price_source, receipt_id, cost_usd, cached).

    The returned dict follows the section-9 shape.
    """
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

    # Phase 2: buy live prices for the most expensive items, then re-fit the budget.
    live_notes = []
    telegraph_mode = pricing.PRICING_MODE == "telegraph"
    if telegraph_mode and chosen:
        chosen, total, live_notes = _apply_live_prices(chosen, budget_inr)

    within_budget = total <= budget_inr

    if telegraph_mode:
        live_count = sum(1 for p in chosen if p.get("price_source") == "telegraph_live")
        notes_parts = [
            f"{live_count} of {len(chosen)} prices were bought live through Telegraph "
            "(Sepolia testnet) for the item type; the rest are catalog estimates."
        ]
    else:
        notes_parts = ["Mock plan — prices are placeholder catalog values (Phase 1)."]
    if alternatives_used:
        notes_parts.append(
            f"No items found for style '{style}'; showing alternatives from the full catalog."
        )
    notes_parts.extend(live_notes)

    return {
        "style":             style,
        "analysis":          analysis_summary,
        "items":             chosen,
        "total_inr":         total,
        "budget_inr":        budget_inr,
        "within_budget":     within_budget,
        "alternatives_used": alternatives_used,
        "notes":             " ".join(notes_parts),
    }


def price_items(item_ids: list[str]) -> list[dict]:
    """Return enriched pricing for a list of item ids (delegates to pricing service)."""
    return pricing.price_items(item_ids)


def run_design(photo_filename: str, budget_inr: int, style: str) -> dict:
    """Run the full design pipeline end to end.

    Returns a dict with analysis, plan (section 9), and prices (section 7).
    """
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
