"""Free-text seller questions."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..auth import Caller, current_caller
from .listings import _llm_limits
from .models import AskRequest

router = APIRouter(prefix="/v1", tags=["ask"])


@router.post("/ask")
async def ask(body: AskRequest, request: Request, caller: Caller = Depends(current_caller)):
    _llm_limits(request, caller)
    return await request.app.state.assistant.ask(body.query)
