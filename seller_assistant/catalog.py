"""Read-only access to Deligo's catalogue: categories and comparable products."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from bson import ObjectId
from bson.errors import InvalidId

from .config import Settings
from .similarity import similarity, tokens


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    parent_id: Optional[str]


@dataclass
class CatalogProduct:
    id: str
    name: str
    price: float
    discount: float
    order_count: int
    category_id: str
    tags: list[str] = field(default_factory=list)

    @property
    def effective_price(self) -> float:
        # Deligo stores `discount` as a rupee amount off the price (cart and checkout use price - discount)
        return round(max(self.price - max(self.discount, 0.0), 0.0), 2)


def to_object_id(value: Optional[str]) -> Optional[ObjectId]:
    if not value:
        return None
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


class Catalog:
    """Category list and product lookups, with small in-memory caches."""

    def __init__(self, db: Any, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self._categories: Optional[list[Category]] = None
        self._categories_at = 0.0

    # --- categories ---------------------------------------------------------------
    async def categories(self) -> list[Category]:
        fresh = time.monotonic() - self._categories_at < self.settings.category_cache_seconds
        if self._categories is not None and fresh:
            return self._categories
        cats = []
        cursor = self.db["categories"].find(
            {"status": {"$nin": ["inactive", "deleted"]}},
            {"name": 1, "parentId": 1, "parentCategoryId": 1})
        async for d in cursor:
            parent = d.get("parentId") or d.get("parentCategoryId")
            if d.get("name"):
                cats.append(Category(str(d["_id"]), str(d["name"]), str(parent) if parent else None))
        cats.sort(key=lambda c: c.name.lower())
        self._categories, self._categories_at = cats, time.monotonic()
        return cats

    async def category(self, category_id: Optional[str]) -> Optional[Category]:
        if not category_id:
            return None
        return next((c for c in await self.categories() if c.id == category_id), None)

    async def with_children(self, category_id: str) -> list[str]:
        cats = await self.categories()
        ids, frontier = {category_id}, [category_id]
        while frontier:
            current = frontier.pop()
            for c in cats:
                if c.parent_id == current and c.id not in ids:
                    ids.add(c.id)
                    frontier.append(c.id)
        return sorted(ids)

    # --- products -----------------------------------------------------------------
    async def category_products(self, category_id: str,
                                exclude_product_id: Optional[str] = None) -> list[CatalogProduct]:
        """Active, priced products in the category and its children, most ordered first."""
        oids = [o for o in (to_object_id(i) for i in await self.with_children(category_id)) if o]
        if not oids:
            return []
        query: dict = {"categoryId": {"$in": oids}, "status": "active", "price": {"$gt": 0}}
        exclude = to_object_id(exclude_product_id)
        if exclude:
            query["_id"] = {"$ne": exclude}
        cursor = (self.db["products"]
                  .find(query, {"name": 1, "price": 1, "discount": 1, "orderCount": 1,
                                "categoryId": 1, "seo.tags": 1})
                  .sort("orderCount", -1)
                  .limit(self.settings.max_category_scan))
        out = []
        async for d in cursor:
            try:
                price = float(d.get("price") or 0)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            out.append(CatalogProduct(
                id=str(d["_id"]), name=str(d.get("name") or ""), price=price,
                discount=float(d.get("discount") or 0), order_count=int(d.get("orderCount") or 0),
                category_id=str(d.get("categoryId")),
                tags=[str(t) for t in ((d.get("seo") or {}).get("tags") or [])][:20]))
        return out


@dataclass
class ScoredProduct:
    product: CatalogProduct
    similarity: float


def rank_by_similarity(name: str, features: Optional[str],
                       products: list[CatalogProduct]) -> list[ScoredProduct]:
    """Name words count fully; feature words add context at half weight via a second set."""
    query = tokens(name)
    extra = tokens(features or "") - query
    scored = []
    for p in products:
        theirs = tokens(p.name) | tokens(" ".join(p.tags))
        s = similarity(query, theirs)
        if extra:
            s = 0.8 * s + 0.2 * similarity(query | extra, theirs)
        scored.append(ScoredProduct(p, round(s, 4)))
    scored.sort(key=lambda x: (-x.similarity, -x.product.order_count))
    return scored
