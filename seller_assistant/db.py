"""MongoDB connection (shared database with the Deligo app)."""
from __future__ import annotations

from typing import Optional

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

_client: Optional[AsyncIOMotorClient] = None


def connect(uri: str, db_name: str) -> AsyncIOMotorDatabase:
    global _client
    _client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=5000, tz_aware=True)
    return _client[db_name]


def close() -> None:
    global _client
    if _client is not None:
        _client.close()
    _client = None
