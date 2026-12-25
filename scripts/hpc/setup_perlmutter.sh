#!/bin/bash
# Setup helper for running SPLASH on Perlmutter @ NERSC.
#
# Usage:
#   ./scripts/hpc/setup_perlmutter.sh install
#   ./scripts/hpc/setup_perlmutter.sh build-notes        # MACE-LAMMPS/CP2K recipe POINTERS
#   ./scripts/hpc/setup_perlmutter.sh stage-checkpoints  # login-node MACE checkpoint staging
#   ./scripts/hpc/setup_perlmutter.sh config
#   ./scripts/hpc/setup_perlmutter.sh endpoint           # writes + starts the GC endpoint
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
CHECKPOINT_DIR="$SPLASH_ROOT/checkpoints"
# MIT-licensed MACE foundation checkpoint (MPA-0). LICENSING: MPA-0 and MP-0b
# are MIT; NEVER stage the ASL-licensed OMAT/MATPES checkpoints without review.
MACE_MPA0_URL="https://github.com/ACEsuit/mace-foundations/releases/download/mace_mpa_0/mace-mpa-0-medium.model"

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
  url: https://exchange.academy-agents.org/v1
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

build_notes() {
  cat <<'EOF'
[perlmutter] Build recipe POINTERS (multi-hour builds — NOT run by this script):

  MACE-LAMMPS (Kokkos/CUDA, A100 = sm_80):
    - Recipe: https://mace-docs.readthedocs.io/en/latest/guide/lammps.html
    - Build LAMMPS with -DKokkos_ENABLE_CUDA=ON -DKokkos_ARCH_AMPERE80=ON
      and the MACE pair style (pair_style mace).
    - CONSTRAINT: single GPU per MACE-LAMMPS job — multi-rank MACE is broken
      (ACEsuit/mace#1294). SPLASH parallelises at the flow level instead
      (endpoint available_accelerators: 4).

  CP2K (NGC container via Shifter — no build needed):
    - shifterimg pull docker:nvcr.io/hpc/cp2k:v9.1.0
    - CP2K_COMMAND (set in endpoint worker_init):
      srun -n 4 --module=gpu shifter --image=docker:nvcr.io/hpc/cp2k:v9.1.0 cp2k_shell.psmp
    - Risk flag: CP2K-in-Shifter under a Globus Compute worker is unvalidated.
EOF
}

stage_checkpoints() {
  # Compute nodes have no internet: stage foundation checkpoints on the LOGIN
  # node; workers run with MACE_OFFLINE=1 (endpoint worker_init).
  mkdir -p "$CHECKPOINT_DIR"
  local dest="$CHECKPOINT_DIR/mace-mpa-0.model"
  if [ -f "$dest" ]; then
    log "checkpoint already staged: $dest"
  else
    log "downloading MACE MPA-0 (MIT license) -> $dest"
    curl -fL --retry 3 -o "$dest" "$MACE_MPA0_URL"
  fi
  log "LICENSING: MPA-0/MP-0b are MIT. Never stage ASL-licensed OMAT/MATPES checkpoints without review."
}

setup_endpoint() {
  export PATH="$CONDA_ENV/bin:$PATH"
  local cfg
  cfg=$(python3 -c "from src.compute.endpoint_config import write_endpoint_config; print(write_endpoint_config('perlmutter'))")
  sed -i "s|\${NERSC_ACCOUNT}|$NERSC_ACCOUNT|g" "$cfg"
  log "wrote $cfg"
  if command -v globus-compute-endpoint >/dev/null 2>&1; then
    globus-compute-endpoint start splash-perlmutter
    globus-compute-endpoint list
    log "export PERLMUTTER_GLOBUS_ENDPOINT=<uuid from the list above>"
  else
    log "globus-compute-endpoint not on PATH; run '$0 install' first"
  fi
}

case "${1:-config}" in
  install) install_deps; write_config ;;
  build-notes) build_notes ;;
  stage-checkpoints) stage_checkpoints ;;
  config) write_config ;;
  endpoint) setup_endpoint ;;
  preflight) preflight ;;
  *)
    echo "Usage: $0 {install|build-notes|stage-checkpoints|config|endpoint|preflight}"
    exit 2
    ;;
esac
