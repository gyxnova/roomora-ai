"""TWO real Telegraph purchases (about 2 cents on testnet).
Put in: backend/scripts/telegraph_smoke_test.py   (replaces the old one)

Run from the backend folder:
    $env:TELEGRAPH_API_KEY = "your key"
    py scripts\telegraph_smoke_test.py
    py scripts\telegraph_smoke_test.py Delhi        (optional: another city)
It prints each result and the saved receipts. It never prints the key.
Repeat runs inside the cache window (24 h rate, 3 h temperature) buy nothing new.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services import telegraph_client as tc  # noqa: E402

CITY = sys.argv[1] if len(sys.argv) > 1 else "Mumbai"


def show(title, result):
    print(f"\n== {title}")
    for key in ("ok", "value", "intent", "receipt_hash", "cost_usd", "cached",
                "receipt_id", "fallback_reason"):
        print(f"  {key}: {result.get(key)}")


show("USD -> INR rate", tc.get_usd_inr_rate())
show(f"Temperature in {CITY}", tc.get_temperature_c(CITY))

print("\nLatest receipts saved:")
for row in tc.list_receipts(limit=4):
    print(f"  #{row['id']} {row['created_at']} {row['item_name']} status={row['status']} "
          f"cost_usd={row['cost_usd']} value={row['value']} hash={row['receipt_hash']}")
