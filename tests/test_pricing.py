from conftest import MUG_PRICES  # noqa: F401
from seller_assistant.catalog import CatalogProduct, ScoredProduct, rank_by_similarity
from seller_assistant.config import Settings
from seller_assistant.pricing import (build_basis, charm_at_least, charm_price, check_price, quantile,
                                      recommend, remove_outliers, weighted_quantile)

S = Settings(seller_assistant_jwt_secret="x", category_bounds_min_products=10)


def prod(i, price, name="Ceramic Coffee Mug", discount=0, orders=0):
    return CatalogProduct(id=f"{i:024x}", name=f"{name} {i}", price=price, discount=discount,
                          order_count=orders, category_id="c")


def scored(prices, sim=0.6):
    return [ScoredProduct(prod(i, p), sim) for i, p in enumerate(prices)]


def test_quantiles():
    assert quantile([1, 2, 3, 4, 5], 0.5) == 3
    assert weighted_quantile([10, 20], [1, 1], 0.5) == 15
    # A heavy weight pulls the median towards its value.
    assert weighted_quantile([10, 20, 30], [1, 1, 10], 0.5) > 20


def test_effective_price_uses_discount():
    # discount is rupees off the price
    assert prod(1, 1000, discount=20).effective_price == 980
    assert prod(1, 1000, discount=150).effective_price == 850
    assert prod(1, 1000, discount=1500).effective_price == 0


def test_outliers_removed():
    kept, removed = remove_outliers(scored([400, 450, 500, 520, 550, 600, 9999]))
    assert removed == 1 and all(s.product.price < 9999 for s in kept)


def test_charm_prices():
    assert [charm_price(x) for x in (7.6, 47, 503, 1287, 12345)] == [8, 49, 499, 1289, 12299]
    assert charm_at_least(498, 500) == 509
    assert charm_at_least(9990, 10001) >= 10001


def test_band_from_comparables():
    basis = build_basis(scored([349, 399, 449, 499, 499, 549, 599, 649, 9999]), [], None, S)
    assert basis.kind == "comparables" and basis.outliers_removed == 1
    assert 399 <= basis.band.low < basis.band.median < basis.band.high <= 649


def test_falls_back_to_category_then_none():
    weak = scored([300, 400, 500, 600, 700, 800], sim=0.05)
    assert build_basis(weak, [], None, S).kind == "category"
    assert build_basis(scored([300, 400]), [], None, S).kind == "none"


def test_recommend_positions_and_rounds():
    basis = build_basis(scored([349, 399, 449, 499, 499, 549, 599, 649]), [], None, S)
    budget = recommend(basis, "budget", S).recommended
    premium = recommend(basis, "premium", S).recommended
    assert budget < premium and budget % 10 == 9 and premium % 10 == 9
    assert recommend(basis, "nonsense", S).positioning == "mid"


def test_cost_floor_wins_and_warns():
    basis = build_basis(scored([349, 399, 449, 499, 499, 549, 599, 649]), [], 700, S)
    rec = recommend(basis, "budget", S)
    assert rec.recommended >= 770  # 700 + 10%
    assert any(w.code == "cost_above_market" and w.hard for w in rec.warnings)


def test_no_data_uses_cost_or_nothing():
    empty = build_basis([], [], None, S)
    assert recommend(empty, "mid", S).recommended is None
    with_cost = build_basis([], [], 200, S)
    rec = recommend(with_cost, "mid", S)
    assert rec.recommended >= 220 and rec.warnings[0].code == "no_price_data"


def test_category_bounds_flag_extremes():
    cat = [prod(i, p) for i, p in enumerate([300 + 10 * i for i in range(30)])]
    basis = build_basis(scored([300, 320, 340, 360, 380]), cat, 5000, S)
    rec = recommend(basis, "mid", S)
    assert any(w.code == "outside_category_bounds" for w in rec.warnings)


def test_check_price():
    basis = build_basis(scored([349, 399, 449, 499, 499, 549, 599, 649]), [], 300, S)
    ok = check_price(basis, 499, 300, S)
    assert ok["position"] == "in_band" and not ok["warnings"] and ok["marginPercent"] == 66.3
    low = check_price(basis, 250, 300, S)
    assert low["position"] == "below_band"
    assert {w.code for w in low["warnings"]} >= {"below_cost", "below_p10"}
    thin = check_price(basis, 320, 300, S)
    assert any(w.code == "below_cost_floor" for w in thin["warnings"])
    high = check_price(basis, 5000, None, S)
    assert high["position"] == "above_band" and any(w.code == "above_p90" for w in high["warnings"])


def test_similarity_ranking():
    products = [prod(1, 100, "Ceramic Coffee Mug"), prod(2, 100, "Bluetooth Speaker"),
                prod(3, 100, "Coffee Mugs Matte")]
    ranked = rank_by_similarity("ceramic coffee mug set", "350 ml", products)
    assert ranked[0].product.id == products[0].id and ranked[-1].similarity == 0
