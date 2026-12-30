"""SFTP with path authorisation. No path on the gateway is ever exposed."""

from __future__ import annotations

import asyncio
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


def _normalise(path: str, windows: bool) -> str:
    if not path or "\x00" in path or len(path) > 4096:
        raise GateError("invalid_path", "The path is not valid.")
    if windows:
        path = path.replace("\\", "/")
        if re.match(r"[A-Za-z]:(/|$)", path):
            path = "/" + path
    return path


def _inside(path: str, root: str, windows: bool) -> bool:
    if windows:
        path, root = path.lower(), root.lower()
    root = root.rstrip("/") or "/"
    return path == root or path.startswith(root if root == "/" else root + "/")


class Files:
    """File operations on one server, limited to ``roots`` (None: no limit)."""

    def __init__(self, sftp: asyncssh.SFTPClient, target: Target, roots: list[str] | None) -> None:
        self._sftp = sftp
        self._windows = target.platform == "windows"
        self._roots = roots

    async def _real(self, path: str) -> str:
        return str(await self._sftp.realpath(path))

    async def _resolve(self, path: str) -> str:
        """Resolve a requested path without telling whether a forbidden one exists."""
        try:
            return await self._real(path)
        except asyncssh.SFTPError:
            plain = posixpath.normpath(path)
            if self._roots is not None and not any(
                _inside(plain, _normalise(root, self._windows), self._windows) for root in self._roots
            ):
                raise _not_allowed() from None
            raise

    async def _authorise(self, real: str) -> str:
        """Compare fully resolved paths, so links cannot lead outside a root."""
        if self._roots is None:
            return real
        for root in self._roots:
            with contextlib.suppress(asyncssh.SFTPError):
                if _inside(real, await self._real(_normalise(root, self._windows)), self._windows):
                    return real
        raise _not_allowed()

    async def existing(self, path: str) -> str:
        path = _normalise(path, self._windows)
        # realpath may accept missing files, so check existence explicitly.
        real = await self._resolve(path)
        await self._authorise(real)
        await self._sftp.lstat(real)
        return real

    async def new(self, path: str) -> str:
        """Resolve the parent; the last component is replaced, never followed."""
        path = _normalise(path, self._windows)
        parent, name = posixpath.split(path.rstrip("/"))
        if name in ("", ".", ".."):
            raise GateError("invalid_path", "The path must name a file or directory.")
        real_parent = await self._resolve(parent or ".")
        await self._authorise(posixpath.join(real_parent, name))
        await self._sftp.lstat(real_parent)
        return posixpath.join(real_parent, name)

    async def resolve(self, path: str) -> str:
        """Follow links on the server and check where they lead. The file itself may be missing."""
        try:
            real = await self.existing(path)
        except asyncssh.SFTPNoSuchFile:
            real = await self.new(path)
        return real[1:] if self._windows and re.match(r"/[A-Za-z]:", real) else real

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
            if not _inside(real, await self._real(root), self._windows):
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
        return {"path": sanitize(real), "entries": entries, "truncated": truncated}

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
        return {"path": sanitize(real), "bytes": size}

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
                    if stat.S_ISDIR(mode):
                        pending.append((remote, local))
                        continue
                    if not stat.S_ISREG(mode):
                        skipped += 1  # links and devices could point anywhere
                        continue
                    files += 1
                    size = entry.attrs.size or 0
                    total += size
                    if total > limit:
                        raise _directory_too_large(limit)
                    await self._pack_file(tar, remote, local, size, mode, entry.attrs.mtime)
        return {"path": sanitize(root), "files": files, "bytes": total, "skipped_links": skipped}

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
            if stat.S_ISLNK((await self._sftp.lstat(root)).permissions or 0):
                root = await self.existing(root)
        try:
            tar = tarfile.open(archive, "r:gz")  # noqa: SIM115 - closed below
        except (tarfile.TarError, OSError, EOFError):
            raise GateError("invalid_archive", "The upload is not a .tar.gz archive.") from None
        with tar:
            members = await asyncio.to_thread(self._check_archive, tar, limit)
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
        return {"path": sanitize(root), "files": files, "bytes": total}

    @staticmethod
    def _check_archive(tar: tarfile.TarFile, limit: int) -> list[tuple[tarfile.TarInfo, str]]:
        accepted: list[tuple[tarfile.TarInfo, str]] = []
        total = 0
        try:
            for member in tar:
                pure = PurePosixPath(member.name)
                parts = [p for p in pure.parts if p != "."]
                if pure.is_absolute() or ".." in parts or "\\" in member.name or "\x00" in member.name:
                    raise GateError("unsafe_archive", "The archive contains a path outside its root.")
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
            yield Files(sftp, target, roots)
    except asyncssh.SFTPError as exc:
        raise _sftp_error(exc) from None
    except asyncssh.ChannelOpenError:
        raise GateError("sftp_unavailable", "The server does not offer SFTP.", 502) from None
    except asyncssh.Error:
        raise GateError("connection_lost", "The connection to the server was lost.", 502) from None
