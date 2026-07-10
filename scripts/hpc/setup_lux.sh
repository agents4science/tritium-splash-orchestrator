#!/bin/bash
# =============================================================================
# !!! DOCS-PENDING: Lux @ ORNL (AMD MI355X / gfx950, ROCm 7).
# !!! No public user guide exists yet. Module names, scheduler (slurm
# !!! presumed), partitions, Globus endpoint policy, and filesystem layout are
# !!! UNCONFIRMED — copied from Frontier as a starting point. Re-verify every
# !!! step against the Lux user guide when it lands.
# =============================================================================
# Setup helper for running SPLASH on Lux @ ORNL.
#
# Usage:
#   ./scripts/hpc/setup_lux.sh install            # venv + deps (ROCm 7 torch wheels)
#   ./scripts/hpc/setup_lux.sh build-notes        # MACE-LAMMPS/CP2K build recipe POINTERS
#   ./scripts/hpc/setup_lux.sh stage-checkpoints  # login-node MACE checkpoint staging
#   ./scripts/hpc/setup_lux.sh config             # writes configs/lux_live.yaml
#   ./scripts/hpc/setup_lux.sh endpoint           # writes + starts the GC endpoint
#   ./scripts/hpc/setup_lux.sh preflight          # imports/CP2K/checkpoint sanity

set -euo pipefail

OLCF_PROJECT="${OLCF_PROJECT:-}"
SPLASH_ROOT="${SPLASH_ROOT:-$HOME/splash}"
REPO_DIR="${REPO_DIR:-$SPLASH_ROOT/tritium-splash-orchestrator}"
VENV_DIR="${VENV_DIR:-$SPLASH_ROOT/envs/splash}"
CHECKPOINT_DIR="$SPLASH_ROOT/checkpoints"
# MIT-licensed MACE foundation checkpoint (MPA-0). LICENSING: MPA-0 and MP-0b
# are MIT; NEVER stage the ASL-licensed OMAT/MATPES checkpoints without review.
MACE_MPA0_URL="https://github.com/ACEsuit/mace-foundations/releases/download/mace_mpa_0/mace-mpa-0-medium.model"
LUX_GLOBUS_ENDPOINT="${LUX_GLOBUS_ENDPOINT:-}"
LUX_PARTITION="${LUX_PARTITION:-batch}"
# ROCm 7 torch wheel index (vendor-correct for MI355X/gfx950). Verify the
# exact index once Lux docs land; MACE-on-ROCm7 itself is solid.
TORCH_INDEX_URL="${TORCH_INDEX_URL:-https://download.pytorch.org/whl/rocm7.0}"

log() { printf '[lux] %s\n' "$*"; }

require_project() {
  [ -n "$OLCF_PROJECT" ] || { log "ERROR: export OLCF_PROJECT first"; exit 1; }
}

install_deps() {
  mkdir -p "$SPLASH_ROOT/envs"
  module load rocm 2>/dev/null || log "warning: 'module load rocm' failed (module names unconfirmed on Lux)"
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
[lux] Build recipe POINTERS (multi-hour builds — NOT run by this script):
[lux] DOCS-PENDING — everything below is presumed from Frontier + ROCm 7.

  MACE-LAMMPS (Kokkos/HIP, gfx950):
    - Recipe: https://mace-docs.readthedocs.io/en/latest/guide/lammps.html
    - Build LAMMPS with -DKokkos_ENABLE_HIP=ON and the gfx950 arch flag
      (-DKokkos_ARCH_AMD_GFX950=ON once Kokkos ships it), plus the MACE
      pair style (pair_style mace).
    - CONSTRAINT: single GPU per MACE-LAMMPS job — multi-rank MACE is broken
      (ACEsuit/mace#1294). SPLASH parallelises at the flow level instead
      (endpoint available_accelerators: 8, presumed).
    - MACE on ROCm 7 is solid.

  CP2K (ROCm self-build, EXPERIMENTAL on gfx950 — DBCSR is ready):
    - Spack: spack install cp2k +rocm amdgpu_target=gfx950
    - Install prefix expected at $SPLASH_ROOT/cp2k/exe/local_hip/cp2k_shell.psmp
    - CP2K_COMMAND (set in endpoint worker_init):
      srun -n 8 $SPLASH_ROOT/cp2k/exe/local_hip/cp2k_shell.psmp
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
  [ -n "$LUX_GLOBUS_ENDPOINT" ] || {
    log "ERROR: export LUX_GLOBUS_ENDPOINT first (see: $0 endpoint)"; exit 1; }
  mkdir -p "$REPO_DIR/configs"
  SPLASH_ROOT="$SPLASH_ROOT" OLCF_PROJECT="$OLCF_PROJECT" \
  LUX_GLOBUS_ENDPOINT="$LUX_GLOBUS_ENDPOINT" LUX_PARTITION="$LUX_PARTITION" \
  python3 - "$REPO_DIR" <<'PY'
import os, re, sys
repo = sys.argv[1]
src = open(f"{repo}/configs/lux.yaml").read()
resolved = re.sub(
    r"\$\{([^}:]+)(?::-(.*?))?\}",
    lambda m: os.environ.get(m.group(1)) or (m.group(2) if m.group(2) is not None else m.group(0)),
    src,
)
out = f"{repo}/configs/lux_live.yaml"
with open(out, "w") as fh:
    fh.write("# Auto-generated from configs/lux.yaml with resolved envs (DOCS-PENDING site)\n" + resolved)
print(f"[lux] wrote {out}")
PY
}

setup_endpoint() {
  require_project
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate" 2>/dev/null || true
  local cfg
  cfg=$(python3 -c "from src.compute.endpoint_config import write_endpoint_config; print(write_endpoint_config('lux'))")
  sed -i "s|\${OLCF_PROJECT}|$OLCF_PROJECT|g; s|^    partition: batch.*|    partition: $LUX_PARTITION|" "$cfg"
  log "wrote $cfg (partition: $LUX_PARTITION — unconfirmed until Lux docs land)"
  if command -v globus-compute-endpoint >/dev/null 2>&1; then
    globus-compute-endpoint start splash-lux
    globus-compute-endpoint list
    log "export LUX_GLOBUS_ENDPOINT=<uuid from the list above>"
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
        print(f"[lux] {name}: ok")
    except ImportError as exc:
        print(f"[lux] {name}: MISSING ({exc})")
PY
  if [ -n "${CP2K_COMMAND:-}" ]; then
    log "CP2K_COMMAND=$CP2K_COMMAND (experimental on gfx950)"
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
  [ -n "$LUX_GLOBUS_ENDPOINT" ] || log "gate: LUX_GLOBUS_ENDPOINT unset — configs/lux.yaml will fail validation until exported"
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
