"""Static checks on hunting KQL before a person reviews it: what it reads, and what it must not contain.

Lexical, like the catalog check it builds on (app/detection/kql_schema.py): it works on the text with strings and
comments removed and never parses KQL, so it can't find a syntax error. It refuses what would let a query read
something the reviewer can't see named in it (another cluster or database, external data, plugins, a function saved
in the tenant, every table at once) and anything that is not one query. It is defence in depth, not the boundary:
the boundaries are the person's review, the hunting API being read-only, and the app's read-only permission.

A table is a name where a query, a subquery, a join or a union reads one; one that is neither in the catalog nor
defined by a `let` is an unknown table, whatever its case.

Known gaps: a tenant function with a lowercase name called with arguments looks like a KQL built-in, and so does any
name used as a table somewhere other than those positions (`(Name)` alone inside a function call, say).
"""

import re
from dataclasses import dataclass, field

from app.detection.kql_schema import TABLES, check_kql, strip
from app.text import invisible

# Functions Defender XDR advanced hunting provides itself (from the Microsoft Learn pages; not checked on a tenant).
DEFENDER_FUNCTIONS = frozenset({"FileProfile", "DeviceFromIP", "AssignedIPAddresses", "SeenBy"})

_OUTSIDE = "reads data from outside the tenant's tables"
_UNSEEN = "reads stored results a reviewer can't see"
_EVERYTHING = "reads every table; name the tables instead"
_DENIED_WORDS = {
    "externaldata": _OUTSIDE,
    "external_table": _OUTSIDE,
    "evaluate": "plugins can reach outside the tables a reviewer sees",
    "materialized_view": _UNSEEN,
    "stored_query_result": _UNSEEN,
    "search": _EVERYTHING,
    "find": _EVERYTHING,
    "fork": "returns several result tables, and the row cap bounds only one",
    "facet": "returns several result tables, and the row cap bounds only one",
}
_ELSEWHERE = "reaches another cluster, database or workspace"
_DENIED_CALLS = {
    **dict.fromkeys(("cluster", "database", "workspace", "app", "adx", "arg"), _ELSEWHERE),
    "table": "names a table in a string, which hides it from the checks",
}
_DOT_COMMAND = re.compile(r"(?:^|;)\s*\.\s*[A-Za-z]", re.MULTILINE)
_LET = re.compile(r"\s*let\s+([A-Za-z_]\w*)\s*=")
_ANY_LET = re.compile(r"\blet\s+([A-Za-z_]\w*)\s*=")
_LET_PARAMETERS = re.compile(r"\blet\s+[A-Za-z_]\w*\s*=\s*\(([^{;]*)\)\s*\{")  # let F = (T:(*), n:long) { ... }
_PARAMETER = re.compile(r"([A-Za-z_]\w*)\s*:")
_OPTIONS = r"(?:\s*[a-z][a-z.]*\s*=\s*\w+)*"  # kind=inner, hint.strategy=shuffle, withsource=T
_NAME = r"([A-Za-z_]\w*)"
_SUBQUERY_HEAD = re.compile(r"[({]\s*" + _NAME + r"\s*\|")  # (Name | ...) or { Name | ... }
_STATEMENT_HEAD = re.compile(r"\s*" + _NAME + r"\s*(?:\||$)")
_JOINED = re.compile(r"\b(?:join|lookup)\b" + _OPTIONS + r"\s*\(?\s*" + _NAME + r"(?!\s*[=(\w])")
_QUOTED_NAME = re.compile(r"\[\s*\"\"\s*\]")  # ['name'] or ["name"] once strings are stripped
_ASSIGNED = re.compile(r"\b([A-Za-z_]\w*)\s*=(?![=~])")
_DYNAMIC = re.compile(r"\bdynamic\s*\(")
_CALL = re.compile(r"(?<![\w.$])([A-Z_]\w*)\s*\(")
_IDENT = re.compile(r"(?<![\w.$])[A-Za-z_]\w*")
# Lowercase words that can stand where a table name does without being one.
_NOT_TABLES = frozenset({"true", "false", "null", "print", "range", "union"})


@dataclass
class KqlCheck:
    tables: list[str] = field(default_factory=list)  # catalog tables the query reads
    columns: list[str] = field(default_factory=list)  # their columns it names, in the order first used
    unknown_columns: list[str] = field(default_factory=list)  # the caller decides how serious these are
    errors: list[str] = field(default_factory=list)


def check_hunting_kql(kql: str) -> KqlCheck:
    """Every problem with the query text at once. Unknown columns are reported apart from the errors.

    The first four refusals return alone: past any of them the text can't be split into strings and code reliably."""
    kql = kql.replace("\r\n", "\n")
    hidden = sorted({f"U+{ord(char):04X}" for char in kql if invisible(char)})
    if hidden:
        return KqlCheck(errors=[f"a control or invisible character ({', '.join(hidden)}) is not allowed: "
                                "it can hide where a line or a comment ends"])
    if "```" in kql or "~~~" in kql:
        return KqlCheck(errors=["``` or ~~~ (a multi-line string) is not allowed anywhere, a comment included: "
                                "the checks can't see where it ends"])
    code = strip(kql)
    if '"' in code.replace('""', "") or "'" in code:
        return KqlCheck(errors=["an unterminated string: close every quote on the line it opens"])
    if not code.isascii():
        return KqlCheck(errors=["a non-ASCII character outside a string is not allowed: names and operators are ASCII"])
    if not code.strip():
        return KqlCheck(errors=["the query is empty"])

    errors: list[str] = []
    if _DOT_COMMAND.search(code):
        errors.append("a management command (a statement starting with '.') is not allowed")
    statements = _statements(code)
    if not statements[-1].strip():
        errors.append("end the query without a final ';' (the row cap is added after the last line)")
        statements = statements[:-1]
    lets = set(_ANY_LET.findall(code))  # wherever bound, a let function's body included
    for statement in statements[:-1]:
        if not _LET.match(statement) and not statement.lstrip().startswith("."):  # a dot command is already reported
            errors.append(f"only let statements may come before the query; found '{(statement.split() or [';'])[0]}'")

    for word, reason in _DENIED_WORDS.items():
        if re.search(rf"(?<![\w.$]){word}\b", code):
            errors.append(f"'{word}' is not allowed: {reason}")
    for name, reason in _DENIED_CALLS.items():
        if re.search(rf"\b{name}\s*\(", code):
            errors.append(f"'{name}(' is not allowed: {reason}")
    operands = _union_operands(code)
    if any("*" in operand for operand in operands if not operand.startswith("(")):
        errors.append("a wildcard in union (union * or Name*) is not allowed: name each table")
    if _quoted_names(code, lets):
        errors.append("a bracket-quoted name (['name']) is not allowed as a table or function: "
                      "write the table's name plainly so the checks can see it")
    for name in dict.fromkeys(match.group(1) for match in _CALL.finditer(code)):
        if name not in lets and name not in DEFENDER_FUNCTIONS:
            errors.append(
                f"'{name}(' calls a function that is neither a KQL built-in nor defined in this query: "
                "a function saved in the tenant is invisible to a reviewer"
            )

    schema = check_kql(kql)
    parameters = {name for match in _LET_PARAMETERS.finditer(code) for name in _PARAMETER.findall(match.group(1))}
    local = lets | parameters | _NOT_TABLES
    read_as_tables = [*schema.unknown_tables, *_table_positions(statements, code, operands)]
    schema.unknown_tables = [name for name in dict.fromkeys(read_as_tables) if name not in TABLES and name not in local]
    errors.extend(schema.table_errors)
    readable = set().union(*(TABLES[name] for name in schema.tables)) if schema.tables else set()
    columns = dict.fromkeys(match.group(0) for match in _IDENT.finditer(code) if match.group(0) in readable)
    unknown_columns = [name for name in schema.unknown_columns if name not in parameters and name not in schema.unknown_tables]
    return KqlCheck(tables=schema.tables, columns=list(columns), unknown_columns=unknown_columns, errors=errors)


def _statements(code: str) -> list[str]:
    """The text split at each ';' outside braces, so a let-defined function's body stays in its statement."""
    statements, start, depth = [], 0, 0
    for index, char in enumerate(code):
        if char == "{":
            depth += 1
        elif char == "}":
            depth = max(depth - 1, 0)
        elif char == ";" and depth == 0:
            statements.append(code[start:index])
            start = index + 1
    return [*statements, code[start:]]


def _table_positions(statements: list[str], code: str, union_operands: list[str]) -> list[str]:
    """Every name standing where a table is read: opening a statement or a let's value, opening a subquery, joined,
    or a union operand. check_kql finds the capitalised ones in some of these; this finds them whatever their case."""
    names = [match.group(1) for statement in statements
             if (match := _STATEMENT_HEAD.match(_LET.sub("", statement, count=1)))]
    names += [match.group(1) for match in _SUBQUERY_HEAD.finditer(code)]
    names += [match.group(1) for match in _JOINED.finditer(code)]
    names += [match.group(1) for operand in union_operands
              if (match := re.fullmatch(r"\(?\s*" + _NAME + r"\s*\)?", operand))]
    return names


def _union_operands(code: str) -> list[str]:
    """Each operand of each union, its options (kind=, withsource=, isfuzzy=) removed. Bracket depth is followed, so
    a pipe inside a parenthesised operand doesn't end the list."""
    operands: list[str] = []
    for match in re.finditer(r"\bunion\b", code):
        depth, start, index = 0, match.end(), match.end()
        while index < len(code):
            char = code[index]
            if char in "([{":
                depth += 1
            elif char in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and char in "|;":
                break
            elif depth == 0 and char == ",":
                operands.append(code[start:index])
                start = index + 1
            index += 1
        operands.append(code[start:index])
    return [re.sub(r"^" + _OPTIONS, "", operand).strip() for operand in operands]


def _quoted_names(code: str, lets: set[str]) -> bool:
    """Whether a ['name'] stands anywhere but as an index into a value (Column["key"], f(x)["key"], a["b"]["c"]) or
    inside a dynamic(...) literal. Elsewhere it names a table or a function the checks can't read."""
    spans = [(match.end(), _closing(code, match.end())) for match in _DYNAMIC.finditer(code)]
    indexable = lets | {match.group(1) for match in _ASSIGNED.finditer(code)}
    for match in _QUOTED_NAME.finditer(code):
        if any(start <= match.start() < end for start, end in spans):
            continue
        before = code[: match.start()]
        if before.endswith((")", "]")):
            continue
        owner = re.search(r"[A-Za-z_]\w*$", before)
        if owner is None or not (owner.group(0)[0].isupper() or owner.group(0) in indexable):
            return True
    return False


def _closing(code: str, index: int) -> int:
    """The position just past the parenthesis that closes the one opened before `index`."""
    depth = 1
    while index < len(code) and depth:
        depth += {"(": 1, ")": -1}.get(code[index], 0)
        index += 1
    return index
