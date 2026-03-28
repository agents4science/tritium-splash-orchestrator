#!/bin/bash
# Start Redis server on HPC login node for Academy agent exchange
#
# Usage:
#   ./scripts/hpc/start_redis.sh
#
# This script starts a Redis server that agents use to communicate.
# Run this on a login node before starting agent workers.
#
# Note: Redis should be available via conda or module. Adjust as needed.

set -e

# Configuration
REDIS_PORT=${REDIS_PORT:-6379}
REDIS_BIND=${REDIS_BIND:-0.0.0.0}
REDIS_DIR=${REDIS_DIR:-/tmp/splash_redis}

echo "=== SPLASH Redis Server ==="
echo "Port: $REDIS_PORT"
echo "Bind: $REDIS_BIND"
echo "Data dir: $REDIS_DIR"

# Create data directory
mkdir -p "$REDIS_DIR"

# Try to load Redis
if command -v redis-server &> /dev/null; then
    echo "Using system redis-server"
elif module avail redis 2>&1 | grep -q redis; then
    echo "Loading Redis module..."
    module load redis
elif [ -d "/eagle/AuroraGPT/foster/conda/envs/gc_test" ]; then
    echo "Adding gc_test to PATH for Redis..."
    export PATH="/eagle/AuroraGPT/foster/conda/envs/gc_test/bin:$PATH"
elif [ -f "/soft/datascience/conda/2024-04-29/etc/profile.d/conda.sh" ]; then
    echo "Initializing conda from module..."
    source /soft/datascience/conda/2024-04-29/etc/profile.d/conda.sh
    conda activate gc_test 2>/dev/null || conda activate base
fi

# Check if Redis is available
if ! command -v redis-server &> /dev/null; then
    echo "Error: redis-server not found"
    echo "Install with: conda install redis"
    exit 1
fi

# Check if Redis is already running
if redis-cli -p "$REDIS_PORT" ping 2>/dev/null | grep -q PONG; then
    echo "Redis already running on port $REDIS_PORT"
    exit 0
fi

# Start Redis
echo "Starting Redis server..."
redis-server \
    --port "$REDIS_PORT" \
    --bind "$REDIS_BIND" \
    --dir "$REDIS_DIR" \
    --daemonize yes \
    --logfile "$REDIS_DIR/redis.log" \
    --pidfile "$REDIS_DIR/redis.pid"

# Wait for startup
sleep 1

# Verify
if redis-cli -p "$REDIS_PORT" ping 2>/dev/null | grep -q PONG; then
    echo "Redis started successfully"
    echo "Log: $REDIS_DIR/redis.log"
    echo "PID: $(cat $REDIS_DIR/redis.pid)"
else
    echo "Error: Redis failed to start"
    cat "$REDIS_DIR/redis.log"
    exit 1
fi
