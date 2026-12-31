"""VPN lifecycle, isolation and routing."""

from __future__ import annotations

import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import lab as harness

from .conftest import Agent, World, host_routes


def sh(*argv: str) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=False).stdout


def test_direct_ssh(full: Agent) -> None:
    result = full.ok("execute_command", server="direct", command="cat site; echo problem >&2; exit 3")
    assert (result["status"], result["exit_code"]) == ("failed", 3)
    assert result["stdout"] == "site-d\n"
    assert result["stderr"] == "problem\n"


def test_wireguard_with_dns_inside_the_tunnel(full: Agent) -> None:
    """The host name app.internal exists only in the resolver behind the VPN."""
    assert full.ok("execute_command", server="site-a", command="cat site")["stdout"] == "site-a\n"


def test_openvpn(full: Agent) -> None:
    assert full.ok("execute_command", server="site-b", command="cat site")["stdout"] == "site-b\n"


def test_overlapping_vpns_at_the_same_time(world: World, full: Agent) -> None:
    """Both servers are 10.0.0.10. Neither tunnel may ever reach the other site."""

    def run(index: int) -> tuple[str, str]:
        site = "ab"[index % 2]
        result = full.ok(
            "execute_command", server=f"site-{site}", command="cat site; sleep 0.5; echo $LAB_SITE"
        )
        return site, result["stdout"]

    with ThreadPoolExecutor(12) as pool:
        for site, output in pool.map(run, range(24)):
            assert output == f"site-{site}\n{site}\n"
    assert world.vpn_state(world.wireguard)["state"] == "up"
    assert world.vpn_state(world.openvpn)["state"] == "up"


def test_host_network_is_untouched(world: World, full: Agent) -> None:
    for site in ("site-a", "site-b"):
        full.ok("execute_command", server=site, command="true")
    assert world.routes_before
    assert host_routes() == world.routes_before
    assert "10.99." not in sh("ip", "address")
    assert "ngt" not in sh("ip", "-o", "link")
    # Without the gateway's sockets there is no way to the managed network.
    probe = subprocess.run(
        ["timeout", "2", "bash", "-c", "exec 3<>/dev/tcp/10.0.0.10/22"], capture_output=True
    )
    assert probe.returncode != 0


def test_tunnel_namespace_contains_only_the_tunnel(world: World, full: Agent) -> None:
    full.ok("execute_command", server="site-a", command="true")
    found = world.api.call("GET", f"/vpns/{world.wireguard['id']}/diagnostics")
    names = {link["ifname"] for link in found["addresses"]}
    assert names == {"lo", found["device"]}
    assert all(route.get("dev") in names for route in found["routes"])
    assert "policy drop" in found["firewall"]


def test_openvpn_runs_without_privileges(full: Agent) -> None:
    full.ok("execute_command", server="site-b", command="true")
    pids = sh("pgrep", "-u", harness.OVPN_USER, "-x", "openvpn").split()
    assert pids
    for pid in pids:
        status = dict(
            line.split(":\t", 1)
            for line in Path(f"/proc/{pid}/status").read_text().splitlines()
            if ":\t" in line
        )
        assert int(status["CapEff"], 16) == 0
        assert int(status["CapPrm"], 16) == 0
        # The command line must not contain anything about the configuration.
        assert Path(f"/proc/{pid}/cmdline").read_text() == "openvpn\0--config\0stdin\0"


def test_idle_disconnect_but_never_during_a_job(world: World) -> None:
    agent = world.agent(sites="a")
    path = f"/vpns/{world.wireguard['id']}"
    world.api.call("PATCH", path, {"idle_timeout": 30})
    try:
        job = agent.ok(
            "start_job", server="site-a", command="for i in $(seq 1 50); do echo $i; sleep 1; done"
        )
        time.sleep(45)
        # Far beyond the idle timeout, but the job holds the tunnel.
        state = world.vpn_state(world.wireguard)
        assert (state["state"], state["leases"] > 0) == ("up", True)
        done = agent.wait_job(job["job_id"])
        assert done["status"] == "succeeded"
        assert done["stdout"].split() == [str(i) for i in range(1, 51)]
        # The pooled SSH connection closes after 60 s, then the idle time runs.
        world.wait(lambda: world.vpn_state(world.wireguard)["state"] == "down", 120, "idle disconnect")
        assert agent.ok("execute_command", server="site-a", command="cat site")["stdout"] == "site-a\n"
    finally:
        world.api.call("PATCH", path, {"idle_timeout": 300})


def test_fail_closed_when_the_vpn_is_down(world: World) -> None:
    """The same address answers on the host network here, and must not be used."""
    broken = world.wireguard_body("unreachable")
    broken["text"] = broken["text"].replace(f"{harness.NET}.10:51820", f"{harness.NET}.10:51999")
    vpn = world.api.call("POST", "/vpns", broken)
    host = f"{harness.NET}.30"
    keys = world.api.call("POST", "/servers/scan", {"host": host, "port": 22})["host_keys"]
    body = {
        "alias": "behind-broken-vpn",
        "name": "x",
        "host": host,
        "username": harness.SITES["d"],
        "auth_kind": "key",
        "credential_id": world.key["id"],
        "vpn_id": vpn["id"],
        "host_keys": keys,
    }
    server = world.api.call("POST", "/servers", body)
    try:
        result = world.api.call("POST", f"/servers/{server['id']}/test")
        assert (result["ok"], result["code"]) == (False, "vpn_unavailable")
        assert "was not contacted" in result["message"]
        # A VPN that servers depend on cannot silently disappear either.
        world.api.call("DELETE", f"/vpns/{vpn['id']}", expect=409)
    finally:
        world.api.call("DELETE", f"/servers/{server['id']}")
        world.api.call("DELETE", f"/vpns/{vpn['id']}")


def test_disconnect_refuses_while_in_use(world: World, full: Agent) -> None:
    job = full.ok("start_job", server="site-b", command="sleep 30")
    path = f"/vpns/{world.openvpn['id']}/disconnect"
    world.wait(lambda: world.vpn_state(world.openvpn)["leases"] > 0, 20, "lease")
    assert world.api.call("POST", path, {"force": False}, expect=409)["error"]["code"] == "vpn_in_use"
    full.ok("cancel_job", job_id=job["job_id"])


def test_tunnel_recovers_after_the_vpn_server_restarts(world: World, full: Agent) -> None:
    job = full.ok("start_job", server="site-b", command="for i in $(seq 1 40); do echo $i; sleep 1; done")
    time.sleep(3)
    lab = world.lab
    argv = lab.processes["openvpn-server"].args
    lab.stop_process("openvpn-server")
    time.sleep(8)
    lab._spawn("openvpn-server", argv)
    done = full.wait_job(job["job_id"], 180)
    assert done["status"] == "succeeded"
    assert done["stdout"].split() == [str(i) for i in range(1, 41)]


def test_wrong_vpn_login_is_explained(world: World) -> None:
    vpn = world.api.call("POST", "/vpns", world.openvpn_body("wrong login", password="nope"))
    try:
        error = world.api.call("POST", f"/vpns/{vpn['id']}/connect", expect=502)["error"]
        assert error["code"] == "vpn_unavailable"
        assert "rejected the login" in error["message"]
    finally:
        world.api.call("DELETE", f"/vpns/{vpn['id']}")


def test_malicious_files_never_become_a_tunnel(world: World) -> None:
    marker = harness.ROOT / "pwned"
    wireguard = world.wireguard_body("evil")
    wireguard["text"] = wireguard["text"].replace("[Peer]", f"PostUp = touch {marker}\n\n[Peer]", 1)
    openvpn = world.openvpn_body("evil")
    openvpn["text"] += f"script-security 2\nup /usr/bin/touch {marker}\nplugin /tmp/evil.so\n"
    for body in (wireguard, openvpn):
        checked = world.api.call("POST", "/vpns/validate", {k: body[k] for k in ("kind", "text")}, expect=200)
        assert not checked["ok"]
        assert "code_execution" in {f["code"] for f in checked["findings"]}
        error = world.api.call("POST", "/vpns", body, expect=422)["error"]
        assert error["code"] == "vpn_file_rejected"
    assert not marker.exists()
    assert "evil" not in {v["name"] for v in world.api.call("GET", "/vpns")}


def test_no_leftovers_after_disconnect(world: World, full: Agent) -> None:
    for vpn in (world.wireguard, world.openvpn):
        world.api.call("POST", f"/vpns/{vpn['id']}/disconnect", {"force": True})
        assert world.vpn_state(vpn)["state"] == "down"
    netd = world.lab.processes["netd"].pid
    assert not sh("pgrep", "-P", str(netd), "-x", "openvpn").split()
    own = os.stat("/proc/self/ns/net").st_ino
    handles = [os.stat(f"/proc/{netd}/fd/{f}") for f in os.listdir(f"/proc/{netd}/fd")]
    namespaces = {h.st_ino for h in handles if h.st_dev == os.stat("/proc/self/ns/net").st_dev} - {own}
    assert not namespaces
    assert full.ok("execute_command", server="site-a", command="cat site")["stdout"] == "site-a\n"


def test_vpn_configuration_can_be_replaced(world: World) -> None:
    """New keys from the provider: the servers stay assigned, the old secret is gone."""
    vpn = world.api.call("POST", "/vpns", world.wireguard_body("replace-me"))
    path = f"/vpns/{vpn['id']}"
    body = {k: v for k, v in world.wireguard_body("x").items() if k != "name"}
    broken = {**body, "text": body["text"].replace("Endpoint = ", "Endpoint = 192.0.2.1:9 #")}
    world.api.call("PUT", f"{path}/configuration", broken)
    assert world.api.call("GET", path)["public"]["endpoints"] == ["192.0.2.1:9"]
    assert world.api.call("PUT", f"{path}/configuration", body)["public"] == vpn["public"]
    assert world.api.call("POST", f"{path}/connect")["status"]["state"] == "up"
    # Replacing interrupts the connection, so the old keys are not used any longer.
    world.api.call("PUT", f"{path}/configuration", body)
    assert world.vpn_state(vpn)["state"] == "down"
    other = {k: v for k, v in world.openvpn_body("x").items() if k != "name"}
    error = world.api.call("PUT", f"{path}/configuration", other, expect=422)["error"]
    assert error["code"] == "vpn_kind_mismatch"
    world.api.call("DELETE", path)
