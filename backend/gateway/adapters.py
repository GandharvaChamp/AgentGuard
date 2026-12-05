"""Controlled tool adapters. The agent never calls these directly: only the gateway does, after authorization.

These are SIMULATED tools so the demo works with no external dependency. Real adapters (Olostep, Crustdata) register
themselves here the same way. Tool output is untrusted data and is size-capped before it leaves the gateway.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

MAX_RESULT_BYTES = 20_000
Adapter = Callable[[str, "str | None", "dict[str, Any]"], "dict[str, Any]"]


class ToolError(Exception):
    """A tool failed or rejected its input. The message is shown to the caller, so keep it free of secrets."""


_CATALOG = [
    {"sku": "LAP-1", "name": "Aero 14 Laptop", "price_minor": 5_499_900, "rating": 4.4},
    {"sku": "LAP-2", "name": "Zen 15 Laptop", "price_minor": 5_999_900, "rating": 4.1},
    {"sku": "LAP-3", "name": "Pro 16 Laptop", "price_minor": 8_999_900, "rating": 4.7},
    {"sku": "MOU-1", "name": "Wireless Mouse", "price_minor": 129_900, "rating": 4.2},
]
_REVIEWS = {
    "LAP-1": [{"stars": 5, "text": "Fast and light."}, {"stars": 4, "text": "Battery could be better."}],
    "LAP-2": [{"stars": 4, "text": "Good screen."}],
    "LAP-3": [{"stars": 5, "text": "Great for work."}],
    "MOU-1": [{"stars": 4, "text": "Does the job."}],
}


def product_search(action: str, resource: str | None, params: dict[str, Any]) -> dict[str, Any]:
    if action != "query":
        raise ToolError("product_search supports only the 'query' action")
    q = str(params.get("query", ""))[:200].lower()
    words = [w for w in q.split() if w.isalpha()]
    items = [p for p in _CATALOG if not words or any(w in p["name"].lower() for w in words)]
    return {"items": items[:10]}


def reviews(action: str, resource: str | None, params: dict[str, Any]) -> dict[str, Any]:
    if action != "read":
        raise ToolError("reviews supports only the 'read' action")
    if resource not in _REVIEWS:
        raise ToolError("Unknown product")
    return {"sku": resource, "reviews": _REVIEWS[resource]}


def cart(action: str, resource: str | None, params: dict[str, Any]) -> dict[str, Any]:
    if action != "add":
        raise ToolError("cart supports only the 'add' action")
    if resource not in _REVIEWS:
        raise ToolError("Unknown product")
    qty = params.get("quantity", 1)
    if not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= 10:
        raise ToolError("quantity must be an integer from 1 to 10")
    return {"cart": {"sku": resource, "quantity": qty, "status": "added"}}


REGISTRY: dict[str, Adapter] = {"product_search": product_search, "reviews": reviews, "cart": cart}


def cap_result(result: dict[str, Any]) -> dict[str, Any]:
    size = len(json.dumps(result, default=str).encode("utf-8"))
    if size > MAX_RESULT_BYTES:
        return {"truncated": True, "note": "Tool output exceeded the size limit and was dropped", "bytes": size}
    return result


def run_tool(tool: str, action: str, resource: str | None, params: dict[str, Any]) -> dict[str, Any]:
    adapter = REGISTRY.get(tool)
    if adapter is None:
        raise ToolError("No adapter is registered for this tool")
    return cap_result(adapter(action, resource, params))
