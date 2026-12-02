"""The package stays liftable: no imports from its host, and its published files match the code."""

import ast
import sys
from pathlib import Path

from workflow_engine import generate

PACKAGE = Path(__file__).parent.parent
# Everything the engine may import besides the standard library and itself. A new entry is a new dependency every
# host must accept, so add one deliberately.
THIRD_PARTY = {"pydantic", "sqlalchemy"}
TEST_ONLY = {"pytest"}


def imported_roots(path: Path) -> set[str]:
    roots = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_the_engine_imports_only_the_standard_library_pydantic_sqlalchemy_and_itself():
    offenders = {}
    for path in PACKAGE.rglob("*.py"):
        allowed = set(sys.stdlib_module_names) | THIRD_PARTY | {"workflow_engine"}
        if "tests" in path.relative_to(PACKAGE).parts:
            allowed |= TEST_ONLY
        outside = imported_roots(path) - allowed
        if outside:
            offenders[str(path.relative_to(PACKAGE))] = sorted(outside)

    assert offenders == {}


def test_the_sql_server_script_uses_nvarchar_max_not_the_deprecated_ntext():
    script = generate.ddl("mssql")

    assert "NTEXT" not in script
    assert "error NVARCHAR(max) NULL" in script


def test_published_schema_and_sql_scripts_match_the_code():
    stale = [
        str(path.relative_to(PACKAGE)) for path, content in generate.published().items()
        if not path.exists() or path.read_text(encoding="utf-8") != content
    ]

    assert stale == [], "Regenerate with `uv run python -m workflow_engine.generate` (in api/)."
