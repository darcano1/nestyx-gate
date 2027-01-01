"""Building remote command lines without giving the caller a shell.

Two mechanisms, both allowlists:

* **Templates** (``restricted`` mode, workflow parameters). The request is split
  into words and matched word by word against a template. The command that runs is
  reassembled from quoted words, so ``;``, ``|``, ``$()`` and friends are text.
* **Diagnostics** (``read_only`` mode). Fixed scripts with typed parameters. There
  is no way to pass a command at all.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass, field
from typing import Any

from .errors import GateError

# Characters whose meaning differs between shells even inside single quotes.
_UNSAFE_WORD = re.compile(r"[\\!\x00-\x1f\x7f]|[^\x00-\x7e]")
_WINDOWS_WORD = re.compile(r"[A-Za-z0-9._:/\\=@+,-]+")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@:/+-]{0,199}")
_INT = re.compile(r"\d{1,9}")
#: Shell syntax outside quotes, once placeholders are taken out.
_SHELL_SYNTAX = re.compile(r"[;|&<>()$`*?~#]")
_QUOTED = re.compile(r"""'[^']*'|"[^"$`]*"|\{[^{}\s]*\}""")
_CHOICE = re.compile(r"[A-Za-z0-9._@:/+-]+(?:\|[A-Za-z0-9._@:/+-]+)+")


def quote(word: str) -> str:
    """One literal word for sh and the shells that resemble it.

    zsh, the default on macOS, replaces ``=name`` by the path of that program, and in an
    assignment ``:=name`` as well.
    """
    quoted = shlex.quote(word)
    return f"'{word}'" if quoted == word and re.search("(^|:)=", word) else quoted


def quote_words(words: list[str], windows: bool = False) -> str:
    if not words:
        raise GateError("invalid_command", "The command is empty.")
    for word in words:
        if windows and not _WINDOWS_WORD.fullmatch(word):
            raise GateError(
                "invalid_command",
                "On Windows servers restricted commands may only contain letters, digits and . _ : / \\ = @ + , -",
            )
        if not windows and _UNSAFE_WORD.search(word):
            raise GateError("invalid_command", "The command contains characters that are not allowed.")
    if not windows:
        return " ".join(quote(word) for word in words)
    # cmd splits the arguments of its own commands at ',' and '=', PowerShell reads
    # ',' and '@' as operators.
    quoted = [f'"{word}"' if re.search("[,=@]", word) else word for word in words]
    if quoted[0] != words[0] or any(q.endswith('\\"') for q in quoted):
        raise GateError(
            "invalid_command",
            "On Windows servers , = and @ are not allowed in a program name or before a final backslash.",
        )
    return " ".join(quoted)


def clean_path(value: str) -> str | None:
    """Canonical absolute path, or None if it is not one."""
    path = value.replace("\\", "/")
    drive = re.match(r"([A-Za-z]:)(/.*)", path)
    prefix, rest = (drive[1].upper(), drive[2]) if drive else ("", path)
    if not rest.startswith("/") or ".." in rest.split("/") or _UNSAFE_WORD.search(rest):
        return None
    normal = posixpath.normpath(rest)
    return prefix + ("/" + normal.lstrip("/"))


def path_within(value: str, roots: list[str]) -> bool:
    path = clean_path(value)
    if path is None:
        return False
    for root in roots:
        base = clean_path(root)
        if base and (path == base or path.startswith(base.rstrip("/") + "/")):
            return True
    return False


def _placeholder(name: str, word: str, roots: list[str]) -> bool:
    if name == "int":
        return bool(_INT.fullmatch(word))
    if name == "word":
        # Must not start with '-', or it could become an option.
        return bool(_WORD.fullmatch(word)) and ".." not in word
    if name == "path":
        return path_within(word, roots)
    return word in name.split("|")


def check_template(template: str) -> list[str]:
    """Validate a template written by an administrator."""
    try:
        words = shlex.split(template)
    except ValueError:
        raise GateError("invalid_template", f"Unbalanced quotes in: {template[:80]}") from None
    if not words:
        raise GateError("invalid_template", "A command template must not be empty.")
    if "{" in words[0]:
        raise GateError("invalid_template", "The program name cannot be a placeholder.")
    # It would be harmless, but never do what the administrator expects.
    syntax = _SHELL_SYNTAX.search(_QUOTED.sub("", template))
    if syntax:
        raise GateError(
            "invalid_template",
            f"'{syntax[0]}' has no effect here, because commands run without a shell. Write one program per "
            "line. To pass the character to the program, put the argument in single quotes.",
        )
    for word in words:
        holder = re.fullmatch(r"\{(.*)\}", word)
        if holder and holder[1] not in ("int", "word", "path") and not _CHOICE.fullmatch(holder[1]):
            raise GateError(
                "invalid_template",
                f"Unknown placeholder {word[:40]}. Use {{word}}, {{int}}, {{path}} or {{one|two}}.",
            )
        if not holder:
            quote_words([word])
    return words


def match_command(command: str, templates: list[str], roots: list[str], windows: bool = False) -> str:
    """Return the safe command line, or raise if no template matches."""
    return quote_words(match_words(command, templates, roots, windows)[0], windows)


def match_words(
    command: str, templates: list[str], roots: list[str], windows: bool = False
) -> tuple[list[str], list[int]]:
    """The words of an allowed command and the positions of ``{path}`` arguments.

    Paths are compared as text here. The caller has to resolve links on the server.
    """
    try:
        words = shlex.split(command.replace("\\", "\\\\") if windows else command)
    except ValueError:
        raise GateError("invalid_command", "The command has unbalanced quotes.") from None
    for template in templates:
        pattern = check_template(template)
        if len(pattern) != len(words):
            continue
        for expected, word in zip(pattern, words, strict=True):
            holder = re.fullmatch(r"\{(.*)\}", expected)
            if not (_placeholder(holder[1], word, roots) if holder else expected == word):
                break
        else:
            quote_words(words, windows)
            return words, [i for i, expected in enumerate(pattern) if expected == "{path}"]
    raise GateError(
        "command_not_allowed",
        "The access policy does not allow this command. describe_server lists the allowed commands.",
        403,
    )


@dataclass(frozen=True)
class Diagnostic:
    summary: str
    scripts: dict[str, str]
    #: parameter name -> service | container | lines | directory
    parameters: dict[str, str] = field(default_factory=dict)


def _powershell(script: str) -> str:
    """A command line for cmd and PowerShell, which both leave such a script as it is."""
    assert not set(script) & set('$%"')
    return f'powershell -NoProfile -NonInteractive -Command "{script}"'


# For Windows nothing here may need an administrator. systeminfo, tasklist and the sizes
# in Get-PSDrive do. Windows 11 still has the name of Windows 10 in its registry.
_WINDOWS_SYSTEM = _powershell(
    "[Environment]::MachineName; "
    r"(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').ProductName "
    "-replace 'Windows 10', 'Windows 10 or 11'; "
    "cmd /c ver; "
    "'Time now: ' + (Get-Date -Format o); "
    "'Time since start: ' + [TimeSpan]::FromSeconds("
    "[Diagnostics.Stopwatch]::GetTimestamp() / [Diagnostics.Stopwatch]::Frequency); "
    "Add-Type -AssemblyName Microsoft.VisualBasic; "
    "New-Object Microsoft.VisualBasic.Devices.ComputerInfo | "
    "Format-List TotalPhysicalMemory, AvailablePhysicalMemory"
)
_WINDOWS_DISKS = _powershell(
    "[IO.DriveInfo]::GetDrives() | Where-Object IsReady | "
    "Format-Table Name, VolumeLabel, DriveFormat, TotalSize, AvailableFreeSpace -AutoSize | "
    "Out-String -Width 160"
)
_WINDOWS_PROCESSES = _powershell(
    "Get-Process | Sort-Object WorkingSet64 -Descending | "
    "Format-Table Id, SessionId, CPU, WorkingSet64, ProcessName -AutoSize | Out-String -Width 160"
)

# 'git' reads configuration from the repository; switch off what could run code.
_GIT = "git -c core.fsmonitor=false -c core.hooksPath=/dev/null -c core.pager=cat -c color.ui=false --no-optional-locks"

DIAGNOSTICS: dict[str, Diagnostic] = {
    "system_info": Diagnostic(
        "Operating system, kernel, uptime and load",
        {
            "linux": "uname -a; cat /etc/os-release; uptime",
            "macos": "uname -a; sw_vers; uptime",
            "windows": _WINDOWS_SYSTEM,
        },
    ),
    "disk_usage": Diagnostic(
        "Free space per file system",
        {
            "linux": "df -hP",
            "macos": "df -h",
            "windows": _WINDOWS_DISKS,
        },
    ),
    "memory": Diagnostic("Memory usage", {"linux": "free -m", "macos": "vm_stat; sysctl hw.memsize"}),
    "processes": Diagnostic(
        "Busiest processes",
        {
            # 'comm' instead of 'args': command lines often contain credentials.
            "linux": "ps -eo pid,user,pcpu,pmem,etime,comm --sort=-pcpu | head -n 40",
            "macos": "ps -Aro pid,user,pcpu,pmem,etime,comm | head -n 40",
            "windows": _WINDOWS_PROCESSES,
        },
    ),
    "listening_ports": Diagnostic(
        "Listening network ports",
        {"linux": "ss -tuln", "macos": "netstat -anp tcp | grep LISTEN", "windows": "netstat -an"},
    ),
    "failed_services": Diagnostic(
        "Services in failed state", {"linux": "systemctl --failed --no-pager --plain"}
    ),
    "service_status": Diagnostic(
        "State of one service",
        {
            "linux": "systemctl status --no-pager --full --lines=20 -- {service}",
            "macos": "launchctl print system/{service}",
            # In PowerShell "sc" alone means Set-Content.
            "windows": "sc.exe query {service}",
        },
        {"service": "service"},
    ),
    "service_logs": Diagnostic(
        "Recent log lines of one service",
        {"linux": "journalctl --no-pager --output=short-iso --lines={lines} --unit={service}"},
        {"service": "service", "lines": "lines"},
    ),
    "containers": Diagnostic(
        "Docker containers and their state",
        dict.fromkeys(("linux", "macos", "windows"), "docker ps --all --no-trunc=false"),
    ),
    "container_logs": Diagnostic(
        "Recent log lines of one container",
        dict.fromkeys(("linux", "macos", "windows"), "docker logs --timestamps --tail {lines} {container}"),
        {"container": "container", "lines": "lines"},
    ),
    "git_status": Diagnostic(
        "Branch and changes of a repository",
        dict.fromkeys(("linux", "macos"), f"{_GIT} -C {{directory}} status --short --branch"),
        {"directory": "directory"},
    ),
    "git_log": Diagnostic(
        "Recent commits of a repository",
        dict.fromkeys(
            ("linux", "macos"), f"{_GIT} -C {{directory}} log --oneline --decorate --max-count={{lines}}"
        ),
        {"directory": "directory", "lines": "lines"},
    ),
}


def build_diagnostic(name: str, arguments: dict[str, Any], platform: str, roots: list[str]) -> str:
    diagnostic = DIAGNOSTICS.get(name)
    if diagnostic is None or platform not in diagnostic.scripts:
        available = ", ".join(k for k, d in DIAGNOSTICS.items() if platform in d.scripts)
        raise GateError("unknown_diagnostic", f"Not available on this server. Available: {available}.")
    unknown = set(arguments) - set(diagnostic.parameters)
    if unknown:
        raise GateError("invalid_argument", f"Unexpected argument: {', '.join(sorted(unknown))[:80]}.")
    values = {}
    for key, kind in diagnostic.parameters.items():
        value = arguments.get(key, 100 if kind == "lines" else None)
        if kind == "lines":
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 2000:
                raise GateError("invalid_argument", "'lines' must be a number from 1 to 2000.")
            values[key] = str(value)
        elif kind == "directory":
            if not isinstance(value, str) or not path_within(value, roots):
                raise GateError(
                    "path_not_allowed",
                    "'directory' must be inside a directory allowed by the access policy.",
                    403,
                )
            values[key] = shlex.quote(clean_path(value) or "")
        else:
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}", value):
                raise GateError("invalid_argument", f"'{key}' is missing or contains invalid characters.")
            values[key] = value
    return diagnostic.scripts[platform].format(**values)
