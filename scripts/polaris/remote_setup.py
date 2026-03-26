#!/usr/bin/env python3
"""
Splash Orchestrator - Remote Polaris Setup

Automatically set up and manage Globus Compute endpoint on Polaris via SSH.
No manual login required - just run this script locally.

Prerequisites:
    - SSH key access to Polaris (ssh polaris.alcf.anl.gov works without password)
    - ALCF allocation/project

Usage:
    # Set up endpoint (one-time)
    python remote_setup.py setup --project <ALCF_PROJECT>

    # Start endpoint
    python remote_setup.py start

    # Check status
    python remote_setup.py status

    # Stop endpoint
    python remote_setup.py stop

    # Get endpoint UUID
    python remote_setup.py uuid
"""

import argparse
import subprocess
import sys
import os
import re
from pathlib import Path


POLARIS_HOST = "polaris.alcf.anl.gov"
ENDPOINT_NAME = "splash-polaris"


def run_ssh(cmd: str, user: str = None, capture: bool = True) -> tuple[int, str, str]:
    """Run command on Polaris via SSH."""
    host = f"{user}@{POLARIS_HOST}" if user else POLARIS_HOST
    ssh_cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd]

    if capture:
        result = subprocess.run(ssh_cmd, capture_output=True, text=True)
        return result.returncode, result.stdout, result.stderr
    else:
        result = subprocess.run(ssh_cmd)
        return result.returncode, "", ""


def check_ssh_access(user: str = None) -> bool:
    """Check if we can SSH to Polaris without password."""
    print(f"Checking SSH access to {POLARIS_HOST}...")
    code, out, err = run_ssh("echo ok", user=user)
    if code == 0 and "ok" in out:
        print("  SSH access confirmed")
        return True
    else:
        print(f"  SSH access failed: {err}")
        return False


def setup_endpoint(project: str, user: str = None):
    """Set up Globus Compute endpoint on Polaris."""
    print(f"\n{'='*60}")
    print("Setting up Splash endpoint on Polaris")
    print(f"{'='*60}")
    print(f"Project: {project}")
    print(f"Endpoint: {ENDPOINT_NAME}")
    print()

    # Check SSH access
    if not check_ssh_access(user):
        print("\nSSH access failed. Ensure you have SSH keys configured:")
        print("  ssh-copy-id polaris.alcf.anl.gov")
        sys.exit(1)

    env_path = f"/lus/eagle/projects/{project}/envs/splash"

    # Step 1: Create conda environment
    print("\n[1/5] Creating conda environment...")
    setup_env_cmd = f"""
    module load conda 2>/dev/null
    if [ -d "{env_path}" ]; then
        echo "Environment exists"
        conda activate {env_path}
    else
        echo "Creating environment..."
        conda create -p {env_path} python=3.11 -y
        conda activate {env_path}
    fi
    pip install --quiet globus-compute-endpoint globus-compute-sdk
    echo "Environment ready"
    """
    code, out, err = run_ssh(setup_env_cmd, user=user)
    print(f"  {out.strip().split(chr(10))[-1]}")

    # Step 2: Install physics packages
    print("\n[2/5] Installing physics packages...")
    install_cmd = f"""
    module load conda 2>/dev/null
    conda activate {env_path}
    pip install --quiet mace-torch pyscf numpy scipy 2>/dev/null
    echo "Packages installed"
    """
    code, out, err = run_ssh(install_cmd, user=user)
    print(f"  {out.strip().split(chr(10))[-1]}")

    # Step 3: Configure endpoint
    print("\n[3/5] Configuring Globus Compute endpoint...")
    config_content = f'''display_name: Splash-Polaris-{project}

engine:
  type: GlobusComputeEngine

  provider:
    type: PBSProProvider
    queue: preemptable
    account: {project}
    nodes_per_block: 1
    init_blocks: 0
    min_blocks: 0
    max_blocks: 4
    walltime: "01:00:00"

    scheduler_options: |
      #PBS -l filesystems=home:eagle
      #PBS -l place=scatter

    worker_init: |
      module load conda
      conda activate {env_path}
      export OPENMC_CROSS_SECTIONS=/lus/eagle/projects/{project}/nuclear_data/endfb-viii.0-hdf5/cross_sections.xml

  strategy:
    type: SimpleStrategy
    max_idletime: 300

heartbeat_period: 30
heartbeat_threshold: 120
'''

    config_cmd = f"""
    module load conda 2>/dev/null
    conda activate {env_path}

    # Configure endpoint if needed
    if [ ! -d "$HOME/.globus_compute/{ENDPOINT_NAME}" ]; then
        globus-compute-endpoint configure {ENDPOINT_NAME} 2>/dev/null
    fi

    # Write config
    cat > $HOME/.globus_compute/{ENDPOINT_NAME}/config.yaml << 'CONFIGEOF'
{config_content}
CONFIGEOF

    echo "Endpoint configured"
    """
    code, out, err = run_ssh(config_cmd, user=user)
    if "configured" in out:
        print("  Endpoint configured")
    else:
        print(f"  Warning: {err}")

    # Step 4: Check if logged in to Globus
    print("\n[4/5] Checking Globus authentication...")
    auth_cmd = f"""
    module load conda 2>/dev/null
    conda activate {env_path}
    globus-compute-endpoint list 2>&1
    """
    code, out, err = run_ssh(auth_cmd, user=user)

    if "Please log in" in out or "authenticate" in out.lower() or code != 0:
        print("  Globus authentication required!")
        print("\n  Run this command on Polaris:")
        print(f"    ssh {POLARIS_HOST}")
        print(f"    module load conda && conda activate {env_path}")
        print(f"    globus-compute-endpoint login")
        print("\n  Then run this script again with: python remote_setup.py start")
        return None
    else:
        print("  Globus authentication OK")

    # Step 5: Start endpoint
    print("\n[5/5] Starting endpoint...")
    return start_endpoint(user=user)


def start_endpoint(user: str = None) -> str:
    """Start the endpoint and return UUID."""
    print("Starting Globus Compute endpoint...")

    start_cmd = f"""
    module load conda 2>/dev/null
    # Find and activate splash environment
    for proj in $(ls /lus/eagle/projects/); do
        if [ -d "/lus/eagle/projects/$proj/envs/splash" ]; then
            conda activate /lus/eagle/projects/$proj/envs/splash
            break
        fi
    done

    # Start endpoint
    globus-compute-endpoint start {ENDPOINT_NAME} 2>&1
    sleep 2
    globus-compute-endpoint list 2>&1
    """
    code, out, err = run_ssh(start_cmd, user=user)

    # Parse UUID from output
    uuid = None
    for line in out.split('\n'):
        if ENDPOINT_NAME in line:
            # Format: name    uuid    status
            parts = line.split()
            for part in parts:
                if len(part) == 36 and '-' in part:  # UUID format
                    uuid = part
                    break

    if uuid:
        print(f"  Endpoint started!")
        print(f"  UUID: {uuid}")
        print(f"\n  Set locally with:")
        print(f"    export GLOBUS_COMPUTE_ENDPOINT={uuid}")

        # Save to file for convenience
        uuid_file = Path(__file__).parent / ".endpoint_uuid"
        uuid_file.write_text(uuid)
        print(f"\n  UUID saved to: {uuid_file}")
        return uuid
    else:
        print(f"  Could not parse UUID from output:")
        print(out)
        return None


def stop_endpoint(user: str = None):
    """Stop the endpoint."""
    print("Stopping Globus Compute endpoint...")

    stop_cmd = f"""
    module load conda 2>/dev/null
    for proj in $(ls /lus/eagle/projects/); do
        if [ -d "/lus/eagle/projects/$proj/envs/splash" ]; then
            conda activate /lus/eagle/projects/$proj/envs/splash
            break
        fi
    done
    globus-compute-endpoint stop {ENDPOINT_NAME} 2>&1
    """
    code, out, err = run_ssh(stop_cmd, user=user)
    print(f"  {out.strip()}")


def get_status(user: str = None):
    """Get endpoint status."""
    print("Checking endpoint status...")

    status_cmd = f"""
    module load conda 2>/dev/null
    for proj in $(ls /lus/eagle/projects/); do
        if [ -d "/lus/eagle/projects/$proj/envs/splash" ]; then
            conda activate /lus/eagle/projects/$proj/envs/splash
            break
        fi
    done
    globus-compute-endpoint list 2>&1
    """
    code, out, err = run_ssh(status_cmd, user=user)

    print("\nEndpoint Status:")
    print("-" * 60)
    for line in out.split('\n'):
        if line.strip():
            print(f"  {line}")
    print("-" * 60)


def get_uuid(user: str = None) -> str:
    """Get and print endpoint UUID."""
    # First check local cache
    uuid_file = Path(__file__).parent / ".endpoint_uuid"
    if uuid_file.exists():
        uuid = uuid_file.read_text().strip()
        print(f"Cached UUID: {uuid}")
        print(f"\nexport GLOBUS_COMPUTE_ENDPOINT={uuid}")
        return uuid

    # Otherwise query Polaris
    status_cmd = f"""
    module load conda 2>/dev/null
    for proj in $(ls /lus/eagle/projects/); do
        if [ -d "/lus/eagle/projects/$proj/envs/splash" ]; then
            conda activate /lus/eagle/projects/$proj/envs/splash
            break
        fi
    done
    globus-compute-endpoint list 2>&1 | grep {ENDPOINT_NAME}
    """
    code, out, err = run_ssh(status_cmd, user=user)

    for line in out.split('\n'):
        if ENDPOINT_NAME in line:
            parts = line.split()
            for part in parts:
                if len(part) == 36 and '-' in part:
                    print(f"UUID: {part}")
                    print(f"\nexport GLOBUS_COMPUTE_ENDPOINT={part}")
                    return part

    print("Endpoint not found. Run 'python remote_setup.py setup --project <PROJECT>' first.")
    return None


def main():
    parser = argparse.ArgumentParser(
        description="Remote Polaris endpoint management",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    subparsers = parser.add_subparsers(dest="command", help="Command")

    # Setup command
    setup_parser = subparsers.add_parser("setup", help="Set up endpoint on Polaris")
    setup_parser.add_argument("--project", "-p", required=True, help="ALCF project name")
    setup_parser.add_argument("--user", "-u", help="Polaris username (if different from local)")

    # Start command
    start_parser = subparsers.add_parser("start", help="Start endpoint")
    start_parser.add_argument("--user", "-u", help="Polaris username")

    # Stop command
    stop_parser = subparsers.add_parser("stop", help="Stop endpoint")
    stop_parser.add_argument("--user", "-u", help="Polaris username")

    # Status command
    status_parser = subparsers.add_parser("status", help="Check endpoint status")
    status_parser.add_argument("--user", "-u", help="Polaris username")

    # UUID command
    uuid_parser = subparsers.add_parser("uuid", help="Get endpoint UUID")
    uuid_parser.add_argument("--user", "-u", help="Polaris username")

    # Test command
    test_parser = subparsers.add_parser("test", help="Test endpoint connectivity")
    test_parser.add_argument("--user", "-u", help="Polaris username")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    user = getattr(args, 'user', None)

    if args.command == "setup":
        uuid = setup_endpoint(args.project, user=user)
        if uuid:
            os.environ["GLOBUS_COMPUTE_ENDPOINT"] = uuid

    elif args.command == "start":
        start_endpoint(user=user)

    elif args.command == "stop":
        stop_endpoint(user=user)

    elif args.command == "status":
        get_status(user=user)

    elif args.command == "uuid":
        get_uuid(user=user)

    elif args.command == "test":
        uuid = get_uuid(user=user)
        if uuid:
            print("\nTesting endpoint connectivity...")
            os.environ["GLOBUS_COMPUTE_ENDPOINT"] = uuid
            try:
                from globus_compute_sdk import Executor
                with Executor(endpoint_id=uuid) as ex:
                    future = ex.submit(lambda: "pong")
                    result = future.result(timeout=60)
                    if result == "pong":
                        print("Endpoint test PASSED!")
                    else:
                        print(f"Unexpected result: {result}")
            except Exception as e:
                print(f"Endpoint test FAILED: {e}")


if __name__ == "__main__":
    main()
