#!/bin/bash
# Start physics agent workers on HPC
#
# Usage:
#   ./scripts/hpc/start_workers.sh
#   ./scripts/hpc/start_workers.sh --agents chemistry,quantum
#
# This script starts the physics agent workers that make autonomous
# decisions about computations. Run after starting Redis.

set -e

# Default agents to launch
AGENTS=${1:-"neutronics,chemistry,quantum"}

# Parse --agents flag
while [[ $# -gt 0 ]]; do
    case $1 in
        --agents)
            AGENTS="$2"
            shift 2
            ;;
        *)
            AGENTS="$1"
            shift
            ;;
    esac
done

echo "=== SPLASH Agent Workers ==="
echo "Agents: $AGENTS"

# Find project root
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

echo "Project root: $PROJECT_ROOT"

# Activate conda environment
# Direct activation without conda command (works without conda init)
if [ -d "/eagle/AuroraGPT/foster/conda/envs/gc_test" ]; then
    echo "Activating gc_test environment directly..."
    export PATH="/eagle/AuroraGPT/foster/conda/envs/gc_test/bin:$PATH"
    export CONDA_PREFIX="/eagle/AuroraGPT/foster/conda/envs/gc_test"
elif [ -f "/soft/datascience/conda/2024-04-29/etc/profile.d/conda.sh" ]; then
    echo "Initializing conda from module..."
    source /soft/datascience/conda/2024-04-29/etc/profile.d/conda.sh
    conda activate gc_test 2>/dev/null || conda activate base
fi

# Verify Python
echo "Python: $(which python)"
echo "Version: $(python --version)"

# Check Redis connection
REDIS_HOST=${REDIS_HOST:-sophia.alcf.anl.gov}
REDIS_PORT=${REDIS_PORT:-6379}

echo "Testing Redis connection to $REDIS_HOST:$REDIS_PORT..."
if python -c "import redis; r = redis.Redis('$REDIS_HOST', $REDIS_PORT); print('Redis:', r.ping())" 2>/dev/null; then
    echo "Redis connection OK"
else
    echo "Warning: Could not connect to Redis at $REDIS_HOST:$REDIS_PORT"
    echo "Make sure Redis is running: ./scripts/hpc/start_redis.sh"
fi

# Change to project directory
cd "$PROJECT_ROOT"

# Set config - workers dispatch to compute nodes via Globus Compute MEP
export SPLASH_CONFIG="$PROJECT_ROOT/configs/distributed.yaml"

# Start workers
echo ""
echo "Starting agent workers..."
echo "Press Ctrl+C to stop"
echo ""

python -m src.distributed_main --worker --agents "$AGENTS"
