"""Finding quotes in a text the way evidence is verified: case-insensitive, whitespace collapsed, with offsets in
UTF-16 code units (what browser string indexes use). Shared by the detection pipeline and the workflow engine."""


class FoldedText:
    """A case-folded copy of a text plus a map from each folded character back to its original index.

    Case-folding can lengthen a string ("ß" -> "ss"), so matching on the folded copy and mapping back is the only way
    to report offsets that agree with what case-insensitive matching found. With `collapse_whitespace`, runs of
    whitespace become one space (how evidence quotes are verified). Build once per text, then query many times.
    """

    def __init__(self, text: str, *, collapse_whitespace: bool = False) -> None:
        self.text = text
        folded = text.casefold()
        if not collapse_whitespace and len(folded) == len(text):
            # casefold never shortens a character, so equal length means every character maps to itself.
            self.folded, self._origin = folded, None
            return
        chars: list[str] = []
        origin: list[int] = []
        previous_space = False
        for index, char in enumerate(text):
            if collapse_whitespace and char.isspace():
                if not previous_space and chars:
                    chars.append(" ")
                    origin.append(index)
                previous_space = True
                continue
            previous_space = False
            for piece in char.casefold():
                chars.append(piece)
                origin.append(index)
        self.folded, self._origin = "".join(chars), origin

    def original(self, start: int, end: int) -> tuple[int, int]:
        """Original code-point range covering folded range [start, end); a split expansion rounds outward."""
        if self._origin is None:
            return start, end
        return self._origin[start], self._origin[end - 1] + 1

    def find(self, quote: str) -> tuple[int, int] | None:
        """UTF-16 offsets of a quote (whitespace collapsed, case-insensitive) in the original text, or None."""
        needle = " ".join(quote.split()).casefold()
        position = self.folded.find(needle) if needle else -1
        if position < 0:
            return None
        start, end = self.original(position, position + len(needle))
        return tuple(utf16_offsets(self.text, [start, end]))  # type: ignore[return-value]


def utf16_offsets(text: str, indices: list[int]) -> list[int]:
    """Map sorted Python string indices (code points) to UTF-16 code-unit offsets."""
    result, units, position = [], 0, 0
    for index in indices:
        while position < index:
            units += 2 if ord(text[position]) > 0xFFFF else 1
            position += 1
        result.append(units)
    return result


def escape_markup(text: str) -> str:
    """How text reaches a model inside <input> tags: "&" first, so text already holding "&lt;" survives the round
    trip, then "<", so the data can't close the tag."""
    return text.replace("&", "&amp;").replace("<", "&lt;")


def unescape_markup(text: str) -> str:
    """Undo escape_markup on text a model copied from its input (a quote, for example)."""
    return text.replace("&lt;", "<").replace("&amp;", "&")
