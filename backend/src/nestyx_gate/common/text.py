"""Making remote output safe to hand to a model, a log or a browser.

Two independent steps:

* :func:`sanitize` removes terminal escapes and invisible Unicode that could
  hide instructions from a human reviewer or drive a terminal.
* :class:`Redactor` sanitises a stream, then masks known secret values and common
  credential formats. It is a safety net against accidents, not a barrier against
  exfiltration.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

MASK = "[REDACTED]"

_ESCAPES = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"  # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"  # OSC, including hyperlinks and title changes
    r"|\x1b[PX^_][^\x1b]*(?:\x1b\\)?"  # DCS, SOS, PM, APC
    r"|\x1b[ -/]*[0-~]"  # two-character sequences
    r"|[\x80-\x9f]"  # C1 controls
)
_UNFINISHED = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*|[PX^_][^\x1b]*|[ -/]*)?$")
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INVISIBLE = re.compile(
    "[\u00ad\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f"
    "\ufeff\ufff9-\ufffb\U000e0000-\U000e0fff]"
)


def sanitize(text: str) -> str:
    text = _ESCAPES.sub("", text).replace("\r\n", "\n")
    return _INVISIBLE.sub("", _CONTROLS.sub("", text))


_PEM_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_PEM_END = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY-----")

# (pattern, replacement). Each keeps enough context to stay understandable.
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}\b"), MASK),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"), MASK),
    (re.compile(r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}"), MASK),
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"), MASK),
    (re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}\b"), MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), MASK),
    (re.compile(r"\bngt_[0-9a-f]{12}_[A-Za-z0-9_-]{20,}"), MASK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), MASK),
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*(?:bearer|basic)\s+)[^\s\"']{8,}"), rf"\1{MASK}"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s:/@]{0,64}:)[^\s@/]{1,256}(@)"), rf"\1{MASK}\2"),
    (re.compile(r"(?i)\b((?:PrivateKey|PresharedKey)\s*=\s*)[A-Za-z0-9+/]{43}="), rf"\1{MASK}"),
    (
        re.compile(
            r"(?i)((?:[a-z0-9]+[_-])*(?:password|passwd|passphrase|secret|api[_-]?key|access[_-]?key|private[_-]?key"
            r"|auth[_-]?token|access[_-]?token|refresh[_-]?token|token|pwd)(?:[_-][a-z0-9]+)*"
            r"[\"']?\s*[:=]\s*[\"']?)(?!\s|\[REDACTED\]|\$\{|\$\(|null\b|none\b|true\b|false\b)[^\s\"',;]{4,}"
        ),
        rf"\1{MASK}",
    ),
)


def redact_patterns(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class Redactor:
    """Incremental redaction for one output stream.

    Works on whole lines so that a value split between two network reads is still
    seen. A line longer than ``max_line`` is flushed with an overlap that keeps
    known values intact.
    """

    def __init__(self, secrets: Iterable[str] = (), max_line: int = 64 * 1024) -> None:
        values = {line.strip() for s in secrets for line in s.splitlines()}
        # Very short values would mask ordinary text.
        self._values = sorted((v for v in values if len(v) >= 6), key=len, reverse=True)
        self._max_line = max_line
        self._pending = ""
        self._in_pem = False

    def _line(self, line: str) -> str:
        # First, so that an escape sequence inside a secret cannot hide it.
        line = sanitize(line)
        if self._in_pem:
            end = _PEM_END.search(line)
            if not end:
                return ""
            self._in_pem = False
            line = line[end.end() :]
        begin = _PEM_BEGIN.search(line)
        while begin:
            end = _PEM_END.search(line, begin.end())
            if not end:
                self._in_pem = True
                newline = "\n" if line.endswith("\n") else ""
                line = line[: begin.start()] + "[REDACTED PRIVATE KEY]" + newline
                break
            line = line[: begin.start()] + "[REDACTED PRIVATE KEY]" + line[end.end() :]
            begin = _PEM_BEGIN.search(line)
        for value in self._values:
            line = line.replace(value, MASK)
        return redact_patterns(line)

    def feed(self, text: str) -> str:
        self._pending += text
        if "\n" not in self._pending and len(self._pending) <= self._max_line:
            return ""
        complete, newline, rest = self._pending.rpartition("\n")
        out = "".join(self._line(part) for part in (complete + newline).splitlines(keepends=True))
        if len(rest) > self._max_line:
            overlap = max((len(v) for v in self._values), default=0) + 512
            out += self._line(rest[:-overlap])
            rest = rest[-overlap:]
        self._pending = rest
        return out

    def flush(self) -> str:
        rest, self._pending = self._pending, ""
        return self._line(rest) if rest else ""

    def peek_partial(self) -> str:
        """Redacted view of the unfinished line, for interactive prompts."""
        if self._in_pem or not self._pending:
            return ""
        line = sanitize(_UNFINISHED.sub("", self._pending))
        for value in self._values:
            line = line.replace(value, MASK)
        return redact_patterns(line)


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    redactor = Redactor(secrets)
    return redactor.feed(text) + redactor.flush()
