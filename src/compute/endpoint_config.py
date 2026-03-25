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

# Polaris configuration for Globus Compute endpoint
# Copy this to ~/.globus_compute/splash-polaris/config.yaml on Polaris
POLARIS_CONFIG = """
# Globus Compute endpoint configuration for Polaris
# ALCF Polaris: 560 nodes, 4x A100 GPUs per node

display_name: Splash-Polaris
engine:
  type: GlobusComputeEngine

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
