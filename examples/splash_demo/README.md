# SPLASH Beck demo: laptop driving Stellar-AI + Perlmutter

The laptop runs the campaign. Topical agents run as Globus Compute tasks on
login-node endpoints (LocalProvider) at two sites and talk to the laptop
through the Academy cloud exchange.

| Agent | Runs on |
|---|---|
| coordinator, exp_generation, evaluator, orchestrator, data | laptop |
| neutronics | stellar-ai |
| chemistry, quantum | perlmutter |

To change who runs where, edit `agents:` in `configs/stellar-perlmutter.yaml`.

## Layout

- `tritium-splash-orchestrator/`: clone on branch `new_arch` at `1b701d4`. It has one uncommitted change: `src/runtime.py` now uses the `DillCode` serializer, applied byte for byte from the Perlmutter checkout (blob `d23f61e`). Without it, every remote agent launch fails on the worker with `NameError: name 'log_context' is not defined`.
- `runs/`: logs of the live runs.
- `.venv/`: the laptop env (Python 3.12.13, academy-py 1.0.0, globus-compute-sdk 4.20.0). `requirements-laptop.lock` holds the full freeze.
- `configs/stellar-perlmutter.yaml`: the two-site campaign config.
- `endpoint/config.yaml`: the login-node endpoint config, the same file on both HPC sites.
- `bin/login.py`: one-time Globus Compute and Academy exchange logins.

## Laptop: done once

```bash
cd ~/Desktop/splash_demo
.venv/bin/python bin/login.py      # interactive: paste two Globus auth codes
```

Log in with the **same Globus identity** that owns both endpoints. A
single-user endpoint only accepts tasks from its owner.

## HPC endpoints (already exist)

| Site | Endpoint | UUID | Host | Versions |
|---|---|---|---|---|
| stellar-ai | `<stellar-endpoint>` | `<uuid>` | login node | GC 4.20.0, Py 3.12.15 |
| perlmutter | `<perlmutter-endpoint>` | `<uuid>` | login node | GC 4.20.0, Py 3.12.13 |

Both endpoints are login-node LocalProvider templates.

Start or restart each endpoint **with its venv activated**. The endpoint
starts its worker process through a `PATH` lookup of `globus-compute-endpoint`.
Without the venv on `PATH`, every task fails with
`exit code: 83 ... No such file or directory: b'/opt/cray/pe/bin/globus-compute-endpoint'`
(the error names the last `PATH` directory searched).

```bash
# perlmutter login node
source $HOME/tritium-splash-orchestrator/.venv/bin/activate
globus-compute-endpoint restart <perlmutter-endpoint>

# stellar-ai login node
source $HOME/.venvs/splash/bin/activate
globus-compute-endpoint start <stellar-endpoint>
```

### Rebuilding an endpoint from scratch (only if needed)

The versions must match the laptop. Agents are pickled by reference, so the
Python minor version, academy-py, the GC SDK and the repo commit must all
agree.

```bash
git clone https://github.com/agents4science/tritium-splash-orchestrator.git
cd tritium-splash-orchestrator && git checkout new_arch      # 1b701d4
python3.12 -m venv ~/splash-env && source ~/splash-env/bin/activate   # or: conda create -n splash python=3.12
pip install -e ".[hpc]" academy-py==1.0.0 globus-compute-sdk==4.20.0 globus-compute-endpoint==4.20.0 dill==0.3.9

globus-compute-endpoint configure splash-login
# replace ~/.globus_compute/splash-login/config.yaml with endpoint/config.yaml from the laptop
globus-compute-endpoint start splash-login
globus-compute-endpoint list        # copy the UUID back to the laptop
```

Do not set `SPLASH_CONFIG` on the endpoints. The agents then fall back to
surrogate physics computed in-process, which is light enough for a login node.

## Run (laptop)

```bash
cd ~/Desktop/splash_demo/tritium-splash-orchestrator
export STELLAR_AI_GLOBUS_ENDPOINT=<uuid>
export PERLMUTTER_GLOBUS_ENDPOINT=<uuid>

# 1. Probe both endpoints and print the placement. No agents are launched.
../.venv/bin/python -m src.main -c ../configs/stellar-perlmutter.yaml --beck --dry-run

# 2. Run the campaign. An LLM key (OPENAI_API_KEY / ANTHROPIC_API_KEY / Argonne)
#    turns on the real director; SPLASH_LLM_PROVIDER=mock forces the mock.
../.venv/bin/python -m src.main -c ../configs/stellar-perlmutter.yaml --beck --max-cycles 3 --parallel 2

../.venv/bin/python -m src.report -t      # report with execution timeline
```

Workers per endpoint = agents on that site x `--parallel`: stellar-ai needs
N and perlmutter needs 2N. `endpoint/config.yaml` caps each endpoint at 8
workers, which allows `--parallel` up to 4.

## Verified live run (2026-11-10)

`runs/beck-live-2.log` → `campaigns/campaign-6321eeb5.json`. Mock LLM, 1 cycle, `--parallel 1`, surrogate physics. Exit 0, TBR 1.0645, took about 17 s.

- Provenance: orchestrator and data on local; neutronics on stellar-ai; chemistry and quantum on perlmutter. All traffic went through the cloud exchange.
- Stellar-AI: the endpoint's own log has the neutronics agent's output (`[Neutronics] Creating cylindrical_blanket geometry with FLiBe`, 9 lines).
- Perlmutter: the manager forwarded work to its user endpoint at 09:14:12 PST, inside the run window. The laptop log has no `[Chemistry]`/`[Quantum]` lines. Their output does not show up on disk either, probably because Perlmutter's `worker_init` lacks `PYTHONUNBUFFERED=1`, which Stellar's has.
- Run 1 (`runs/beck-live-1.log`) is the failure from before the patch: `NameError: log_context` on all three remote agents.

## Scaled run under login-node limits (2026-11-10)

Limits: **perlmutter** ≤ 8 threads, ≤ 15 GB; **stellar-ai** < 5 CPU-min per process, ≤ 15 processes, ≤ 10 GB.

```bash
.venv/bin/python bin/scale_run.py configs/stellar-perlmutter-scale.yaml 8 100 beck-scale-main
.venv/bin/python bin/site_usage.py -c configs/stellar-perlmutter-scale.yaml 300   # standalone sampler
```

- **Placement** (`configs/stellar-perlmutter-scale.yaml`): neutronics and chemistry on stellar-ai. Stellar-ai's endpoint is a ThreadPoolEngine, so agents are threads in one process and add no processes. Quantum runs on perlmutter: one worker process per agent, capped at 8 workers with `OMP/OPENBLAS/MKL=1`. That cap is the 8-thread budget. Quantum stays off stellar because its `splash-worker.yaml` selects real PySCF.
- **Width N = 8** is the ceiling under that reading of "8 threads" (8 single-threaded worker processes). It is not a ceiling on measured CPU, which stayed under 0.6 cores.
- **Endpoint templates changed** on both sites. Each hard-coded cap became a variable whose default is the old value:
  - stellar: `max_workers: {{ max_workers | default(4) }}`
  - perlmutter: `max_workers_per_node: {{ max_workers_per_node | default(6) }}`, plus an optional `blas_threads`

  Backups are `user_config_template.yaml.j2.bak-20261110-splash-scale`. The perlmutter template's existing `worker_init` variable is unusable for commands, because GC JSON-quotes string values.

| Run | Flows | Failures | Wall | Stellar: agent-process CPU / procs / RSS | Perlmutter: peak cores / RSS |
|---|---|---|---|---|---|
| pilot `beck-scale-pilot` (N=7, 3 cycles) | 21 | 0 | 85 s | ≈1.3 s / 10 / 0.82 GB | 0.4 / 1.25 GB (sampled) |
| main `beck-scale-main` (N=8, 100 cycles) | 800 | 0 | 9 m 20 s (cycles 470 s) | 9.5 s / ≤ 14 (watchdog never tripped) / < 8 GB; 0.71 GB after | structural ≤ 8 threads; user-cgroup peak 1.40 GB |
| check `beck-scale-check` (N=8, 3 cycles, fixed driver) | 24 | 0 | 144 s | 1.5 s / 9 / 0.71 GB | 0.52 / 1.11 GB |

Caveats:
- Stellar's user cgroup records `memory.peak` 14.02 GB for the whole session, including page cache and other work there. It did not change during the check run, and sampled RSS stayed under 1 GB. The cause is not attributed.
- The main run's perlmutter workers had exited before they could be snapshotted, so its perlmutter numbers come from the cgroup and the structural cap.
- The mock LLM makes VISTA fall back to the midpoint each cycle. Candidates are random variations around that midpoint.

## Gotchas found during setup

- **ThreadPoolEngine threads never exit**, so a watchdog that waits for "agents left" hangs. GC cannot cancel a running task either. `scale_run.py` therefore resubmits 30 s windows.

- `CombinedCode` breaks Academy agent launches. It ships `academy.manager._run_agent_on_worker` as source text, without its module globals. The driver (laptop) must use `DillCode`; see the Layout note.

- The cached Globus Compute token from Feb 2026 was dead (`invalid_grant`),
  and the SDK raises instead of prompting. Fix: clear the token with
  `get_globus_app().logout()`, also remove the leftover `funcx_service` entry
  from the token storage, then rerun `bin/login.py`.
- The endpoint `setup_login_endpoint.sh` script referenced by the stellar-ai
  template is not in `new_arch` (1b701d4) or any pushed branch, so the HPC
  checkouts may be newer than the laptop's.

- The repo's default exchange URL `https://exchange.academy-agents.org`
  returns 502. The API lives under `/v1`, and the config sets it there.
- The repo's pinned dev deps (`numpy==2.5.1`) need Python 3.12 or newer, so
  3.11 will not work.
- The repo was written against academy-py 0.3–0.5. Under 1.0.0 the local
  test suite passes (185/185), as does a local one-cycle Beck run, but no
  cross-site Academy 1.0 run has been done yet.
