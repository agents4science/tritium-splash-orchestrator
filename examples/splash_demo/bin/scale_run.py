"""Run the two-site Beck campaign with a Stellar-AI resource watchdog.

    python examples/splash_demo/bin/scale_run.py CONFIG PARALLEL CYCLES TAG

Each 30-second window uses one thread on the Stellar-AI endpoint. A running
Globus task cannot be cancelled, so the driver resubmits short windows until
the campaign ends. A breach terminates the local campaign process. Adjust the
example thresholds for the host before use. Logs and usage go under runs/.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from site_usage import cgroup_usage, load_sites, sample_usage, watch_usage

DEMO = Path(__file__).resolve().parents[1]
REPO = DEMO.parents[1]
WINDOW_S = 30
CPU_LIMIT_S = 240
PROCESS_LIMIT = 14
RSS_LIMIT_GIB = 8.0


def main() -> int:
    if len(sys.argv) != 5:
        raise SystemExit("Usage: scale_run.py CONFIG PARALLEL CYCLES TAG")
    config, parallel, cycles, tag = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    if not tag or Path(tag).name != tag:
        raise SystemExit("TAG must be a filename without directory components")
    from globus_compute_sdk import Executor
    from globus_compute_sdk.serialize import CombinedCode, ComputeSerializer

    sites = load_sites(config)
    ser = ComputeSerializer(strategy_code=CombinedCode())
    runs = DEMO / "runs"
    runs.mkdir(exist_ok=True)
    log_path = runs / f"{tag}.log"
    usage_path = runs / f"{tag}-usage.json"
    if log_path.exists() or usage_path.exists():
        raise SystemExit("Run already exists. Choose a new TAG.")
    out = {"config": config, "parallel": parallel, "cycles": cycles, "stellar_windows": []}

    st_ep, st_uec = sites["stellar-ai"]
    st_ex = Executor(endpoint_id=st_ep, user_endpoint_config=st_uec, serializer=ser)

    def submit_watch():
        return st_ex.submit(watch_usage, WINDOW_S, CPU_LIMIT_S, PROCESS_LIMIT, RSS_LIMIT_GIB)

    watch = submit_watch()

    env = {**os.environ, "SPLASH_LLM_PROVIDER": "mock", "PYTHONUNBUFFERED": "1"}
    t0 = time.time()
    with log_path.open("x") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "src.main",
                "-c",
                os.path.abspath(config),
                "--beck",
                "--max-cycles",
                str(cycles),
                "--parallel",
                str(parallel),
            ],
            cwd=REPO,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
        while proc.poll() is None:
            if watch.done():
                res = watch.result()
                out["stellar_windows"].append(res)
                if res["reason"] == "limit":
                    proc.terminate()
                    out["killed_by_watchdog"] = res
                    break
                watch = submit_watch()
            time.sleep(2)
        proc.wait()
    out["campaign_exit"] = proc.returncode
    out["campaign_wall_s"] = round(time.time() - t0, 1)
    if "killed_by_watchdog" not in out:
        out["stellar_windows"].append(watch.result(timeout=WINDOW_S + 120))
    w = out["stellar_windows"]
    out["stellar_peak"] = {
        "procs": max(x["peak"]["procs"] for x in w),
        "rss_gb": max(x["peak"]["rss_gb"] for x in w),
        "gc_cpu_s": max(x["peak"]["gc_cpu_s"] for x in w),
        "agent_process_cpu_s_end": w[-1]["own_cpu_s_end"],
        "windows": len(w),
    }
    out["stellar_cgroup"] = st_ex.submit(cgroup_usage).result(timeout=120)
    st_ex.shutdown(wait=False)

    pm_ep, pm_uec = sites["perlmutter"]
    with Executor(endpoint_id=pm_ep, user_endpoint_config=pm_uec, serializer=ser) as pm_ex:
        out["perlmutter_after"] = pm_ex.submit(sample_usage, 0).result(timeout=300)
        out["perlmutter_cgroup"] = pm_ex.submit(cgroup_usage).result(timeout=120)

    with usage_path.open("x") as f:
        json.dump(out, f, indent=1)
    print(json.dumps({k: v for k, v in out.items() if k != "stellar_windows"}, indent=1))
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
