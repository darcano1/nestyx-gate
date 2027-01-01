"""Deployment workflows: steps written by an administrator, values chosen by an agent.

The agent never contributes shell text. Parameter values must match a pattern and
reach the script as quoted shell variables, not by textual substitution.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..common.errors import GateError
from ..common.remote import clean_path, quote
from .db import Row

DEFAULT_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._/@:+-]{0,127}"
_NAME = r"^[A-Za-z][A-Za-z0-9_]{0,39}$"


class Parameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=_NAME)
    description: str = Field("", max_length=300)
    pattern: str = Field(DEFAULT_PATTERN, max_length=300)
    default: str | None = Field(None, max_length=1000)

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error:
            raise ValueError("The pattern is not a valid regular expression.") from None
        return value


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    command: str = Field(min_length=1, max_length=20000)
    continue_on_error: bool = False


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    description: str = Field("", max_length=2000)
    directory: str | None = Field(None, max_length=1000)
    parameters: list[Parameter] = Field(default_factory=list, max_length=20)
    steps: list[Step] = Field(min_length=1, max_length=50)
    timeout: int = Field(1800, ge=10, le=172800)
    server_ids: list[str] = Field(default_factory=list, max_length=500)

    @field_validator("directory")
    @classmethod
    def _directory(cls, value: str | None) -> str | None:
        if not value:
            return None
        path = clean_path(value)
        if path is None:
            raise ValueError("The directory must be an absolute path.")
        return path

    @model_validator(mode="after")
    def _unique(self) -> WorkflowInput:
        names = [p.name.lower() for p in self.parameters]
        if len(set(names)) != len(names):
            raise ValueError("Parameter names must be unique.")
        for parameter in self.parameters:
            if parameter.default is not None and not re.fullmatch(parameter.pattern, parameter.default):
                raise ValueError(f"The default of '{parameter.name}' does not match its pattern.")
        return self


def resolve_parameters(workflow: Row, given: dict[str, Any]) -> dict[str, str]:
    values: dict[str, str] = {}
    known = {p["name"] for p in workflow["parameters"]}
    unknown = set(given) - known
    if unknown:
        raise GateError("invalid_argument", f"Unknown parameter: {', '.join(sorted(unknown))[:100]}.", 422)
    for parameter in workflow["parameters"]:
        name = parameter["name"]
        value = given.get(name, parameter["default"])
        if value is None:
            raise GateError("invalid_argument", f"The parameter '{name}' is required.", 422)
        text = str(value)
        if len(text) > 1000 or "\n" in text or "\x00" in text or not re.fullmatch(parameter["pattern"], text):
            raise GateError("invalid_argument", f"The parameter '{name}' does not match its pattern.", 422)
        values[name] = text
    return values


def render_workflow(workflow: Row, given: dict[str, Any]) -> str:
    """A POSIX script. Values are visible to the steps as ``$PARAM_NAME``."""
    values = resolve_parameters(workflow, given)
    lines = [
        f"PARAM_{name.upper()}={quote(value)}; export PARAM_{name.upper()}" for name, value in values.items()
    ]
    total = len(workflow["steps"])
    for number, step in enumerate(workflow["steps"], 1):
        label = quote(f"==> [{number}/{total}] {step['name']}")
        failure = quote(f"==> [{number}/{total}] failed with exit code")
        lines += [
            f"printf '%s\\n' {label}",
            # A child shell per step: 'cd' or 'exit' in one step cannot affect the next.
            f"sh -e -c {quote(step['command'])}",
            # Not "status": zsh has a read-only variable of that name.
            "code=$?",
            f'if [ "$code" -ne 0 ]; then printf \'%s %s\\n\' {failure} "$code"; '
            + ("fi" if step["continue_on_error"] else 'exit "$code"; fi'),
        ]
    lines.append("printf '%s\\n' '==> workflow finished'")
    return "\n".join(lines)
