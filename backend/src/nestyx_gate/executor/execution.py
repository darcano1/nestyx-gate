"""Commands, detached jobs and interactive sessions."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import logging
import re
import shlex
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import asyncssh

from ..common.errors import GateError, not_found
from ..common.text import Redactor
from .ssh import SshPool, Target
from .tunnels import kill_switch

log = logging.getLogger("nestyx_gate.execution")
Json = dict[str, Any]

MEMORY_LIMIT = 2 * 1024 * 1024
FILE_LIMIT = 50 * 1024 * 1024
RETENTION = 900
MAX_ACTIVE = 100
POLL_CHUNK = 262144
FINAL = {"succeeded", "failed", "timed_out", "cancelled", "lost"}


class Output:
    """Sanitised, redacted output addressed by byte offset."""

    def __init__(self, secrets: list[str], file: Path | None = None) -> None:
        self._redactor = Redactor(secrets)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._file = file
        self._data = bytearray()
        self._base = 0
        self.total = 0
        self.dropped = False
        if file:
            file.write_bytes(b"")
            file.chmod(0o600)

    def _append(self, text: str) -> None:
        data = text.encode()
        if not data:
            return
        if self._file:
            if self.total + len(data) > FILE_LIMIT:
                self.dropped = True
                return
            with self._file.open("ab") as handle:
                handle.write(data)
        else:
            self._data += data
            excess = len(self._data) - MEMORY_LIMIT
            if excess > 0:
                del self._data[:excess]
                self._base += excess
                self.dropped = True
        self.total += len(data)

    def feed(self, data: bytes) -> None:
        self._append(self._redactor.feed(self._decoder.decode(data)))

    def finish(self) -> None:
        self._append(self._redactor.feed(self._decoder.decode(b"", True)) + self._redactor.flush())

    def read(self, offset: int, limit: int) -> Json:
        offset = min(max(offset, 0), self.total)
        if self._file:
            with self._file.open("rb") as handle:
                handle.seek(offset)
                data = handle.read(limit)
        else:
            offset = max(offset, self._base)
            data = bytes(self._data[offset - self._base : offset - self._base + limit])
        if offset + len(data) < self.total:
            # Do not cut a character in half.
            while data and (data[-1] & 0xC0) == 0x80:
                data = data[:-1]
            if data and data[-1] >= 0xC0:
                data = data[:-1]
        return {
            "text": data.decode("utf-8", "replace"),
            "next": offset + len(data),
            "total": self.total,
            "dropped": self.dropped,
        }

    def tail(self, limit: int) -> Json:
        return self.read(max(self.total - limit, 0), limit)

    def partial(self) -> str:
        return self._redactor.peek_partial()


class Execution:
    def __init__(self, params: Json, target: Target, secrets: list[str], spool: Path | None) -> None:
        self.id = str(params["id"])
        if not re.fullmatch(r"[a-z]{3}_[0-9a-f]{16,32}", self.id):
            raise GateError("invalid_id", "Invalid execution id.")
        self.kind = str(params["kind"])
        self.agent_id = str(params["agent_id"])
        self.target = target
        self.command = str(params.get("command", ""))
        self.directory: str | None = params.get("directory")
        self.stdin: str | None = params.get("stdin")
        self.timeout = float(params.get("timeout", 120))
        self.idle_timeout = float(params.get("idle_timeout", 900))
        self.size = (int(params.get("columns", 160)), int(params.get("rows", 48)))
        self.state = "running"
        self.reason: str | None = None
        self.exit_code: int | None = None
        self.started = float(params.get("started_at") or time.time())
        self.finished: float | None = None
        self.last_used = time.time()
        self.connected = False
        self.stop_reason: str | None = None
        self.stop = asyncio.Event()
        self.process: asyncssh.SSHClientProcess[bytes] | None = None
        self.task: asyncio.Task[None] | None = None
        self._changed = asyncio.Event()
        self.out = Output(secrets, spool / f"{self.id}.out" if spool else None)
        self.err = Output(secrets, spool / f"{self.id}.err" if spool else None)
        self._secrets = secrets
        self._spool = spool

    def reset_output(self) -> None:
        self.out = Output(self._secrets, self._spool / f"{self.id}.out" if self._spool else None)
        self.err = Output(self._secrets, self._spool / f"{self.id}.err" if self._spool else None)

    def notify(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    async def wait_change(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self._changed.wait()

    def request_stop(self, reason: str) -> None:
        self.stop_reason = self.stop_reason or reason
        self.stop.set()

    def view(self) -> Json:
        return {
            "id": self.id,
            "kind": self.kind,
            "agent_id": self.agent_id,
            "server_id": self.target.server_id,
            "state": self.state,
            "reason": self.reason,
            "exit_code": self.exit_code,
            "started_at": self.started,
            "finished_at": self.finished,
            "connected": self.connected,
            "last_used": self.last_used,
        }


def wrap_command(target: Target, command: str, directory: str | None) -> str:
    """The command line sent to the server's own shell."""
    if target.platform == "windows":
        # The default shell may be cmd or PowerShell; 'cd' works in both.
        return f'cd "{directory}" && {command}' if directory else command
    script = f"cd -- {shlex.quote(directory)} || exit 1\n{command}" if directory else command
    if target.login_shell:
        return f'exec "$SHELL" -lc {shlex.quote(script)}'
    return script


# The job runs in its own session on the remote host and records its result in
# files, so it does not depend on the SSH connection that started it.
_LAUNCH = """\
umask 077
d="$HOME/.nestyx-gate/jobs/{id}"
mkdir -p "$d" && cat > "$d/run" || exit 90
: > "$d/out"; : > "$d/err"
cat > "$d/wrap" <<'NESTYX_WRAP'
d="$HOME/.nestyx-gate/jobs/{id}"
echo $$ > "$d/pid"
cd "$HOME"
"${{SHELL:-/bin/sh}}" {login}"$d/run" > "$d/out" 2> "$d/err" < /dev/null
s=$?
echo "$s" > "$d/exit.tmp" && mv "$d/exit.tmp" "$d/exit"
NESTYX_WRAP
if command -v setsid > /dev/null 2>&1; then
  setsid sh "$d/wrap" < /dev/null > /dev/null 2>&1 &
else
  set -m
  nohup sh "$d/wrap" < /dev/null > /dev/null 2>&1 &
fi
i=0
while [ ! -s "$d/pid" ] && [ "$i" -lt 50 ]; do sleep 0.1; i=$((i+1)); done
[ -s "$d/pid" ] && echo started
"""
# After a reboot the recorded process id may belong to something else.
_OWN = '{{ cat "/proc/$p/cmdline" 2> /dev/null || ps -o args= -p "$p"; }} 2> /dev/null | grep -q "{id}"'
_POLL = (
    """\
cd "$HOME/.nestyx-gate/jobs/{id}" 2> /dev/null || {{ echo "gone -"; exit 0; }}
e=-; [ -f exit ] && e=$(cat exit)
p=$(cat pid 2> /dev/null)
a=dead; kill -0 "$p" 2> /dev/null && """
    + _OWN
    + """ && a=alive
echo "$e $a"
tail -c +{out} out | head -c {chunk}
tail -c +{err} err | head -c {chunk} >&2
"""
)
_KILL = (
    """\
cd "$HOME/.nestyx-gate/jobs/{id}" 2> /dev/null || exit 0
p=$(cat pid) || exit 0
if kill -0 "$p" 2> /dev/null; then """
    + _OWN
    + """ || exit 0; fi
kill -s TERM -- "-$p" 2> /dev/null
i=0
while kill -0 -- "-$p" 2> /dev/null && [ "$i" -lt 30 ]; do sleep 0.1; i=$((i+1)); done
kill -s KILL -- "-$p" 2> /dev/null
exit 0
"""
)
_CLEAN = 'rm -rf -- "$HOME/.nestyx-gate/jobs/{id}"'


def _sh(script: str) -> str:
    return f"sh -c {shlex.quote(script)}"


class Engine:
    def __init__(self, pool: SshPool, spool: Path, emit: Callable[[Json], None]) -> None:
        self._pool = pool
        self._spool = spool
        self._emit = emit
        self._items: dict[str, Execution] = {}
        self._janitor: asyncio.Task[None] | None = None
        self.frozen = True

    async def start(self) -> None:
        self._janitor = asyncio.create_task(self._clean())

    async def stop(self) -> None:
        """Shut down without touching detached jobs: they are reattached later."""
        if self._janitor:
            self._janitor.cancel()
        for item in self._items.values():
            if item.task and not item.task.done():
                item.task.cancel()
        await asyncio.gather(*(i.task for i in self._items.values() if i.task), return_exceptions=True)

    def get(self, execution_id: str) -> Execution:
        item = self._items.get(execution_id)
        if item is None:
            raise not_found("execution")
        return item

    def views(self) -> list[Json]:
        return [i.view() for i in self._items.values()]

    def launch(self, params: Json, *, resume: bool = False) -> Execution:
        if self.frozen:
            raise kill_switch()
        active = sum(1 for i in self._items.values() if i.state == "running")
        if active >= MAX_ACTIVE:
            raise GateError("gateway_busy", "Too many operations are running on the gateway.", 429)
        target = Target.from_json(params["target"])
        existing = self._items.get(str(params["id"]))
        if existing:
            return existing
        secrets = self._pool.redaction_values(target)
        item = Execution(params, target, secrets, self._spool if params["kind"] == "job" else None)
        runner = {
            "command": self._command,
            "session": self._session,
            "job": self._attached_job if target.platform == "windows" else self._job,
        }.get(item.kind)
        if runner is None:
            raise GateError("invalid_kind", "Unknown execution kind.")
        self._items[item.id] = item
        item.task = asyncio.create_task(self._guard(item, runner, resume))
        return item

    async def _guard(self, item: Execution, runner: Callable[[Execution, bool], Any], resume: bool) -> None:
        state, reason = "failed", None
        try:
            state, reason = await runner(item, resume)
        except GateError as exc:
            state, reason = "failed", exc.code
            item.err.feed(f"nestyx-gate: {exc.message}\n".encode())
        except asyncssh.ChannelOpenError:
            state, reason = "failed", "channel_refused"
            item.err.feed(b"nestyx-gate: the server refused to open a channel for this operation.\n")
        except (asyncssh.Error, OSError):
            state, reason = "lost", "connection_lost"
        except asyncio.CancelledError:
            # The gateway is shutting down. Detached jobs keep their 'running'
            # state in the database and are picked up again after the restart.
            if item.kind == "job" and item.target.platform != "windows":
                return
            state, reason = "lost", "gateway_stopped"
        except Exception:
            log.exception("execution %s failed", item.id)
            state, reason = "failed", "internal_error"
        item.out.finish()
        item.err.finish()
        item.state, item.reason = state, reason
        item.finished = time.time()
        item.connected = False
        item.process = None
        item.notify()
        self._emit({"type": "execution", **item.view()})

    # -- commands and sessions -----------------------------------------------

    async def _pump(self, item: Execution, reader: asyncssh.SSHReader[bytes], output: Output) -> None:
        while data := await reader.read(65536):
            output.feed(data)
            item.notify()

    async def _attached(self, item: Execution, limit: float, **options: Any) -> tuple[str, str | None]:
        """Run a process whose life is tied to its channel."""
        async with self._pool.use(item.target) as connection:
            process = await connection.create_process(encoding=None, **options)
            item.process = process
            item.connected = True
            self._emit({"type": "execution", **item.view()})
            pumps = [
                asyncio.create_task(self._pump(item, process.stdout, item.out)),
                asyncio.create_task(self._pump(item, process.stderr, item.err)),
            ]
            if item.kind != "session":
                if item.stdin:
                    process.stdin.write(item.stdin.encode())
                process.stdin.write_eof()
            waiter = asyncio.create_task(process.wait_closed())
            stopper = asyncio.create_task(item.stop.wait())
            state, reason = "", None
            try:
                deadline = item.started + limit
                while not waiter.done():
                    wait = deadline - time.time()
                    if item.kind == "session":
                        wait = min(wait, item.last_used + item.idle_timeout - time.time())
                    done, _ = await asyncio.wait(
                        {waiter, stopper}, timeout=max(wait, 0), return_when=asyncio.FIRST_COMPLETED
                    )
                    if waiter in done:
                        break
                    if stopper in done:
                        state, reason = "cancelled", item.stop_reason
                    elif time.time() >= deadline:
                        state, reason = "timed_out", "time_limit"
                    elif item.kind == "session" and time.time() >= item.last_used + item.idle_timeout:
                        state, reason = "timed_out", "idle_limit"
                    else:
                        continue
                    await self._terminate(process, waiter)
                    break
            finally:
                stopper.cancel()
                process.close()
                with contextlib.suppress(TimeoutError, asyncssh.Error, OSError):
                    async with asyncio.timeout(5):
                        await asyncio.gather(*pumps)
                for pump in pumps:
                    pump.cancel()
                waiter.cancel()
            item.exit_code = process.exit_status if process.exit_status != -1 else None
            if state:
                return state, reason
            if process.exit_status is None:
                return "lost", "connection_lost"
            if process.exit_signal:
                return "failed", f"signal_{process.exit_signal[0]}"
            return ("succeeded" if process.exit_status == 0 else "failed"), None

    @staticmethod
    async def _terminate(process: asyncssh.SSHClientProcess[bytes], waiter: asyncio.Task[None]) -> None:
        for signal, patience in (("TERM", 3), ("KILL", 2)):
            with contextlib.suppress(OSError):
                process.send_signal(signal)
            done, _ = await asyncio.wait({waiter}, timeout=patience)
            if done:
                return

    async def _command(self, item: Execution, _: bool) -> tuple[str, str | None]:
        command = wrap_command(item.target, item.command, item.directory)
        return await self._attached(item, item.timeout, command=command)

    async def _attached_job(self, item: Execution, resume: bool) -> tuple[str, str | None]:
        if resume:
            return "lost", "gateway_stopped"
        return await self._command(item, resume)

    async def _session(self, item: Execution, _: bool) -> tuple[str, str | None]:
        return await self._attached(
            item, item.timeout, command=None, term_type="xterm-256color", term_size=item.size
        )

    def write(self, item: Execution, data: str) -> None:
        if item.kind != "session" or item.state != "running" or item.process is None:
            raise GateError("session_closed", "The session is not open.", 409)
        item.last_used = time.time()
        item.process.stdin.write(data.encode())

    # -- detached jobs -------------------------------------------------------

    async def _job(self, item: Execution, resume: bool) -> tuple[str, str | None]:
        started = resume
        offsets = [0, 0]
        idle, failures, dead = 0.5, 0, 0
        while True:
            try:
                async with self._pool.use(item.target) as connection:
                    if not started:
                        await self._start_job(connection, item)
                        started = True
                    item.connected, failures = True, 0
                    self._emit({"type": "execution", **item.view()})
                    while True:
                        if item.stop.is_set() or time.time() >= item.started + item.timeout:
                            await connection.run(_sh(_KILL.format(id=item.id)), check=False)
                            await self._poll_job(connection, item, offsets)
                            await connection.run(_sh(_CLEAN.format(id=item.id)), check=False)
                            if item.stop.is_set():
                                return "cancelled", item.stop_reason
                            return "timed_out", "time_limit"
                        status, alive, read = await self._poll_job(connection, item, offsets)
                        if status == "gone":
                            return "lost", "remote_files_missing"
                        if read >= POLL_CHUNK:
                            continue
                        if status != "-":
                            item.exit_code = int(status) if status.isdigit() else None
                            await connection.run(_sh(_CLEAN.format(id=item.id)), check=False)
                            return ("succeeded" if item.exit_code == 0 else "failed"), None
                        dead = 0 if alive else dead + 1
                        if dead >= 3:
                            await connection.run(_sh(_CLEAN.format(id=item.id)), check=False)
                            return "failed", "killed_on_server"
                        idle = 0.3 if read else min(idle * 1.5, 3)
                        with contextlib.suppress(TimeoutError):
                            async with asyncio.timeout(idle):
                                await item.stop.wait()
            except (GateError, asyncssh.Error, OSError) as exc:
                if not started:
                    raise
                item.connected = False
                failures += 1
                if isinstance(exc, GateError) and exc.code in ("host_key_mismatch", "kill_switch_active"):
                    return "lost", exc.code
                if item.stop.is_set() or time.time() >= item.started + item.timeout + 600:
                    # It cannot be stopped because the server cannot be reached.
                    return "lost", "server_unreachable"
                log.info("job %s: reconnecting (attempt %d)", item.id, failures)
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(min(60, 2**failures)):
                        await item.stop.wait()

    async def _start_job(self, connection: asyncssh.SSHClientConnection, item: Execution) -> None:
        script = item.command + "\n"
        if item.directory:
            script = f"cd -- {shlex.quote(item.directory)} || exit 1\n" + script
        launcher = _LAUNCH.format(id=item.id, login="-l " if item.target.login_shell else "")
        done = await connection.run(_sh(launcher), input=script.encode(), encoding=None, check=False)
        if b"started" not in bytes(done.stdout or b""):  # type: ignore[arg-type]
            raise GateError(
                "job_not_started",
                "The job could not be started. The account needs a writable home directory and a POSIX shell.",
                502,
            )

    async def _poll_job(
        self, connection: asyncssh.SSHClientConnection, item: Execution, offsets: list[int]
    ) -> tuple[str, bool, int]:
        script = _POLL.format(id=item.id, out=offsets[0] + 1, err=offsets[1] + 1, chunk=POLL_CHUNK)
        async with asyncio.timeout(60):
            done = await connection.run(_sh(script), encoding=None, check=False)
        header, _, out = bytes(done.stdout or b"").partition(b"\n")  # type: ignore[arg-type]
        err = bytes(done.stderr or b"")  # type: ignore[arg-type]
        fields = header.decode("ascii", "replace").split()
        if len(fields) != 2:
            raise OSError("unexpected poll reply")
        if fields[0] != "gone":
            offsets[0] += len(out)
            offsets[1] += len(err)
            item.out.feed(out)
            item.err.feed(err)
            if out or err:
                item.notify()
        return fields[0], fields[1] == "alive", max(len(out), len(err))

    # -- control -------------------------------------------------------------

    async def cancel(self, items: list[Execution], reason: str, wait: float = 12) -> None:
        for item in items:
            item.request_stop(reason)
        tasks = [i.task for i in items if i.task and not i.task.done()]
        if tasks:
            await asyncio.wait(tasks, timeout=wait)

    def select(
        self, agent_id: str | None = None, server_id: str | None = None, ids: list[str] | None = None
    ) -> list[Execution]:
        return [
            i
            for i in self._items.values()
            if i.state == "running"
            and (agent_id is None or i.agent_id == agent_id)
            and (server_id is None or i.target.server_id == server_id)
            and (ids is None or i.id in ids)
        ]

    def stored_output(self, execution_id: str, stream: str, offset: int, limit: int) -> Json:
        """Output of a job that finished before the last restart."""
        if not re.fullmatch(r"[a-z]{3}_[0-9a-f]{16,32}", execution_id) or stream not in ("out", "err"):
            raise not_found("execution")
        path = self._spool / f"{execution_id}.{stream}"
        if not path.exists():
            return {"text": "", "next": 0, "total": 0, "dropped": False}
        total = path.stat().st_size
        offset = min(max(offset, 0), total)
        with path.open("rb") as handle:
            handle.seek(offset)
            data = handle.read(limit)
        return {
            "text": data.decode("utf-8", "replace"),
            "next": offset + len(data),
            "total": total,
            "dropped": False,
        }

    def purge(self, execution_ids: list[str]) -> None:
        for execution_id in execution_ids:
            if re.fullmatch(r"[a-z]{3}_[0-9a-f]{16,32}", execution_id):
                for stream in ("out", "err"):
                    (self._spool / f"{execution_id}.{stream}").unlink(missing_ok=True)

    async def _clean(self) -> None:
        while True:
            await asyncio.sleep(60)
            limit = time.time() - RETENTION
            for item in list(self._items.values()):
                if item.finished and item.finished < limit:
                    del self._items[item.id]
