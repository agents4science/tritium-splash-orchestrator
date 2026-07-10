# VISTA ↔ SPLASH integration sketch

Status: **interface sketch** (Phase 6 of the production bridge plan). Facts on
the VISTA side were read directly from the VISTA repo (`~/vista`, backend
under `backend/src/vista_backend/`, MCP server under
`mcp_servers/vista_mcp_server/`); nothing here is speculative about what VISTA
ships today. Where the two systems could meet in the future, the options are
listed with their blockers rather than picked.

Key architectural fact: **VISTA re-implemented campaigns natively** (its own
`CampaignRun`/`CampaignStep`/`HpcJob` tables and planner-skill workflow,
`backend/src/vista_backend/db/schemas.py`). It does **not** wrap SPLASH's
orchestrator API. What VISTA does with SPLASH today is run this checkout as a
**read-only sandboxed subprocess skill** and grep its stdout. That subprocess
contract, section (a), is the one interface SPLASH must keep stable now.
Sections (b)–(d) sketch the plausible future seams.

---

## (a) The subprocess-skill contract SPLASH keeps stable

Source: VISTA `backend/src/vista_backend/db/skills/tritium-splash-orchestrator/SKILL.md`
and its `scripts/prepare_splash_smoke.py`.

### Sandbox layout and invocation

- The SPLASH checkout is mounted **read-only** at
  `/mnt/tritium-splash-orchestrator` inside the VISTA sandbox.
- All generated files (configs, venv, campaign state, artifacts, logs) live
  under `/mnt/data/output/splash-runs/<run-id>/`. `prepare_splash_smoke.py`
  writes a `splash.yaml`, a `campaign.yaml`, and a
  `run_splash_with_truststore.py` wrapper (injects `truststore` into SSL, then
  `runpy.run_module("src.main")`) into that run dir.
- Invocation (from the run dir):

  ```
  SPLASH_LLM_PROVIDER=mock PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH=/mnt/tritium-splash-orchestrator \
  <venv-python> run_splash_with_truststore.py \
    --beck --config <run-dir>/splash.yaml \
    --campaign-config <run-dir>/campaign.yaml \
    --campaign-dir <run-dir>/campaigns \
    --max-cycles 1 --parallel 1
  ```

- **CLI-precedence contract** (VISTA relies on it to pin the smoke to one
  cycle): explicit CLI flag > campaign-config value > built-in default
  (`resolve_campaign_setting` in `src/main.py`; argparse defaults are `None`
  so "flag absent" is distinguishable).

### Frozen stdout sentinels

VISTA's success criteria **grep stdout for exact literals**. These two strings
are frozen; `tests/test_vista_contract.py` fails CI if either is reworded:

| Sentinel | Emitted by |
|---|---|
| `VISTA Backend: <mode>` (part of `Execution backend: <backend>, VISTA Backend: <mode>`) | campaign banner, `src/workflows/runner.py` |
| `[VISTA] Suggestion via responses API` | `VISTAResponsesBackend.get_parameter_suggestion`, `src/backends/vista_backend.py` |

Policy: changing either literal is a coordinated two-repo change (update
VISTA's SKILL.md success criteria in the same release), never a drive-by edit.

### Campaign JSON: location, schema, evolution policy

- VISTA reads campaign state **off the filesystem**, not via any API:
  `<campaign_dir>/campaign-<uuid>.json`, written by `CampaignState.save`
  (`src/campaign.py`).
- The JSON carries `schema_version` (currently `1`).
- **Evolution policy: additive-only nullable fields.** New fields must have
  `None`/empty defaults (e.g. `search_space`, `neutronics_provenance`);
  `CampaignState.load` is key-filtered, so older SPLASH reads newer JSON and
  vice versa. Any non-additive change (rename, type change, semantic change of
  an existing field) **bumps `schema_version`** and gets called out here and
  in the VISTA skill.

### Write-discipline rule (cwd-relative writes)

SPLASH must write only under: `--campaign-dir` (campaign JSON, plus
`metrics-<id>.json` / `timeline-<id>.png` when `--metrics`/`--timeline` are
used), `SPLASH_ARTIFACTS_DIR` (artifact store), and paths passed explicitly
(e.g. `--result-json`). Never to the checkout or to bare cwd — the checkout is
read-only in the sandbox. `tests/test_vista_contract.py::
test_campaign_writes_stay_inside_designated_dirs` is the executable guard.

**Known violation (open):** local CP2K labeling (`src/backends/dft_cp2k.py`)
uses ASE's `CP2K(label="cp2k-label-<i>")`, which writes project files relative
to cwd. It never fires in the VISTA sandbox smoke (all-surrogate backends) but
must be moved into the persistent artifact-store scratch layout
(`<artifacts.dir>/scratch/...`, the Phase 2.4 pattern already used by
MACE/LAMMPS) before CP2K runs under this contract.

---

## (b) Plausible future REST/MCP mapping

SPLASH ships an unimplemented REST contract (`apis/orchestrator.openapi.yaml`)
that predates VISTA's native campaign model. If the org decides VISTA should
drive SPLASH campaigns programmatically, the mapping is:

| SPLASH `orchestrator.openapi.yaml` | VISTA project-scoped API (`api/campaign.py`) | Notes |
|---|---|---|
| `POST /campaigns` (`StartCampaignRequest{search_space, objectives, constraints}`) | `POST /projects/{project_name}/campaigns` (`CampaignCreate{domain, planner_skill, title, spec}`) | `domain="tritium-splash"`, `planner_skill="tritium-splash-orchestrator"`, `spec.variables ← search_space`, `spec.targets ← objectives`, `spec.constraints ← constraints` |
| `GET /campaigns` (filter by status) | `GET /projects/{p}/campaigns` → `list[CampaignRunPublic]` | VISTA scopes by project membership, not query params |
| `GET /campaigns/{id}` → `CampaignStatus` | `GET /projects/{p}/campaigns/{run_id}` → `CampaignStatePublic{run, steps, jobs}` | SPLASH's iteration/best/pareto ≈ VISTA's `run.status` + `steps[].result` |
| `GET /campaigns/{id}/results` | no direct route — results live in `steps[].result` on `CampaignStatePublic` | |
| `POST /campaigns/{id}/stop` (→ `paused`) | `PATCH /projects/{p}/campaigns/{run_id}` body `{"status": "exited"}` (`CampaignUpdate`) | VISTA stop = status PATCH, not a verb route |
| `DELETE /campaigns/{id}` | no equivalent | VISTA keeps the durable run record |

Status-enum mapping (SPLASH `{running, converged, failed, paused}` ↔ VISTA
`CampaignStatus = gathering | planning | running | awaiting_user | converged | exited`):

| SPLASH | VISTA | Comment |
|---|---|---|
| — | `gathering`, `planning` | VISTA-only pre-launch phases (spec elicitation / plan approval); SPLASH campaigns start already specified |
| `running` | `running` | |
| `paused` | `awaiting_user` | both mean "halted, resumable" |
| `converged` | `converged` | |
| `failed` | `exited` (+ step-level `failed` on `CampaignStepStatus`) | VISTA has no run-level `failed`; failure detail lives on the step |
| — (user stop) | `exited` | |

**Recorded blocker:** every VISTA route above is login-gated
(`UserDep` + project membership via `project_service.get_project_by_name`);
tokens for HPC tools are per-user, plumbed via MCP metadata
(`lib/user_config.py`). **VISTA has no service-account/API-token path today**,
so SPLASH cannot call VISTA (nor VISTA's backend call SPLASH's future REST
server) machine-to-machine until one is added. This, plus the org-level
decision of who owns orchestration (SPLASH `CoordinatorAgent` vs VISTA-native
planner campaigns), gates the whole section.

VISTA's MCP passthrough (`api/mcp.py`: `GET .../mcp/tools`,
`POST .../mcp/call`) exposes `rag_search` (cited passages from project
knowledge bases), `submit_hpc_job` / `get_hpc_job_status` /
`get_hpc_job_outputs` (clusters `odo | frontier | perlmutter`, via OLCF S3M
and NERSC IRI tokens), and the `agenthpc_*` BO-loop tools
(`agenthpc_get_search_space`, `agenthpc_submit_parameter_set`,
`agenthpc_get_job_result`, ...). These are the natural targets for option 3
below and for the Phase-3 `rest_batch` runner slot.

---

## (c) Parameter-suggestion seam: three options

SPLASH's per-cycle callback is `VISTABackendClient`
(`src/backends/vista_backend.py`), selected by `vista.mode` in `splash.yaml`
(`stub | responses | http`).

1. **Today — AmSC gateway passthrough (what actually runs).** VISTA's
   `prepare_splash_smoke.py` generates a `splash.yaml` with
   `vista.mode: responses`, `base_url: ${OPENAI_BASE_URL}`,
   `api_key_env: OPENAI_API_KEY`, `model: ${SPLASH_VISTA_MODEL:-claude-sonnet}`.
   Per VISTA's `.env.sample`, `OPENAI_BASE_URL` is the AmSC inference gateway
   (`https://api.i2-core.american-science-cloud.org`). So the "VISTA responses
   backend" is currently a direct OpenAI-compatible `/responses` call to AmSC —
   **not a VISTA route**. VISTA's contribution is config generation + sentinel
   checking.
2. **Future — VISTA-hosted `/responses` proxy with RAG grounding.** VISTA
   stands up an OpenAI-compatible `/responses` endpoint that augments prompts
   with `rag_search` grounding over the project's knowledge bases before
   hitting its own LLM config. **Zero SPLASH code change** — point
   `vista.base_url` at the proxy and set `vista.api_key_env`. Blocked on (b)'s
   auth story. This is the recommended target: best grounding-per-coupling
   ratio.
3. **SPLASH-as-MCP-client.** SPLASH calls VISTA MCP tools directly
   (`rag_search` for context, or delegating candidate generation to the
   `agenthpc_*` BO loop). Per repo invariant, this new retrieval capability
   would get **its own ABC/Protocol** (the `delta_base.py` precedent), not a
   grown `VISTABackendClient`. Highest coupling, same auth blocker, plus a
   liveness dependency on the VISTA server mid-campaign — only worth it if the
   BO loop replaces LLM suggestion outright.

---

## (d) Reusable auth machinery (reference, don't copy)

VISTA already solved token acquisition for the facilities SPLASH targets:

- **OLCF S3M / NERSC IRI**: `submit_hpc_job` authenticates per user with
  `odo_s3m_token` / `frontier_s3m_token` (OLCF S3M) and `nersc_iri_token` (+
  `nersc_account`, `nersc_remote_dir`) — see
  `mcp_servers/vista_mcp_server/src/vista_mcp_server/lib/user_config.py`.
  These are exactly the credentials SPLASH's future `rest_batch` runner slot
  (Phase 3 sketch: `RestBatchFlowRunner`, OLCF S3M / NERSC SF-API) will need.
- **Globus transfer refresh tokens**: `scripts/get_olcf_token.py` runs the
  Globus Native App flow per OLCF enclave (SSO domains `opensso.ccs.ornl.gov`
  for odo, `sso.ccs.ornl.gov` for frontier), caches to
  `~/.globus/olcf_tokens_<cluster>.json` (0600), auto-refreshes, and with
  `--save-env` writes the refresh token into VISTA's `.env` as
  `VISTA_MCP_ODO_GLOBUS_REFRESH_TOKEN` /
  `VISTA_MCP_FRONTIER_GLOBUS_REFRESH_TOKEN`. It knows the GCS4-vs-GCS5
  `data_access`-scope distinction and the PKCE failure modes.
- SPLASH's own `src/transfer.py` (`GlobusTransferAdapter`) consumes the same
  pattern via `SPLASH_GLOBUS_TRANSFER_REFRESH_TOKEN` and
  `SPLASH_GLOBUS_CLIENT_ID`.

**Recommendation: reference, don't copy.** `get_olcf_token.py` imports
`vista_mcp_server` settings (collection UUIDs, Native App client ID) and is
maintained there; a vendored copy would rot. Operators should run the script
from a VISTA checkout to mint/refresh the token, then export it under SPLASH's
env-var names. Env-var **names** only appear in docs and configs — values are
never committed or printed (VISTA's SKILL.md enforces the same rule for
`OPENAI_API_KEY`).
