"""The executor process: IPC surface over vault, tunnels and SSH.

There is intentionally no method that returns a stored secret.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import signal
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import asyncssh

from ..common.config import Config
from ..common.errors import GateError
from ..common.ipc import CHUNK, Call, Server
from . import vpnconf
from .execution import Engine
from .ssh import SshPool, Target, fingerprint, load_private_key
from .transfer import Files, open_files
from .tunnels import NetdClient, TunnelManager, VpnRef, kill_switch
from .vault import Keyring, LocalVault

log = logging.getLogger("nestyx_gate.executor")
Json = dict[str, Any]


class Executor:
    def __init__(self, config: Config, allowed_uids: list[int]) -> None:
        self.vault = LocalVault(config.vault_db, Keyring.load(config.master_key))
        self._subscribers: set[asyncio.Queue[Json]] = set()
        self.tunnels = TunnelManager(NetdClient(config.socket("netd")), self.vault, self.emit)
        self.pool = SshPool(self.tunnels, self.vault, self.emit)
        self._spool: Path = config.spool_dir
        self._spool.mkdir(mode=0o700, parents=True, exist_ok=True)
        for leftover in self._spool.glob("tmp-*"):
            leftover.unlink()
        self.engine = Engine(self.pool, self._spool, self.emit)
        self._file_tasks: set[asyncio.Task[Any]] = set()
        self._switching = asyncio.Lock()
        self.server = Server(config.socket("executor"), allowed_uids)
        self._register()

    def emit(self, event: Json) -> None:
        for queue in self._subscribers:
            if queue.full():
                # A stuck subscriber resynchronises after reconnecting.
                continue
            queue.put_nowait(event)

    @contextlib.contextmanager
    def _temporary(self) -> Any:
        path = self._spool / f"tmp-{secrets.token_hex(8)}"
        path.touch(mode=0o600)
        try:
            yield path
        finally:
            path.unlink(missing_ok=True)

    def _freeze(self, frozen: bool) -> None:
        self.engine.frozen = self.tunnels.frozen = frozen

    async def _halt(self) -> None:
        """Stop everything. A detached job on a server that does not answer is tried again until
        it is confirmed as stopped; nothing else may connect meanwhile."""
        self._freeze(True)
        for task in list(self._file_tasks):
            task.cancel()
        await self.engine.cancel(self.engine.running(), "kill_switch")
        await self.pool.close()
        await self.tunnels.close_all()

    def _register(self) -> None:
        method = self.server.method
        vault, engine, pool, tunnels = self.vault, self.engine, self.pool, self.tunnels

        def vpn(call: Call, key: str = "vpn") -> VpnRef | None:
            data = call.params.get(key)
            return VpnRef.from_json(data) if data else None

        # -- lifecycle ---------------------------------------------------------

        @method("status")
        async def status(_: Call) -> Json:
            return {
                "frozen": engine.frozen,
                "vault": vault.status(),
                "vpns": tunnels.views(),
                "executions": engine.views(),
            }

        @method("sync")
        async def sync(call: Call) -> Json:
            """Control announces its state after either side restarted."""
            frozen, stop = bool(call.params["frozen"]), call.params["stop"]
            async with self._switching:
                if frozen and not engine.frozen:
                    await self._halt()
                self._freeze(frozen)
            for job in call.params["jobs"]:
                with contextlib.suppress(GateError):
                    engine.resume(job, stop.get(job["id"]))
            for item in engine.running(list(stop)):
                item.request_stop(stop[item.id])
            await tunnels.sync([VpnRef.from_json(v) for v in call.params["vpns"]])
            return {"executions": engine.views(), "vpns": tunnels.views()}

        @method("events")
        async def events(call: Call) -> Json:
            queue: asyncio.Queue[Json] = asyncio.Queue(1000)
            self._subscribers.add(queue)
            try:
                await call.send({"type": "ready"})
                while True:
                    await call.send(await queue.get())
            finally:
                self._subscribers.discard(queue)

        @method("freeze")
        async def freeze(_: Call) -> Json:
            async with self._switching:
                await self._halt()
            return {"unconfirmed": len(engine.running())}

        @method("unfreeze")
        async def unfreeze(_: Call) -> Json:
            async with self._switching:
                self._freeze(False)
            return {}

        @method("terminate")
        async def terminate(call: Call) -> Json:
            p, ids = call.params, [str(i) for i in call.params["ids"]]
            engine.forbid(ids)
            await engine.cancel(engine.running(ids), str(p["reason"]))
            if p.get("server_id"):
                await pool.close(p["server_id"])
            return {}

        # -- secrets -----------------------------------------------------------

        @method("secret.put")
        async def secret_put(call: Call) -> Json:
            p = call.params
            if p["kind"] == "ssh_key":
                key = load_private_key(str(p["private_key"]), p.get("passphrase") or None)
                public = key.export_public_key().decode()
                payload = {"private_key": p["private_key"], "passphrase": p.get("passphrase") or None}
                info = fingerprint(public)
                return {"secret_id": vault.put("ssh_key", payload, info), "public": info}
            if p["kind"] == "ssh_password":
                target = Target.from_json({**p["target"], "auth": {"kind": "password", "secret_id": ""}})
                payload = {
                    "password": str(p["password"]),
                    "binding": target.binding,
                    "host_keys": list(target.host_keys),
                }
                return {"secret_id": vault.put("ssh_password", payload, {}), "public": {}}
            raise GateError("invalid_kind", "Unknown credential kind.")

        @method("secret.generate_key")
        async def secret_generate(call: Call) -> Json:
            comment = str(call.params["comment"])
            key = asyncssh.generate_private_key("ssh-ed25519", comment=comment)
            info = fingerprint(key.export_public_key().decode())
            payload = {"private_key": key.export_private_key().decode(), "passphrase": None}
            return {"secret_id": vault.put("ssh_key", payload, info), "public": info}

        @method("secret.delete")
        async def secret_delete(call: Call) -> Json:
            vault.delete(str(call.params["secret_id"]))
            return {}

        @method("secret.describe")
        async def secret_describe(call: Call) -> Json:
            return {"secrets": vault.describe(call.params["secret_ids"])}

        # -- networks ----------------------------------------------------------

        def parse(p: Json) -> vpnconf.Parsed:
            return vpnconf.parse(str(p["kind"]), str(p["text"]), p.get("attachments") or {})

        @method("vpn.validate")
        async def vpn_validate(call: Call) -> Json:
            parsed = parse(call.params)
            return {"ok": parsed.ok, "public": parsed.public, "findings": parsed.findings}

        @method("vpn.import")
        async def vpn_import(call: Call) -> Json:
            p = call.params
            parsed = parse(p)
            if not parsed.ok:
                raise GateError(
                    "vpn_file_rejected", "The VPN file was rejected.", 422, findings=parsed.findings
                )
            if parsed.kind == "openvpn":
                if parsed.public["needs_login"] and not (p.get("username") and p.get("password")):
                    raise GateError("vpn_login_required", "This VPN needs a user name and password.", 422)
                if parsed.public["needs_key_passphrase"] and not p.get("key_passphrase"):
                    raise GateError(
                        "vpn_passphrase_required", "The client key is encrypted. Enter its passphrase.", 422
                    )
                if p.get("username"):
                    parsed.params |= {"username": p["username"], "password": p["password"]}
                if p.get("key_passphrase"):
                    parsed.params["key_passphrase"] = p["key_passphrase"]
            secret_id = vault.put(f"vpn_{parsed.kind}", parsed.params, {})
            return {"secret_id": secret_id, "public": parsed.public, "findings": parsed.findings}

        @method("vpn.connect")
        async def vpn_connect(call: Call) -> Json:
            ref = vpn(call)
            assert ref
            return await tunnels.connect(ref)

        @method("vpn.disconnect")
        async def vpn_disconnect(call: Call) -> Json:
            await tunnels.disconnect(str(call.params["vpn_id"]), bool(call.params.get("force")))
            return {}

        @method("vpn.diagnostics")
        async def vpn_diagnostics(call: Call) -> Json:
            return await tunnels.diagnostics(str(call.params["vpn_id"]))

        # -- servers -----------------------------------------------------------

        @method("ssh.scan")
        async def ssh_scan(call: Call) -> Json:
            p = call.params
            return {"host_keys": await pool.scan_host_keys(vpn(call), str(p["host"]), int(p["port"]))}

        @method("ssh.test")
        async def ssh_test(call: Call) -> Json:
            return await pool.test(Target.from_json(call.params["target"]))

        # -- execution ---------------------------------------------------------

        @method("exec.start")
        async def exec_start(call: Call) -> Json:
            return engine.launch(call.params).view()

        @method("exec.read")
        async def exec_read(call: Call) -> Json:
            p = call.params
            limit = min(int(p.get("limit", 65536)), 1024 * 1024)
            item = engine.get(str(p["id"]))
            if p.get("touch"):
                item.last_used = time.time()
            wait = min(float(p.get("wait", 0)), 60)
            deadline = time.time() + wait
            until_done = bool(p.get("until_done"))
            interactive = item.kind == "session"
            while item.state == "running" and time.time() < deadline:
                fresh = item.out.total > p.get("stdout", 0) or item.err.total > p.get("stderr", 0)
                if not until_done and (fresh or (interactive and item.out.partial())):
                    # Give a chatty process a moment to finish its thought.
                    await asyncio.sleep(0.15)
                    break
                await item.wait_change(deadline - time.time())
            tail = p.get("tail")
            return {
                **item.view(),
                "stdout": item.out.tail(int(tail)) if tail else item.out.read(int(p.get("stdout", 0)), limit),
                "stderr": item.err.tail(int(tail)) if tail else item.err.read(int(p.get("stderr", 0)), limit),
                "partial": item.out.partial() if item.kind == "session" else "",
            }

        @method("exec.stored")
        async def exec_stored(call: Call) -> Json:
            p = call.params
            limit = min(int(p.get("limit", 65536)), 1024 * 1024)
            return {
                "stdout": engine.stored_output(str(p["id"]), "out", int(p.get("stdout", 0)), limit),
                "stderr": engine.stored_output(str(p["id"]), "err", int(p.get("stderr", 0)), limit),
            }

        @method("exec.purge")
        async def exec_purge(call: Call) -> Json:
            engine.purge(list(call.params["ids"]))
            return {}

        @method("exec.write")
        async def exec_write(call: Call) -> Json:
            engine.write(engine.get(str(call.params["id"])), str(call.params["data"]))
            return {}

        # -- files -------------------------------------------------------------

        @contextlib.asynccontextmanager
        async def files(p: Json) -> AsyncIterator[Files]:
            if engine.frozen:
                raise kill_switch()
            task = asyncio.current_task()
            assert task
            self._file_tasks.add(task)
            try:
                async with open_files(pool, Target.from_json(p["target"]), p.get("roots")) as remote:
                    yield remote
            finally:
                self._file_tasks.discard(task)

        @method("files.resolve")
        async def files_resolve(call: Call) -> Json:
            """Real paths of what a restricted command may touch, or an error."""
            async with files(call.params) as remote:
                return {"paths": [await remote.resolve(str(p)) for p in call.params["paths"]]}

        @method("files.list")
        async def files_list(call: Call) -> Json:
            async with files(call.params) as remote:
                result: Json = await remote.listing(str(call.params["path"]))
                return result

        @method("files.get")
        async def files_get(call: Call) -> Json:
            p, size = call.params, 0
            async with files(p) as remote:
                if p.get("directory"):
                    with self._temporary() as archive:
                        info: Json = await remote.pack(str(p["path"]), archive, int(p["limit"]))
                        with archive.open("rb") as handle:
                            while data := handle.read(CHUNK):
                                await call.send({}, data)
                        return info
                length = p.get("length")
                async for data in remote.read(
                    str(p["path"]), int(p["limit"]), int(p.get("offset", 0)), length
                ):
                    size += len(data)
                    await call.send({}, data)
                return {"bytes": size}

        @method("files.put", uploads=True)
        async def files_put(call: Call) -> Json:
            p = call.params
            limit = int(p["limit"])
            async with files(p) as remote:
                if not p.get("directory"):
                    result: Json = await remote.write(str(p["path"]), call.chunks(), limit, p.get("mode"))
                    return result
                with self._temporary() as archive:
                    await _receive(call.chunks(), archive, limit)
                    unpacked: Json = await remote.unpack(str(p["path"]), archive, limit * 4)
                    return unpacked

    async def run(self) -> None:
        await self.tunnels.start()
        await self.engine.start()
        await self.server.start()
        log.info("executor ready, waiting for control")
        stop = asyncio.Event()
        for number in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(number, stop.set)
        await stop.wait()
        await self.server.stop()
        await self.engine.stop()
        await self.pool.close()
        await self.tunnels.stop()
        self.vault.close()


async def _receive(chunks: AsyncIterator[bytes], destination: Path, limit: int) -> None:
    size = 0
    with destination.open("wb") as handle:
        async for chunk in chunks:
            size += len(chunk)
            if size > limit:
                raise GateError("file_too_large", f"The upload is larger than {limit} bytes.", 413)
            handle.write(chunk)


def main(config: Config) -> None:
    # Key material must not end up in a core dump or be readable via ptrace.
    import ctypes
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
    asyncssh.set_log_level(logging.WARNING)
    asyncio.run(Executor(config, [config.users.uid("control")]).run())
