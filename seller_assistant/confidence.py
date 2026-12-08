"""Confidence score (0 to 100) with the reasons a seller sees.

Six weighted parts: comparable count 30, similarity 20, price spread 15, cost given 15,
category certainty 10, content checks 10.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from .config import Settings
from .pricing import PriceBasis


@dataclass
class Confidence:
    score: int
    level: Literal["high", "medium", "low"]
    reasons: list[str]
    parts: dict[str, float]

    def as_dict(self) -> dict:
        return {"score": self.score, "level": self.level, "reasons": self.reasons,
                "parts": self.parts}


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def score(basis: PriceBasis, settings: Settings, *, cost_given: bool,
          category_source: Literal["seller", "model", "none"],
          content_issues: Optional[int] = None) -> Confidence:
    reasons: list[str] = []
    parts: dict[str, float] = {}
    n = len(basis.comparables) if basis.kind == "comparables" else 0

    # 1. How many close comparables (30)
    if basis.kind == "comparables":
        parts["comparables"] = round(30 * _clamp(n / 15), 1)
        reasons.append(f"{n} similar products found on Deligo.")
    elif basis.kind == "category":
        parts["comparables"] = 5.0
        reasons.append(f"Few close matches, so the range uses all {basis.category_size} products "
                       f"in the category.")
    else:
        parts["comparables"] = 0.0
        reasons.append("Not enough products in this category to compare prices.")

    # 2. How close they are (20)
    parts["similarity"] = round(20 * _clamp((basis.avg_top_similarity - 0.2) / 0.4), 1)
    if basis.kind != "none":
        if basis.avg_top_similarity >= 0.5:
            reasons.append("The closest matches are very similar products.")
        elif basis.avg_top_similarity < 0.3:
            reasons.append("The closest matches are only loosely similar.")

    # 3. How tight the band is (15)
    if basis.spread_ratio is None:
        parts["spread"] = 0.0
    else:
        parts["spread"] = round(15 * _clamp((1.0 - basis.spread_ratio) / 0.6), 1)
        if basis.spread_ratio > 0.8:
            reasons.append("Prices of similar products vary widely.")
        elif basis.spread_ratio <= 0.4:
            reasons.append("Prices of similar products are consistent.")

    # 4. Cost price (15)
    band = basis.band
    if not cost_given:
        parts["cost"] = 0.0
        reasons.append("No cost price given, so margin can't be checked.")
    elif band is not None and basis.cost_floor is not None and basis.cost_floor > band.high:
        parts["cost"] = 5.0
        reasons.append("Your cost is high for this market.")
    else:
        parts["cost"] = 15.0
        reasons.append("Price checked against your cost and minimum margin.")

    # 5. Category (10)
    parts["category"] = {"seller": 10.0, "model": 5.0, "none": 0.0}[category_source]
    if category_source == "model":
        reasons.append("Category was suggested by the assistant; confirm it.")

    # 6. Content checks (10); None means no text was generated (price check)
    if content_issues is None:
        parts["content"] = 10.0
    else:
        parts["content"] = float(max(0, 10 - 4 * content_issues))
        if content_issues:
            reasons.append(f"{content_issues} part(s) of the text were changed or flagged.")

    total = int(round(sum(parts.values())))
    level = ("high" if total >= settings.high_confidence
             else "medium" if total >= settings.medium_confidence else "low")
    return Confidence(total, level, reasons, parts)
