#!/bin/bash
# Setup helper for running SPLASH on Aurora @ ALCF (Intel PVC, GPU-ATTEMPT).
#
# Usage:
#   ./scripts/hpc/setup_aurora.sh install            # venv on top of `module load frameworks`
#   ./scripts/hpc/setup_aurora.sh build-notes        # MACE-LAMMPS/CP2K build recipe POINTERS
#   ./scripts/hpc/setup_aurora.sh stage-checkpoints  # login-node MACE checkpoint staging
#   ./scripts/hpc/setup_aurora.sh config             # writes configs/aurora_live.yaml
#   ./scripts/hpc/setup_aurora.sh endpoint           # writes + starts the GC endpoint
#   ./scripts/hpc/setup_aurora.sh preflight          # imports/XPU/CP2K/checkpoint sanity
#
# GPU-attempt status:
#   - MACE on native torch-XPU is unvalidated (ACEsuit/mace#1302).
#   - LAMMPS Kokkos-SYCL is single-tile only (ACEsuit/mace#1294).
#   - CP2K is CPU-ONLY on Aurora (no SYCL offload).
#   - CPU fallback in configs/aurora.yaml: mlff.options.device: null,
#     md.options.kokkos: false.

set -euo pipefail

ALCF_PROJECT="${ALCF_PROJECT:-}"
SPLASH_ROOT="${SPLASH_ROOT:-/lus/flare/projects/${ALCF_PROJECT:-splash}/splash}"
REPO_DIR="${REPO_DIR:-$SPLASH_ROOT/tritium-splash-orchestrator}"
VENV_DIR="${VENV_DIR:-$SPLASH_ROOT/envs/splash}"
CHECKPOINT_DIR="$SPLASH_ROOT/checkpoints"
# MIT-licensed MACE foundation checkpoint (MPA-0). LICENSING: MPA-0 and MP-0b
# are MIT; NEVER stage the ASL-licensed OMAT/MATPES checkpoints without review.
MACE_MPA0_URL="https://github.com/ACEsuit/mace-foundations/releases/download/mace_mpa_0/mace-mpa-0-medium.model"
AURORA_GLOBUS_ENDPOINT="${AURORA_GLOBUS_ENDPOINT:-}"

log() { printf '[aurora] %s\n' "$*"; }

require_project() {
  [ -n "$ALCF_PROJECT" ] || { log "ERROR: export ALCF_PROJECT first"; exit 1; }
}

install_deps() {
  mkdir -p "$SPLASH_ROOT/envs"
  # Vendor-correct torch: the ALCF frameworks module provides torch with XPU
  # support (Intel GPUs). Do NOT pip-install CUDA/ROCm torch wheels here.
  module load frameworks 2>/dev/null || true
  if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv --system-site-packages "$VENV_DIR"
  fi
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate"
  pip install --upgrade pip
  pip install -e "$REPO_DIR[hpc,mlp,md,cp2k]"
  pip install globus-compute-endpoint
  log "installed into $VENV_DIR (torch from the frameworks module, XPU-enabled)"
}

build_notes() {
  cat <<'EOF'
[aurora] Build recipe POINTERS (multi-hour builds — NOT run by this script):

  MACE-LAMMPS (Kokkos/SYCL, PVC):
    - Recipe: https://mace-docs.readthedocs.io/en/latest/guide/lammps.html
    - Build LAMMPS with -DKokkos_ENABLE_SYCL=ON -DKokkos_ARCH_INTEL_PVC=ON
      and the MACE pair style (pair_style mace).
    - CONSTRAINT: Kokkos-SYCL is SINGLE-TILE only and multi-rank MACE is
      broken (ACEsuit/mace#1294). SPLASH parallelises at the flow level
      (endpoint available_accelerators: 12, one PVC tile per worker,
      pinned via ZE_AFFINITY_MASK).
    - MACE training on torch-XPU is unvalidated (ACEsuit/mace#1302) — run the
      XPU probe first; fall back to device: null (CPU) on failure.

  CP2K (CPU-ONLY on Aurora — no SYCL offload):
    - Standard CPU toolchain build; install prefix expected at
      $SPLASH_ROOT/cp2k/exe/local/cp2k_shell.psmp
    - CP2K_COMMAND (set in endpoint worker_init):
      mpiexec -n 16 $SPLASH_ROOT/cp2k/exe/local/cp2k_shell.psmp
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
  [ -n "$AURORA_GLOBUS_ENDPOINT" ] || {
    log "ERROR: export AURORA_GLOBUS_ENDPOINT first (see: $0 endpoint)"; exit 1; }
  mkdir -p "$REPO_DIR/configs"
  SPLASH_ROOT="$SPLASH_ROOT" ALCF_PROJECT="$ALCF_PROJECT" \
  AURORA_GLOBUS_ENDPOINT="$AURORA_GLOBUS_ENDPOINT" \
  python3 - "$REPO_DIR" <<'PY'
import os, re, sys
repo = sys.argv[1]
src = open(f"{repo}/configs/aurora.yaml").read()
resolved = re.sub(
    r"\$\{([^}:]+)(?::-(.*?))?\}",
    lambda m: os.environ.get(m.group(1)) or (m.group(2) if m.group(2) is not None else m.group(0)),
    src,
)
out = f"{repo}/configs/aurora_live.yaml"
with open(out, "w") as fh:
    fh.write("# Auto-generated from configs/aurora.yaml with resolved envs\n" + resolved)
print(f"[aurora] wrote {out}")
PY
}

setup_endpoint() {
  require_project
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate" 2>/dev/null || true
  local cfg
  cfg=$(python3 -c "from src.compute.endpoint_config import write_endpoint_config; print(write_endpoint_config('aurora'))")
  sed -i "s|\${ALCF_PROJECT}|$ALCF_PROJECT|g" "$cfg"
  log "wrote $cfg"
  if command -v globus-compute-endpoint >/dev/null 2>&1; then
    globus-compute-endpoint start splash-aurora
    globus-compute-endpoint list
    log "export AURORA_GLOBUS_ENDPOINT=<uuid from the list above>"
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
        mod = importlib.import_module(name)
        print(f"[aurora] {name}: ok")
        if name == "torch":
            xpu = getattr(mod, "xpu", None)
            avail = bool(xpu and xpu.is_available())
            print(f"[aurora] torch.xpu available: {avail} (GPU-attempt; CPU fallback = device: null)")
    except ImportError as exc:
        print(f"[aurora] {name}: MISSING ({exc})")
PY
  if [ -n "${CP2K_COMMAND:-}" ]; then
    log "CP2K_COMMAND=$CP2K_COMMAND (CPU-only on Aurora)"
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
