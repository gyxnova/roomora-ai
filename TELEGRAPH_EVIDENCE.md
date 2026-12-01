# Telegraph evidence

All purchases were made on the Telegraph testnet (Sepolia, escrow-funded key). Values below are copied from real output. Nothing here is invented.

## Autonomous purchases made by the Roomora app (`scripts/telegraph_smoke_test.py` and the design flow)

Recorded in `backend/data/telegraph_receipts.db`, visible in the app's Receipts table and `GET /api/receipts`.

| Receipt # | Time (UTC) | Intent | Question | Status | Cost (USD) | Value | Miner receipt hash |
|---|---|---|---|---|---|---|---|
| 3 | 2026-11-29 05:50 | `CURRENCY_EXCHANGE_CONVERT` | How much is 1000 USD in INR right now? | success | 0.01 | 93.00356 INR per USD | `0x2add3c15a8a3e55b9b3665c2c2a980348b7995989c759ee359a5c7385ac8adb9` |
| 4 | 2026-11-29 05:51 | `WEATHER_CHECK_TEMPERATURE` | What is the temperature in Mumbai right now? | success | 0.01 | 31 °C | `0xfa36b6f68c039fec6e87790525d783da475ab6f4e9652f6a62fe509b8a20088c` |
| 9 | 2026-12-01 | `CURRENCY_EXCHANGE_CONVERT` | How much is 1000 USD in INR right now? | success | 0.01 | 92.30723 INR per USD | `0x40996d7ee9834d87f516a6541d6dd5fb0332f276b38ed810274f8a27d9c01044` |

## Direct API purchases (PowerShell, `POST /agent/chat`, status `complete`)

| Job ID | Intent | Cost (USD) | Miner receipt hash |
|---|---|---|---|
| `bcf004ab-6882-433a-a0e0-1459a660524b` | `WEATHER_CHECK_TEMPERATURE` | 0.01 | `0xe6956223d4a515fafc9ff383ac604dc237bb0bfcda665205ceecf93b294b4770` |
| `d519f34e-6cb8-4d05-900a-bca3e0dbc35e` | `CURRENCY_EXCHANGE_CONVERT` | 0.01 | `0x49b765b4b8bafee842f2a0f917de02a6ca84ea2d7e92146a64b9a179ada91d1c` |


## What failed, and what we learned

- `LIVE_SHELF_PRICE_GENERAL` (retail shelf prices): jobs reached miners but returned no data, including Telegraph's own doc example ("What is the current listed price of the Sony WH-1000XM5 at Amazon and Walmart right now?"). We therefore label furniture prices as estimates.
- Early calls hung at `waiting_authorization` and ended in `ReadTimeout` and `504` while no miner answered. Roomora treats these as labelled fallbacks, records them as receipt rows (for example #1 and #2), and never claims a live value.
- Intent phrasing matters: "What is the current USD/INR exchange rate?" was routed to a web-search fallback and cost nothing, while "How much is 1000 USD in INR right now?" routed to `CURRENCY_EXCHANGE_CONVERT` and completed.

## How to reproduce

```powershell
$env:TELEGRAPH_API_KEY = "your key"
cd backend
py scripts\telegraph_smoke_test.py
```
## Screenshots

**Plan re-priced at the live rate (receipt 9):**

## Screenshots

**Plan re-priced at the live rate (receipt 9):**

![Furniture plan with live FX rate badges](docs/screenshots/plan-live-fx.png.png)

**Receipts table in the app:**

![Telegraph receipts table](docs/screenshots/receipts-table.png.png)

**Anjoman dashboard (jobs and balance):**

![Anjoman dashboard](docs/screenshots/anjoman-dashboard.png.png)
