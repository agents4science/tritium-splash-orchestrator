"""Run a scaled two-site Beck campaign under the login-node limits, with a watchdog.

    .venv/bin/python bin/scale_run.py CONFIG PARALLEL CYCLES TAG

1. Submits watch_usage to stellar-ai (in the agents' thread-pool process).
2. Starts the campaign with mock LLM; the log goes to runs/<TAG>.log.
3. Kills the campaign if the watchdog reports a limit breach.
4. After the run, snapshots perlmutter (sample_usage, window 0).
Results go to runs/<TAG>-usage.json.

Stellar watchdog thresholds sit below the login-node limits: 240 CPU-s per endpoint
process (limit 300), 14 processes (limit 15), 8 GB (limit 10).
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

from site_usage import load_sites, sample_usage, watch_usage  # noqa: E402


def main() -> int:
    config, parallel, cycles, tag = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    from globus_compute_sdk import Executor
    from globus_compute_sdk.serialize import CombinedCode, ComputeSerializer

    sites = load_sites(config)
    ser = ComputeSerializer(strategy_code=CombinedCode())
    log_path = os.path.join(ROOT, "runs", f"{tag}.log")
    out = {"config": config, "parallel": parallel, "cycles": cycles}

    st_ep, st_uec = sites["stellar-ai"]
    st_ex = Executor(endpoint_id=st_ep, user_endpoint_config=st_uec, serializer=ser)
    watch = st_ex.submit(watch_usage, 3600, 240, 14, 8.0)
    time.sleep(15)  # let the watchdog start and record the baseline thread count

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
                if res["reason"] == "limit":
                    proc.terminate()
                    out["killed_by_watchdog"] = True
                    break
            time.sleep(5)
        proc.wait()
    out["campaign_exit"] = proc.returncode
    out["campaign_wall_s"] = round(time.time() - t0, 1)
    out["stellar_watchdog"] = watch.result(timeout=300)
    st_ex.shutdown(wait=False)

    pm_ep, pm_uec = sites["perlmutter"]
    with Executor(endpoint_id=pm_ep, user_endpoint_config=pm_uec, serializer=ser) as pm_ex:
        out["perlmutter_after"] = pm_ex.submit(sample_usage, 0).result(timeout=300)

    with open(os.path.join(ROOT, "runs", f"{tag}-usage.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
