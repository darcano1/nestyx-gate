#!/usr/bin/env python3
"""Measure the gateway with the resources of a small VM: two CPUs, 2 GiB.

    sudo python lab/benchmark.py

The four services share CPUs 0 and 1 and a 2 GiB limit. The managed servers, the
VPN servers and this client use the other CPUs. WireGuard encrypts in kernel
threads that are not confined.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

os.environ.setdefault("NESTYX_LAB_INSTANCE", "2")
os.environ["NESTYX_LAB_SYSTEMD"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import lab as harness

SERVICES = ("control", "executor", "mcp", "netd")
SLICE = f"{harness.PREFIX}bench.slice"


def confine() -> None:
    Path("/run/systemd/system", SLICE).write_text("[Slice]\nAllowedCPUs=0-1\nMemoryMax=2G\nMemorySwapMax=0\n")
    start = harness.Unit.__init__

    def in_slice(self: Any, name: str, command: list[str]) -> None:
        directory = Path("/run/systemd/system", f"{harness.PREFIX}-{name}.service.d")
        directory.mkdir(exist_ok=True)
        (directory / "bench.conf").write_text(f"[Service]\nSlice={SLICE}\n")
        start(self, name, command)

    harness.Unit.__init__ = in_slice  # type: ignore[method-assign]


def cleanup() -> None:
    for name in SERVICES:
        directory = Path("/run/systemd/system", f"{harness.PREFIX}-{name}.service.d")
        (directory / "bench.conf").unlink(missing_ok=True)
        if directory.exists():
            directory.rmdir()
    Path("/run/systemd/system", SLICE).unlink(missing_ok=True)
    harness.sh("systemctl", "daemon-reload")


def cgroup() -> Path:
    return Path("/sys/fs/cgroup") / harness.sh("systemctl", "show", "-P", "ControlGroup", SLICE).strip("/\n ")


def memory() -> dict[str, float]:
    """Anonymous memory per service in MiB: what cannot be reclaimed."""
    result = {}
    for name in SERVICES:
        stat = (cgroup() / f"{harness.PREFIX}-{name}.service" / "memory.stat").read_text()
        result[name] = round(int(dict(line.split() for line in stat.splitlines())["anon"]) / 2**20, 1)
    result["total"] = round(sum(result.values()), 1)
    return result


def cpu_seconds() -> float:
    stat = dict(line.split() for line in (cgroup() / "cpu.stat").read_text().splitlines())
    return int(stat["usage_usec"]) / 1e6


def percentiles(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        "p50_ms": round(statistics.median(ordered) * 1000, 1),
        "p95_ms": round(ordered[int(len(ordered) * 0.95) - 1] * 1000, 1),
    }


def main() -> None:
    from tests.lab.conftest import World

    confine()
    lab = harness.Lab()
    report: dict[str, Any] = {}
    try:
        lab.up()
        world = World(lab)
        report["memory_after_start_mib"] = memory()
        agent = world.agent("full")

        def run(alias: str, command: str = "true") -> float:
            began = time.perf_counter()
            result = agent.call("execute_command", server=alias, command=command)
            assert result.get("exit_code") == 0, result
            return time.perf_counter() - began

        report["first_command_including_tunnel_ms"] = {
            "wireguard": round(run("site-a") * 1000),
            "openvpn": round(run("site-b") * 1000),
        }
        report["command_latency"] = {}
        for alias, label in (("direct", "direct"), ("site-a", "wireguard"), ("site-b", "openvpn")):
            run(alias)
            report["command_latency"][label] = percentiles([run(alias) for _ in range(100)])

        with ThreadPoolExecutor(20) as pool:
            began, used = time.perf_counter(), cpu_seconds()
            samples = list(pool.map(lambda i: run(("direct", "site-a", "site-b")[i % 3]), range(600)))
            seconds = time.perf_counter() - began
        report["20_parallel_clients"] = {
            "commands_per_second": round(600 / seconds, 1),
            **percentiles(samples),
            "cpu_percent_of_two": round((cpu_seconds() - used) / seconds / 2 * 100),
        }

        size = 200 * 2**20
        blob = os.urandom(2**20) * 200
        report["transfer_200_mib"] = {}
        for alias, site, label in (("direct", "d", "direct"), ("site-a", "a", "wireguard"), ("site-b", "b", "openvpn")):
            path = f"{world.home(site)}/blob"
            speeds = {}
            for direction in ("upload", "download"):
                ticket = agent.call("create_transfer", server=alias, path=path, direction=direction)
                url = f"https://127.0.0.1:{harness.MCP_PORT}/transfer/" + ticket["url"].rsplit("/", 1)[1]
                began = time.perf_counter()
                if direction == "upload":
                    response = agent.http.put(url, content=blob)
                else:
                    response = agent.http.get(url)
                    assert len(response.content) == size
                assert response.status_code == 200, response.text[:200]
                speeds[f"{direction}_mib_s"] = round(200 / (time.perf_counter() - began))
            run(alias, f"rm {path}")
            report["transfer_200_mib"][label] = speeds

        jobs = [agent.call("start_job", server="direct", command="for i in $(seq 200); do echo line $i; sleep 0.1; done")
                for _ in range(20)]  # fmt: skip
        peak: dict[str, float] = {}
        stop = threading.Event()

        def watch() -> None:
            while not stop.wait(0.5):
                now = memory()
                if now["total"] > peak.get("total", 0):
                    peak.update(now)

        watcher = threading.Thread(target=watch)
        watcher.start()
        used, began = cpu_seconds(), time.perf_counter()
        for job in jobs:
            assert agent.wait_job(job["job_id"], 120)["status"] == "succeeded"
        stop.set()
        watcher.join()
        report["20_streaming_jobs"] = {
            "cpu_percent_of_two": round((cpu_seconds() - used) / (time.perf_counter() - began) / 2 * 100),
            "memory_mib": peak,
        }
        time.sleep(10)
        used = cpu_seconds()
        time.sleep(20)
        report["idle_two_tunnels"] = {
            "cpu_percent_of_two": round((cpu_seconds() - used) / 20 / 2 * 100, 1),
            "memory_mib": memory(),
        }
        report["peak_including_page_cache_mib"] = round(int((cgroup() / "memory.peak").read_text()) / 2**20)
    finally:
        lab.down()
        cleanup()
    model = [line.split(":")[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if "model name" in line]
    report["machine"] = {
        "cpu": model[0] if model else "unknown",
        "kernel": os.uname().release,
        "openssh": subprocess.run(["ssh", "-V"], capture_output=True, text=True).stderr.strip(),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
