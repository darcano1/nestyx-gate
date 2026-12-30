"""Rules from ARCHITECTURE.md that a refactoring could silently break."""

from __future__ import annotations

import ast
import inspect
import re
import subprocess
import sys
from pathlib import Path

import pytest

import nestyx_gate

PACKAGE = Path(nestyx_gate.__file__).parent


def modules(part: str) -> list[Path]:
    found = sorted((PACKAGE / part).rglob("*.py"))
    assert found
    return found


def imports(path: Path) -> set[str]:
    """Absolute names of everything a module imports, also inside functions."""
    names: set[str] = set()
    base = ("nestyx_gate", *path.relative_to(PACKAGE).parent.parts)
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            prefix = base[: len(base) - node.level + 1] if node.level else ()
            module = ".".join([*prefix, *([node.module] if node.module else [])])
            names |= {module, *(f"{module}.{alias.name}" for alias in node.names)}
    return names


@pytest.mark.parametrize(
    ("part", "forbidden"),
    [
        ("mcp", r"nestyx_gate\.(control|executor|netd|admin)"),
        ("control", r"nestyx_gate\.(executor|netd|mcp|admin)"),
        ("executor", r"nestyx_gate\.(control|netd|mcp|admin)"),
        ("netd", r"nestyx_gate\.(control|executor|mcp|common|admin)"),
        ("common", r"nestyx_gate\.(control|executor|mcp|netd|admin)"),
    ],
)
def test_components_do_not_import_each_other(part: str, forbidden: str) -> None:
    for path in modules(part):
        crossing = {name for name in imports(path) if re.match(forbidden, name)}
        assert not crossing, f"{path.name} imports {crossing}"


def test_requests_are_handled_on_the_database_thread() -> None:
    """FastAPI moves plain functions to a thread pool, where the database must not be used."""
    from fastapi.dependencies.models import Dependant
    from fastapi.routing import APIRoute

    from nestyx_gate.control.api import access, accounts, inventory, operations

    def calls(dependant: Dependant) -> set[object]:
        return {dependant.call} | {c for d in dependant.dependencies for c in calls(d)}

    routes = [r for m in (access, accounts, inventory, operations) for r in m.router.routes]
    assert len(routes) > 50
    for route in routes:
        assert isinstance(route, APIRoute)
        for call in calls(route.dependant):
            assert inspect.iscoroutinefunction(call), f"{route.path}: {call}"


def test_privileged_helper_uses_the_standard_library_only() -> None:
    for path in modules("netd"):
        outside = {
            name.split(".")[0]
            for name in imports(path)
            if name.split(".")[0] not in sys.stdlib_module_names and not name.startswith("nestyx_gate.netd")
        }
        assert not outside, f"{path.name} imports {outside}"


def test_starting_netd_loads_no_third_party_code() -> None:
    script = (
        "import sys; from nestyx_gate import cli; from nestyx_gate.netd import server;"
        "print([m for m in sys.modules if m.split('.')[0] in"
        " ('asyncssh','cryptography','pydantic','fastapi','uvicorn','mcp','dns','argon2')])"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"


def test_no_local_shell() -> None:
    for path in PACKAGE.rglob("*.py"):
        source = path.read_text()
        assert not re.search(r"shell\s*=\s*True|os\.system\(|os\.popen\(", source), path.name


def test_executor_has_no_method_that_returns_a_secret() -> None:
    source = (PACKAGE / "executor" / "service.py").read_text()
    methods = set(re.findall(r'@method\("(secret\.[a-z_]+)"', source))
    assert methods == {"secret.put", "secret.generate_key", "secret.delete", "secret.describe"}


def test_dashboard_answers_have_no_secret_fields() -> None:
    from nestyx_gate.control import schemas

    secret = re.compile(r"password|private|passphrase|preshared|secret|hash", re.IGNORECASE)
    for name, model in vars(schemas).items():
        if isinstance(model, type) and issubclass(model, schemas.BaseModel):
            request = issubclass(model, schemas.In | schemas.SecretIn)
            if not request:
                exposed = {field for field in model.model_fields if secret.search(field)}
                assert not exposed, f"{name} exposes {exposed}"


def test_every_route_checks_the_caller() -> None:
    from fastapi.routing import APIRoute

    from nestyx_gate.control.api import access, accounts, deps, inventory, operations

    public = {"/api/setup", "/api/auth/login"}
    for module in (access, accounts, inventory, operations):
        for route in module.router.routes:
            assert isinstance(route, APIRoute)
            if route.path in public:
                continue
            pending, calls = [route.dependant], set()
            while pending:
                item = pending.pop()
                calls.add(item.call)
                pending += item.dependencies
            assert deps.current_session in calls, f"{route.methods} {route.path} is public"
            if route.methods - {"GET"}:
                own_account = route.path.startswith("/api/auth/")
                checked = any("_role" in getattr(c, "__qualname__", "") for c in calls)
                assert checked or own_account, f"{route.methods} {route.path} has no role"


def test_tool_contract() -> None:
    from nestyx_gate.common.tools import INSTRUCTIONS, TOOLS, input_schema

    assert len(INSTRUCTIONS) < 2000
    for name, tool in TOOLS.items():
        schema = input_schema(tool)
        assert schema["additionalProperties"] is False, name
        assert tool.description and len(tool.description) < 400
        assert not (tool.read_only and tool.destructive)
        text = str(schema).lower()
        for word in ("password", "private_key", "passphrase", "token"):
            assert word not in text, f"{name} asks for {word}"
