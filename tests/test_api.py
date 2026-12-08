import time

from bson import ObjectId
from conftest import (ADMIN_USER, ELECTRONICS, EMPTY, MUGS, OTHER_USER, SECRET, auth, default_handler,
                      kind_of, listing_for, reply)
from fastapi.testclient import TestClient

from seller_assistant.auth import mint_token

DRAFT = {"name": "Ceramic coffee mug set", "categoryId": str(MUGS),
         "features": "4 mugs, 350 ml, microwave safe", "costPrice": 200}


def test_auth_rules(app):
    with TestClient(app) as c:
        assert c.post("/v1/listings/draft", json=DRAFT).status_code == 401
        bad_aud = mint_token(sub="u", role="seller", seller_id="s", secret=SECRET, audience="deligo-chatbot")
        assert c.post("/v1/listings/draft", json=DRAFT,
                      headers={"Authorization": f"Bearer {bad_aud}"}).status_code == 401
        expired = mint_token(sub="u", role="seller", seller_id="s", secret=SECRET, ttl_seconds=-10)
        assert c.post("/v1/listings/draft", json=DRAFT,
                      headers={"Authorization": f"Bearer {expired}"}).status_code == 401
        no_profile = mint_token(sub="u", role="seller", secret=SECRET)
        assert c.post("/v1/listings/draft", json=DRAFT,
                      headers={"Authorization": f"Bearer {no_profile}"}).status_code == 401
        assert c.post("/v1/listings/draft", json=DRAFT, headers=auth("customer")).status_code == 403


def test_draft_happy_path(app, fake_llm, mongo):
    with TestClient(app) as c:
        r = c.post("/v1/listings/draft", json=DRAFT, headers=auth())
        assert r.status_code == 200, r.text
        body = r.json()
    assert body["listing"]["categoryId"] == str(MUGS) and body["listing"]["categorySource"] == "seller"
    price = body["price"]
    assert price["basis"] == "comparables" and price["outliersRemoved"] == 1
    assert price["band"]["low"] <= price["recommended"] <= price["band"]["high"]
    assert price["recommended"] % 10 == 9 and price["costFloor"] == 220
    assert all(c["effectivePrice"] < 9999 for c in price["comparables"])
    assert body["confidence"]["level"] in {"high", "medium"} and body["confidence"]["reasons"]
    assert body["suggestionId"]
    # The listing call saw the market data and was constrained to the seller's category.
    call = fake_llm.calls("listing")[0]
    assert "Similar products already on Deligo" in call["messages"][0]["content"]
    assert call["output_config"]["format"]["schema"]["properties"]["categoryId"]["enum"] == [str(MUGS)]
    assert "suggestedPrice" not in call["output_config"]["format"]["schema"]["properties"]
    assert call["betas"] and call["fallbacks"] == "default"
    assert len(fake_llm.calls("claims")) == 1 and not fake_llm.calls("category")


def test_draft_is_stored(app, mongo):
    import asyncio
    with TestClient(app) as c:
        sid = c.post("/v1/listings/draft", json=DRAFT, headers=auth()).json()["suggestionId"]
    doc = asyncio.run(mongo["listing_suggestions"].find_one({"_id": ObjectId(sid)}))
    assert doc["input"]["costPrice"] == 200 and doc["price"]["recommended"]


def test_category_picked_when_missing(app, fake_llm):
    with TestClient(app) as c:
        body = c.post("/v1/listings/draft", json={**DRAFT, "categoryId": None}, headers=auth()).json()
    assert body["listing"]["categoryId"] == str(MUGS) and body["listing"]["categorySource"] == "model"
    assert len(fake_llm.calls("category")) == 1


def test_unknown_category_rejected(app):
    with TestClient(app) as c:
        r = c.post("/v1/listings/draft", json={**DRAFT, "categoryId": str(ObjectId())}, headers=auth())
    assert r.status_code == 400


def test_retry_on_invalid_output(app, fake_llm):
    attempts = []

    def handler(kw):
        if kind_of(kw) == "listing":
            attempts.append(kw)
            if len(attempts) == 1:
                return listing_for(MUGS, title="Mug")
        return default_handler(kw)

    fake_llm.handler = handler
    with TestClient(app) as c:
        r = c.post("/v1/listings/draft", json=DRAFT, headers=auth())
    assert r.status_code == 200 and len(attempts) == 2
    assert "title must be at least" in attempts[1]["messages"][-1]["content"]


def test_gives_up_after_two_bad_outputs(app, fake_llm):
    fake_llm.handler = lambda kw: "not json" if kind_of(kw) == "listing" else default_handler(kw)
    with TestClient(app) as c:
        assert c.post("/v1/listings/draft", json=DRAFT, headers=auth()).status_code == 502


def test_refusal(app, fake_llm):
    fake_llm.handler = lambda kw: reply("", "refusal") if kind_of(kw) == "listing" else default_handler(kw)
    with TestClient(app) as c:
        assert c.post("/v1/listings/draft", json=DRAFT, headers=auth()).status_code == 422


def test_unsupported_claims_removed(app, fake_llm):
    desc = ("<p>Start your mornings with these <strong>ceramic mugs</strong>, each 350 ml. "
            "Made in Italy from lead-free clay.</p><ul><li>Set of 4</li><li>BIS certified</li></ul>")

    def handler(kw):
        if kind_of(kw) == "listing":
            return listing_for(MUGS, description=desc)
        if kind_of(kw) == "claims":
            return {"unsupported": [
                {"quote": "Made in Italy", "where": "description", "reason": "origin not given"},
                {"quote": "BIS certified", "where": "description", "reason": "not given"}]}
        return default_handler(kw)

    fake_llm.handler = handler
    with TestClient(app) as c:
        body = c.post("/v1/listings/draft", json=DRAFT, headers=auth()).json()
    d = body["listing"]["description"]
    assert "Italy" not in d and "BIS" not in d and "350 ml" in d
    codes = [w["code"] for w in body["warnings"]]
    # "BIS certified" is caught first by the banned-phrase rules, "Made in Italy" by the claim check.
    assert codes.count("unsupported_claim") == 1 and codes.count("banned_phrase") == 1


def test_claim_check_failure_needs_review(app, fake_llm):
    fake_llm.handler = lambda kw: "oops" if kind_of(kw) == "claims" else default_handler(kw)
    with TestClient(app) as c:
        body = c.post("/v1/listings/draft", json=DRAFT, headers=auth()).json()
    assert body["status"] == "needs_review" and body["autofillPrice"] is False


def test_thin_category_needs_review(app):
    with TestClient(app) as c:
        body = c.post("/v1/listings/draft", json={**DRAFT, "categoryId": str(EMPTY), "costPrice": None},
                      headers=auth()).json()
    assert body["price"]["recommended"] is None and body["status"] == "needs_review"
    assert body["confidence"]["level"] == "low" and body["autofillPrice"] is False


def test_cost_above_market(app):
    with TestClient(app) as c:
        body = c.post("/v1/listings/draft", json={**DRAFT, "costPrice": 1500}, headers=auth()).json()
    assert body["price"]["recommended"] >= 1650 and body["status"] == "needs_review"
    assert any(w["code"] == "cost_above_market" for w in body["warnings"])
    assert "Raised to cover your cost" in body["price"]["explanation"]


def test_price_check(app, fake_llm):
    with TestClient(app) as c:
        r = c.post("/v1/pricing/check", json={"name": "Ceramic coffee mug", "categoryId": str(MUGS),
                                              "price": 150, "costPrice": 200}, headers=auth())
        body = r.json()
        assert r.status_code == 200 and body["position"] == "below_band"
        assert any(w["code"] == "below_cost" for w in body["warnings"])
        few = c.post("/v1/pricing/check", json={"name": "Bluetooth speaker", "categoryId": str(ELECTRONICS),
                                                "price": 2499}, headers=auth()).json()
        assert few["basis"] == "none" and few["band"] is None
    assert fake_llm.requests == []  # no model involved


def test_feedback_only_by_owner(app):
    with TestClient(app) as c:
        sid = c.post("/v1/listings/draft", json=DRAFT, headers=auth()).json()["suggestionId"]
        fb = {"finalPrice": 529, "kept": {"title": True, "price": False}}
        assert c.post(f"/v1/listings/{sid}/feedback", json=fb, headers=auth(sub=OTHER_USER)).status_code == 404
        assert c.post(f"/v1/listings/{sid}/feedback", json=fb, headers=auth()).status_code == 204
        assert c.post("/v1/listings/nope/feedback", json=fb, headers=auth()).status_code == 404
        q = c.get("/v1/admin/suggestions?status=all", headers=auth("admin", sub=ADMIN_USER)).json()
    item = next(i for i in q["items"] if i["suggestionId"] == sid)
    assert item["feedback"]["finalPrice"] == 529 and item["feedback"]["kept"]["title"] is True


def test_admin_queue(app):
    with TestClient(app) as c:
        c.post("/v1/listings/draft", json={**DRAFT, "costPrice": 1500}, headers=auth())
        assert c.get("/v1/admin/suggestions", headers=auth()).status_code == 403
        q = c.get("/v1/admin/suggestions", headers=auth("admin", sub=ADMIN_USER)).json()
    assert q["total"] == 1 and q["items"][0]["status"] == "needs_review"


def test_ask(app, fake_llm):
    with TestClient(app) as c:
        r = c.post("/v1/ask", json={"query": "How do I get more orders?"}, headers=auth())
    assert r.status_code == 200 and "photos" in r.json()["answer"]


def test_validation_errors(app):
    with TestClient(app) as c:
        assert c.post("/v1/listings/draft", json={"name": ""}, headers=auth()).status_code == 422
        assert c.post("/v1/listings/draft", json={**DRAFT, "costPrice": -5}, headers=auth()).status_code == 422
        assert c.post("/v1/listings/draft", json={**DRAFT, "sellerId": "x"}, headers=auth()).status_code == 422


def test_not_configured(settings, mongo):
    from seller_assistant.main import create_app
    app = create_app(settings, db=mongo)
    with TestClient(app) as c:
        assert c.post("/v1/ask", json={"query": "hi"}, headers=auth()).status_code == 503
        assert c.get("/healthz").status_code == 503
        assert c.get("/health").status_code == 200


def test_rate_limit(app, settings):
    settings.rate_limit_per_minute = 2
    with TestClient(app) as c:
        codes = [c.post("/v1/ask", json={"query": "hi"}, headers=auth()).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
