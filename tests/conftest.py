import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SELLER_ASSISTANT_JWT_SECRET", "test-seller-secret-that-is-long-enough")
os.environ.setdefault("ANTHROPIC_API_KEY", "")

from bson import ObjectId  # noqa: E402
from mongomock_motor import AsyncMongoMockClient  # noqa: E402

from seller_assistant.auth import mint_token  # noqa: E402
from seller_assistant.config import Settings  # noqa: E402

SECRET = os.environ["SELLER_ASSISTANT_JWT_SECRET"]
SELLER_USER = str(ObjectId())
SELLER_PROFILE = str(ObjectId())
OTHER_USER = str(ObjectId())
ADMIN_USER = str(ObjectId())

HOME = ObjectId()
MUGS = ObjectId()
ELECTRONICS = ObjectId()
EMPTY = ObjectId()

MUG_PRICES = [349, 399, 399, 449, 449, 499, 499, 499, 549, 549, 599, 599, 649, 699, 749, 799]


def token(role="seller", sub=SELLER_USER, **kw):
    if role == "seller" and "seller_id" not in kw:
        kw["seller_id"] = SELLER_PROFILE
    return mint_token(sub=sub, role=role, secret=SECRET, **kw)


def auth(role="seller", sub=SELLER_USER, **kw):
    return {"Authorization": f"Bearer {token(role, sub, **kw)}"}


def reply(text, stop_reason="end_turn"):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason)


class FakeAnthropic:
    """Answers each request with handler(kwargs) and records every request."""

    def __init__(self, handler=None):
        self.handler = handler
        self.requests = []
        outer = self

        class _Messages:
            async def create(self, **kw):
                outer.requests.append(kw)
                result = outer.handler(kw)
                return result if not isinstance(result, (dict, str)) else reply(
                    result if isinstance(result, str) else json.dumps(result))

        self.messages = _Messages()
        self.beta = SimpleNamespace(messages=_Messages())

    def calls(self, kind):
        return [r for r in self.requests if kind_of(r) == kind]


def kind_of(kw):
    system = kw.get("system") or ""
    if "file products" in system:
        return "category"
    if "check product listings" in system:
        return "claims"
    if "write product listings" in system:
        return "listing"
    return "ask"


GOOD_LISTING = {
    "title": "Ceramic Coffee Mug Set of 4, 350 ml, Microwave Safe",
    "description": "<p>Start your mornings with this set of four <strong>ceramic coffee mugs</strong>. "
                   "Each mug holds 350 ml and is safe in the microwave.</p><ul><li>Set of 4 mugs</li>"
                   "<li>350 ml each</li><li>Microwave safe</li></ul>",
    "keywords": ["coffee mug set", "ceramic mugs", "mug set of 4", "350 ml mug", "microwave safe mug",
                 "tea cups"],
    "positioning": "value",
    "positioningReason": "A plain four-mug set with standard capacity fits the value tier.",
}


def listing_for(category_id, **over):
    return {**GOOD_LISTING, "categoryId": str(category_id), **over}


def default_handler(kw):
    kind = kind_of(kw)
    if kind == "category":
        return {"categoryId": str(MUGS)}
    if kind == "claims":
        return {"unsupported": []}
    if kind == "listing":
        enum = kw["output_config"]["format"]["schema"]["properties"]["categoryId"].get("enum") or [""]
        return listing_for(enum[0])
    return "Use clear photos and answer questions quickly."


@pytest.fixture
def settings():
    return Settings(seller_assistant_jwt_secret=SECRET, anthropic_api_key="",
                    category_bounds_min_products=10)


@pytest.fixture
def mongo():
    db = AsyncMongoMockClient(tz_aware=True)["deligo_test"]
    return db


async def seed(db):
    await db["categories"].insert_many([
        {"_id": HOME, "name": "Home & Kitchen", "parentId": None, "status": "active"},
        {"_id": MUGS, "name": "Mugs & Cups", "parentId": HOME, "status": "active"},
        {"_id": ELECTRONICS, "name": "Electronics", "parentId": None, "status": "active"},
        {"_id": EMPTY, "name": "Garden", "parentId": None, "status": "active"},
        {"_id": ObjectId(), "name": "Old stuff", "parentId": None, "status": "deleted"},
    ])
    docs = []
    for i, p in enumerate(MUG_PRICES):
        docs.append({"name": f"Ceramic Coffee Mug {['Set', 'Pair', 'Classic', 'Matte'][i % 4]} {i}",
                     "price": p, "discount": 0, "orderCount": i, "categoryId": MUGS, "status": "active",
                     "seo": {"tags": ["mug", "coffee"]}})
    docs.append({"name": "Ceramic Coffee Mug Gold Edition", "price": 9999, "discount": 0,
                 "orderCount": 0, "categoryId": MUGS, "status": "active"})
    docs.append({"name": "Ceramic Coffee Mug Draft", "price": 1, "categoryId": MUGS, "status": "draft"})
    docs.append({"name": "Steel Water Bottle", "price": 450, "categoryId": HOME, "status": "active"})
    for i in range(3):
        docs.append({"name": f"Bluetooth Speaker {i}", "price": 1999 + i * 500, "categoryId": ELECTRONICS,
                     "status": "active"})
    await db["products"].insert_many(docs)


@pytest.fixture
def fake_llm():
    return FakeAnthropic(default_handler)


@pytest.fixture
def app(settings, mongo, fake_llm):
    from seller_assistant.main import create_app
    from seller_assistant.ratelimit import limiter
    limiter.reset()
    import asyncio
    asyncio.run(seed(mongo))
    return create_app(settings, db=mongo, anthropic_client=fake_llm)
