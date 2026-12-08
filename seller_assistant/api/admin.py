"""Admin review queue for suggestions."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from ..auth import Caller, require_admin

router = APIRouter(prefix="/v1/admin", tags=["admin"])


def _summary(d: dict) -> dict:
    price = d.get("price") or {}
    return {
        "suggestionId": str(d["_id"]),
        "createdAt": d.get("createdAt").isoformat() if d.get("createdAt") else None,
        "sellerId": d.get("sellerId"),
        "status": d.get("status"),
        "input": d.get("input"),
        "title": (d.get("listing") or {}).get("title"),
        "categoryName": (d.get("listing") or {}).get("categoryName"),
        "recommendedPrice": price.get("recommended"),
        "band": price.get("band"),
        "confidence": (d.get("confidence") or {}).get("score"),
        "warnings": d.get("warnings") or [],
        "feedback": d.get("feedback"),
    }


@router.get("/suggestions")
async def list_suggestions(request: Request,
                           status: Literal["needs_review", "ok", "flagged", "all"] = "needs_review",
                           limit: int = Query(50, ge=1, le=200), skip: int = Query(0, ge=0),
                           _: Caller = Depends(require_admin)):
    items, total = await request.app.state.store.list(status=status, limit=limit, skip=skip)
    return {"total": total, "items": [_summary(d) for d in items]}
