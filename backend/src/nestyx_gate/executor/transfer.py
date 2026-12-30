"""SFTP with path authorisation. No path on the gateway is ever exposed."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import posixpath
import re
import secrets
import stat
import tarfile
import tempfile
import time
from collections.abc import AsyncGenerator, AsyncIterator
from pathlib import Path, PurePosixPath
from typing import Any

import asyncssh

from ..common.errors import GateError
from ..common.text import sanitize
from .ssh import SshPool, Target

Json = dict[str, Any]

CHUNK = 256 * 1024
#: One read or write of this size is split into parallel SFTP requests. Smaller
#: ones would wait for a round trip each, which is slow through a VPN.
WINDOW = 4 * 1024 * 1024
MAX_ENTRIES = 1000
MAX_ARCHIVE_FILES = 20000


def _not_allowed() -> GateError:
    return GateError(
        "path_not_allowed",
        "The access policy does not allow this path. describe_server lists the allowed directories.",
        403,
    )


def _directory_too_large(limit: int) -> GateError:
    return GateError(
        "directory_too_large", f"The directory exceeds {limit} bytes or {MAX_ARCHIVE_FILES} entries.", 413
    )


def _sftp_error(exc: asyncssh.SFTPError) -> GateError:
    if isinstance(exc, asyncssh.SFTPNoSuchFile | asyncssh.SFTPNoSuchPath):
        return GateError("path_not_found", "The path does not exist on the server.", 404)
    if isinstance(exc, asyncssh.SFTPPermissionDenied):
        return GateError("remote_permission_denied", "The SSH account may not access this path.", 403)
    return GateError("sftp_failed", "The server refused the file operation.", 502)


def _binary(data: str | bytes) -> bytes:
    """Files are opened without an encoding, so AsyncSSH returns bytes."""
    assert isinstance(data, bytes)
    return data


async def _ahead(source: AsyncIterator[bytes]) -> AsyncGenerator[bytes]:
    """Fetch the next item while the consumer is busy with the current one."""

    async def fetch() -> bytes | None:
        return await anext(source, None)

    task = asyncio.create_task(fetch())
    try:
        while (item := await task) is not None:
            task = asyncio.create_task(fetch())
            yield item
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task


async def _windows(source: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """Collect small network reads into windows."""
    buffer = bytearray()
    async for data in source:
        buffer += data
        if len(buffer) >= WINDOW:
            yield bytes(buffer)
            buffer.clear()
    if buffer:
        yield bytes(buffer)


def _component(name: str) -> str:
    """A name reported by the server must be one path component, not a path."""
    if "/" in name or "\\" in name or "\x00" in name:
        raise GateError("unsafe_remote_name", "The server reported an unsafe file name.", 502)
    return name


#: Names that Windows gives to devices in every directory.
_DEVICE = re.compile(
    r"(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9\u00b9\u00b2\u00b3]) *(\.|$)", re.IGNORECASE
)


def _windows_name(name: str) -> bool:
    """Whether Windows takes this name literally.

    ``name:stream`` and ``name::$INDEX_ALLOCATION`` are further names of the same thing,
    and a final dot or space is dropped.
    """
    return ":" not in name and name[-1:] not in (".", " ") and not _DEVICE.match(name)


def _normalise(path: str, windows: bool) -> str:
    if not path or "\x00" in path or len(path) > 4096:
        raise GateError("invalid_path", "The path is not valid.")
    if windows:
        path = path.replace("\\", "/")
        drive = re.match(r"/?([A-Za-z]:)(?=/|$)", path)
        rest = path[drive.end() :] if drive else path
        if not all(part in ("", ".", "..") or _windows_name(part) for part in rest.split("/")):
            raise GateError(
                "invalid_path", "The path contains a name that has a special meaning on Windows servers."
            )
        path = f"/{drive[1].upper()}{rest}" if drive else path
    return path


def _native(path: str) -> str:
    """A path from SFTP as Windows programs expect it."""
    return (path[1:] if re.match(r"/[A-Za-z]:", path) else path).replace("/", "\\")


def _inside(path: str, root: str) -> bool:
    # Upper and lower case count, also on Windows: directories there may distinguish them.
    root = root.rstrip("/") or "/"
    return path == root or path.startswith(root if root == "/" else root + "/")


# A path that is a file with a reparse point but no link type is only stored in a
# special way, for example deduplicated.
_LINK_SCRIPT = """\
$input | ForEach-Object {
  $answer = 'error'
  try {
    $path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($_))
    $a = [IO.File]::GetAttributes($path)
    $link = $false
    if ($a -band [IO.FileAttributes]::ReparsePoint) {
      $link = ($a -band [IO.FileAttributes]::Directory) -or
        (Get-Item -LiteralPath $path -Force -ErrorAction Stop).LinkType
    }
    if ($link) { $answer = 'link' } else { $answer = 'plain' }
  } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] { $answer = 'missing' } catch { }
  [Console]::Out.WriteLine($answer)
}
"""


class WindowsLinks:
    """Asks Windows whether a path is a symbolic link, junction or mount point.

    OpenSSH for Windows does not resolve links in ``realpath`` and shows a junction as
    an ordinary directory. One PowerShell process answers line by line. Paths travel as
    Base64 on its input, so no shell interprets them, and the full name of the program
    leaves no choice of another one.
    """

    COMMAND = (
        r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -NonInteractive -EncodedCommand "
        + base64.b64encode(_LINK_SCRIPT.encode("utf-16-le")).decode()
    )

    def __init__(self, connection: asyncssh.SSHClientConnection) -> None:
        self._connection = connection
        self._process: asyncssh.SSHClientProcess[bytes] | None = None

    async def is_link(self, path: str) -> bool:
        """A missing path is no link. If Windows gives no clear answer, access is refused."""
        answer = b""
        with contextlib.suppress(TimeoutError, OSError, EOFError, asyncssh.Error):
            async with asyncio.timeout(30):
                if self._process is None:
                    self._process = await self._connection.create_process(self.COMMAND, encoding=None)
                self._process.stdin.write(base64.b64encode(_native(path).encode()) + b"\n")
                answer = (await self._process.stdout.readline()).strip()
        if answer not in (b"plain", b"missing", b"link"):
            raise GateError(
                "links_not_checked",
                "The server did not say whether the path leads through a link, so access was refused. "
                "This check needs Windows PowerShell on the server.",
                502,
            )
        return answer == b"link"

    def close(self) -> None:
        if self._process:
            self._process.close()


class Files:
    """File operations on one server, limited to ``roots`` (None: no limit)."""

    def __init__(
        self,
        sftp: asyncssh.SFTPClient,
        target: Target,
        roots: list[str] | None,
        links: WindowsLinks | None = None,
    ) -> None:
        self._sftp = sftp
        self._windows = target.platform == "windows"
        self._roots = roots
        self._links = links

    def _shown(self, path: str) -> str:
        return sanitize(path[1:] if self._windows and re.match(r"/[A-Za-z]:", path) else path)

    async def _real(self, path: str) -> str:
        return str(await self._sftp.realpath(path))

    async def _resolve(self, path: str) -> str:
        """Resolve a requested path without telling whether a forbidden one exists."""
        try:
            return await self._real(path)
        except asyncssh.SFTPError:
            plain = posixpath.normpath(path)
            if self._roots is not None and not any(
                _inside(plain, _normalise(root, self._windows)) for root in self._roots
            ):
                raise _not_allowed() from None
            raise

    async def _authorise(self, real: str, followed: str) -> None:
        """Compare fully resolved paths, so links cannot lead outside a root.

        ``followed`` is the part of the path whose links the server would follow.
        """
        if self._roots is None:
            return
        for root in self._roots:
            with contextlib.suppress(asyncssh.SFTPError):
                base = await self._real(_normalise(root, self._windows))
                if _inside(real, base) and not await self._through_link(base, followed):
                    return
        raise _not_allowed()

    async def _through_link(self, base: str, path: str) -> bool:
        """Windows leaves links in resolved paths: refuse any below the root."""
        if not self._windows:
            return False
        assert self._links
        parts = path.rstrip("/").split("/")
        for end in range(len(base.rstrip("/").split("/")) + 1, len(parts) + 1):
            if await self._links.is_link("/".join(parts[:end])):
                return True
        return False

    async def existing(self, path: str) -> str:
        path = _normalise(path, self._windows)
        # realpath may accept missing files, so check existence explicitly.
        real = await self._resolve(path)
        await self._authorise(real, real)
        await self._sftp.lstat(real)
        return real

    async def new(self, path: str) -> str:
        """Resolve the parent; the last component is replaced, never followed."""
        path = _normalise(path, self._windows)
        parent, name = posixpath.split(path.rstrip("/"))
        if name in ("", ".", ".."):
            raise GateError("invalid_path", "The path must name a file or directory.")
        real_parent = await self._resolve(parent or ".")
        await self._authorise(posixpath.join(real_parent, name), real_parent)
        await self._sftp.lstat(real_parent)
        return posixpath.join(real_parent, name)

    async def resolve(self, path: str) -> str:
        """Follow links on the server and check where they lead. The file itself may be missing."""
        try:
            real = await self.existing(path)
        except asyncssh.SFTPNoSuchFile:
            real = await self.new(path)
        # cmd takes the part after a slash for an option.
        return _native(real) if self._windows else real

    async def _descend(self, root: str, parts: list[str], made: set[str]) -> str:
        """Create directories one by one, never through a link that leads outside ``root``."""
        path = root
        for part in parts:
            path = posixpath.join(path, part)
            if path in made:
                continue
            try:
                await self._sftp.lstat(path)
            except asyncssh.SFTPNoSuchFile:
                await self._sftp.mkdir(path)
            real = await self._real(path)
            leaves = not _inside(real, await self._real(root))
            if leaves or (self._links and await self._links.is_link(path)):
                raise GateError("path_not_allowed", "A link inside the destination leads outside it.", 403)
            if not stat.S_ISDIR((await self._sftp.lstat(real)).permissions or 0):
                raise GateError("not_a_directory", "The archive needs a directory where a file exists.", 409)
            made.add(path)
        return path

    async def listing(self, path: str) -> Json:
        real = await self.existing(path)
        entries: list[Json] = []
        truncated = False
        async for entry in self._sftp.scandir(real):
            name = str(entry.filename)
            if name in (".", ".."):
                continue
            if len(entries) >= MAX_ENTRIES:
                truncated = True
                break
            mode = entry.attrs.permissions or 0
            entries.append(
                {
                    "name": sanitize(name),
                    "type": "directory"
                    if stat.S_ISDIR(mode)
                    else "link"
                    if stat.S_ISLNK(mode)
                    else "file"
                    if stat.S_ISREG(mode)
                    else "other",
                    "size": entry.attrs.size,
                    "modified_at": entry.attrs.mtime,
                    "mode": stat.filemode(mode),
                }
            )
        entries.sort(key=lambda e: (e["type"] != "directory", e["name"]))
        return {"path": self._shown(real), "entries": entries, "truncated": truncated}

    async def read(
        self, path: str, limit: int, offset: int = 0, length: int | None = None
    ) -> AsyncIterator[bytes]:
        """Read a file, or only ``length`` bytes of it, whatever its size."""
        real = await self.existing(path)
        attrs = await self._sftp.lstat(real)
        if not stat.S_ISREG(attrs.permissions or 0):
            raise GateError("not_a_file", "The path is not a regular file.")
        if length is None and (attrs.size or 0) > limit:
            raise GateError("file_too_large", f"The file is larger than the limit of {limit} bytes.", 413)
        async with self._sftp.open(real, "rb", encoding=None) as handle:
            if length is not None:
                data = _binary(await handle.read(length, offset))
                for start in range(0, len(data), CHUNK):
                    yield data[start : start + CHUNK]
                return

            async def windows() -> AsyncIterator[bytes]:
                while data := _binary(await handle.read(WINDOW)):
                    yield data

            sent = 0
            async with contextlib.aclosing(_ahead(windows())) as ahead:
                async for data in ahead:
                    sent += len(data)
                    if sent > limit:
                        raise GateError("file_too_large", f"The file is larger than {limit} bytes.", 413)
                    for start in range(0, len(data), CHUNK):
                        yield data[start : start + CHUNK]

    async def write(self, path: str, data: AsyncIterator[bytes], limit: int, mode: int | None) -> Json:
        """Write next to the destination, then rename, so readers never see half a file."""
        real = await self.new(path)
        with contextlib.suppress(asyncssh.SFTPNoSuchFile):
            attrs = await self._sftp.lstat(real)
            if stat.S_ISDIR(attrs.permissions or 0):
                raise GateError("is_a_directory", "The destination is a directory; name the file.")
            if mode is None and stat.S_ISREG(attrs.permissions or 0):
                mode = stat.S_IMODE(attrs.permissions or 0o644)
        parent, name = posixpath.split(real)
        temporary = posixpath.join(parent, f".{name[:100]}.nestyx-{secrets.token_hex(4)}")
        size = 0
        try:
            async with (
                self._sftp.open(temporary, "xb", encoding=None) as handle,
                contextlib.aclosing(_ahead(_windows(data))) as windows,
            ):
                async for chunk in windows:
                    size += len(chunk)
                    if size > limit:
                        raise GateError(
                            "file_too_large", f"The upload is larger than the limit of {limit} bytes.", 413
                        )
                    await handle.write(chunk)
            if mode is not None and not self._windows:
                await self._sftp.chmod(temporary, mode & 0o777)
            await self._replace(temporary, real)
        except BaseException:
            with contextlib.suppress(Exception):
                await self._sftp.remove(temporary)
            raise
        return {"path": self._shown(real), "bytes": size}

    async def _replace(self, source: str, destination: str) -> None:
        try:
            await self._sftp.posix_rename(source, destination)
        except asyncssh.SFTPOpUnsupported:
            with contextlib.suppress(asyncssh.SFTPNoSuchFile):
                await self._sftp.remove(destination)
            await self._sftp.rename(source, destination)

    async def pack(self, path: str, archive: Path, limit: int) -> Json:
        """Collect a remote directory into a local temporary archive."""
        root = await self.existing(path)
        if not stat.S_ISDIR((await self._sftp.lstat(root)).permissions or 0):
            raise GateError("not_a_directory", "The path is not a directory.")
        total = count = files = skipped = 0
        base = posixpath.basename(root) or "root"
        with tarfile.open(archive, "w:gz", compresslevel=5) as tar:
            pending = [(root, base)]
            while pending:
                directory, relative = pending.pop()
                info = tarfile.TarInfo(relative)
                info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
                tar.addfile(info)
                async for entry in self._sftp.scandir(directory):
                    name = str(entry.filename)
                    if name in (".", ".."):
                        continue
                    count += 1
                    if count > MAX_ARCHIVE_FILES:
                        raise _directory_too_large(limit)
                    _component(name)
                    remote, local = posixpath.join(directory, name), f"{relative}/{name}"
                    mode = entry.attrs.permissions or 0
                    known = stat.S_ISDIR(mode) or stat.S_ISREG(mode)
                    if not known or (self._links and await self._links.is_link(remote)):
                        skipped += 1  # links and devices could point anywhere
                        continue
                    if stat.S_ISDIR(mode):
                        pending.append((remote, local))
                        continue
                    files += 1
                    size = entry.attrs.size or 0
                    total += size
                    if total > limit:
                        raise _directory_too_large(limit)
                    await self._pack_file(tar, remote, local, size, mode, entry.attrs.mtime)
        return {"path": self._shown(root), "files": files, "bytes": total, "skipped_links": skipped}

    async def _pack_file(
        self, tar: tarfile.TarFile, remote: str, local: str, size: int, mode: int, mtime: float | None
    ) -> None:
        info = tarfile.TarInfo(local)
        info.size, info.mode, info.mtime = size, stat.S_IMODE(mode) & 0o755, int(mtime or 0)
        tar.addfile(info, None) if size == 0 else None
        if size == 0:
            return
        # tarfile needs a synchronous reader; stream the exact size through a spool.
        with tempfile.SpooledTemporaryFile(max_size=4 * CHUNK) as spool:
            async with self._sftp.open(remote, "rb", encoding=None) as handle:
                remaining = size
                while remaining and (data := _binary(await handle.read(min(CHUNK, remaining)))):
                    spool.write(data)
                    remaining -= len(data)
            # The file may shrink while it is read; keep the archive consistent.
            info.size = size - remaining
            spool.seek(0)
            await asyncio.to_thread(tar.addfile, info, spool)

    async def unpack(self, path: str, archive: Path, limit: int) -> Json:
        """Extract an uploaded .tar.gz below ``path``, creating it if needed."""
        root = await self.new(path)
        with contextlib.suppress(asyncssh.SFTPNoSuchFile):
            if stat.S_ISLNK((await self._sftp.lstat(root)).permissions or 0) or self._windows:
                root = await self.existing(root)
        try:
            tar = tarfile.open(archive, "r:gz")  # noqa: SIM115 - closed below
        except (tarfile.TarError, OSError, EOFError):
            raise GateError("invalid_archive", "The upload is not a .tar.gz archive.") from None
        with tar:
            members = await asyncio.to_thread(self._check_archive, tar, limit, self._windows)
            try:
                await self._sftp.lstat(root)
            except asyncssh.SFTPNoSuchFile:
                await self._sftp.mkdir(root)
            made: set[str] = {root}
            files = total = 0
            for member, relative in members:
                parts = relative.split("/")
                parent = await self._descend(root, parts if member.isdir() else parts[:-1], made)
                if member.isdir():
                    continue
                destination = posixpath.join(parent, parts[-1])
                source = tar.extractfile(member)
                assert source is not None

                async def chunks(handle: Any = source) -> AsyncIterator[bytes]:
                    while data := await asyncio.to_thread(handle.read, CHUNK):
                        yield data

                unrestricted = Files(self._sftp, _WINDOWS if self._windows else _POSIX, None)
                await unrestricted.write(destination, chunks(), limit, member.mode & 0o755)
                files += 1
                total += member.size
        return {"path": self._shown(root), "files": files, "bytes": total}

    @staticmethod
    def _check_archive(tar: tarfile.TarFile, limit: int, windows: bool) -> list[tuple[tarfile.TarInfo, str]]:
        accepted: list[tuple[tarfile.TarInfo, str]] = []
        total = 0
        try:
            for member in tar:
                pure = PurePosixPath(member.name)
                parts = [p for p in pure.parts if p != "."]
                if pure.is_absolute() or ".." in parts or "\\" in member.name or "\x00" in member.name:
                    raise GateError("unsafe_archive", "The archive contains a path outside its root.")
                if windows and not all(_windows_name(p) for p in parts):
                    raise GateError(
                        "unsafe_archive", "The archive contains a name that Windows does not take literally."
                    )
                if not member.isdir() and not member.isreg():
                    raise GateError(
                        "unsafe_archive",
                        "The archive contains links or devices. Pack files and directories only.",
                    )
                if not parts:
                    continue
                total += member.size
                if total > limit or len(accepted) >= MAX_ARCHIVE_FILES:
                    raise GateError(
                        "directory_too_large",
                        f"The archive expands beyond {limit} bytes or has too many files.",
                        413,
                    )
                accepted.append((member, "/".join(parts)))
        except (tarfile.TarError, OSError, EOFError):
            raise GateError("invalid_archive", "The archive is damaged.") from None
        return accepted


def _fake_target(platform: str) -> Target:
    return Target("", "", 22, "", "key", "", (), platform, False, None)


_POSIX, _WINDOWS = _fake_target("linux"), _fake_target("windows")


@contextlib.asynccontextmanager
async def open_files(pool: SshPool, target: Target, roots: list[str] | None) -> AsyncIterator[Files]:
    try:
        async with pool.use(target) as connection, connection.start_sftp_client() as sftp:
            links = WindowsLinks(connection) if target.platform == "windows" else None
            try:
                yield Files(sftp, target, roots, links)
            finally:
                if links:
                    links.close()
    except asyncssh.SFTPError as exc:
        raise _sftp_error(exc) from None
    except asyncssh.ChannelOpenError:
        raise GateError("sftp_unavailable", "The server does not offer SFTP.", 502) from None
    except asyncssh.Error:
        raise GateError("connection_lost", "The connection to the server was lost.", 502) from None
