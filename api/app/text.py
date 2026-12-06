"""Characters a saved document must not hold and a returned string loses, shared by data and hunting queries."""

import unicodedata
from typing import Any

# Control and format characters, line and paragraph separators, and lone surrogates (which JSONB refuses).
INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})


def invisible(char: str) -> bool:
    """A character that can hide where a line or a comment ends, or can't be stored. Newline and tab are visible."""
    return char not in "\n\t" and unicodedata.category(char) in INVISIBLE_CATEGORIES


def without_invisible(value: str) -> str:
    return "".join(char for char in value if not invisible(char))


def lone_surrogates(document: Any, path: str = "") -> list[str]:
    """`path: message` for every string, key or value, holding half a surrogate pair. JSON can spell one
    (`"\\ud800"`) and Python reads it, but it can't be encoded or stored, so a save would fail with a server error.
    The path is cleaned, so the message itself can be sent back."""
    problems: list[str] = []
    if isinstance(document, str):
        if any(unicodedata.category(char) == "Cs" for char in document):
            problems.append(f"{path or 'document'}: holds half of a surrogate pair, which is not a character")
    elif isinstance(document, dict):
        for key, value in document.items():
            child = f"{path}.{without_invisible(str(key))}" if path else without_invisible(str(key))
            if isinstance(key, str) and any(unicodedata.category(char) == "Cs" for char in key):
                problems.append(f"{child}: the name holds half of a surrogate pair, which is not a character")
            problems.extend(lone_surrogates(value, child))
    elif isinstance(document, list):
        for index, value in enumerate(document):
            problems.extend(lone_surrogates(value, f"{path}.{index}" if path else str(index)))
    return problems
