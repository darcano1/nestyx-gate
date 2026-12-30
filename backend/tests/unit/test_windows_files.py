"""Path rules on Windows servers.

OpenSSH for Windows returns paths with their links unresolved, and shows junctions as
directories. The fake server below behaves like the real one (Win32-OpenSSH 10.4).
"""

from __future__ import annotations

import base64
import ntpath
import posixpath
import tarfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import asyncssh
import pytest

from nestyx_gate.common.errors import GateError
from nestyx_gate.executor.ssh import Target, windows_shell
from nestyx_gate.executor.transfer import Files, WindowsLinks, _windows_name

DIRECTORY, FILE = 0o040700, 0o100600
TREE = {
    "/D:/site/open": DIRECTORY,
    "/D:/site/open/a.txt": FILE,
    "/D:/site/open/sub": DIRECTORY,
    "/D:/site/open/sub/b.txt": FILE,
    "/D:/site/open/junction": DIRECTORY,
    "/D:/site/open/junction/secret.txt": FILE,
    "/D:/site/closed": DIRECTORY,
    "/D:/site/closed/secret.txt": FILE,
}
LINKS = {r"d:\site\open\junction"}


class Sftp:
    async def realpath(self, path: str) -> str:
        return posixpath.normpath(path)

    async def lstat(self, path: str) -> Any:
        for name, mode in TREE.items():
            if name.lower() == path.lower():
                return SimpleNamespace(permissions=mode, size=1)
        raise asyncssh.SFTPNoSuchFile("no such file")


class Reader:
    def __init__(self) -> None:
        self.answers: list[bytes] = []

    async def readline(self) -> bytes:
        return self.answers.pop(0) if self.answers else b""


class Connection:
    """Runs the link check like Windows would, or answers with ``broken``."""

    def __init__(self, broken: bytes | None = None) -> None:
        self.broken = broken
        self.started = 0

    async def create_process(self, command: str, encoding: None) -> Any:
        assert command.startswith("C:\\Windows\\System32\\")
        self.started += 1
        reader = Reader()

        def write(data: bytes) -> None:
            path = base64.b64decode(data).decode()
            assert ntpath.isabs(path) and "/" not in path
            answer = b"link\r\n" if path.lower() in LINKS else b"plain\r\n"
            reader.answers.append(answer if self.broken is None else self.broken)

        return SimpleNamespace(stdin=SimpleNamespace(write=write), stdout=reader, close=lambda: None)


def files(roots: list[str] | None, connection: Connection | None = None) -> Files:
    target = Target("srv", "192.0.2.1", 22, "x", "key", "", (), "windows", False, None)
    links = WindowsLinks(connection or Connection())  # type: ignore[arg-type]
    return Files(Sftp(), target, roots, links)  # type: ignore[arg-type]


async def refused(work: Any) -> str:
    with pytest.raises(GateError) as caught:
        await work
    return caught.value.code


async def test_allowed_paths() -> None:
    remote = files(["D:/site/open"])
    assert await remote.existing(r"D:\site\open\sub\b.txt") == "/D:/site/open/sub/b.txt"
    assert await remote.existing("d:/site/open/a.txt") == "/D:/site/open/a.txt"
    assert await remote.new("D:/site/open/sub/new.txt") == "/D:/site/open/sub/new.txt"
    # Commands get backslashes: 'type D:/site' would be a syntax error in cmd.
    assert await remote.resolve("D:/site/open/a.txt") == r"D:\site\open\a.txt"


@pytest.mark.parametrize(
    "path",
    [
        "D:/site/closed/secret.txt",
        "D:/site/open/../closed/secret.txt",
        "D:/site/open/junction",
        "D:/site/open/junction/secret.txt",
        "D:/site/open/JUNCTION/secret.txt",
        "D:/site/OPEN/a.txt",  # may be another directory
        "D:/site/open/junction/missing.txt",
        "//?/D:/site/closed/secret.txt",
        "D:site/closed/secret.txt",
    ],
)
async def test_no_way_out(path: str) -> None:
    remote = files(["D:/site/open"])
    for work in (remote.existing(path), remote.resolve(path)):
        assert await refused(work) in ("path_not_allowed", "invalid_path")
    if not path.endswith("junction"):  # as the last part it is replaced or refused, not followed
        assert await refused(remote.new(path)) in ("path_not_allowed", "invalid_path")


@pytest.mark.parametrize(
    "name",
    [
        "junction::$INDEX_ALLOCATION/secret.txt",
        "a.txt:stream",
        "a.txt::$DATA",
        "junction /secret.txt",
        "junction.",
        "CON",
        "sub/nul.txt",
        "com1",
        "LPT\u00b9 .log",
        "conin$",
    ],
)
async def test_no_second_names(name: str) -> None:
    for roots in (["D:/site/open"], None):
        assert await refused(files(roots).existing(f"D:/site/open/{name}")) == "invalid_path"


async def test_a_link_an_administrator_named_is_a_root() -> None:
    remote = files(["D:/site/open", "D:/site/open/junction"])
    assert await remote.existing("D:/site/open/junction/secret.txt")


@pytest.mark.parametrize("answer", [b"", b"error\r\n", b"plain", b"'powershell' is not recognized\r\n"])
async def test_no_answer_means_no(answer: bytes) -> None:
    remote = files(["D:/site/open"], Connection(answer))
    if answer.strip() == b"plain":
        assert await remote.existing("D:/site/open/a.txt")
    else:
        assert await refused(remote.existing("D:/site/open/a.txt")) == "links_not_checked"


def test_names_that_only_look_special() -> None:
    for name in ("console.log", "nullable.cs", ".env", "com", "com10.txt", "a.b", "auxiliary"):
        assert _windows_name(name), name


async def test_an_archive_with_special_names_changes_nothing(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name in ("good.txt", "bad:stream"):
            tar.addfile(tarfile.TarInfo(name))
    # The fake server cannot write, so an attempt would fail differently.
    assert await refused(files(None).unpack("D:/site/open/sub", archive, 1000)) == "unsafe_archive"


async def test_one_process_for_all_questions() -> None:
    connection = Connection()
    remote = files(["D:/site/open"], connection)
    for _ in range(3):
        await remote.existing("D:/site/open/sub/b.txt")
    assert connection.started == 1


@pytest.mark.parametrize(
    ("answer", "shell"),
    [
        (b"$PSVersionTable.PSVersion.Major\r\n", "cmd"),
        (b"5\r\n", "powershell"),
        (b"7\r\n", "powershell"),
        (b".PSVersion.Major\n", None),
        (b"", None),
    ],
)
async def test_default_shell(monkeypatch: pytest.MonkeyPatch, answer: bytes, shell: str | None) -> None:
    async def run_limited(*_: object) -> tuple[bytes, bytes]:
        return answer, b""

    monkeypatch.setattr("nestyx_gate.executor.ssh.run_limited", run_limited)
    if shell:
        assert await windows_shell(None) == shell  # type: ignore[arg-type]
    else:
        assert await refused(windows_shell(None)) == "unsupported_shell"  # type: ignore[arg-type]
