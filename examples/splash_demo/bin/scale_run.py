"""Run a scaled two-site Beck campaign under the login-node limits, with a watchdog.

    .venv/bin/python bin/scale_run.py CONFIG PARALLEL CYCLES TAG

1. While the campaign runs, keeps a 30 s watch_usage window running on
   stellar-ai, inside the agents' thread-pool process. Windows are resubmitted
   back to back. A long window would outlive the campaign: thread-pool threads
   stay alive after tasks end, and a running GC task cannot be cancelled.
2. Runs the campaign with the mock LLM; the log goes to runs/<TAG>.log.
3. Kills the campaign if any window reports a limit breach.
4. After the run: sample_usage plus cgroup_usage on perlmutter, and
   cgroup_usage on stellar-ai. Perlmutter's workers exit about 5 min after
   going idle, so read them promptly.
Results go to runs/<TAG>-usage.json.

Stellar watchdog thresholds sit below the login-node limits: 240 CPU-s per endpoint
process (limit 300), 14 processes (limit 15), 8 GB summed RSS (limit 10).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from site_usage import cgroup_usage, load_sites, sample_usage, watch_usage  # noqa: E402

WINDOW_S = 30


def main() -> int:
    config, parallel, cycles, tag = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    from globus_compute_sdk import Executor
    from globus_compute_sdk.serialize import CombinedCode, ComputeSerializer

    sites = load_sites(config)
    ser = ComputeSerializer(strategy_code=CombinedCode())
    log_path = os.path.join(ROOT, "runs", f"{tag}.log")
    out = {"config": config, "parallel": parallel, "cycles": cycles, "stellar_windows": []}

    st_ep, st_uec = sites["stellar-ai"]
    st_ex = Executor(endpoint_id=st_ep, user_endpoint_config=st_uec, serializer=ser)
    submit_watch = lambda: st_ex.submit(watch_usage, WINDOW_S, 240, 14, 8.0)  # noqa: E731
    watch = submit_watch()

    env = {**os.environ, "SPLASH_LLM_PROVIDER": "mock", "PYTHONUNBUFFERED": "1"}
    t0 = time.time()
    with open(log_path, "w") as log:
        proc = subprocess.Popen(
            [os.path.join(ROOT, ".venv", "bin", "python"), "-m", "src.main", "-c", os.path.abspath(config),
             "--beck", "--max-cycles", str(cycles), "--parallel", str(parallel)],
            cwd=os.path.join(ROOT, "tritium-splash-orchestrator"), stdout=log, stderr=subprocess.STDOUT, env=env)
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

    with open(os.path.join(ROOT, "runs", f"{tag}-usage.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps({k: v for k, v in out.items() if k != "stellar_windows"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
