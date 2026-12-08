"""listing_suggestions: every draft, what the seller kept, and the review queue.

The only collection this service writes to.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from bson import ObjectId

from .catalog import to_object_id
from .config import Settings

COLLECTION = "listing_suggestions"


class SuggestionStore:
    def __init__(self, db: Any, settings: Settings) -> None:
        self.col = db[COLLECTION]
        self.settings = settings

    async def ensure_indexes(self) -> None:
        await self.col.create_index([("sellerId", 1), ("createdAt", -1)])
        await self.col.create_index([("status", 1), ("createdAt", -1)])
        await self.col.create_index("expiresAt", expireAfterSeconds=0)

    async def insert(self, doc: dict) -> str:
        now = datetime.now(timezone.utc)
        doc = {**doc, "createdAt": now, "feedback": None,
               "expiresAt": now + timedelta(days=self.settings.suggestion_ttl_days)}
        res = await self.col.insert_one(doc)
        return str(res.inserted_id)

    async def get(self, suggestion_id: str) -> Optional[dict]:
        oid = to_object_id(suggestion_id)
        return await self.col.find_one({"_id": oid}) if oid else None

    async def set_feedback(self, suggestion_id: str, feedback: dict) -> None:
        await self.col.update_one({"_id": ObjectId(suggestion_id)},
                                  {"$set": {"feedback": {**feedback,
                                                         "at": datetime.now(timezone.utc)}}})

    async def list(self, *, status: Optional[str], limit: int, skip: int) -> tuple[list[dict], int]:
        query: dict = {}
        if status == "needs_review":
            query["status"] = "needs_review"
        elif status == "ok":
            query["status"] = "ok"
        elif status == "flagged":
            query["warnings.0"] = {"$exists": True}
        total = await self.col.count_documents(query)
        cursor = self.col.find(query).sort("createdAt", -1).skip(skip).limit(limit)
        return [d async for d in cursor], total
