"""Measure this user's resource footprint on SPLASH endpoint hosts.

Runs a sampler ON each endpoint (via Globus Compute) that reads /proc
directly, so it forks nothing, and reports peaks over a window:
  procs    - number of processes owned by the user
  threads  - total OS threads across those processes
  rss_gb   - summed RSS in GiB (an upper bound; shared pages count once per process)
  cores    - CPU in use, as (delta of summed utime+stime) / wall time
  max_cpu_min - largest cumulative CPU time of any one process, with its process name

    python examples/splash_demo/bin/site_usage.py [-c CONFIG] SECONDS [site ...]

A window of 0 gives a single snapshot. Endpoints and user_endpoint_config
come from the SPLASH config (default configs/stellar-perlmutter.yaml), so
the sampler lands in the same user-endpoint process as that config's agents.
It occupies one worker or thread on each site for the length of the window.
"""

from __future__ import annotations

import json
import os
import re
import sys
from concurrent.futures import as_completed

DEFAULT_CONFIG = os.path.join(os.path.dirname(__file__), "..", "configs", "stellar-perlmutter.yaml")


def load_sites(path: str) -> dict:
    import yaml

    def expand(v: str) -> str:
        return re.sub(
            r"\$\{([^}:]+)(?::-(.*?))?\}", lambda m: os.environ.get(m.group(1), m.group(2) or ""), v
        )

    with open(path) as stream:
        sites = yaml.safe_load(stream)["sites"]
    resolved = {
        name: (expand(s.get("endpoint") or ""), s.get("user_endpoint_config") or None)
        for name, s in sites.items()
        if s.get("kind", "globus_compute") == "globus_compute"
    }
    for name, (endpoint, _) in resolved.items():
        if not endpoint.strip():
            raise ValueError(f"Missing endpoint for {name}. Check the config and environment.")
    return resolved


def sample_usage(window_s: float = 0.0, interval_s: float = 2.0) -> dict:
    import os
    import time

    uid = os.getuid()
    hz = os.sysconf("SC_CLK_TCK")
    page_kb = os.sysconf("SC_PAGE_SIZE") // 1024

    def snapshot():
        procs = {}
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                if os.stat(f"/proc/{d}").st_uid != uid:
                    continue
                with open(f"/proc/{d}/stat") as f:
                    stat = f.read()
                rest = stat[stat.rfind(")") + 2 :].split()
                utime, stime = int(rest[11]), int(rest[12])
                threads, rss_pages = int(rest[17]), int(rest[21])
                # Do not transmit arguments from unrelated processes.
                cmd = stat[stat.find("(") + 1 : stat.rfind(")")]
                procs[int(d)] = {
                    "cpu_s": (utime + stime) / hz,
                    "threads": threads,
                    "rss_kb": rss_pages * page_kb,
                    "cmd": cmd[:110],
                }
            except (FileNotFoundError, ProcessLookupError, PermissionError, IndexError, ValueError):
                continue
        return procs

    t_start = time.time()
    first = prev = snapshot()
    t_prev = t_start
    peak = {"procs": 0, "threads": 0, "rss_gb": 0.0, "cores": 0.0}
    max_cpu = (0.0, "")
    while True:
        cur = snapshot()
        now = time.time()
        peak["procs"] = max(peak["procs"], len(cur))
        peak["threads"] = max(peak["threads"], sum(p["threads"] for p in cur.values()))
        peak["rss_gb"] = max(peak["rss_gb"], sum(p["rss_kb"] for p in cur.values()) / 1024**2)
        if now > t_prev:
            d_cpu = sum(
                p["cpu_s"] - prev.get(pid, {"cpu_s": p["cpu_s"]})["cpu_s"] for pid, p in cur.items()
            )
            peak["cores"] = max(peak["cores"], d_cpu / (now - t_prev))
        for p in cur.values():
            if p["cpu_s"] > max_cpu[0]:
                max_cpu = (p["cpu_s"], p["cmd"])
        if now - t_start >= window_s:
            break
        prev, t_prev = cur, now
        time.sleep(interval_s)

    span = max(now - t_start, 1e-9)
    total_cores = (
        sum(p["cpu_s"] for p in cur.values())
        - sum(p["cpu_s"] for pid, p in first.items() if pid in cur)
    ) / span
    top = sorted(cur.values(), key=lambda p: -p["cpu_s"])[:6]
    return {
        "window_s": round(span, 1),
        "peak": {k: round(v, 2) for k, v in peak.items()},
        "avg_cores": round(total_cores, 2) if window_s else None,
        "max_cpu_min": round(max_cpu[0] / 60, 2),
        "max_cpu_cmd": max_cpu[1],
        "top_cpu": [
            (round(p["cpu_s"] / 60, 2), p["threads"], round(p["rss_kb"] / 1024), p["cmd"])
            for p in top
        ],
        "n_now": len(cur),
    }


def watch_usage(
    window_s: float,
    cpu_limit_s: float,
    proc_limit: int,
    rss_limit_gb: float,
    interval_s: float = 2.0,
) -> dict:
    """Watchdog for a thread-pool endpoint (runs inside the user-endpoint process).

    Returns early with reason "limit" if any Globus Compute endpoint process
    passes cpu_limit_s, the user's process count passes proc_limit, or summed
    RSS passes rss_limit_gb. Returns with reason "idle" once this process's
    thread count has risen by >= 10 (agents arrived) and then fallen back
    (agents left), held for 10 s. Otherwise returns at the end of window_s.
    """
    import os
    import time

    uid, hz = os.getuid(), os.sysconf("SC_CLK_TCK")
    page_kb = os.sysconf("SC_PAGE_SIZE") // 1024
    me = os.getpid()

    def snap():
        out = {}
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                if os.stat(f"/proc/{d}").st_uid != uid:
                    continue
                with open(f"/proc/{d}/stat") as stream:
                    s = stream.read()
                r = s[s.rfind(")") + 2 :].split()
                # /proc/comm truncates the endpoint title. Match it locally
                # and return only a label, never the full command line.
                with open(f"/proc/{d}/cmdline", "rb") as stream:
                    endpoint = b"Globus Compute Endpoint" in stream.read().replace(b"\0", b" ")
                label = "Globus Compute Endpoint" if endpoint else ""
                out[int(d)] = (
                    (int(r[11]) + int(r[12])) / hz,
                    int(r[17]),
                    int(r[21]) * page_kb,
                    label,
                )
            except Exception:
                continue
        return out

    t0 = time.time()
    base_threads = snap().get(me, (0, 0, 0, ""))[1]
    peak = {
        "procs": 0,
        "rss_gb": 0.0,
        "own_threads": base_threads,
        "gc_cpu_s": 0.0,
        "gc_cpu_cmd": "",
    }
    arrived, idle_since, reason = False, None, "window"
    while time.time() - t0 < window_s:
        s = snap()
        own = s.get(me, (0, 0, 0, ""))
        peak["procs"] = max(peak["procs"], len(s))
        peak["rss_gb"] = max(peak["rss_gb"], sum(v[2] for v in s.values()) / 1024**2)
        peak["own_threads"] = max(peak["own_threads"], own[1])
        for cpu, _, _, cmd in s.values():
            if "Globus Compute Endpoint" in cmd and cpu > peak["gc_cpu_s"]:
                peak["gc_cpu_s"], peak["gc_cpu_cmd"] = cpu, cmd
        if peak["gc_cpu_s"] > cpu_limit_s or len(s) > proc_limit or peak["rss_gb"] > rss_limit_gb:
            reason = "limit"
            break
        if own[1] >= base_threads + 10:
            arrived, idle_since = True, None
        elif arrived and own[1] <= base_threads + 3:
            idle_since = idle_since or time.time()
            if time.time() - idle_since >= 10:
                reason = "idle"
                break
        time.sleep(interval_s)
    return {
        "reason": reason,
        "elapsed_s": round(time.time() - t0, 1),
        "base_threads": base_threads,
        "peak": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in peak.items()},
        "own_cpu_s_end": round(snap().get(me, (0,))[0], 1),
    }


def cgroup_usage() -> dict:
    """Per-user cgroup v2 counters for the whole user slice: memory.peak covers
    the whole session, including page cache; pids.* count tasks (threads); also
    the enforced cpu.max and memory.max."""
    import pathlib

    lines = pathlib.Path("/proc/self/cgroup").read_text().splitlines()
    rel = [line.split(":", 2)[2] for line in lines if line.startswith("0::")]
    p = pathlib.Path("/sys/fs/cgroup" + rel[0]) if rel else None
    while p is not None and p != pathlib.Path("/sys/fs/cgroup") and not p.name.startswith("user-"):
        p = p.parent
    out = {}
    for f in (
        "memory.peak",
        "memory.current",
        "memory.max",
        "pids.peak",
        "pids.current",
        "cpu.max",
    ):
        try:
            v = (p / f).read_text().strip()
            out[f] = f"{int(v) / 1024**3:.2f} GiB" if f.startswith("memory.") and v.isdigit() else v
        except Exception as e:
            out[f] = f"n/a ({type(e).__name__})"
    return out


def main() -> None:
    from globus_compute_sdk import Executor
    from globus_compute_sdk.serialize import CombinedCode, ComputeSerializer

    args = sys.argv[1:]
    config = DEFAULT_CONFIG
    if args[:1] == ["-c"]:
        config, args = args[1], args[2:]
    sites = load_sites(config)
    window = float(args[0]) if args else 0.0
    names = args[1:] or list(sites)
    ser = ComputeSerializer(strategy_code=CombinedCode())
    executors = {
        n: Executor(endpoint_id=sites[n][0], user_endpoint_config=sites[n][1], serializer=ser)
        for n in names
    }
    futures = {executors[n].submit(sample_usage, window): n for n in names}
    for fut in as_completed(futures, timeout=window + 240):
        print(f"== {futures[fut]}")
        print(json.dumps(fut.result(), indent=1))
    for ex in executors.values():
        ex.shutdown(wait=False)


if __name__ == "__main__":
    main()
