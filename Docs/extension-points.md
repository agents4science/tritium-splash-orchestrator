# SPLASH extension points

Use `python -m src.main --help` for command-line options and
[`splash.yaml.example`](../splash.yaml.example) for settings loaded with
`-c`. Reserved options stop the campaign at startup. Leave them unset for
normal runs. The slide numbers below refer to the November Tritium SPLASH
talk unless a different presentation is named.

## Model serving

- **ExaServe** (slide 29). `--provider exaserve` reserves one batched
  inference endpoint for generation, evaluation and monitoring. Connect
  `EXASERVE_BASE_URL` in [`create_llm`](../src/llm_fallback.py) when the
  service is available. The option does not start a model or a batch job.
- **Genesis Model Access Gateway** (Genesis Year-End v2, slide 4).
  `--provider amsc` reserves the model client in the same factory.
  Embeddings and MCP tools are separate gateway capabilities with no
  direct client here. The existing Argonne provider uses a different service.

Both names also work as reserved values of `SPLASH_LLM_PROVIDER`.
Selecting either stops before credential lookup or provider fallback.

## Monitoring and steering

[`src.monitor`](../src/monitor.py) polls health. The
[demo watchdog](../examples/splash_demo/bin/scale_run.py) stops the driver
on a resource limit. The [coordinator](../src/agents/coordinator.py)
already exposes status and stop actions.
An in-flight cycle can overwrite the `paused` status set by `stop_campaign`
when the evaluator returns `running`. Preserve a pending stop when applying
the evaluation patch, before starting another cycle.

Slides 26–28 and 35 add a general-purpose agent as a user entry point.
`--monitor-agent general` or `monitoring.agent: general` reserves this
role. It would read traces, logs and the campaign record, diagnose a
failure and use `monitoring.action` to report, ask, repair or steer.
`monitoring.skills_dir` reserves a path to reviewed Genesis Skills for
facility and code knowledge. No skills load and no repairs run today.
`--monitor-agent none` disables the agent even if the file specifies an
action and a skills directory.

## Decisions from live metrics

Slide 35, APeX v2 slide 7 and Genesis Year-End v2 slide 6 describe using
live measurements to change the next batch. [Computation metrics](../src/metrics.py)
record operation times and payload sizes. [Flow results](../src/inner_loop.py)
carry provenance. Neither currently drives an adaptive policy.

`execution.adapt_to` reserves three inputs for the coordinator's decision
at a batch boundary. `time_to_decision` tracks elapsed time to a decision,
`data_movement` tracks transfers between sites and `provenance` identifies
the physics used for each candidate. An empty list retains current behavior.

## Identity and facility services

Genesis Year-End v2 slide 4 describes platform services available to the
project. `exchange.auth: amsc` reserves single sign-on at the
[Academy exchange](../src/runtime.py). Keep `globus` for the cloud exchange
today. Model access, exchange authentication and Compute endpoint
authorization are separate settings.

The [flow runner](../src/flow_runner.py) submits and tracks jobs through
`mcp_genesis`. Its existing `execution.backend: rest_batch` slot reserves
facility REST jobs, including Integrated Research Infrastructure (IRI).
Site settings `rest_api_url` and `rest_token_env` describe the endpoint
and the name of a credential variable. IRI data access would need a
separate [artifact transfer adapter](../src/transfer.py). Current transfers
use Globus.

## Facility placement

The [two-site demo](../examples/splash_demo/README.md) exercises remote
agent placement with surrogate physics. [Stellar-AI](../configs/stellar-ai.yaml)
isolates its PPPL neutronics placement for one worker. Set
`STELLAR_AI_GLOBUS_ENDPOINT` to an authorized endpoint and verify its
worker environment. A driver's configuration cannot override the physics
chosen by a remote worker. Even `--dry-run` contacts configured endpoints.

Slides 35 and 43 describe full-fidelity physics at scale as work in progress.
`execution.full_fidelity: true` reserves a requirement to verify the codes
and data on each worker and reject any surrogate result. Leaving it off
preserves the existing per-backend settings, including real-code adapters.
The [MLP placement checks](../src/config.py) already keep training and
molecular dynamics together. They do not establish the fidelity of a run.

The [four-site example](../configs/four-site.yaml) illustrates the coverage
on slides 8 and 21. It places neutronics at PPPL, quantum at NERSC,
chemistry at OLCF and the orchestrator at ALCF. This mapping is a new
example. The original four-facility job settings are unavailable. Supply
all four endpoint variables shown in the file. Validation checks them
before the first probe.

## Local scale run

Slide 43 separates concurrency on one machine from facility scale. The
October 2026 run used the existing `--parallel` option with a mock model
and surrogate physics. Its one cycle completed 16,384 distinct flows on
16,384 stacks in a single event loop. Five agents per stack plus three
campaign agents account for the 81,923 agents in the slide. This count
does not measure simultaneous hardware workers or full-fidelity throughput.

## Existing interfaces and remaining work

- **Quantum results** (slides 36 and 47). The [quantum agent](../src/agents/quantum.py)
  can query collaborator data through `quantum_features.path`. The
  [table contract](data-requests/quantum-features-request.md) specifies
  formats and provenance. The repository includes a synthetic test fixture.
  It contains neither the production table nor an adapter for live quantum
  hardware.
- **VISTA** (Genesis Year-End v2, slide 5). `--campaign-config` supplies
  search settings. A [callback interface](../src/backends/vista_backend.py)
  supports a stub and a Responses client. See the [integration notes](vista-integration.md).
- **Next experiments** (slide 35 and Genesis Year-End v2, slide 5).
  Fixed-budget optimizer comparisons, validation against experiments,
  feedback before a batch completes, reuse outside fusion, live VISTA MCP
  calls and live quantum corrections remain separate follow-up work.

## What the examples still need

The talks describe both individual components and complete runs. These
are the remaining gaps in the local checkout. The Beck CLI prints a note
when a non-default setting below would give a misleading picture of the run.

### Campaign settings

| Setting or claim | Current behavior and connection point |
| --- | --- |
| Optional quantum corrections (APeX v2, slide 4) | [The Beck composition](../src/inner_loop.py) selects clusters by accuracy. It ignores `workflow.always_run_quantum` and sends an empty `vqe_results` list to aggregation. Connect the selection switch and actual results here before counting corrections in the loop (slides 36 and 47). |
| Batch width (scaled demo) | [The CLI](../src/main.py) uses `--parallel`, then the campaign file's `parallel`, then one. The [pool](../src/flow_runner.py) uses `execution.max_parallel_flows` only when no size is supplied. |
| Minimum successes (Orchestrator Overview, slide 13) | [Evaluation](../src/agents/evaluator.py) reads the campaign's `constraints.min_successful_flows`, defaulting to one. It does not inherit `execution.min_successful_flows`. |
| Per-agent placement (Genesis Year-End v2, slide 3) | The [campaign runner](../src/workflows/runner.py) launches the coordinator, generation and evaluator locally, as in Technical Academy slide 11. The director is absent from that loop. Remote placement applies to the candidate crew. |
| Cross-site data (APeX v2, slide 6) | The [default store](../src/artifacts.py) labels manifests `local`. Pass the worker's actual site to `ArtifactStore` to distinguish origins. The transfer adapter runs only when the manifest and store sites differ. |

### Data, physics and execution

| Presentation | Current behavior and connection point |
| --- | --- |
| Salt data (slide 6) | The Beck step named `mstdb-query` calls the [data agent](../src/agents/data.py). Its available sources are surrogate data and Materials Project. `backends.data.type: mstdb` is reserved for a database adapter. |
| Transport tables (slide 13) | Use the worker-local table backend on a host with the data. The [backend factory](../src/backends/__init__.py) rejects a remote site for table dispatch because the remote transport path runs a different code. |
| Electronic structure (APeX v2, slide 5) | `backends.dft.type: vasp` selects a [surrogate stub](../src/backends/dft_surrogate.py) with hardware checks. Real labeling requires an implementation of that adapter. |
| Model choice (slide 27) | The [evaluator](../src/agents/evaluator.py) receives a model at construction. The illustrated per-call `model_provider` and `model_id` arguments are absent from `evaluate`. |
| Proposal history (slide 31) | [Generation](../src/agents/exp_generation.py) prints up to 60 characters of the suggestion rationale in verbose mode. Persist it with the parameters to complement the evaluator's recorded decision. |
| Facility scale (APeX v2, slide 7) | The [batch endpoint examples](../src/compute/endpoint_config.py) use one node per block and a maximum of one or four blocks. Reproducing larger runs requires the actual endpoint and allocation settings. |
| Worker code (APeX v2, slide 6) | [Academy launch](../src/runtime.py) sends the worker function by reference. Install matching code and dependencies at each site, even where standalone functions ship with their tasks. |
| Preemption (Orchestrator Overview, slide 13) | The [MCP runner](../src/flow_runner.py) resubmits failed, timed-out and node-failed jobs. A persistent `PREEMPTED` status polls until the deadline. It needs an explicit retry or terminal rule. |
| Validation (Orchestrator Overview, slide 8) | [CI](../.github/workflows/validate.yaml) checks golden examples against the composition schema. The CLI's `--validate-only` parses JSON. Runtime schema checking would need to happen before dispatch. |

### Reading a campaign record

**Check the physics before using a result** (Orchestrator Overview, slide 13).
If a [remote OpenMC](../src/backends/globus_neutronics.py) or
[remote chemistry](../src/backends/globus_chemistry.py) task returns an
error and the backend substitutes values, the step records
`metrics.backend: surrogate`, `requested_backend` and
`surrogate_reason: remote_error`. The remote chemistry worker calculates
empirical values both when MACE cannot load (`mace_unavailable`) and when it
loads without evaluating the model (`mace_not_evaluated`).

The flow keeps these substitutions in `provenance.surrogate_steps` even
when the exchange drops stage details. The campaign report marks affected
cycle winners and the overall winner. A deliberately selected surrogate
retains its ordinary backend label. The labels do not change scoring or
retroactively identify substitutions in older records.

Other paths still need source labels. [Local retention](../src/backends/chemistry_mace.py)
uses empirical formulas even when the MACE calculator loads.
[Remote PySCF](../src/backends/globus_quantum.py) uses empirical corrections
when unavailable and basis-dependent scaling even when the solver runs.
[Local PySCF](../src/backends/quantum_pyscf.py) can use analytical corrections
when the library is unavailable or no cluster converges for a bond.

**OpenMC scores.** The [local model](../src/backends/openmc_backend.py)
and [Globus worker](../src/compute/functions.py) now use net outward current
per source neutron and blanket heating per unit source energy. Both
ratios can exceed one. The `heating-local` estimate assumes secondary
photons deposit their energy where they originate. A coupled neutron and
photon calculation would resolve photon escape. Keep earlier OpenMC
scores separate when comparing or resuming campaigns. See the
[backend definitions](../README.md#backend-details).

| Presentation | Current behavior and connection point |
| --- | --- |
| Site labels (slide 31) | The Globus neutronics, chemistry and [quantum](../src/backends/globus_quantum.py) backends append `@ ALCF` to every location. Use the configured facility when recording the site. |
| Retry history (slide 41) | [Generation](../src/agents/exp_generation.py) keeps the last result and records the retry count in `attempts`. Keep earlier job IDs and errors alongside it to explain a recovery. |
| Prompts and timing (APeX Initial Results, slide 1) | The March run had a detailed report. The current loop never calls the [campaign](../src/campaign.py) methods `add_llm_trace`, `add_agent_trace` or `add_stage_trace`. |
| Transport data (Technical Academy, slide 13) | The [SHIFT adapter](../src/backends/shift_backend.py) accepts a table path or interpolator. File inputs need a versioned artifact manifest to check their digest. |

### Candidate decisions

| Presentation | Current behavior and connection point |
| --- | --- |
| Acceptance criteria (slide 45 and Technical Academy, slide 2) | The [evaluator](../src/agents/evaluator.py) ranks scores without calling `check_constraints_met`. Align objective thresholds with campaign constraints and check eligibility before ranking. |
| Candidate bounds (Orchestrator Overview, slide 5) | [Generation](../src/agents/exp_generation.py) merges proposed values over constraints. Validate them against the search space before dispatch. |
| Proposal fallback (Orchestrator Overview, slide 5) | The VISTA stub can use an LLM. If the suggestion call raises, generation uses midpoints. Extra candidates use uniform random draws. There is no separate LLM retry or Latin hypercube sampler here. |
| Point queries (Technical Academy, slide 6) | The [VISTA protocol](../src/backends/vista_backend.py) exposes `get_parameter_suggestion`. A query about a particular point needs a separate method. |
| Provider failure (APeX v2, slide 10 notes) | The [model client](../src/llm_fallback.py) raises after exhausting the configured providers. The mock is a startup choice. Switching to it mid-run would require an explicit policy. |
| Beryllium addition (slides 12 and 15) | The [Beck composition](../src/inner_loop.py) passes `be_concentration` to chemistry. The MLP composition names the salt but has no corresponding additive input. |

### Worker selection

| Presentation or example | Current behavior and connection point |
| --- | --- |
| Capacity (APeX v2, slide 5) | The [pool](../src/flow_runner.py) launches every stack with the same placement by role. Distributing candidates across alternative sites would require per-stack placement. |
| Adaptive placement (Orchestrator Overview, slide 15) | The campaign uses its configured sites and fidelity throughout the run. It never calls [`get_fallback_site`](../src/config.py) to move work. |
| Worker environment (demo) | [Site configuration](../src/config.py) parses `worker_init` and `env`. The driver does not apply them to workers. Configure the environment on the endpoint. |
| One-shot flows (Orchestrator Overview, slide 11) | The [runner factory](../src/flow_runner.py) maps `local` to the pool. `LocalAcademyFlowRunner` exists but has no factory selection. |
| Distributed Beck campaign (Orchestrator Overview, slide 11) | The [Redis runner](../src/distributed/runner.py) still calls [`DirectorAgent.run_beck_campaign`](../src/agents/director.py), which returns `deprecated`. Route that entry point through the coordinator. |

## Missing site files

The November checkout records identify these untracked files. Their
contents were unavailable when the examples were assembled.

| Checkout | Files to recover and compare |
| --- | --- |
| Stellar-AI | `configs/beck-multisite.yaml`, `configs/beck-multisite-functions.yaml` |
| Perlmutter | `configs/beck-3site.yaml` |
| Both | `scripts/hpc/setup_login_endpoint.sh` |

Compare placement, worker configuration and endpoint setup against the
examples before importing any site-specific changes. Keep live endpoint
identifiers and user settings outside version control.
