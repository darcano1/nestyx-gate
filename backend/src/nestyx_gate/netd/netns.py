"""Anonymous network namespaces and the few commands netd runs.

A namespace is kept alive only by a file descriptor. Nothing is mounted or
written to disk, so when netd exits the kernel removes the tunnels by itself.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import socket
import subprocess
import threading
from collections.abc import Callable, Iterator, Sequence

from .validate import NetdError

log = logging.getLogger("nestyx_gate.netd")

_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
_KEYLIKE = re.compile(r"[A-Za-z0-9+/]{42,}={0,2}")


def run(argv: Sequence[str], *, stdin: str | None = None, fds: Sequence[int] = (), check: bool = True) -> str:
    """Run a system tool from an argv array. Never uses a shell."""
    try:
        done = subprocess.run(
            list(argv),
            input=stdin,
            stdin=subprocess.DEVNULL if stdin is None else None,
            capture_output=True,
            text=True,
            env=_ENV,
            pass_fds=tuple(fds),
            timeout=15,
            check=False,
        )
    except FileNotFoundError:
        raise NetdError("tool_missing", f"'{argv[0]}' is not installed on the gateway.") from None
    except subprocess.TimeoutExpired:
        raise NetdError("network_setup_failed", f"'{argv[0]}' did not finish in time.") from None
    if check and done.returncode != 0:
        # Tools may echo a rejected key; keep it out of the journal.
        log.error("%s failed: %s", argv[0], _KEYLIKE.sub("<key>", done.stderr.strip())[:500])
        raise NetdError("network_setup_failed", f"'{argv[0]}' failed. Details are in the netd journal.")
    return done.stdout


def _in_thread[T](function: Callable[[], T]) -> T:
    """Run in a throwaway thread: setns/unshare only affect the calling thread."""
    result: list[T] = []
    error: list[BaseException] = []

    def body() -> None:
        try:
            result.append(function())
        except BaseException as exc:
            error.append(exc)

    thread = threading.Thread(target=body)
    thread.start()
    thread.join()
    if error:
        raise error[0]
    return result[0]


class Namespace:
    def __init__(self) -> None:
        def create() -> int:
            os.unshare(os.CLONE_NEWNET)
            return os.open("/proc/thread-self/ns/net", os.O_RDONLY | os.O_CLOEXEC)

        self._lock = threading.Lock()
        try:
            self._fd = _in_thread(create)
        except OSError as exc:
            log.error("cannot create a network namespace: %s", exc)
            raise NetdError(
                "namespaces_unavailable",
                "The gateway host does not allow creating network namespaces.",
            ) from None
        self.run("ip", "link", "set", "dev", "lo", "up")

    @contextlib.contextmanager
    def _open(self) -> Iterator[int]:
        """A private descriptor. After close() the number may already mean another namespace."""
        with self._lock:
            if self._fd < 0:
                raise NetdError("tunnel_down", "The tunnel is not active.")
            fd = os.dup(self._fd)
        try:
            yield fd
        finally:
            os.close(fd)

    def run(self, *argv: str, stdin: str | None = None, check: bool = True) -> str:
        with self._open() as fd:
            return run(
                ["nsenter", f"--net=/proc/self/fd/{fd}", "--", *argv], stdin=stdin, fds=[fd], check=check
            )

    def adopt(self, device: str) -> None:
        """Move a device from the host namespace into this one."""
        with self._open() as fd:
            run(["ip", "link", "set", "dev", device, "netns", f"/proc/self/fd/{fd}"], fds=[fd])

    def socket(self, family: int, kind: int) -> socket.socket:
        """Create a socket that belongs to this namespace."""

        with self._open() as fd:

            def create() -> socket.socket:
                os.setns(fd, os.CLONE_NEWNET)
                return socket.socket(family, kind | socket.SOCK_CLOEXEC | socket.SOCK_NONBLOCK)

            return _in_thread(create)

    def firewall(self, device: str) -> None:
        """Only outbound TCP and DNS may leave; nothing may connect in."""
        self.run(
            "nft",
            "-f",
            "-",
            stdin=f"""
table inet nestyx_gate {{
  chain input {{
    type filter hook input priority 0; policy drop;
    ct state established,related accept
  }}
  chain forward {{
    type filter hook forward priority 0; policy drop;
  }}
  chain output {{
    type filter hook output priority 0; policy drop;
    ct state established,related accept
    oifname "{device}" meta l4proto tcp accept
    oifname "{device}" udp dport 53 accept
  }}
}}
""",
        )

    def close(self) -> None:
        with self._lock:
            if self._fd >= 0:
                os.close(self._fd)
                self._fd = -1
