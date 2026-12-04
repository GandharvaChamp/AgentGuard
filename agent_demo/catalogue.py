"""
Deterministic product search, filtering and ranking for the Procurement Agent.

Ranking formula (all components normalised 0–1):
    Score = 0.35·P + 0.30·R + 0.25·S + 0.10·V

Where:
    P — price suitability  (1.0 at or below budget; scaled down when over)
    R — product rating     (rating / max_rating, capped at 5.0)
    S — spec match         (fraction of required spec keywords matched)
    V — review sentiment   (sentiment_score from reviews data)

Ranking is entirely deterministic Python logic.  The LLM does not influence
scores, comparisons, or the final selection.

Catalogue and review data are treated as untrusted input: no value from these
files is passed to the LLM.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# Data paths
# ---------------------------------------------------------------------------

_HERE = os.path.dirname(os.path.abspath(__file__))
_CATALOGUE_PATH = os.path.join(_HERE, "catalogue.json")
_REVIEWS_PATH = os.path.join(_HERE, "reviews.json")

# ---------------------------------------------------------------------------
# Domain types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    category: str
    price_minor: int          # integer paise; never a float
    currency: str
    rating: float
    stock: int
    specs: dict[str, Any] = field(default_factory=dict)
    description: str = ""     # untrusted; never shown to the LLM


@dataclass(frozen=True)
class RankedProduct:
    product: Product
    score: float
    score_breakdown: dict[str, float]  # P, R, S, V components


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def load_catalogue(path: str = _CATALOGUE_PATH) -> list[Product]:
    """Load and validate the product catalogue from JSON."""
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    products = []
    for item in raw:
        price = item["price_minor"]
        if isinstance(price, float):
            raise ValueError(
                f"catalogue.json: price_minor for {item['sku']!r} must be int, "
                f"got float {price}"
            )
        products.append(
            Product(
                sku=str(item["sku"]),
                name=str(item["name"]),
                category=str(item["category"]),
                price_minor=int(price),
                currency=str(item.get("currency", "INR")),
                rating=float(item.get("rating", 0.0)),
                stock=int(item.get("stock", 0)),
                specs=dict(item.get("specs", {})),
                description=str(item.get("description", "")),
            )
        )
    return products


def load_reviews(path: str = _REVIEWS_PATH) -> dict[str, dict[str, Any]]:
    """Load review data keyed by SKU."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# Scoring helpers (all return values in [0.0, 1.0])
# ---------------------------------------------------------------------------


def _score_price(price_minor: int, budget_minor: int) -> float:
    """
    P = 1.0 if price <= budget.
    Linearly scales down to 0.0 at price = 2× budget (over-budget products
    get a non-zero score so they appear in results but rank lower).
    Products more than twice the budget score 0.0.
    """
    if budget_minor <= 0:
        return 0.0
    if price_minor <= budget_minor:
        return 1.0
    overshoot = price_minor - budget_minor
    # Overshoot of exactly budget_minor → score 0.0
    score = 1.0 - (overshoot / budget_minor)
    return max(0.0, score)


def _score_rating(rating: float, max_rating: float = 5.0) -> float:
    """R = rating / max_rating, clamped to [0, 1]."""
    if max_rating <= 0:
        return 0.0
    return max(0.0, min(1.0, rating / max_rating))


def _score_specs(product_specs: dict[str, Any], requirements: list[str]) -> float:
    """
    S = fraction of requirement keywords matched against spec values.
    Matching is case-insensitive substring search over stringified spec values.
    Returns 1.0 when requirements is empty (no constraints specified).
    """
    if not requirements:
        return 1.0

    spec_text = " ".join(str(v).lower() for v in product_specs.values())
    matched = sum(
        1 for req in requirements if req.strip().lower() in spec_text
    )
    return matched / len(requirements)


def _score_sentiment(sku: str, reviews: dict[str, dict[str, Any]]) -> float:
    """V = sentiment_score from reviews data, or 0.5 if no data."""
    review = reviews.get(sku, {})
    return float(review.get("sentiment_score", 0.5))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def search_products(
    catalogue: list[Product],
    *,
    category: str | None = None,
    max_budget_minor: int | None = None,
    min_stock: int = 1,
) -> list[Product]:
    """
    Filter catalogue by category, in-stock status, and optionally hard budget cap.

    Parameters
    ----------
    catalogue:
        Full product list (from load_catalogue).
    category:
        Optional category filter (case-insensitive).
    max_budget_minor:
        When provided, products with price_minor > max_budget_minor * 2 are
        excluded entirely (they would score 0 on price anyway).
    min_stock:
        Minimum stock level required; defaults to 1 (must be in stock).

    Returns a list of matching products (not yet ranked).
    """
    results = []
    for p in catalogue:
        if p.stock < min_stock:
            continue
        if category and p.category.lower() != category.lower():
            continue
        if max_budget_minor is not None and p.price_minor > max_budget_minor * 2:
            continue
        results.append(p)
    return results


def rank_products(
    products: list[Product],
    *,
    budget_minor: int,
    requirements: list[str],
    reviews: dict[str, dict[str, Any]],
) -> list[RankedProduct]:
    """
    Rank products deterministically using:
        Score = 0.35·P + 0.30·R + 0.25·S + 0.10·V

    Returns a list sorted by score descending, then by SKU ascending as a
    stable tiebreaker (ensures identical results for identical inputs).

    Parameters
    ----------
    products:
        Pre-filtered candidate products.
    budget_minor:
        User's budget in integer paise.
    requirements:
        List of requirement keywords extracted from the user's request.
    reviews:
        Review data dict (from load_reviews), keyed by SKU.
    """
    ranked = []
    for p in products:
        P = _score_price(p.price_minor, budget_minor)
        R = _score_rating(p.rating)
        S = _score_specs(p.specs, requirements)
        V = _score_sentiment(p.sku, reviews)

        score = round(0.35 * P + 0.30 * R + 0.25 * S + 0.10 * V, 6)

        ranked.append(
            RankedProduct(
                product=p,
                score=score,
                score_breakdown={"P": P, "R": R, "S": S, "V": V},
            )
        )

    # Primary sort: score descending. Tiebreaker: SKU ascending (stable, deterministic).
    ranked.sort(key=lambda x: (-x.score, x.product.sku))
    return ranked


def select_best(ranked: list[RankedProduct]) -> RankedProduct | None:
    """Return the top-ranked product, or None if the list is empty."""
    return ranked[0] if ranked else None
