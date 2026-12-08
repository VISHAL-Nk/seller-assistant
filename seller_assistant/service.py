"""The seller assistant's workflows: draft a listing, check a price, answer a question."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional

from fastapi import HTTPException, status
from loguru import logger

from . import llm
from .auth import Caller
from .catalog import Catalog, Category, rank_by_similarity
from .claims import check_claims
from .confidence import score
from .config import Settings
from .pricing import PriceBasis, Recommendation, Warning, build_basis, check_price, recommend
from .prompts import (ASK_SYSTEM, CATEGORY_PROMPT, CATEGORY_SYSTEM, LISTING_PROMPT, LISTING_SYSTEM,
                      MARKET_NO_DATA, MARKET_WITH_DATA)
from .store import SuggestionStore
from .validate import CleanListing, ListingInvalid, clean_listing, listing_schema

# Content warnings that need the seller's attention before publishing.
REVIEW_CONTENT_CODES = {"unsupported_claim_title", "claim_check_failed"}


@dataclass
class DraftInput:
    name: str
    category_id: Optional[str]
    features: Optional[str]
    cost_price: Optional[float]


class SellerAssistant:
    def __init__(self, *, db: Any, settings: Settings, client: Any, catalog: Catalog,
                 store: SuggestionStore) -> None:
        self.db, self.settings, self.client = db, settings, client
        self.catalog, self.store = catalog, store

    # --- shared ---------------------------------------------------------------------
    async def require_category(self, category_id: str) -> Category:
        cat = await self.catalog.category(category_id)
        if cat is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown category")
        return cat

    async def basis_for(self, category: Optional[Category], name: str, features: Optional[str],
                        cost_price: Optional[float], exclude_product_id: Optional[str] = None) -> PriceBasis:
        products = (await self.catalog.category_products(category.id, exclude_product_id)
                    if category else [])
        ranked = rank_by_similarity(name, features, products)
        return build_basis(ranked, products, cost_price, self.settings)

    async def pick_category(self, inp: DraftInput, categories: list[Category]) -> Optional[Category]:
        if not categories:
            return None
        listing = "\n".join(f"{c.id}: {c.name}" for c in categories)
        schema = {"type": "object", "properties": {"categoryId": {"type": "string",
                                                                  "enum": [c.id for c in categories]}},
                  "required": ["categoryId"], "additionalProperties": False}
        try:
            data, _ = await llm.create_json(
                self.client, model=self.settings.helper_model, system=CATEGORY_SYSTEM,
                messages=[{"role": "user", "content": CATEGORY_PROMPT.format(
                    name=inp.name,
                    features=inp.features or "None provided", categories=listing)}],
                max_tokens=2000, effort="low", schema=schema)
        except Exception as exc:  # noqa: BLE001 - the main call can still choose
            logger.warning("Category pick failed: {}", exc)
            return None
        return next((c for c in categories if c.id == data.get("categoryId")), None)

    # --- draft ----------------------------------------------------------------------
    async def _generate(self, inp: DraftInput, category: Optional[Category],
                        categories: list[Category], basis: PriceBasis) -> CleanListing:
        if category:
            allowed = [category.id]
            cat_text = category.name
            cat_instruction = f"\"{category.id}\" ({category.name})"
        else:
            allowed = [c.id for c in categories]
            cat_text = "Not chosen"
            cat_instruction = ("the id of the best category from this list:\n" +
                               "\n".join(f"  {c.id}: {c.name}" for c in categories)
                               if categories else "an empty string")
        if basis.band is not None and basis.comparables:
            rows = "\n".join(f"- {c['name']}: ₹{c['effectivePrice']:,.0f}"
                             for c in basis.comparables_out(8))
            market = MARKET_WITH_DATA.format(rows=rows, low=basis.band.low, high=basis.band.high,
                                             median=basis.band.median)
        else:
            market = MARKET_NO_DATA
        prompt = LISTING_PROMPT.format(name=inp.name, category=cat_text,
                                       features=inp.features or "None provided", market=market,
                                       category_instruction=cat_instruction)
        messages: list[dict] = [{"role": "user", "content": prompt}]
        schema = listing_schema(allowed)
        seller_text = f"{inp.name}\n{inp.features or ''}"
        last_error = "The listing could not be generated."
        for attempt in range(2):
            try:
                data, raw = await llm.create_json(
                    self.client, model=self.settings.listing_model, system=LISTING_SYSTEM,
                    messages=messages, max_tokens=16000, effort=self.settings.listing_effort,
                    schema=schema, fallback=self.settings.refusal_fallback)
            except llm.ModelRefused:
                raise HTTPException(422,
                                    "This product can't be listed with the assistant.")
            except llm.ModelOutputError as exc:
                last_error = str(exc)
                logger.warning("Listing attempt {} unusable: {}", attempt + 1, exc)
                continue
            try:
                return clean_listing(data, category_ids=allowed, seller_text=seller_text)
            except ListingInvalid as exc:
                last_error = "; ".join(exc.errors)
                logger.info("Listing attempt {} failed validation: {}", attempt + 1, last_error)
                messages = messages + [
                    {"role": "assistant", "content": raw},
                    {"role": "user", "content": "That listing has problems. Fix all of them and "
                                                "return the whole listing again:\n- " +
                                                "\n- ".join(exc.errors)}]
        logger.warning("Giving up on listing: {}", last_error)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            "Couldn't generate a valid listing. Please try again.")

    async def draft(self, caller: Caller, inp: DraftInput) -> dict:
        categories = await self.catalog.categories()
        source: Literal["seller", "model", "none"]
        if inp.category_id:
            category = await self.require_category(inp.category_id)
            source = "seller"
        else:
            category = await self.pick_category(inp, categories)
            source = "model" if category else "none"

        basis = await self.basis_for(category, inp.name, inp.features, inp.cost_price)
        listing = await self._generate(inp, category, categories, basis)
        if category is None and listing.category_id:
            category = await self.catalog.category(listing.category_id)
            if category:
                source = "model"
                basis = await self.basis_for(category, inp.name, inp.features, inp.cost_price)

        await check_claims(self.client, self.settings, listing, name=inp.name, features=inp.features)

        rec = recommend(basis, listing.positioning, self.settings)
        conf = score(basis, self.settings, cost_given=inp.cost_price is not None,
                     category_source=source, content_issues=len(listing.content_warnings))
        warnings = [w.as_dict() for w in rec.warnings] + [
            {**w, "hard": w["code"] in REVIEW_CONTENT_CODES} for w in listing.content_warnings]
        needs_review = conf.level == "low" or any(w["hard"] for w in warnings)
        price = self._price_out(basis, rec, listing.positioning_reason)

        out = {
            "status": "needs_review" if needs_review else "ok",
            "listing": {
                "title": listing.title,
                "categoryId": category.id if category else None,
                "categoryName": category.name if category else None,
                "categorySource": source,
                "description": listing.description,
                "keywords": listing.keywords,
            },
            "price": price,
            "confidence": conf.as_dict(),
            "warnings": warnings,
            "fixes": listing.fixes,
            "autofillPrice": (not needs_review and conf.level == "high"
                              and rec.recommended is not None),
            "model": self.settings.listing_model,
        }
        out["suggestionId"] = await self.store.insert({
            "sellerId": caller.seller_id, "userId": caller.sub, "role": caller.role,
            "input": {"name": inp.name, "categoryId": inp.category_id, "features": inp.features,
                      "costPrice": inp.cost_price},
            **{k: out[k] for k in ("status", "listing", "price", "confidence", "warnings", "fixes",
                                   "model")},
        })
        return out

    def _price_out(self, basis: PriceBasis, rec: Recommendation, reason: str) -> dict:
        band, recommended, positioning = basis.band, rec.recommended, rec.positioning
        if recommended is None:
            explanation = "No price suggested: there is nothing to compare with yet."
        elif band is None:
            explanation = (f"Based only on your cost plus the {self.settings.min_margin_percent:g}% "
                           f"minimum margin, rounded to ₹{recommended:,}.")
        else:
            source = (f"{len(basis.comparables)} similar products" if basis.kind == "comparables"
                      else f"the {basis.category_size} products in this category")
            explanation = (f"Placed at the {positioning} point of the ₹{band.low:,.0f} to "
                           f"₹{band.high:,.0f} range of {source}, rounded to ₹{recommended:,}.")
            if rec.raised_to_floor:
                explanation += " Raised to cover your cost and minimum margin."
        return {
            "recommended": recommended,
            "currency": "INR",
            "positioning": positioning,
            "reason": reason,
            "explanation": explanation,
            "basis": basis.kind,
            "band": band.as_dict() if band else None,
            "costFloor": basis.cost_floor,
            "categoryBounds": ({"low": basis.category_bounds[0], "high": basis.category_bounds[1]}
                               if basis.category_bounds else None),
            "comparables": basis.comparables_out(8),
            "comparableCount": len(basis.comparables),
            "outliersRemoved": basis.outliers_removed,
        }

    # --- price check -------------------------------------------------------------------
    async def check(self, *, name: str, category_id: str, price: float, cost_price: Optional[float],
                    exclude_product_id: Optional[str]) -> dict:
        category = await self.require_category(category_id)
        basis = await self.basis_for(category, name, None, cost_price, exclude_product_id)
        result = check_price(basis, price, cost_price, self.settings)
        conf = score(basis, self.settings, cost_given=cost_price is not None,
                     category_source="seller", content_issues=None)
        warnings: list[Warning] = result["warnings"]
        return {
            "price": price,
            "position": result["position"],
            "percentile": result["percentile"],
            "marginPercent": result["marginPercent"],
            "band": basis.band.as_dict() if basis.band else None,
            "costFloor": basis.cost_floor,
            "basis": basis.kind,
            "comparables": basis.comparables_out(8),
            "comparableCount": len(basis.comparables),
            "warnings": [w.as_dict() for w in warnings],
            "confidence": conf.as_dict(),
        }

    # --- questions -------------------------------------------------------------------
    async def ask(self, query: str) -> dict:
        try:
            msg = await llm.create(self.client, model=self.settings.listing_model, system=ASK_SYSTEM,
                                   messages=[{"role": "user", "content": query}], max_tokens=8000,
                                   effort="low", fallback=self.settings.refusal_fallback)
        except llm.ModelRefused:
            raise HTTPException(422, "I can't help with that one.")
        return {"answer": llm.text_of(msg)}
