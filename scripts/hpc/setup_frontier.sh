#!/bin/bash
# Setup helper for running SPLASH on Frontier @ OLCF (AMD MI250X, ROCm).
#
# Usage:
#   ./scripts/hpc/setup_frontier.sh install            # venv + deps (ROCm torch wheels)
#   ./scripts/hpc/setup_frontier.sh build-notes        # MACE-LAMMPS/CP2K build recipe POINTERS
#   ./scripts/hpc/setup_frontier.sh stage-checkpoints  # login-node MACE checkpoint staging
#   ./scripts/hpc/setup_frontier.sh config             # writes configs/frontier_live.yaml
#   ./scripts/hpc/setup_frontier.sh endpoint           # writes + starts the GC endpoint
#   ./scripts/hpc/setup_frontier.sh preflight          # imports/CP2K/checkpoint sanity
#
# NOTE: OLCF does not document Globus Compute endpoints; `endpoint` sets up a
# user-managed single-user endpoint on a login node. Verify it stays alive
# >= 24h before trusting it for long campaigns.

set -euo pipefail

OLCF_PROJECT="${OLCF_PROJECT:-}"
SPLASH_ROOT="${SPLASH_ROOT:-$HOME/splash}"
REPO_DIR="${REPO_DIR:-$SPLASH_ROOT/tritium-splash-orchestrator}"
VENV_DIR="${VENV_DIR:-$SPLASH_ROOT/envs/splash}"
CHECKPOINT_DIR="$SPLASH_ROOT/checkpoints"
# MIT-licensed MACE foundation checkpoint (MPA-0). LICENSING: MPA-0 and MP-0b
# are MIT; NEVER stage the ASL-licensed OMAT/MATPES checkpoints without review.
MACE_MPA0_URL="https://github.com/ACEsuit/mace-foundations/releases/download/mace_mpa_0/mace-mpa-0-medium.model"
FRONTIER_GLOBUS_ENDPOINT="${FRONTIER_GLOBUS_ENDPOINT:-}"
# ROCm torch wheel index (vendor-correct; do NOT use the default CUDA wheels)
TORCH_INDEX_URL="${TORCH_INDEX_URL:-https://download.pytorch.org/whl/rocm6.2}"

log() { printf '[frontier] %s\n' "$*"; }

require_project() {
  [ -n "$OLCF_PROJECT" ] || { log "ERROR: export OLCF_PROJECT first"; exit 1; }
}

install_deps() {
  mkdir -p "$SPLASH_ROOT/envs"
  module load PrgEnv-gnu rocm cray-python 2>/dev/null || true
  if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv "$VENV_DIR"
  fi
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate"
  pip install --upgrade pip
  # Vendor-correct torch first so mace-torch does not drag in CUDA wheels.
  pip install torch --index-url "$TORCH_INDEX_URL"
  pip install -e "$REPO_DIR[hpc,mlp,md,cp2k]"
  pip install globus-compute-endpoint
  log "installed into $VENV_DIR (torch from $TORCH_INDEX_URL)"
}

build_notes() {
  cat <<'EOF'
[frontier] Build recipe POINTERS (multi-hour builds — NOT run by this script):

  MACE-LAMMPS (Kokkos/HIP, gfx90a):
    - Recipe: https://mace-docs.readthedocs.io/en/latest/guide/lammps.html
    - Build LAMMPS with -DKokkos_ENABLE_HIP=ON -DKokkos_ARCH_AMD_GFX90A=ON
      and the MACE pair style (pair_style mace).
    - CONSTRAINT: single GPU per MACE-LAMMPS job — multi-rank MACE is broken
      (ACEsuit/mace#1294). SPLASH parallelises at the flow level instead
      (endpoint available_accelerators: 8).

  CP2K (ROCm self-build — no facility module):
    - Spack: spack install cp2k +rocm amdgpu_target=gfx90a
    - Install prefix expected at $SPLASH_ROOT/cp2k/exe/local_hip/cp2k_shell.psmp
    - Runtime: export MPICH_GPU_SUPPORT_ENABLED=1 (endpoint worker_init does this).
    - CP2K_COMMAND (set in endpoint worker_init):
      srun -n 8 --gpus-per-node=8 $SPLASH_ROOT/cp2k/exe/local_hip/cp2k_shell.psmp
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
  [ -n "$FRONTIER_GLOBUS_ENDPOINT" ] || {
    log "ERROR: export FRONTIER_GLOBUS_ENDPOINT first (see: $0 endpoint)"; exit 1; }
  mkdir -p "$REPO_DIR/configs"
  SPLASH_ROOT="$SPLASH_ROOT" OLCF_PROJECT="$OLCF_PROJECT" \
  FRONTIER_GLOBUS_ENDPOINT="$FRONTIER_GLOBUS_ENDPOINT" \
  python3 - "$REPO_DIR" <<'PY'
import os, re, sys
repo = sys.argv[1]
src = open(f"{repo}/configs/frontier.yaml").read()
resolved = re.sub(
    r"\$\{([^}:]+)(?::-(.*?))?\}",
    lambda m: os.environ.get(m.group(1), m.group(2) or m.group(0)),
    src,
)
out = f"{repo}/configs/frontier_live.yaml"
with open(out, "w") as fh:
    fh.write("# Auto-generated from configs/frontier.yaml with resolved envs\n" + resolved)
print(f"[frontier] wrote {out}")
PY
}

setup_endpoint() {
  require_project
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate" 2>/dev/null || true
  local cfg
  cfg=$(python3 -c "from src.compute.endpoint_config import write_endpoint_config; print(write_endpoint_config('frontier'))")
  # Substitute the account placeholder the template ships with.
  sed -i "s|\${OLCF_PROJECT}|$OLCF_PROJECT|g" "$cfg"
  log "wrote $cfg"
  if command -v globus-compute-endpoint >/dev/null 2>&1; then
    globus-compute-endpoint start splash-frontier
    globus-compute-endpoint list
    log "export FRONTIER_GLOBUS_ENDPOINT=<uuid from the list above>"
  else
    log "globus-compute-endpoint not on PATH; run '$0 install' first"
  fi
}

preflight() {
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate" 2>/dev/null || true
  python3 - <<'PY'
import importlib
for name in ("academy", "globus_compute_sdk", "torch"):
    try:
        importlib.import_module(name)
        print(f"[frontier] {name}: ok")
    except ImportError as exc:
        print(f"[frontier] {name}: MISSING ({exc})")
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
