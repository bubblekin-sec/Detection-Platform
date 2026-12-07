"""Making what a security platform returns safe to store in a step's output and to show a model: every string
without control or invisible characters and cut short, nested values as their JSON text, non-finite numbers as
nothing. Used by saved hunting queries (saved.py) and the platform read tools (reads.py). Tenant data is untrusted:
any string in it may have been written by an attacker.
"""

import json
import math
from typing import Any

from app.text import without_invisible

MAX_CELL_CHARS = 2000
MAX_OUTPUT_CHARS = 1_000_000  # of names and text across all rows: the output is stored whole and shown to later steps
MAX_ERROR_CHARS = 500


def clean_text(value: str) -> str:
    return without_invisible(value)


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def clean_name(value: str) -> str:
    return clean_text(value)[:200] or "column"


def clean_cell(value: Any, limit: int = MAX_CELL_CHARS) -> Any:
    """Text cleaned and cut to `limit`; anything nested as its JSON text, cut the same way; a number JSON can't hold
    as nothing."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict | list | tuple):
        value = json.dumps(value, default=str, ensure_ascii=False)
    return cut(clean_text(str(value)), limit)


def size(value: Any) -> int:
    """About how many characters a cleaned value adds to an output, for MAX_OUTPUT_CHARS."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(len(str(key)) + size(item) for key, item in value.items())
    if isinstance(value, list | tuple):
        return sum(size(item) for item in value) + len(value)
    return 8
