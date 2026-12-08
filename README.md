# Deligo Seller Assistant

A small FastAPI service that helps sellers list products on Deligo. It writes the title,
description and keywords with Claude, and sets the price with code from real Deligo prices,
so every suggested price can be traced back to the products it came from.

Runs on **port 8006** next to the other Deligo services (recommendation 8000, search 8002,
demand 8004, chatbot 8005). It reads the shared MongoDB and writes only its own
`listing_suggestions` collection.

## Run it

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set SELLER_ASSISTANT_JWT_SECRET, ANTHROPIC_API_KEY, MONGODB_*
python main.py         # http://localhost:8006
```

`SELLER_ASSISTANT_JWT_SECRET` must match the same variable in Deligo's `.env`. Check the
setup with `curl localhost:8006/healthz`. For a token to use with curl:

```bash
python -m seller_assistant.devtoken --role seller --sub <userId> --seller-id <sellerProfileId>
```

Tests: `pip install -r requirements-dev.txt && pytest`.

Docker: `docker build -t deligo-seller-assistant . && docker run --env-file .env -p 8006:8006 deligo-seller-assistant`.
The production stack is in the deligo repo under `deploy/`.

## How a draft is made

1. **Category.** The seller's chosen category wins. Otherwise Claude Haiku picks one id from
   the real category list (a JSON schema enum, so it can't invent one).
2. **Comparables.** Active products in that category and its sub-categories, ranked by word
   overlap with the new product's name and features. Price is what a buyer pays
   (`price × (1 − discount/100)`). Outliers outside 1.5 × IQR are dropped.
3. **Band.** Weighted 25th to 75th percentile of the comparables (closer matches and products
   that sell count more). With fewer than `MIN_COMPARABLES` close matches the whole category
   is used, and with too little data there is no band.
4. **Text.** Claude writes title, description, keywords and a positioning tier (budget,
   value, mid, premium) under a strict JSON schema. It sees the comparables but has no price
   field to fill.
5. **Validation.** Strict Pydantic model, category check, title rules (length, no price, no
   emoji, no shouting), HTML cleaned to `p ul ol li strong em br`, keyword clean-up, banned
   phrases (absolute guarantees, medical and certification claims). Hard failures are retried
   once with the errors; a second failure returns 502.
6. **Claim check.** Claude Haiku lists claims the seller never made (brands, certifications,
   materials, sizes, warranties); those sentences or list items are removed.
7. **Price.** The tier maps to a point in the band (budget p25, value p40, mid median,
   premium p75), is raised to the cost floor (`cost × (1 + MIN_MARGIN_PERCENT/100)`) when
   needed, rounded to a price ending in 9, and checked against category (p1 to p99) and
   global bounds.
8. **Confidence.** 0 to 100 from six parts (comparable count 30, similarity 20, spread 15,
   cost given 15, category certainty 10, content checks 10), with reasons. Low confidence or
   any hard warning sets `status: needs_review`, and `autofillPrice` is true only for high
   confidence.
9. **Record.** The draft is stored in `listing_suggestions` (kept 180 days) for feedback and
   the admin review queue.

## API

All routes except `/health` and `/healthz` need `Authorization: Bearer <token>` from Deligo's
`GET /api/seller-assistant/token` (audience `deligo-seller-assistant`, sellers and admins only).

| Method and path | Who | Purpose |
| --- | --- | --- |
| `POST /v1/listings/draft` | Seller, admin | Listing text plus a checked price |
| `POST /v1/pricing/check` | Seller, admin | Check a price the seller typed (no model call) |
| `POST /v1/listings/{id}/feedback` | Seller who made the draft | Final price and which fields were kept |
| `POST /v1/ask` | Seller, admin | Answer a seller question |
| `GET /v1/admin/suggestions?status=needs_review` | Admin | Review queue (`needs_review`, `ok`, `flagged`, `all`) |
| `GET /health`, `GET /healthz` | Anyone | Liveness, and readiness with checks |

Draft request: `{"name", "categoryId?", "features?", "costPrice?"}`.
Price check request: `{"name", "categoryId", "price", "costPrice?", "excludeProductId?"}`.

Limits: 10 drafts or questions a minute and 200 a day per user; 60 price checks a minute.

## Checking the pricing engine

```bash
python -m scripts.eval_pricing --sample 300
```

Hides each sampled product, prices it from the rest of the catalogue and reports how often the
real price falls inside the p25 to p75 and p10 to p90 bands, and the median error.

## Settings

See `.env.example` and `seller_assistant/config.py`. The main pricing knobs are
`MIN_MARGIN_PERCENT` (10), `MIN_COMPARABLES` (5), `MIN_SIMILARITY` (0.2) and the confidence
thresholds `HIGH_CONFIDENCE` (75) and `MEDIUM_CONFIDENCE` (50).
