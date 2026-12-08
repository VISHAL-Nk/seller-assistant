"""The pricing engine: pure functions over comparable products.

The language model never sets a rupee amount. It only picks a positioning tier; this module
turns comparables, the seller's cost and the bounds into a band and a recommended price,
so the same input always gives the same numbers and each one can be traced to products.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal, Optional

from .catalog import CatalogProduct, ScoredProduct
from .config import Settings

Positioning = Literal["budget", "value", "mid", "premium"]
POSITION_QUANTILE: dict[str, float] = {"budget": 0.25, "value": 0.40, "mid": 0.50, "premium": 0.75}

# Warning codes. Hard warnings always send the suggestion to review.
HARD_WARNINGS = {"cost_above_market", "below_cost", "below_cost_floor", "no_price_data",
                 "outside_category_bounds", "outside_global_bounds"}


@dataclass
class Warning:
    code: str
    message: str

    @property
    def hard(self) -> bool:
        return self.code in HARD_WARNINGS

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "hard": self.hard}


@dataclass
class Band:
    low: float
    median: float
    high: float
    p10: float
    p90: float

    def as_dict(self) -> dict:
        return {"low": self.low, "median": self.median, "high": self.high}


@dataclass
class PriceBasis:
    """Everything the price is derived from, before positioning."""
    kind: Literal["comparables", "category", "none"]
    band: Optional[Band]
    comparables: list[ScoredProduct]
    outliers_removed: int
    cost_floor: Optional[float]
    category_bounds: Optional[tuple[float, float]]
    category_size: int
    avg_top_similarity: float
    spread_ratio: Optional[float]  # IQR / median

    def comparables_out(self, limit: int = 8) -> list[dict]:
        return [{"productId": s.product.id, "name": s.product.name,
                 "price": s.product.price, "discount": s.product.discount,
                 "effectivePrice": s.product.effective_price,
                 "similarity": s.similarity, "orders": s.product.order_count}
                for s in self.comparables[:limit]]


# --- statistics ---------------------------------------------------------------------
def weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    """Quantile of a weighted sample, interpolating between weighted midpoints."""
    if not values:
        raise ValueError("no values")
    pairs = sorted(zip(values, weights))
    total = sum(w for _, w in pairs)
    if total <= 0:
        pairs = [(v, 1.0) for v, _ in pairs]
        total = float(len(pairs))
    acc, mids = 0.0, []
    for v, w in pairs:
        mids.append(((acc + w / 2) / total, v))
        acc += w
    if q <= mids[0][0]:
        return mids[0][1]
    if q >= mids[-1][0]:
        return mids[-1][1]
    for (q0, v0), (q1, v1) in zip(mids, mids[1:]):
        if q0 <= q <= q1:
            return v0 if q1 == q0 else v0 + (v1 - v0) * (q - q0) / (q1 - q0)
    return mids[-1][1]


def quantile(values: list[float], q: float) -> float:
    return weighted_quantile(values, [1.0] * len(values), q)


def remove_outliers(items: list[ScoredProduct]) -> tuple[list[ScoredProduct], int]:
    """Tukey's rule on effective price: drop anything outside 1.5 × IQR."""
    if len(items) < 4:
        return items, 0
    prices = [s.product.effective_price for s in items]
    q1, q3 = quantile(prices, 0.25), quantile(prices, 0.75)
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    kept = [s for s in items if lo <= s.product.effective_price <= hi]
    return kept, len(items) - len(kept)


def weight(s: ScoredProduct) -> float:
    """Closer matches count more; products that sell get a small boost."""
    return max(s.similarity, 0.05) * (1 + 0.2 * math.log1p(max(s.product.order_count, 0)))


def charm_price(x: float) -> int:
    """Nearest familiar Indian retail price ending in 9 (₹49, ₹499, ₹1,299, ₹12,499)."""
    if x < 10:
        return max(1, int(math.floor(x + 0.5)))
    unit = 10 if x < 10_000 else 100
    return max(9, int(math.floor((x + 1) / unit + 0.5)) * unit - 1)


def charm_at_least(x: float, floor: float) -> int:
    """Charm price of x, stepped up until it is not below floor."""
    p = charm_price(x)
    guard = 0
    while p < floor and guard < 1000:
        step = 1 if p < 10 else (10 if p < 9_999 else 100)
        p = charm_price(p + step) if p >= 10 else p + 1
        guard += 1
    return p


def cost_floor(cost_price: Optional[float], settings: Settings) -> Optional[float]:
    if cost_price is None or cost_price <= 0:
        return None
    return round(cost_price * (1 + settings.min_margin), 2)


def category_bounds(products: list[CatalogProduct], settings: Settings) -> Optional[tuple[float, float]]:
    if len(products) < settings.category_bounds_min_products:
        return None
    prices = [p.effective_price for p in products]
    return (round(quantile(prices, 0.01), 2), round(quantile(prices, 0.99), 2))


# --- the basis: comparables → band ------------------------------------------------------
def build_basis(ranked: list[ScoredProduct], category_products: list[CatalogProduct],
                cost_price: Optional[float], settings: Settings) -> PriceBasis:
    floor = cost_floor(cost_price, settings)
    bounds = category_bounds(category_products, settings)
    close = [s for s in ranked if s.similarity >= settings.min_similarity][: settings.max_comparables]

    kind: Literal["comparables", "category", "none"]
    if len(close) >= settings.min_comparables:
        kind, pool = "comparables", close
    elif len(ranked) >= settings.min_comparables:
        # Not enough close matches: fall back to the whole category, weighted by similarity.
        kind, pool = "category", ranked
    else:
        kind, pool = "none", []

    pool, removed = remove_outliers(pool)
    band, spread = None, None
    if pool:
        values = [s.product.effective_price for s in pool]
        weights = [weight(s) for s in pool]
        q = lambda p: round(weighted_quantile(values, weights, p), 2)  # noqa: E731
        band = Band(low=q(0.25), median=q(0.5), high=q(0.75), p10=q(0.10), p90=q(0.90))
        spread = round((band.high - band.low) / band.median, 3) if band.median > 0 else None

    top = (close or ranked)[:8]
    avg_sim = round(sum(s.similarity for s in top) / len(top), 3) if top else 0.0
    shown = close if kind == "comparables" else ranked[: settings.max_comparables]
    return PriceBasis(kind=kind, band=band, comparables=[s for s in shown if s in pool] or shown,
                      outliers_removed=removed, cost_floor=floor, category_bounds=bounds,
                      category_size=len(category_products), avg_top_similarity=avg_sim,
                      spread_ratio=spread)


# --- recommendation -----------------------------------------------------------------------
@dataclass
class Recommendation:
    recommended: Optional[int]
    positioning: Optional[str]
    warnings: list[Warning] = field(default_factory=list)
    raised_to_floor: bool = False


def recommend(basis: PriceBasis, positioning: Optional[str], settings: Settings) -> Recommendation:
    warnings: list[Warning] = []
    floor = basis.cost_floor
    if basis.band is None:
        if floor is None:
            warnings.append(Warning("no_price_data",
                                    "No similar products on Deligo and no cost price, so no price is "
                                    "suggested. Please set the price yourself."))
            return Recommendation(None, positioning, warnings)
        warnings.append(Warning("no_price_data",
                                "No similar products on Deligo to compare with. The price shown is "
                                "your cost plus the minimum margin; please check it."))
        return Recommendation(charm_at_least(floor, floor), positioning, warnings)

    tier = positioning if positioning in POSITION_QUANTILE else "mid"
    band = basis.band
    target = {"budget": band.low, "value": band.low + (band.median - band.low) * 0.6,
              "mid": band.median, "premium": band.high}[tier]
    target = min(max(target, band.low), band.high)

    if floor is not None and floor > band.high:
        warnings.append(Warning(
            "cost_above_market",
            f"Your cost plus {settings.min_margin_percent:g}% margin (₹{floor:,.0f}) is above what most "
            f"similar products sell for (₹{band.low:,.0f} to ₹{band.high:,.0f})."))
    raised = floor is not None and floor > target
    price = charm_at_least(max(target, floor or 0), max(floor or 0, settings.global_min_price))

    if basis.category_bounds and not (basis.category_bounds[0] <= price <= basis.category_bounds[1]):
        warnings.append(Warning("outside_category_bounds",
                                "This price is outside the range almost all products in this "
                                "category sell for."))
    if not (settings.global_min_price <= price <= settings.global_max_price):
        warnings.append(Warning("outside_global_bounds", "This price is outside Deligo's allowed range."))
        price = int(min(max(price, settings.global_min_price), settings.global_max_price))
    return Recommendation(price, tier, warnings, raised)


# --- checking a price the seller typed -------------------------------------------------------
def check_price(basis: PriceBasis, price: float, cost_price: Optional[float],
                settings: Settings) -> dict:
    warnings: list[Warning] = []
    position, percentile = "unknown", None
    if basis.band is not None:
        band = basis.band
        position = "below_band" if price < band.low else ("above_band" if price > band.high else "in_band")
        values = sorted(s.product.effective_price for s in basis.comparables)
        if values:
            percentile = round(100 * sum(v <= price for v in values) / len(values))
        if price > band.p90:
            warnings.append(Warning("above_p90", f"Higher than 90% of similar products "
                                                 f"(₹{band.p90:,.0f} and below)."))
        elif price < band.p10:
            warnings.append(Warning("below_p10", f"Lower than 90% of similar products "
                                                 f"(₹{band.p10:,.0f} and above)."))
    else:
        warnings.append(Warning("no_price_data", "No similar products on Deligo to compare with."))
    if cost_price is not None and cost_price > 0:
        if price < cost_price:
            warnings.append(Warning("below_cost", "This price is below your cost."))
        elif basis.cost_floor is not None and price < basis.cost_floor:
            warnings.append(Warning("below_cost_floor",
                                    f"This leaves less than the {settings.min_margin_percent:g}% "
                                    f"minimum margin (₹{basis.cost_floor:,.0f})."))
    if basis.category_bounds and not (basis.category_bounds[0] <= price <= basis.category_bounds[1]):
        warnings.append(Warning("outside_category_bounds",
                                "Outside the range almost all products in this category sell for."))
    if not (settings.global_min_price <= price <= settings.global_max_price):
        warnings.append(Warning("outside_global_bounds", "Outside Deligo's allowed price range."))
    margin = None
    if cost_price:
        margin = round(100 * (price - cost_price) / cost_price, 1)
    return {"position": position, "percentile": percentile, "marginPercent": margin,
            "warnings": warnings}
