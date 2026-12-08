"""Word-overlap similarity between a new product and catalogue products.

Deterministic and dependency-free: lowercase word sets with simple plural folding and a
stopword list, compared with cosine similarity on binary vectors (|A∩B| / sqrt(|A|·|B|)).
"""
from __future__ import annotations

import math
import re

_STOP = {
    "a", "an", "and", "the", "for", "with", "of", "in", "on", "to", "by", "from", "at", "or",
    "set", "pack", "pcs", "pc", "piece", "pieces", "new", "best", "premium", "quality", "high",
    "free", "size", "color", "colour", "men", "women", "unisex", "kids", "combo", "pack",
    "x", "cm", "mm", "ml", "l", "kg", "g", "inch", "inches",
}
_WORD = re.compile(r"[a-z0-9]+")


def _fold(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("es") and word[-3] in "sxz":
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokens(text: str) -> set[str]:
    out = set()
    for w in _WORD.findall((text or "").lower()):
        if w in _STOP or w.isdigit() or len(w) < 2:
            continue
        out.add(_fold(w))
    return out


def similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))
