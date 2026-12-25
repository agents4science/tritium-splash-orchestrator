# Two-site SPLASH demo

Run a Beck campaign from a laptop with a mock language model and surrogate
physics. Globus Compute places the remote agents. Academy carries their
messages over its cloud exchange. Run the commands below from the repository
root.

| Location | Basic example | Scaled example |
| --- | --- | --- |
| Driver | Coordinator, experiment generation, evaluator, orchestrator, data | Same |
| Stellar-AI | Neutronics | Neutronics and chemistry |
| Perlmutter | Chemistry and quantum | Quantum |

The three campaign agents are shared. Each parallel candidate stack holds one
orchestrator and four domain agents for the duration of the campaign. For
`N` stacks, the basic example needs `N` Stellar-AI workers and `2N` Perlmutter
workers. Check site policy and capacity before launching either example.

## Prepare the driver and endpoints

Use the same checkout, Python minor version, Academy, Globus Compute SDK and
dill versions on every host. The driver uses `DillCode` to send Academy's
worker function by reference so the worker can access its module globals.
The [driver lock file](requirements-laptop.lock) records the Python 3.12
environment used for the demo. Install it in an activated virtual environment.

```sh
demo=examples/splash_demo
python -m pip install -r "$demo/requirements-laptop.lock" -e .
```

On each Linux host, install the matching project and endpoint software in
the worker environment. For the basic example, use
[endpoint/config.yaml](endpoint/config.yaml) as a template for a new
single-user endpoint on a host where local workers are permitted. It uses
`LocalProvider` and runs on the endpoint host without a scheduler. Adjust the
worker cap before starting it. Start the endpoint with its environment active
so workers can find `globus-compute-endpoint` on `PATH` (otherwise exit 83).

Remote agents instantiate their backends on the worker. Check the worker's
`SPLASH_CONFIG`, local configuration files and environment overrides on both
sites. Select surrogate backends there as well as on the driver.

Use the Globus identity that owns both endpoints. The login helper checks
Compute and the Academy exchange separately. If an expired login returns
`invalid_grant`, sign out of the affected Compute profile and run the helper
again. Keep credentials and endpoint IDs out of version control.

```sh
python "$demo/bin/login.py"
# Set STELLAR_AI_GLOBUS_ENDPOINT and PERLMUTTER_GLOBUS_ENDPOINT in this shell.
: "${STELLAR_AI_GLOBUS_ENDPOINT:?set the Stellar-AI endpoint UUID}"
: "${PERLMUTTER_GLOBUS_ENDPOINT:?set the Perlmutter endpoint UUID}"
export STELLAR_AI_GLOBUS_ENDPOINT PERLMUTTER_GLOBUS_ENDPOINT
```

## Run a small campaign

The dry run sends a probe to **both live endpoints**. Check the placement
and probe results before proceeding to the second command.

```sh
config="$demo/configs/stellar-perlmutter.yaml"
python -m src.main -c "$config" --beck --dry-run
SPLASH_LLM_PROVIDER=mock python -m src.main -c "$config" --beck --max-cycles 1 --parallel 1
python -m src.report -t
```

## Scale with a watchdog

The [scaled configuration](configs/stellar-perlmutter-scale.yaml) requires
different endpoint templates. Stellar-AI uses a thread pool with
`max_workers` of at least `2N + 1`, including one watchdog thread.
Perlmutter uses `GlobusComputeEngine` with at least `N` workers per node and
one math thread per worker. Its template must apply `max_workers_per_node`
and `blas_threads`. The basic endpoint template cannot substitute for these.

Check the example thresholds in [scale_run.py](bin/scale_run.py) against
current resource limits. The watchdog samples endpoint CPU time and the
user's process count and summed resident memory on Stellar-AI. A breach
terminates the local campaign process. Short windows bound the time a remote
sampler can outlive the campaign, since thread-pool threads can stay alive
after agents exit. The driver also requests post-run samples on both sites.
These are user-wide measurements and may include other workloads.

```sh
config="$demo/configs/stellar-perlmutter-scale.yaml"
python "$demo/bin/scale_run.py" "$config" 2 3 trial-01
python "$demo/bin/site_usage.py" -c "$config" 0
```

Use a fresh tag for each run. The log and usage JSON are written under
`examples/splash_demo/runs/`. The standalone sampler takes one slot per site.
Its last argument above requests a single snapshot.

On 2026-11-10 the original demo completed 100 cycles of eight flows each.
The mock model's replies triggered midpoint fallback in all 100 cycles.
Those 800 completions demonstrate coordination with surrogate physics.
They do not establish optimization quality or full-fidelity performance.
