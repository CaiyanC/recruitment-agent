from __future__ import annotations

import json
from typing import Any, TypeVar

T = TypeVar("T")


def safe_json_loads(value: str | None, default: T) -> dict[str, Any] | list[Any] | T:
    if not value:
        return default
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default
    return parsed


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def clamp_int(value: Any, minimum: int = 0, maximum: int = 100, default: int = 0) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))
