"""Offline check of the pricing engine against prices already on Deligo. No model calls.

For a sample of active products, hide the product, run the engine on its name and category,
and compare the band with the price it actually has. Use it to tune MIN_SIMILARITY,
MIN_COMPARABLES and the confidence thresholds.

    python -m scripts.eval_pricing --sample 300
"""
from __future__ import annotations

import argparse
import asyncio
import random
import statistics
from typing import Any

from seller_assistant import db as dbmod
from seller_assistant.catalog import Catalog, rank_by_similarity
from seller_assistant.config import Settings, get_settings
from seller_assistant.pricing import build_basis, recommend


async def evaluate(db: Any, settings: Settings, sample: int = 300, seed: int = 7) -> dict:
    catalog = Catalog(db, settings)
    cursor = db["products"].find({"status": "active", "price": {"$gt": 0}},
                                 {"name": 1, "categoryId": 1})
    targets = [d async for d in cursor]
    random.Random(seed).shuffle(targets)
    targets = targets[:sample]

    rows = []
    for t in targets:
        cat_id = str(t.get("categoryId") or "")
        if not await catalog.category(cat_id):
            continue
        products = await catalog.category_products(cat_id)
        me = next((p for p in products if p.id == str(t["_id"])), None)
        if me is None:
            continue
        others = [p for p in products if p.id != me.id]
        basis = build_basis(rank_by_similarity(me.name, None, others), others, None, settings)
        rec = recommend(basis, "mid", settings)
        actual = me.effective_price
        row = {"basis": basis.kind, "actual": actual}
        if basis.band:
            row["in_band"] = basis.band.low <= actual <= basis.band.high
            row["in_p10_p90"] = basis.band.p10 <= actual <= basis.band.p90
            row["err_median"] = abs(basis.band.median - actual) / actual
        if rec.recommended:
            row["err_recommended"] = abs(rec.recommended - actual) / actual
        rows.append(row)

    def summarise(rs: list[dict]) -> dict:
        banded = [r for r in rs if "in_band" in r]
        out: dict = {"products": len(rs), "with_band": len(banded)}
        if banded:
            out["in_p25_p75_percent"] = round(100 * sum(r["in_band"] for r in banded) / len(banded), 1)
            out["in_p10_p90_percent"] = round(100 * sum(r["in_p10_p90"] for r in banded) / len(banded), 1)
            out["median_error_percent"] = round(100 * statistics.median(r["err_median"] for r in banded), 1)
        recs = [r["err_recommended"] for r in rs if "err_recommended" in r]
        if recs:
            out["recommended_error_percent"] = round(100 * statistics.median(recs), 1)
        return out

    return {"all": summarise(rows),
            **{kind: summarise([r for r in rows if r["basis"] == kind])
               for kind in ("comparables", "category", "none")}}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sample", type=int, default=300)
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args()
    s = get_settings()
    db = dbmod.connect(s.mongodb_uri, s.mongodb_db_name)
    report = asyncio.run(evaluate(db, s, a.sample, a.seed))
    dbmod.close()
    print(f"{'basis':<12} {'products':>8} {'banded':>7} {'in p25-p75':>11} {'in p10-p90':>11} "
          f"{'median err':>11} {'rec err':>8}")
    for name, r in report.items():
        print(f"{name:<12} {r['products']:>8} {r['with_band']:>7} "
              f"{r.get('in_p25_p75_percent', '-'):>10}% {r.get('in_p10_p90_percent', '-'):>10}% "
              f"{r.get('median_error_percent', '-'):>10}% {r.get('recommended_error_percent', '-'):>7}%")


if __name__ == "__main__":
    main()
