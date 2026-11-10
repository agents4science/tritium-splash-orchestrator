"""Measure this user's resource footprint on SPLASH endpoint login nodes.

Runs a sampler ON each endpoint (via Globus Compute) that reads /proc
directly, so it forks nothing, and reports peaks over a window:
  procs    - number of processes owned by the user
  threads  - total OS threads across those processes
  rss_gb   - summed RSS in GB (an upper bound; shared pages count once per process)
  cores    - CPU in use, as (delta of summed utime+stime) / wall time
  max_cpu_min - largest cumulative CPU time of any one process, with its command

    .venv/bin/python bin/site_usage.py SECONDS [site ...]    # default: both sites

A window of 0 gives a single snapshot. The sampler occupies one worker on
each site for the length of the window.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import as_completed

SITES = {
    "stellar-ai": "<uuid>",
    "perlmutter": "<uuid>",
}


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
                rest = stat[stat.rfind(")") + 2:].split()
                utime, stime = int(rest[11]), int(rest[12])
                threads, rss_pages = int(rest[17]), int(rest[21])
                with open(f"/proc/{d}/cmdline", "rb") as f:
                    cmd = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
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
            d_cpu = sum(p["cpu_s"] - prev.get(pid, {"cpu_s": p["cpu_s"]})["cpu_s"] for pid, p in cur.items())
            peak["cores"] = max(peak["cores"], d_cpu / (now - t_prev))
        for p in cur.values():
            if p["cpu_s"] > max_cpu[0]:
                max_cpu = (p["cpu_s"], p["cmd"])
        if now - t_start >= window_s:
            break
        prev, t_prev = cur, now
        time.sleep(interval_s)

    span = max(now - t_start, 1e-9)
    total_cores = (sum(p["cpu_s"] for p in cur.values()) - sum(p["cpu_s"] for pid, p in first.items() if pid in cur)) / span
    top = sorted(cur.values(), key=lambda p: -p["cpu_s"])[:6]
    return {
        "host": os.uname().nodename,
        "window_s": round(span, 1),
        "peak": {k: round(v, 2) for k, v in peak.items()},
        "avg_cores": round(total_cores, 2) if window_s else None,
        "max_cpu_min": round(max_cpu[0] / 60, 2),
        "max_cpu_cmd": max_cpu[1],
        "top_cpu": [(round(p["cpu_s"] / 60, 2), p["threads"], round(p["rss_kb"] / 1024), p["cmd"]) for p in top],
        "n_now": len(cur),
    }


def main() -> None:
    from globus_compute_sdk import Executor
    from globus_compute_sdk.serialize import CombinedCode, ComputeSerializer

    window = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0
    names = sys.argv[2:] or list(SITES)
    ser = ComputeSerializer(strategy_code=CombinedCode())
    executors = {n: Executor(endpoint_id=SITES[n], serializer=ser) for n in names}
    futures = {executors[n].submit(sample_usage, window): n for n in names}
    for fut in as_completed(futures, timeout=window + 240):
        print(f"== {futures[fut]}")
        print(json.dumps(fut.result(), indent=1))
    for ex in executors.values():
        ex.shutdown(wait=False)


if __name__ == "__main__":
    main()
