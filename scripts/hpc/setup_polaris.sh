#!/bin/bash
# Setup helper for running SPLASH on Polaris @ ALCF (NVIDIA A100, CUDA).
#
# Usage:
#   ./scripts/hpc/setup_polaris.sh install            # conda env + deps (CUDA torch wheels)
#   ./scripts/hpc/setup_polaris.sh build-notes        # MACE-LAMMPS/CP2K build recipe POINTERS
#   ./scripts/hpc/setup_polaris.sh stage-checkpoints  # login-node MACE checkpoint staging
#   ./scripts/hpc/setup_polaris.sh config             # writes configs/polaris_live.yaml
#   ./scripts/hpc/setup_polaris.sh endpoint           # writes + starts the GC endpoint
#   ./scripts/hpc/setup_polaris.sh preflight          # imports/CP2K/checkpoint sanity
#
# Risk flags: PBS caps MaxRunning=5/MaxQueued=20 — keep endpoint max_blocks <= 4
# and never run job-per-task. No facility-provided CP2K (self-build required).

set -euo pipefail

ALCF_PROJECT="${ALCF_PROJECT:-}"
SPLASH_ROOT="${SPLASH_ROOT:-/lus/eagle/projects/${ALCF_PROJECT:-splash}/splash}"
REPO_DIR="${REPO_DIR:-$SPLASH_ROOT/tritium-splash-orchestrator}"
CONDA_ENV="${CONDA_ENV:-$SPLASH_ROOT/envs/splash}"
CHECKPOINT_DIR="$SPLASH_ROOT/checkpoints"
# MIT-licensed MACE foundation checkpoint (MPA-0). LICENSING: MPA-0 and MP-0b
# are MIT; NEVER stage the ASL-licensed OMAT/MATPES checkpoints without review.
MACE_MPA0_URL="https://github.com/ACEsuit/mace-foundations/releases/download/mace_mpa_0/mace-mpa-0-medium.model"
POLARIS_GLOBUS_ENDPOINT="${POLARIS_GLOBUS_ENDPOINT:-}"
# CUDA torch wheel index (vendor-correct for A100)
TORCH_INDEX_URL="${TORCH_INDEX_URL:-https://download.pytorch.org/whl/cu121}"

log() { printf '[polaris] %s\n' "$*"; }

require_project() {
  [ -n "$ALCF_PROJECT" ] || { log "ERROR: export ALCF_PROJECT first"; exit 1; }
}

install_deps() {
  mkdir -p "$SPLASH_ROOT/envs"
  module load conda 2>/dev/null || true
  if [ ! -d "$CONDA_ENV" ]; then
    conda create -p "$CONDA_ENV" python=3.11 -y
  fi
  export PATH="$CONDA_ENV/bin:$PATH"
  pip install --upgrade pip
  pip install torch --index-url "$TORCH_INDEX_URL"
  pip install -e "$REPO_DIR[hpc,mlp,md,cp2k]"
  pip install globus-compute-endpoint
  log "installed into $CONDA_ENV (torch from $TORCH_INDEX_URL)"
}

build_notes() {
  cat <<'EOF'
[polaris] Build recipe POINTERS (multi-hour builds — NOT run by this script):

  MACE-LAMMPS (Kokkos/CUDA, A100 = sm_80):
    - Recipe: https://mace-docs.readthedocs.io/en/latest/guide/lammps.html
    - Build LAMMPS with -DKokkos_ENABLE_CUDA=ON -DKokkos_ARCH_AMPERE80=ON
      and the MACE pair style (pair_style mace).
    - CONSTRAINT: single GPU per MACE-LAMMPS job — multi-rank MACE is broken
      (ACEsuit/mace#1294). SPLASH parallelises at the flow level instead
      (endpoint available_accelerators: 4).

  CP2K (CUDA self-build — no facility module on Polaris):
    - Toolchain: ./install_cp2k_toolchain.sh --enable-cuda --gpu-ver=A100
      (or Spack: spack install cp2k +cuda cuda_arch=80)
    - Install prefix expected at $SPLASH_ROOT/cp2k/exe/local_cuda/cp2k_shell.psmp
    - CP2K_COMMAND (set in endpoint worker_init):
      mpiexec -n 4 --ppn 4 $SPLASH_ROOT/cp2k/exe/local_cuda/cp2k_shell.psmp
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

write_config() {
  require_project
  mkdir -p "$REPO_DIR/configs"
  SPLASH_ROOT="$SPLASH_ROOT" ALCF_PROJECT="$ALCF_PROJECT" \
  POLARIS_GLOBUS_ENDPOINT="$POLARIS_GLOBUS_ENDPOINT" \
  python3 - "$REPO_DIR" <<'PY'
import os, re, sys
repo = sys.argv[1]
src = open(f"{repo}/configs/polaris.yaml").read()
resolved = re.sub(
    r"\$\{([^}:]+)(?::-(.*?))?\}",
    lambda m: os.environ.get(m.group(1)) or (m.group(2) if m.group(2) is not None else m.group(0)),
    src,
)
out = f"{repo}/configs/polaris_live.yaml"
with open(out, "w") as fh:
    fh.write("# Auto-generated from configs/polaris.yaml with resolved envs\n" + resolved)
print(f"[polaris] wrote {out}")
PY
}

setup_endpoint() {
  require_project
  export PATH="$CONDA_ENV/bin:$PATH"
  local cfg
  cfg=$(python3 -c "from src.compute.endpoint_config import write_endpoint_config; print(write_endpoint_config('polaris'))")
  sed -i "s|\${ALCF_PROJECT}|$ALCF_PROJECT|g" "$cfg"
  log "wrote $cfg"
  if command -v globus-compute-endpoint >/dev/null 2>&1; then
    globus-compute-endpoint start splash-polaris
    globus-compute-endpoint list
    log "export POLARIS_GLOBUS_ENDPOINT=<uuid from the list above>"
  else
    log "globus-compute-endpoint not on PATH; run '$0 install' first"
  fi
}

preflight() {
  export PATH="$CONDA_ENV/bin:$PATH"
  python3 - <<'PY'
import importlib
for name in ("academy", "globus_compute_sdk", "torch"):
    try:
        importlib.import_module(name)
        print(f"[polaris] {name}: ok")
    except ImportError as exc:
        print(f"[polaris] {name}: MISSING ({exc})")
PY
  if [ -n "${CP2K_COMMAND:-}" ]; then
    log "CP2K_COMMAND=$CP2K_COMMAND"
    command -v "$(echo "$CP2K_COMMAND" | awk '{print $1}')" >/dev/null 2>&1 \
      || log "warning: CP2K_COMMAND launcher not on PATH (fine on login node; workers set it in worker_init)"
  else
    log "warning: CP2K_COMMAND unset here (endpoint worker_init sets it on workers)"
  fi
  if [ -f "$CHECKPOINT_DIR/mace-mpa-0.model" ]; then
    log "checkpoint staged: $CHECKPOINT_DIR/mace-mpa-0.model"
  else
    log "warning: no staged checkpoint; run '$0 stage-checkpoints' (workers run MACE_OFFLINE=1)"
  fi
  [ "${MACE_OFFLINE:-}" = "1" ] || log "note: MACE_OFFLINE not set in this shell; worker_init exports it on compute nodes"
}

case "${1:-preflight}" in
  install) install_deps ;;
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
