"""Listing drafts, price checks and feedback (sellers and admins)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import Caller, current_caller
from ..ratelimit import limiter
from ..service import DraftInput
from .models import DraftRequest, FeedbackRequest, PriceCheckRequest

router = APIRouter(prefix="/v1", tags=["listings"])


def _llm_limits(request: Request, caller: Caller) -> None:
    st = request.app.state
    if not st.anthropic_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "AI features are not configured")
    limiter.check(f"min:{caller.sub}", st.settings.rate_limit_per_minute, 60)
    limiter.check(f"day:{caller.sub}", st.settings.rate_limit_per_day, 86_400,
                  "Daily limit for the assistant reached. Try again tomorrow.")


@router.post("/listings/draft")
async def draft_listing(body: DraftRequest, request: Request,
                        caller: Caller = Depends(current_caller)):
    _llm_limits(request, caller)
    return await request.app.state.assistant.draft(caller, DraftInput(
        name=body.name, category_id=body.categoryId, features=body.features,
        cost_price=body.costPrice))


@router.post("/pricing/check")
async def check_price(body: PriceCheckRequest, request: Request,
                      caller: Caller = Depends(current_caller)):
    limiter.check(f"check:{caller.sub}", request.app.state.settings.price_check_rate_limit_per_minute)
    return await request.app.state.assistant.check(
        name=body.name, category_id=body.categoryId, price=body.price, cost_price=body.costPrice,
        exclude_product_id=body.excludeProductId)


@router.post("/listings/{suggestion_id}/feedback", status_code=204)
async def feedback(suggestion_id: str, body: FeedbackRequest, request: Request,
                   caller: Caller = Depends(current_caller)):
    store = request.app.state.store
    doc = await store.get(suggestion_id)
    if doc is None or doc.get("userId") != caller.sub:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Suggestion not found")
    recommended = (doc.get("price") or {}).get("recommended")
    delta = (round(100 * (body.finalPrice - recommended) / recommended, 1)
             if recommended else None)
    await store.set_feedback(suggestion_id, {
        "finalPrice": body.finalPrice, "productId": body.productId,
        "kept": body.kept.model_dump(), "priceDeltaPercent": delta})
