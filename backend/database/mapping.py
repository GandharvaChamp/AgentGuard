from __future__ import annotations

from datetime import datetime
from typing import Any, TypeVar

from pydantic import BaseModel

from database.models import as_utc

M = TypeVar("M", bound=BaseModel)


def to_model(model_cls: type[M], obj: Any) -> M:
    """Build a generated API model from an ORM row by field name (datetimes are normalised to aware UTC)."""
    data = {}
    for name in model_cls.model_fields:
        value = getattr(obj, name, None)
        data[name] = as_utc(value) if isinstance(value, datetime) else value
    return model_cls.model_validate(data)
