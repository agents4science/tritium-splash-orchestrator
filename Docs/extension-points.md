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
