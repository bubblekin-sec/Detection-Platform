"""Static checks on hunting XQL before a person reviews it: what it reads, and what it must not contain (assistant
authoring increment 7.6).

Lexical, like app/hunting/kql_check.py, with the same result shape, and more cautious: XQL's reference couldn't be
read, so its grammar here is from memory and from the built-in queries of Palo Alto's XSOAR module, and every rule is
a tenant-only check. Stages are an allowlist, not a denylist. Refused with a reason of their own: `target` (writes a
dataset), `call` (runs a saved query the reviewer can't see), `config` (`config timeframe` would override the lookback
the platform is sent) and `datamodel` (XDM's dotted names, which these checks can't read yet). Any other stage these
checks don't know is refused too.

The text rules keep XSIAM and the checks agreeing on where a string or comment ends: strings are double-quoted on one
line, where a backslash takes the next character with it, and `\\"`, a backslash ending a line and two strings side
by side (so three quotes in a row too) are refused; comments run from `//` to the end of the line; block comments, backticks, single
quotes outside a string, non-ASCII outside a string and control or invisible characters are refused. One query,
starting with `dataset` or `preset`, and no `;`. A denied word is refused anywhere in the code but as a key after
`->`, so a field of that name can't be read.

Datasets are read from `dataset = name`, `dataset in (a, b)`, `preset = name` and `union name`; one the catalog
(app/hunting/xql_catalog.py) doesn't have is an error, and so is any other way of naming one (`dataset = a, b`, a
`join` or `union` subquery that doesn't start with `dataset` or `preset`). Fields are XQL's lowercase names: a
lowercase word that is not a keyword, a function (followed by `(`), a name after `.` or `->`, a dataset, or an alias
the query has made by then (`as x`, an `alter` assignment). Uppercase words (`PROCESS`, `ENUM.FILE`) are values, so a
field whose name starts with a capital is never reported, and a field in a joined subquery is checked against every
dataset the query reads. Defence in depth, never the boundary.
"""

import re
from dataclasses import dataclass, field

from app.hunting.xql_catalog import DATASETS, PRESETS
from app.text import invisible

STAGES = frozenset({"dataset", "preset", "filter", "fields", "alter", "comp", "sort", "limit", "dedup", "join",
                    "union", "bin", "top", "arrayexpand", "windowcomp", "replacenull"})
_DENIED = {
    "target": "writes its results to a dataset",
    "call": "runs a query saved in the tenant, which a reviewer can't see",
    "config": "can change the query's settings, its timeframe among them, after the lookback is sent",
    "datamodel": "data model queries (XDM) can't be checked yet; query a dataset",
}
# Words that are part of XQL's syntax, not fields (from memory)
_KEYWORDS = STAGES | frozenset({
    "and", "or", "not", "in", "contains", "incidr", "like", "by", "as", "asc", "desc", "type", "inner", "left",
    "right", "cross", "true", "false", "null", "span", "timeshift", "conflict_strategy", "both", "first",
})
_WORD = re.compile(r"(?<![\w.$])[A-Za-z_]\w*")
_STAGE = re.compile(r"(?:^|\|)\s*([A-Za-z_]\w*)")
_DATASET = re.compile(r"\b(dataset|preset)\s*=\s*([\w*]*)", re.IGNORECASE)
_DATASET_IN = re.compile(r"\bdataset\s+in\s*\(([^)]*)\)", re.IGNORECASE)
_UNION = re.compile(r"\|\s*union\s+([\w*]+)", re.IGNORECASE)
_ALIAS = re.compile(r"\bas\s+([A-Za-z_]\w*)", re.IGNORECASE)
_ALTER = re.compile(r"\|\s*alter\b([^|]*)", re.IGNORECASE)
_ASSIGNED = re.compile(r"(?:^|,)\s*([A-Za-z_]\w*)\s*=(?!=)")
_PLAIN = re.compile(r"[A-Za-z_]\w*")
_DATASET_LIST = re.compile(r"\b(?:dataset|preset)\s*=\s*[\w*]*\s*,", re.IGNORECASE)
_SUBQUERY_OPEN = re.compile(r"\|\s*(?:join\b[^|(]*|union\s*)\(", re.IGNORECASE)
_SOURCE = re.compile(r"\s*(?:dataset|preset)\b", re.IGNORECASE)


@dataclass
class XqlCheck:
    tables: list[str] = field(default_factory=list)  # datasets (and presets) the query reads
    columns: list[str] = field(default_factory=list)  # their fields it names, in the order first used
    unknown_columns: list[str] = field(default_factory=list)  # the caller decides how serious these are
    errors: list[str] = field(default_factory=list)


def check_hunting_xql(xql: str) -> XqlCheck:
    """Every problem with the query text at once. Unknown fields are reported apart from the errors.

    A problem with the text itself returns alone: past it the text can't be split into strings and code reliably."""
    xql = xql.replace("\r\n", "\n")
    hidden = sorted({f"U+{ord(char):04X}" for char in xql if invisible(char)})
    if hidden:
        return XqlCheck(errors=[f"a control or invisible character ({', '.join(hidden)}) is not allowed: "
                                "it can hide where a line or a comment ends"])
    code, problem = _strip(xql)
    if problem:
        return XqlCheck(errors=[problem])
    if not code.strip():
        return XqlCheck(errors=["the query is empty"])

    errors: list[str] = []
    if ";" in code:
        errors.append("';' is not allowed: one query only")
    if not _balanced(code):
        errors.append("unbalanced parentheses: close every '(' so the row cap added after the last line applies to "
                      "the whole query")
    first = re.match(r"\s*([A-Za-z_]\w*)", code)
    if first is None or first.group(1).lower() not in ("dataset", "preset"):
        errors.append("the query must start with 'dataset' or 'preset'")
    stages = [match.group(1) for match in _STAGE.finditer(code)]  # a subquery's later stages follow a '|' too
    for word, reason in _DENIED.items():  # anywhere but as a key after '->', which no stage follows
        if any(not code[:match.start()].rstrip().endswith("->")
               for match in re.finditer(rf"(?<![\w.$]){word}\b", code, re.IGNORECASE)):
            errors.append(f"'{word}' is not allowed: {reason}")
    unknown_stages = [name for name in dict.fromkeys(stage.lower() for stage in stages)
                      if name not in STAGES and name not in _DENIED]
    errors.extend(f"'{name}' is not a stage these checks know; use one of: {', '.join(sorted(STAGES))}"
                  for name in unknown_stages)

    named = _datasets(code)
    if any("*" in name for name in named) or any(not name for name in named):
        errors.append("name each dataset plainly: a wildcard or a quoted name hides what is read")
    if _DATASET_LIST.search(code):
        errors.append("name one dataset after 'dataset =' or 'preset ='; read several with 'dataset in (a, b)'")
    if any(not _SOURCE.match(code, match.end()) for match in _SUBQUERY_OPEN.finditer(code)):
        errors.append("a join or union subquery must start with 'dataset' or 'preset', so the checks see what it reads")
    named = [name for name in named if name and "*" not in name]
    unknown = [name for name in named if name not in DATASETS and name not in PRESETS]
    if unknown:
        errors.append(f"Unknown XSIAM datasets: {', '.join(unknown)}.")
    tables = [name for name in named if name in DATASETS or name in PRESETS]

    readable = set().union(*(DATASETS[name] if name in DATASETS else PRESETS[name] for name in tables))
    aliases: dict[str, int] = {}  # each alias the query makes, from where it is made
    for match in _ALIAS.finditer(code):
        aliases.setdefault(match.group(1), match.start(1))
    for alter in _ALTER.finditer(code):
        for match in _ASSIGNED.finditer(alter.group(1)):
            aliases.setdefault(match.group(1), alter.start(1) + match.start(1))
    words = dict.fromkeys(
        match.group(0) for match in _WORD.finditer(code)
        if match.group(0)[0].islower() or match.group(0)[0] == "_"
        if not code[match.end():].lstrip().startswith("(")
        and not code[:match.start()].rstrip().endswith("->")
        and match.start() < aliases.get(match.group(0), len(code)))
    fields = [word for word in words if word.lower() not in _KEYWORDS and word not in named and word not in _DENIED]
    columns = [word for word in fields if word in readable]
    unknown_columns = [word for word in fields if word not in readable] if tables else []
    return XqlCheck(tables=tables, columns=columns, unknown_columns=unknown_columns, errors=errors)


def _strip(xql: str) -> tuple[str, str | None]:
    """The text with each string's contents removed (`""` stays) and comments dropped; or the problem that stops it
    from being split reliably."""
    out: list[str] = []
    index = 0
    while index < len(xql):
        char = xql[index]
        if char == '"':
            end = index + 1
            while True:
                if end >= len(xql) or xql[end] == "\n":
                    return "", "an unterminated string: close every quote on the line it opens"
                if xql[end] == "\\":
                    if xql[end + 1:end + 2] == '"':
                        return "", '\\" in a string is not allowed: XSIAM and these checks could disagree about where ' \
                                   "it ends"
                    if xql[end + 1:end + 2] in ("\n", ""):
                        return "", "a backslash at the end of a line is not allowed: a string stays on one line"
                    end += 2
                    continue
                if xql[end] == '"':
                    break
                end += 1
            if xql[end + 1:end + 2] == '"':
                return "", ('two strings side by side ("" "" or """) are not allowed: XSIAM and these checks could '
                            "disagree about where they end")
            out.append('""')
            index = end + 1
        elif xql.startswith("//", index):
            newline = xql.find("\n", index)
            index = len(xql) if newline < 0 else newline
        elif xql.startswith("/*", index):
            return "", "a block comment (/* */) is not allowed: write // comments"
        elif char == "`":
            return "", "a backtick is not allowed: XQL strings here are double-quoted"
        elif char == "'":
            return "", "a single quote is not allowed outside a string: write strings in double quotes"
        elif not char.isascii():
            return "", "a non-ASCII character outside a string is not allowed: names and operators are ASCII"
        else:
            out.append(char)
            index += 1
    return "".join(out), None


def _balanced(code: str) -> bool:
    depth = 0
    for char in code:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth < 0:
            return False
    return depth == 0


def _datasets(code: str) -> list[str]:
    """Every dataset or preset named, in the order written, once each. A wildcard is kept as written and a quoted or
    missing name becomes empty, for the caller to report."""
    found = [(match.start(), match.group(2)) for match in _DATASET.finditer(code)]
    found += [(match.start(), part.strip()) for match in _DATASET_IN.finditer(code)
              for part in match.group(1).split(",")]
    found += [(match.start(), match.group(1)) for match in _UNION.finditer(code)]
    names = [name if _PLAIN.fullmatch(name) or "*" in name else "" for _, name in sorted(found, key=lambda x: x[0])]
    return list(dict.fromkeys(names))
