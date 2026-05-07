#!/bin/bash
# Setup helper for running SPLASH on Perlmutter @ NERSC.
#
# Usage:
#   ./scripts/hpc/setup_perlmutter.sh install
#   ./scripts/hpc/setup_perlmutter.sh config
#   ./scripts/hpc/setup_perlmutter.sh preflight
#
# This script writes configs/perlmutter_live.yaml using the shared execution
# schema. Live Globus endpoint startup is still managed by NERSC user policy
# and globus-compute-endpoint.

set -euo pipefail

NERSC_ACCOUNT="${NERSC_ACCOUNT:-m2845}"
SPLASH_ROOT="${PSCRATCH:-$HOME}/splash"
REPO_DIR="${REPO_DIR:-$SPLASH_ROOT/tritium-splash-orchestrator}"
CONDA_ENV="${CONDA_ENV:-$SPLASH_ROOT/envs/splash}"
PERLMUTTER_GLOBUS_ENDPOINT="${PERLMUTTER_GLOBUS_ENDPOINT:-9cd5e058-4ded-4f68-bb34-7e9df7efccee}"

log() { printf '[perlmutter] %s\n' "$*"; }

install_deps() {
  mkdir -p "$SPLASH_ROOT/envs"
  module load conda
  if [ ! -d "$CONDA_ENV" ]; then
    conda create -p "$CONDA_ENV" python=3.11 -y
  fi
  export PATH="$CONDA_ENV/bin:$PATH"
  if [ -f "$REPO_DIR/requirements-hpc.txt" ]; then
    pip install -r "$REPO_DIR/requirements-hpc.txt"
  else
    pip install academy-py globus-compute-sdk globus-compute-endpoint mp-api
  fi
}

write_config() {
  mkdir -p "$REPO_DIR/configs"
  cat > "$REPO_DIR/configs/perlmutter_live.yaml" <<EOF
# Auto-generated SPLASH config for Perlmutter @ NERSC
workflow:
  always_run_quantum: true
  dft_accuracy_threshold: 0.95

execution:
  backend: globus_compute
  default_site: perlmutter
  flow_timeout_s: 7200
  poll_interval_s: 30
  max_parallel_flows: 4

backends:
  neutronics:
    type: real
    site: perlmutter
  chemistry:
    type: real
    site: perlmutter
  quantum:
    type: real
    site: perlmutter
  data:
    type: real
    site: local

exchange:
  type: cloud
  url: https://exchange.academy-agents.org
  auth: globus

agents:
  coordinator: local
  exp_generation: local
  evaluator: local
  orchestrator: perlmutter
  data: perlmutter
  neutronics: perlmutter
  chemistry: perlmutter
  quantum: perlmutter

sites:
  perlmutter:
    kind: globus_compute
    facility: NERSC
    system: perlmutter
    scheduler: slurm
    endpoint: "$PERLMUTTER_GLOBUS_ENDPOINT"
    account: "$NERSC_ACCOUNT"
    partition: gpu
    constraint: gpu
    workdir: "$SPLASH_ROOT"
    python: python
    config_key: "module load conda; conda activate $CONDA_ENV"
    user_endpoint_config:
      account: "$NERSC_ACCOUNT"
      partition: gpu
      constraint: gpu
      config_key: "module load conda; conda activate $CONDA_ENV"
EOF
  log "wrote $REPO_DIR/configs/perlmutter_live.yaml"
}

preflight() {
  export PATH="$CONDA_ENV/bin:$PATH"
  python - <<'PY'
import importlib
for name in ("academy", "globus_compute_sdk"):
    importlib.import_module(name)
    print(f"{name}: ok")
PY
  test -n "${OPENAI_API_KEY:-${ANTHROPIC_API_KEY:-${SPLASH_LLM_PROVIDER:-}}}" || {
    log "warning: no LLM provider configured; use SPLASH_LLM_PROVIDER=mock for smoke tests"
  }
  test -f "$REPO_DIR/configs/perlmutter_live.yaml" || write_config
}

case "${1:-config}" in
  install) install_deps; write_config ;;
  config) write_config ;;
  preflight) preflight ;;
  *)
    echo "Usage: $0 {install|config|preflight}"
    exit 2
    ;;
esac
