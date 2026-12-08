"""app.workflows imports app/hunting/saved.py (its registry serves saved hunting queries), so neither that module nor
document.py may reach app.workflows, directly or through another app module: that would be an import cycle."""

import ast
from pathlib import Path

APP = Path(__file__).parent.parent / "app"


def _app_imports(module: str) -> set[str]:
    path = APP.parent / (module.replace(".", "/") + ".py")
    if not path.exists():
        path = APP.parent / module.replace(".", "/") / "__init__.py"
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module)
    return {name for name in found if name == "app" or name.startswith("app.")}


def _reachable(start: str) -> set[str]:
    seen, todo = set(), [start]
    while todo:
        module = todo.pop()
        if module not in seen:
            seen.add(module)
            todo.extend(_app_imports(module))
    return seen


def test_the_hunting_documents_and_saved_queries_never_reach_app_workflows():
    for start in ("app.hunting.document", "app.hunting.saved", "app.hunting.reads", "app.hunting.inputs"):
        reached = _reachable(start)
        assert not {module for module in reached if module.startswith("app.workflows")}, (start, sorted(reached))
