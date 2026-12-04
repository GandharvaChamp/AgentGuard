"""
Catalogue and ranking logic tests.

No LLM calls, no HTTP calls, no live backend required.
"""

from __future__ import annotations

import json
import os
import tempfile

import pytest

from agent_demo.catalogue import (
    Product,
    RankedProduct,
    _score_price,
    _score_rating,
    _score_sentiment,
    _score_specs,
    load_catalogue,
    load_reviews,
    rank_products,
    search_products,
    select_best,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_HERE = os.path.dirname(os.path.abspath(__file__))
_CATALOGUE_PATH = os.path.join(_HERE, "..", "agent_demo", "catalogue.json")
_REVIEWS_PATH = os.path.join(_HERE, "..", "agent_demo", "reviews.json")


@pytest.fixture(scope="module")
def catalogue() -> list[Product]:
    return load_catalogue(_CATALOGUE_PATH)


@pytest.fixture(scope="module")
def reviews() -> dict:
    return load_reviews(_REVIEWS_PATH)


def _make_product(
    sku: str = "TEST-001",
    name: str = "Test Laptop",
    price_minor: int = 5000000,
    rating: float = 4.0,
    stock: int = 5,
    specs: dict | None = None,
    category: str = "laptop",
) -> Product:
    return Product(
        sku=sku,
        name=name,
        category=category,
        price_minor=price_minor,
        currency="INR",
        rating=rating,
        stock=stock,
        specs=specs or {"ram_gb": 16, "storage_gb": 512, "processor": "intel i7"},
    )


# ---------------------------------------------------------------------------
# Scoring unit tests
# ---------------------------------------------------------------------------


class TestScorePrice:
    def test_within_budget_scores_one(self):
        assert _score_price(5000000, 6000000) == 1.0

    def test_exactly_at_budget_scores_one(self):
        assert _score_price(6000000, 6000000) == 1.0

    def test_over_budget_by_half_scores_half(self):
        # price = 1.5 × budget → overshoot = 0.5 × budget → score = 0.5
        score = _score_price(9000000, 6000000)
        assert abs(score - 0.5) < 1e-9

    def test_exactly_twice_budget_scores_zero(self):
        assert _score_price(12000000, 6000000) == 0.0

    def test_more_than_twice_budget_scores_zero(self):
        assert _score_price(20000000, 6000000) == 0.0

    def test_zero_budget_scores_zero(self):
        assert _score_price(1000000, 0) == 0.0


class TestScoreRating:
    def test_max_rating_scores_one(self):
        assert _score_rating(5.0) == 1.0

    def test_zero_rating_scores_zero(self):
        assert _score_rating(0.0) == 0.0

    def test_mid_rating(self):
        assert abs(_score_rating(2.5) - 0.5) < 1e-9

    def test_above_max_clamped_to_one(self):
        assert _score_rating(6.0) == 1.0


class TestScoreSpecs:
    def test_all_requirements_match(self):
        specs = {"ram_gb": 16, "processor": "intel i7", "storage_gb": 512}
        score = _score_specs(specs, ["intel i7", "16"])
        assert score == 1.0

    def test_no_requirements_scores_one(self):
        assert _score_specs({"ram_gb": 8}, []) == 1.0

    def test_partial_match(self):
        specs = {"ram_gb": 8, "processor": "intel i5"}
        score = _score_specs(specs, ["intel i5", "16"])
        assert abs(score - 0.5) < 1e-9

    def test_no_match_scores_zero(self):
        specs = {"ram_gb": 8, "processor": "intel i3"}
        score = _score_specs(specs, ["ryzen", "rtx"])
        assert score == 0.0

    def test_case_insensitive(self):
        specs = {"processor": "Intel Core i7"}
        score = _score_specs(specs, ["intel core i7"])
        assert score == 1.0


class TestScoreSentiment:
    def test_known_sku(self):
        reviews = {"LAP-001": {"sentiment_score": 0.77}}
        assert _score_sentiment("LAP-001", reviews) == 0.77

    def test_unknown_sku_returns_default(self):
        assert _score_sentiment("UNKNOWN-001", {}) == 0.5


# ---------------------------------------------------------------------------
# search_products
# ---------------------------------------------------------------------------


class TestSearchProducts:
    def test_returns_all_in_stock_by_default(self, catalogue):
        results = search_products(catalogue)
        assert all(p.stock >= 1 for p in results)
        assert len(results) == len(catalogue)  # all sample products are in stock

    def test_category_filter(self, catalogue):
        results = search_products(catalogue, category="laptop")
        assert all(p.category == "laptop" for p in results)
        assert len(results) > 0

    def test_unknown_category_returns_empty(self, catalogue):
        results = search_products(catalogue, category="nonexistent_category")
        assert results == []

    def test_budget_filter_excludes_very_expensive(self, catalogue):
        # Budget of ₹10 (1000 paise): all laptops should be excluded
        results = search_products(catalogue, max_budget_minor=1000)
        assert results == []

    def test_budget_filter_includes_within_2x(self, catalogue):
        # Budget ₹60,000 (6_000_000 paise): products up to ₹1,20,000 included
        results = search_products(catalogue, max_budget_minor=6_000_000)
        assert len(results) > 0
        for p in results:
            assert p.price_minor <= 12_000_000

    def test_out_of_stock_excluded(self):
        products = [
            _make_product("OOS-001", stock=0),
            _make_product("IN-001", stock=5),
        ]
        results = search_products(products, min_stock=1)
        assert len(results) == 1
        assert results[0].sku == "IN-001"


# ---------------------------------------------------------------------------
# rank_products
# ---------------------------------------------------------------------------


class TestRankProducts:
    def test_ranking_is_deterministic(self, catalogue, reviews):
        ranked_a = rank_products(
            catalogue,
            budget_minor=7_000_000,
            requirements=["16gb ram", "ssd"],
            reviews=reviews,
        )
        ranked_b = rank_products(
            catalogue,
            budget_minor=7_000_000,
            requirements=["16gb ram", "ssd"],
            reviews=reviews,
        )
        assert [r.product.sku for r in ranked_a] == [r.product.sku for r in ranked_b]

    def test_scores_sum_to_correct_formula(self):
        """Manually verify score = 0.35P + 0.30R + 0.25S + 0.10V."""
        p = _make_product(price_minor=5_000_000, rating=4.0, specs={"ram_gb": 16})
        reviews = {"TEST-001": {"sentiment_score": 0.8}}
        ranked = rank_products(
            [p],
            budget_minor=6_000_000,
            requirements=["16"],
            reviews=reviews,
        )
        assert len(ranked) == 1
        r = ranked[0]
        # P=1.0 (within budget), R=0.8 (4/5), S=1.0 (matches "16"), V=0.8
        expected = round(0.35 * 1.0 + 0.30 * 0.8 + 0.25 * 1.0 + 0.10 * 0.8, 6)
        assert abs(r.score - expected) < 1e-5
        assert r.score_breakdown == {"P": 1.0, "R": 0.8, "S": 1.0, "V": 0.8}

    def test_sorted_by_score_descending(self, catalogue, reviews):
        ranked = rank_products(
            catalogue,
            budget_minor=10_000_000,
            requirements=[],
            reviews=reviews,
        )
        scores = [r.score for r in ranked]
        assert scores == sorted(scores, reverse=True)

    def test_tiebreaker_is_sku_ascending(self):
        """Two products with identical scores must be ordered by SKU."""
        p_a = _make_product("ZZZ-001", price_minor=5_000_000, rating=4.0)
        p_b = _make_product("AAA-001", price_minor=5_000_000, rating=4.0)
        reviews = {"ZZZ-001": {"sentiment_score": 0.75}, "AAA-001": {"sentiment_score": 0.75}}
        ranked = rank_products(
            [p_a, p_b],
            budget_minor=5_000_000,
            requirements=[],
            reviews=reviews,
        )
        assert ranked[0].product.sku == "AAA-001"
        assert ranked[1].product.sku == "ZZZ-001"

    def test_empty_catalogue_returns_empty(self, reviews):
        assert rank_products([], budget_minor=1_000_000, requirements=[], reviews=reviews) == []

    def test_budget_zero_all_scores_zero_P(self):
        p = _make_product(price_minor=1_000_000)
        reviews: dict = {}
        ranked = rank_products([p], budget_minor=0, requirements=[], reviews=reviews)
        assert ranked[0].score_breakdown["P"] == 0.0

    def test_over_budget_scores_lower(self):
        cheap = _make_product("CHEAP", price_minor=3_000_000, rating=4.0)
        pricey = _make_product("PRICEY", price_minor=8_000_000, rating=4.5)
        reviews = {"CHEAP": {"sentiment_score": 0.8}, "PRICEY": {"sentiment_score": 0.9}}
        ranked = rank_products(
            [cheap, pricey],
            budget_minor=5_000_000,
            requirements=[],
            reviews=reviews,
        )
        # Cheap is within budget (P=1.0); pricey is over (P < 1.0)
        cheap_ranked = next(r for r in ranked if r.product.sku == "CHEAP")
        pricey_ranked = next(r for r in ranked if r.product.sku == "PRICEY")
        assert cheap_ranked.score_breakdown["P"] == 1.0
        assert pricey_ranked.score_breakdown["P"] < 1.0


# ---------------------------------------------------------------------------
# select_best
# ---------------------------------------------------------------------------


class TestSelectBest:
    def test_selects_first_item(self):
        p = _make_product()
        ranked = [RankedProduct(product=p, score=0.9, score_breakdown={})]
        assert select_best(ranked) is ranked[0]

    def test_empty_list_returns_none(self):
        assert select_best([]) is None


# ---------------------------------------------------------------------------
# Data integrity — real catalogue.json and reviews.json
# ---------------------------------------------------------------------------


class TestCatalogueDataIntegrity:
    def test_all_prices_are_integers(self, catalogue):
        for p in catalogue:
            assert isinstance(p.price_minor, int), (
                f"{p.sku}: price_minor should be int, got {type(p.price_minor)}"
            )

    def test_all_ratings_in_range(self, catalogue):
        for p in catalogue:
            assert 0.0 <= p.rating <= 5.0, (
                f"{p.sku}: rating {p.rating} out of range [0, 5]"
            )

    def test_all_stock_non_negative(self, catalogue):
        for p in catalogue:
            assert p.stock >= 0, f"{p.sku}: stock cannot be negative"

    def test_all_currencies_inr(self, catalogue):
        for p in catalogue:
            assert p.currency == "INR", f"{p.sku}: currency must be INR"

    def test_all_reviews_sentiment_in_range(self, reviews):
        for sku, data in reviews.items():
            score = data.get("sentiment_score", 0)
            assert 0.0 <= score <= 1.0, (
                f"{sku}: sentiment_score {score} out of range [0, 1]"
            )

    def test_no_float_prices_in_json(self):
        """Directly read the JSON file and check all price_minor values are integers."""
        with open(_CATALOGUE_PATH) as f:
            raw = json.load(f)
        for item in raw:
            assert isinstance(item["price_minor"], int), (
                f"{item['sku']}: price_minor in JSON must be integer"
            )

    def test_all_skus_unique(self, catalogue):
        skus = [p.sku for p in catalogue]
        assert len(skus) == len(set(skus)), "Duplicate SKUs in catalogue"
