"""Errors that may cross a process boundary.

Only :class:`GateError` carries text to another process, an administrator or an
agent. Everything else is logged locally and reported as ``internal_error`` so
that exception messages can never leak a path, a key or a password.
"""

from __future__ import annotations


class GateError(Exception):
    """A failure with a stable code and a message that is safe to show."""

    def __init__(self, code: str, message: str, status: int = 400, **details: object) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details

    def as_dict(self) -> dict[str, object]:
        body: dict[str, object] = {"code": self.code, "message": self.message, "status": self.status}
        if self.details:
            body["details"] = self.details
        return body


def not_found(kind: str) -> GateError:
    return GateError("not_found", f"No such {kind}, or you have no access to it.", 404)


def denied(message: str, code: str = "forbidden") -> GateError:
    return GateError(code, message, 403)


INTERNAL = GateError("internal_error", "Internal error. Details are in the gateway journal.", 500)
