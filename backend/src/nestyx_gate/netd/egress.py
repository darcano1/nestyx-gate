"""Where the openvpn processes may send packets.

openvpn has to reach its server through the network of the gateway, so it cannot
live in the tunnel namespace. Its traffic is limited here instead: each process
runs with its own group id, and packets from that group may only go to the
servers of its own tunnel. A process taken over by a hostile VPN server can then
reach neither the local network nor the services of the gateway, and because the
group ids differ it may not trace the openvpn process of another tunnel either.

The rules match only packets of the openvpn account. Everything else on the
machine passes this table untouched.
"""

from __future__ import annotations

import grp
import ipaddress
import threading
from collections.abc import Sequence

from .netns import run
from .validate import NetdError

Remote = tuple[str, int, str]

#: Group ids that systemd documents as unused and Debian does not assign.
GROUPS = range(60578, 60706)


def ruleset(table: str, uid: int, remotes: dict[int, Sequence[Remote]]) -> str:
    """A complete replacement of the table, applied by nft in one transaction."""
    rules = []
    for gid, servers in remotes.items():
        for address, port, proto in servers:
            family = "ip6" if ipaddress.ip_address(address).version == 6 else "ip"
            layer = "udp" if proto.startswith("udp") else "tcp"
            rules.append(f"meta skgid {gid} {family} daddr {address} {layer} dport {port} accept")
    body = "\n    ".join(rules)
    return f"""
table inet {table} {{}}
delete table inet {table}
table inet {table} {{
  chain openvpn {{
    {body}
    counter drop
  }}
  chain output {{
    type filter hook output priority 0; policy accept;
    meta skuid {uid} jump openvpn
  }}
}}
"""


def _registered(gid: int) -> bool:
    try:
        grp.getgrgid(gid)
    except KeyError:
        return False
    return True


class Egress:
    def __init__(self, uid: int) -> None:
        self._uid = uid
        self._table = f"nestyx_gate_{uid}"
        self._remotes: dict[int, Sequence[Remote]] = {}
        self._lock = threading.Lock()

    def _apply(self, check: bool = True) -> None:
        run(["nft", "-f", "-"], stdin=ruleset(self._table, self._uid, self._remotes), check=check)

    def admit(self, remotes: Sequence[Remote]) -> int:
        """Reserve a group id that may reach exactly these servers."""
        with self._lock:
            gid = next((g for g in GROUPS if g not in self._remotes and not _registered(g)), None)
            if gid is None:
                raise NetdError("too_many_tunnels", "No free group id is left for another OpenVPN tunnel.")
            self._remotes[gid] = remotes
            try:
                self._apply()
            except BaseException:
                del self._remotes[gid]
                raise
            return gid

    def release(self, gid: int) -> None:
        with self._lock:
            if self._remotes.pop(gid, None) is not None:
                self._apply(check=False)

    def remove(self) -> None:
        run(["nft", "delete", "table", "inet", self._table], check=False)
