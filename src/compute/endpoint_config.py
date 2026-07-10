"""Polaris endpoint configuration for Globus Compute.

This module provides configuration templates for setting up
Globus Compute endpoints on Polaris at ALCF.

To set up the endpoint on Polaris:

1. SSH to Polaris:
   ssh <username>@polaris.alcf.anl.gov

2. Load required modules:
   module load conda
   conda activate /path/to/your/env

3. Install globus-compute-endpoint:
   pip install globus-compute-endpoint

4. Login (one-time):
   globus-compute-endpoint login

5. Configure endpoint:
   globus-compute-endpoint configure splash-polaris

6. Edit the config file with values from POLARIS_CONFIG below:
   vi ~/.globus_compute/splash-polaris/config.yaml

7. Start the endpoint:
   globus-compute-endpoint start splash-polaris

8. Get the endpoint UUID:
   globus-compute-endpoint list
   # Copy the UUID and set it locally:
   # export GLOBUS_COMPUTE_ENDPOINT=<uuid>
"""

from pathlib import Path

# Polaris configuration for Globus Compute endpoint
# Copy this to ~/.globus_compute/splash-polaris/config.yaml on Polaris
POLARIS_CONFIG = """
# Globus Compute endpoint configuration for Polaris
# ALCF Polaris: 560 nodes, 4x A100 GPUs per node

display_name: Splash-Polaris
engine:
  type: GlobusComputeEngine

  # One GPU per worker: flow-level parallelism instead of rank-level
  # (MACE-LAMMPS multi-rank is broken — ACEsuit/mace#1294).
  available_accelerators: 4

  # Use HighThroughputExecutor for parallel function execution
  provider:
    type: PBSProProvider

    # Polaris queue settings
    queue: debug-scaling  # or: prod, preemptable
    account: ${ALCF_PROJECT}  # Your ALCF project allocation

    # Worker settings
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4

    # Walltime per block
    walltime: "01:00:00"

    # Polaris-specific PBS settings
    scheduler_options: |
      #PBS -l filesystems=home:eagle
      #PBS -l place=scatter

    # Worker initialization
    worker_init: |
      module load conda
      conda activate /lus/eagle/projects/${ALCF_PROJECT}/envs/splash
      export OPENMC_CROSS_SECTIONS=/lus/eagle/projects/${ALCF_PROJECT}/nuclear_data/endfb-viii.0-hdf5/cross_sections.xml

    # Launch command for workers
    launcher:
      type: MpiExecLauncher
      bind_cmd: --cpu-bind
      overrides: --depth=64 --ppn=1

  # Strategy for scaling workers
  strategy:
    type: SimpleStrategy
    max_idletime: 300  # seconds before scaling down

# Heartbeat settings
heartbeat_period: 30
heartbeat_threshold: 120

# Logging
log_dir: ~/.globus_compute/splash-polaris/logs
"""

# Minimal configuration for testing
POLARIS_DEBUG_CONFIG = """
# Minimal Globus Compute config for Polaris debug queue
display_name: Splash-Polaris-Debug

engine:
  type: GlobusComputeEngine

  provider:
    type: PBSProProvider
    queue: debug
    account: ${ALCF_PROJECT}
    nodes_per_block: 1
    init_blocks: 1
    min_blocks: 0
    max_blocks: 1
    walltime: "00:30:00"

    scheduler_options: |
      #PBS -l filesystems=home:eagle

    worker_init: |
      module load conda
      conda activate splash
      export OPENMC_CROSS_SECTIONS=$HOME/nuclear_data/cross_sections.xml

heartbeat_period: 30
"""

# Perlmutter configuration for Globus Compute endpoint
# Copy this to ~/.globus_compute/splash-perlmutter/config.yaml on Perlmutter
PERLMUTTER_CONFIG = """
# Globus Compute endpoint configuration for Perlmutter @ NERSC
display_name: Splash-Perlmutter

engine:
  type: GlobusComputeEngine

  # One GPU per worker: flow-level parallelism instead of rank-level
  # (MACE-LAMMPS multi-rank is broken — ACEsuit/mace#1294).
  available_accelerators: 4

  provider:
    type: SlurmProvider
    partition: gpu
    account: ${NERSC_ACCOUNT}
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4
    walltime: "01:00:00"

    scheduler_options: |
      #SBATCH -C gpu
      #SBATCH --gpus-per-node=4
      #SBATCH --ntasks-per-node=4

    worker_init: |
      module load conda
      conda activate /path/to/splash-env
      export OPENMC_CROSS_SECTIONS=/path/to/endfb-viii.0-hdf5/cross_sections.xml

    launcher:
      type: SrunLauncher

  strategy:
    type: SimpleStrategy
    max_idletime: 300

heartbeat_period: 30
heartbeat_threshold: 120
log_dir: ~/.globus_compute/splash-perlmutter/logs
"""

PERLMUTTER_CPU_CONFIG = """
# Globus Compute endpoint configuration for Perlmutter @ NERSC (CPU)
display_name: Splash-Perlmutter-CPU

engine:
  type: GlobusComputeEngine

  provider:
    type: SlurmProvider
    partition: regular
    account: ${NERSC_ACCOUNT}
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4
    walltime: "01:00:00"

    worker_init: |
      module load conda
      conda activate /path/to/splash-env
      export OPENMC_CROSS_SECTIONS=/path/to/endfb-viii.0-hdf5/cross_sections.xml

    launcher:
      type: SrunLauncher

heartbeat_period: 30
log_dir: ~/.globus_compute/splash-perlmutter-cpu/logs
"""

# Frontier configuration for Globus Compute endpoint
# Copy this to ~/.globus_compute/splash-frontier/config.yaml on Frontier.
# NOTE: OLCF does not (yet) document Globus Compute endpoints; this is a
# user-managed single-user endpoint started from a login node. Verify it
# survives >= 24h before trusting it for long campaigns.
FRONTIER_CONFIG = """
# Globus Compute endpoint configuration for Frontier @ OLCF
# 8x AMD MI250X GCDs per node (ROCm)
display_name: Splash-Frontier

engine:
  type: GlobusComputeEngine

  # One GPU (GCD) per worker: flow-level parallelism instead of rank-level
  # (MACE-LAMMPS multi-rank is broken — ACEsuit/mace#1294).
  available_accelerators: 8

  provider:
    type: SlurmProvider
    partition: batch
    account: ${OLCF_PROJECT}
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4
    walltime: "02:00:00"

    worker_init: |
      module load PrgEnv-gnu rocm
      export SPLASH_ROOT="${SPLASH_ROOT:-$HOME/splash}"
      source "$SPLASH_ROOT/envs/splash/bin/activate"
      export SPLASH_ARTIFACTS_DIR="$SPLASH_ROOT/artifacts"
      # Compute nodes have no internet: foundation checkpoints are staged on
      # the login node (setup_frontier.sh stage-checkpoints).
      export MACE_OFFLINE=1
      export HF_HUB_OFFLINE=1
      export MPICH_GPU_SUPPORT_ENABLED=1
      # Self-built CP2K (Spack: cp2k +rocm amdgpu_target=gfx90a)
      export CP2K_COMMAND="srun -n 8 --gpus-per-node=8 $SPLASH_ROOT/cp2k/exe/local_hip/cp2k_shell.psmp"

    launcher:
      type: SrunLauncher

  strategy:
    type: SimpleStrategy
    max_idletime: 300

heartbeat_period: 30
heartbeat_threshold: 120
log_dir: ~/.globus_compute/splash-frontier/logs
"""

# Lux configuration for Globus Compute endpoint
# !!! DOCS-PENDING: Lux (ORNL, AMD MI355X / gfx950, ROCm 7) has no public
# !!! user guide yet. Scheduler (slurm presumed), partition names, Globus
# !!! endpoint policy, and allocation mechanics are UNCONFIRMED. Treat this
# !!! template as a starting point copied from Frontier; verify every value
# !!! against the Lux user guide when it lands.
LUX_CONFIG = """
# Globus Compute endpoint configuration for Lux @ ORNL (DOCS PENDING)
# AMD MI355X (gfx950), ROCm 7 — values presumed from Frontier; verify.
display_name: Splash-Lux

engine:
  type: GlobusComputeEngine

  # One GPU per worker: flow-level parallelism instead of rank-level
  # (MACE-LAMMPS multi-rank is broken — ACEsuit/mace#1294).
  available_accelerators: 8

  provider:
    type: SlurmProvider
    partition: batch  # UNCONFIRMED — override with $LUX_PARTITION when docs land
    account: ${OLCF_PROJECT}
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4
    walltime: "02:00:00"

    worker_init: |
      module load rocm
      export SPLASH_ROOT="${SPLASH_ROOT:-$HOME/splash}"
      source "$SPLASH_ROOT/envs/splash/bin/activate"
      export SPLASH_ARTIFACTS_DIR="$SPLASH_ROOT/artifacts"
      # Compute nodes have no internet: foundation checkpoints are staged on
      # the login node (setup_lux.sh stage-checkpoints).
      export MACE_OFFLINE=1
      export HF_HUB_OFFLINE=1
      export MPICH_GPU_SUPPORT_ENABLED=1
      # CP2K on gfx950 is experimental (DBCSR ready); gate behind self-build.
      export CP2K_COMMAND="srun -n 8 $SPLASH_ROOT/cp2k/exe/local_hip/cp2k_shell.psmp"

    launcher:
      type: SrunLauncher

  strategy:
    type: SimpleStrategy
    max_idletime: 300

heartbeat_period: 30
heartbeat_threshold: 120
log_dir: ~/.globus_compute/splash-lux/logs
"""

# Aurora configuration for Globus Compute endpoint
# Copy this to ~/.globus_compute/splash-aurora/config.yaml on Aurora.
# GPU-ATTEMPT site: torch-XPU for MACE is unvalidated (ACEsuit/mace#1302);
# LAMMPS Kokkos-SYCL is single-tile only; CP2K has no SYCL offload (CPU-only).
AURORA_CONFIG = """
# Globus Compute endpoint configuration for Aurora @ ALCF
# 6x Intel PVC GPUs per node, 2 tiles each -> 12 accelerator slots
display_name: Splash-Aurora

engine:
  type: GlobusComputeEngine

  # One GPU tile per worker: flow-level parallelism instead of rank-level.
  available_accelerators: 12

  provider:
    type: PBSProProvider
    queue: debug
    account: ${ALCF_PROJECT}
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4
    walltime: "02:00:00"

    scheduler_options: |
      #PBS -l filesystems=home:flare
      #PBS -l place=scatter

    worker_init: |
      module load frameworks
      export SPLASH_ROOT="${SPLASH_ROOT:-$HOME/splash}"
      source "$SPLASH_ROOT/envs/splash/bin/activate"
      export SPLASH_ARTIFACTS_DIR="$SPLASH_ROOT/artifacts"
      # Compute nodes have no internet: foundation checkpoints are staged on
      # the login node (setup_aurora.sh stage-checkpoints).
      export MACE_OFFLINE=1
      export HF_HUB_OFFLINE=1
      # CP2K on Aurora is CPU-only (no SYCL offload) — run wide on CPU ranks.
      export CP2K_COMMAND="mpiexec -n 16 $SPLASH_ROOT/cp2k/exe/local/cp2k_shell.psmp"

    launcher:
      type: MpiExecLauncher
      bind_cmd: --cpu-bind
      overrides: --depth=64 --ppn=1

  strategy:
    type: SimpleStrategy
    max_idletime: 300

heartbeat_period: 30
heartbeat_threshold: 120
log_dir: ~/.globus_compute/splash-aurora/logs
"""

# Sophia configuration for Globus Compute endpoint
# Copy this to ~/.globus_compute/splash-sophia/config.yaml on Sophia.
# Sophia is primarily an LLM/inference host; MLP training here is optional.
SOPHIA_CONFIG = """
# Globus Compute endpoint configuration for Sophia @ ALCF
# NVIDIA DGX A100 nodes, scheduled per-GPU via the by-gpu queue
display_name: Splash-Sophia

engine:
  type: GlobusComputeEngine

  # One GPU per worker: flow-level parallelism instead of rank-level
  # (MACE-LAMMPS multi-rank is broken — ACEsuit/mace#1294).
  available_accelerators: 8

  provider:
    type: PBSProProvider
    queue: by-gpu
    account: ${ALCF_PROJECT}
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4
    walltime: "02:00:00"

    scheduler_options: |
      #PBS -l filesystems=home:eagle

    worker_init: |
      module use /soft/modulefiles
      module load conda
      export SPLASH_ROOT="${SPLASH_ROOT:-$HOME/splash}"
      conda activate "$SPLASH_ROOT/envs/splash"
      export SPLASH_ARTIFACTS_DIR="$SPLASH_ROOT/artifacts"
      # Compute nodes have no internet: foundation checkpoints are staged on
      # the login node (setup_sophia.sh stage-checkpoints).
      export MACE_OFFLINE=1
      export HF_HUB_OFFLINE=1

    launcher:
      type: MpiExecLauncher
      bind_cmd: --cpu-bind
      overrides: --depth=16 --ppn=1

  strategy:
    type: SimpleStrategy
    max_idletime: 300

heartbeat_period: 30
heartbeat_threshold: 120
log_dir: ~/.globus_compute/splash-sophia/logs
"""

# Local configuration for testing without Polaris
LOCAL_CONFIG = """
# Local Globus Compute config for testing
display_name: Splash-Local

engine:
  type: GlobusComputeEngine

  provider:
    type: LocalProvider
    init_blocks: 1
    min_blocks: 0
    max_blocks: 1

heartbeat_period: 30
"""


# Registry of per-site endpoint config templates. Every value must parse
# with yaml.safe_load (guarded by tests/test_config_sites.py). Templates
# carry ${VAR} placeholders (account/project) that operators or the
# scripts/hpc/setup_<site>.sh `endpoint` subcommand substitute before start.
SITE_ENDPOINT_CONFIGS: dict[str, str] = {
    "polaris": POLARIS_CONFIG,
    "perlmutter": PERLMUTTER_CONFIG,
    "frontier": FRONTIER_CONFIG,
    "aurora": AURORA_CONFIG,
    "sophia": SOPHIA_CONFIG,
    "lux": LUX_CONFIG,
    "local": LOCAL_CONFIG,
}


def write_endpoint_config(site: str, dest: "str | Path | None" = None) -> Path:
    """Write the endpoint config template for ``site`` and return its path.

    Default destination is ``~/.globus_compute/splash-<site>/config.yaml``
    (the location ``globus-compute-endpoint start splash-<site>`` reads).
    ${VAR} placeholders in the template are written as-is; substitute them
    (e.g. with the setup script's `endpoint` subcommand) before starting.
    """

    template = SITE_ENDPOINT_CONFIGS.get(site)
    if template is None:
        raise KeyError(
            f"No endpoint config template for site {site!r}; "
            f"known sites: {sorted(SITE_ENDPOINT_CONFIGS)}"
        )
    path = (
        Path(dest)
        if dest is not None
        else Path.home() / ".globus_compute" / f"splash-{site}" / "config.yaml"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(template.lstrip("\n"))
    return path


def print_setup_instructions():
    """Print setup instructions for Polaris endpoint."""
    print("""
╔════════════════════════════════════════════════════════════════════╗
║          GLOBUS COMPUTE SETUP FOR POLARIS                         ║
╚════════════════════════════════════════════════════════════════════╝

STEP 1: On your local machine
─────────────────────────────
  pip install globus-compute-sdk
  globus-compute-endpoint login

STEP 2: SSH to Polaris
─────────────────────────────
  ssh <username>@polaris.alcf.anl.gov

STEP 3: Set up environment on Polaris
─────────────────────────────
  # Create conda environment with dependencies
  module load conda
  conda create -n splash python=3.11 -y
  conda activate splash
  pip install globus-compute-endpoint mace-torch pyscf openmc

  # Download nuclear data (one-time, ~5GB)
  # See: https://openmc.org/official-data-libraries/

STEP 4: Configure endpoint on Polaris
─────────────────────────────
  globus-compute-endpoint configure splash-polaris

  # Edit config with Polaris settings:
  vi ~/.globus_compute/splash-polaris/config.yaml

  # Paste the POLARIS_CONFIG from this file

STEP 5: Start endpoint on Polaris
─────────────────────────────
  globus-compute-endpoint start splash-polaris

  # Get endpoint UUID:
  globus-compute-endpoint list
  # Output: splash-polaris    <UUID>    Running

STEP 6: Set endpoint on local machine
─────────────────────────────
  export GLOBUS_COMPUTE_ENDPOINT=<UUID>

  # Or add to your shell config:
  echo 'export GLOBUS_COMPUTE_ENDPOINT=<UUID>' >> ~/.bashrc

STEP 7: Test the connection
─────────────────────────────
  python -c "from src.compute import is_available; print(is_available())"
  # Should print: True

STEP 8: Run Splash with Globus Compute
─────────────────────────────
  SPLASH_NEUTRONICS_BACKEND=globus \\
  SPLASH_CHEMISTRY_BACKEND=globus \\
  python -m src.main --beck --max-cycles 5
""")


if __name__ == "__main__":
    print_setup_instructions()
