"""ONE real Telegraph purchase. Put in: backend/scripts/telegraph_smoke_test.py

Run from the backend folder, in a terminal where you set the key:
    $env:TELEGRAPH_API_KEY = "anjoman_your_real_key"
    py scripts\\telegraph_smoke_test.py
It prints the result and the saved receipt. It never prints the key.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services import telegraph_client as tc  # noqa: E402

ITEM = sys.argv[1] if len(sys.argv) > 1 else "IKEA KALLAX shelf unit"

print(f"Buying a live price for: {ITEM}")
result = tc.get_live_price(ITEM)
for key, value in result.items():
    print(f"  {key}: {value}")

print("\nLatest receipts saved:")
for row in tc.list_receipts(limit=3):
    print(f"  #{row['id']} {row['created_at']} {row['item_name']} "
          f"status={row['status']} cost_usd={row['cost_usd']} "
          f"price_inr={row['price_inr']} job_id={row['job_id']}")

if not result["ok"]:
    print("\nFallback used. Reason above. Nothing here claims a live price.")
