# Roomora AI

**Upload a room photo, set a budget in INR and pick a style. Roomora returns a budget-aware furniture plan, and it makes real autonomous purchases on Telegraph (Sepolia testnet) to price that plan.**

Built for the Telegraph Protocol Season II hackathon, Apps & Agents track, Mission 15 (Consumer Automation). I am a hackathon participant, and the prize pool is the motivation.

> **Honesty box.** What is real and what is not:
> - **Real:** the app autonomously buys a live USD→INR exchange rate and a live city temperature from Telegraph miners, with miner receipts (see [docs/TELEGRAPH_EVIDENCE.md](docs/TELEGRAPH_EVIDENCE.md)). The furniture plan is re-priced with that live rate.
> - **Not real:** furniture prices are catalog **estimates** (a USD reference price per item). We tried `LIVE_SHELF_PRICE_GENERAL` and the miners returned no data, even for Telegraph's own doc example, so we do not claim live shelf prices. Every price carries a label saying where it came from.
> - **Mock by default:** room-photo analysis is a mock (`VISION_MODE=mock`), and the redesigned-room image panel shows the original photo in mock mode (`IMAGE_MODE=mock`). Real image models on OpenRouter are paid, and real vision is not built yet.

## What it does

1. You upload a room photo, enter a budget (₹5,000 to ₹50,00,000) and pick one of five styles (minimalist, modern, japanese, scandinavian, luxury).
2. The designer picks catalog items for that style that fit the budget.
3. In telegraph mode, Roomora **buys one live USD→INR rate** from Telegraph and re-prices every item with it. If the new total is over budget, the cheapest items are dropped until it fits.
4. It also **buys the current temperature** for your city and adds a climate-aware fabric tip.
5. Every purchase is saved as a receipt (status, cost, intent, miner receipt hash) and shown in the Receipts table.

## Price labels

| Label in the UI | Meaning |
|---|---|
| `MOCK` | Placeholder catalog value (mock mode, no key needed) |
| `EST · LIVE FX RATE` | Catalog estimate re-priced at the live USD/INR rate bought through Telegraph |
| `ESTIMATE` | Catalog estimate because the live purchase failed (the reason is in the tooltip) |
| `LIVE` | Reserved for a real live shelf price. Not used today, because miners did not return any |

## Architecture

```mermaid
flowchart LR
    U[Browser: React + Vite] -->|photo, budget, style| API[FastAPI backend]
    API --> V[vision service<br/>mock]
    API --> D[designer service]
    D --> C[(catalog)]
    D --> P[pricing service]
    P -->|buy rate| TC[telegraph_client]
    D -->|buy temperature| TC
    TC -->|POST /agent/chat, escrow-funded key| TG[Telegraph / Anjoman<br/>Sepolia testnet miners]
    TC --> R[(receipts SQLite)]
    API --> DB[(designs SQLite)]
    API -->|/api/receipts| U
    API -->|/api/image| IG[imagegen<br/>mock or OpenRouter]
```

### Data flow of one design (telegraph mode)

1. `POST /api/design` validates the photo (jpg, png or webp, under 8 MB), budget and style.
2. The designer greedily picks items within the budget using catalog estimates.
3. `pricing.get_fx()` asks `telegraph_client.get_usd_inr_rate()`. That function checks the 24-hour cache and the session spend cap, then sends one paid question to Telegraph.
4. A purchase counts as genuine only if Telegraph answers `complete` **and** the answer names a miner source with a `receiptHash`. Anything else is a labelled fallback.
5. Items are re-priced at that rate. A temperature purchase (3-hour cache) adds the fabric tip.
6. The plan, the prices and the receipt ids are returned and stored.

## Failure handling (tested)

- No key, a timeout, a 504, a `partial` or `failed` job, an answer without a receipt hash, an unreadable answer, or a reached spend cap all return a **labelled fallback**. The estimate is never presented as a live price, and the design still completes.
- Every attempt, successful or not, is saved as a receipt row. The API key is never stored or logged.
- A session spend cap (default $0.50) and per-purchase caching keep the testnet balance safe.

## Run it (Windows PowerShell)

Mock mode needs no keys:

```powershell
cd backend
py -m pip install -r requirements.txt
py -m uvicorn main:app --reload
```
In a second terminal:
```powershell
cd frontend
npm install
npm run dev
```
Open http://localhost:5173.

Real Telegraph purchases (testnet), in the backend terminal before starting the server:

```powershell
$env:PRICING_MODE = "telegraph"
$env:TELEGRAPH_API_KEY = "your key"
$env:ROOMORA_CITY = "Mumbai"          # optional
py scripts\telegraph_smoke_test.py    # makes the two real purchases once (about 2 cents)
py -m uvicorn main:app --reload
```

Optional real room images (needs paid OpenRouter credits):

```powershell
$env:IMAGE_MODE = "openrouter"
$env:OPENROUTER_API_KEY = "your key"
$env:IMAGE_MODEL = "google/gemini-2.5-flash-image"
```

Tests (no network, no keys, no money):

```powershell
cd backend
py -m pytest
```

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `PRICING_MODE` | `mock` | `mock` or `telegraph` |
| `VISION_MODE` | `mock` | Only `mock` is implemented |
| `IMAGE_MODE` | `mock` | `mock` or `openrouter` |
| `TELEGRAPH_API_KEY` | none | Escrow-funded key for the testnet |
| `TELEGRAPH_SESSION_CAP_USD` | `0.50` | Total spend allowed across receipts |
| `TELEGRAPH_TIMEOUT_S` | `120` | Wait for a purchase |
| `ROOMORA_CITY` | `Mumbai` | City for the temperature purchase |
| `IMAGE_DAILY_CAP` | `20` | Real image generations per day |

## Project layout

```
backend/   FastAPI app, services (designer, pricing, telegraph_client, vision, imagegen), tests, scripts
frontend/  React + Vite UI: upload form, furniture plan, redesigned-room panel, receipts table
docs/      Telegraph evidence, demo script, commercial summary
```

## Known limitations

- Furniture prices are estimates, not live shelf prices (see the honesty box).
- The room analysis is a mock, so the plan does not depend on what is actually in your photo yet.
- The redesigned-room image is a placeholder unless you provide a paid image model. Any generated image is an "AI-generated concept, not an exact render".
- Testnet only. No real money moves.

## Roadmap

Real photo analysis with a vision model, chat edits ("make it cheaper", "remove the rug"), and live shelf prices once Telegraph retail miners return data.
