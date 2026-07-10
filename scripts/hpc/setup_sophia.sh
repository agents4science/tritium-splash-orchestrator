#!/bin/bash
# Setup script for running SPLASH on Sophia @ ALCF
#
# Usage:
#   ./scripts/hpc/setup_sophia.sh          # Full setup
#   ./scripts/hpc/setup_sophia.sh install  # Install dependencies only
#   ./scripts/hpc/setup_sophia.sh start    # Start Redis + workers
#   ./scripts/hpc/setup_sophia.sh stop     # Stop everything
#   ./scripts/hpc/setup_sophia.sh status   # Check status
#   ./scripts/hpc/setup_sophia.sh clean    # Clear stale Redis keys
#   ./scripts/hpc/setup_sophia.sh preflight # Validate environment before running
#   ./scripts/hpc/setup_sophia.sh run      # Run workflow (runs preflight first)
#   ./scripts/hpc/setup_sophia.sh build-notes        # MACE-LAMMPS/CP2K recipe POINTERS
#   ./scripts/hpc/setup_sophia.sh stage-checkpoints  # login-node MACE checkpoint staging
#   ./scripts/hpc/setup_sophia.sh endpoint           # write + start the GC endpoint
#
# IMPORTANT: When running everything on the same login node, use localhost
# for Redis. The full hostname can cause Academy+Redis to hang.

set -e

# Configuration
SPLASH_ROOT="/eagle/projects/AuroraGPT/foster/Splash"
REPO_DIR="$SPLASH_ROOT/tritium-splash-orchestrator"
STATE_DIR="$SPLASH_ROOT/agent_state"
REDIS_DIR="$SPLASH_ROOT/redis"
LOG_DIR="$SPLASH_ROOT/logs"
CONDA_ENV="/eagle/AuroraGPT/foster/conda/envs/gc_test"
CHECKPOINT_DIR="$SPLASH_ROOT/checkpoints"
# MIT-licensed MACE foundation checkpoint (MPA-0). LICENSING: MPA-0 and MP-0b
# are MIT; NEVER stage the ASL-licensed OMAT/MATPES checkpoints without review.
MACE_MPA0_URL="https://github.com/ACEsuit/mace-foundations/releases/download/mace_mpa_0/mace-mpa-0-medium.model"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log_info() { echo -e "${GREEN}[INFO]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# Get actual hostname for Redis
get_hostname() {
    hostname -f 2>/dev/null || hostname
}

# Activate conda environment
activate_env() {
    if [ -d "$CONDA_ENV" ]; then
        export PATH="$CONDA_ENV/bin:$PATH"
        export CONDA_PREFIX="$CONDA_ENV"
        log_info "Activated: $CONDA_ENV"
    else
        log_error "Conda environment not found: $CONDA_ENV"
        exit 1
    fi
}

# Create directory structure
setup_directories() {
    log_info "Creating directories..."
    mkdir -p "$SPLASH_ROOT"
    mkdir -p "$STATE_DIR"
    mkdir -p "$REDIS_DIR"
    mkdir -p "$LOG_DIR"
    log_info "Directories ready at $SPLASH_ROOT"
}

# Clone or update repository
setup_repo() {
    if [ -d "$REPO_DIR/.git" ]; then
        log_info "Updating repository..."
        cd "$REPO_DIR"
        git pull
    else
        log_info "Cloning repository..."
        cd "$SPLASH_ROOT"
        git clone git@github.com:agents4science/tritium-splash-orchestrator.git
    fi
    cd "$REPO_DIR"
    log_info "Repository ready at $REPO_DIR"
}

# Install Python dependencies
install_deps() {
    log_info "Installing Python dependencies..."
    activate_env

    # Install from requirements file if available
    if [ -f "$REPO_DIR/requirements-hpc.txt" ]; then
        pip install --quiet -r "$REPO_DIR/requirements-hpc.txt"
    else
        pip install --quiet academy-py redis globus-compute-sdk mp-api
    fi

    # Verify key installations
    log_info "Verifying installations..."
    python -c "import academy; print(f'  academy: {academy.__version__}')" 2>/dev/null || log_warn "academy not installed"
    python -c "import redis; print(f'  redis: {redis.__version__}')" 2>/dev/null || log_warn "redis not installed"
    python -c "import globus_compute_sdk; print('  globus-compute-sdk: OK')" 2>/dev/null || log_warn "globus-compute-sdk not installed"
    python -c "import mp_api; print('  mp-api: OK')" 2>/dev/null || log_warn "mp-api not installed"

    log_info "Dependencies installed"
}

# Update config with current hostname
update_config() {
    log_info "Updating configuration..."
    local full_hostname=$(get_hostname)

    # IMPORTANT: Use localhost when running on same node (avoids Academy+Redis hang)
    # Set SPLASH_USE_HOSTNAME=1 to use full hostname for cross-node setups
    local redis_host="localhost"
    if [ "${SPLASH_USE_HOSTNAME:-0}" = "1" ]; then
        redis_host="$full_hostname"
        log_warn "Using full hostname for Redis (cross-node mode)"
    fi

    # Create a sophia-specific config
    cat > "$REPO_DIR/configs/sophia_live.yaml" << EOF
# Auto-generated config for Sophia
# Generated: $(date)
# Node: $full_hostname
# Redis: $redis_host (use SPLASH_USE_HOSTNAME=1 for cross-node)
#
# KNOWN ISSUES:
# - Using full hostname instead of localhost can cause Academy+Redis to hang
# - Always clear stale keys before starting: ./setup_sophia.sh clean
# - Ensure OPENAI_API_KEY is set for evaluator/parameter-generation LLM calls

workflow:
  always_run_quantum: true
  dft_accuracy_threshold: 0.95

backends:
  neutronics:
    type: real
    site: sophia
  chemistry:
    type: real
    site: sophia
  quantum:
    type: real
    site: sophia
  data:
    type: real
    site: local

agents:
  director: local
  orchestrator: local
  data: local
  neutronics: sophia
  chemistry: sophia
  quantum: sophia

exchange:
  type: redis
  host: $redis_host
  port: 6379

sites:
  sophia:
    endpoint: "fad4d968-8c9a-45ce-9fb4-60a9ab90be60"
    account: "APSDataAnalysis"
    queue: "by-gpu"
    config_key: "module use /soft/modulefiles; module load conda; conda activate gc_test"
EOF

    log_info "Config written to configs/sophia_live.yaml"
    log_info "Redis host: $redis_host:6379"
}

# Start exchange server (Redis by default, or HTTP)
start_exchange() {
    local exchange_type="${SPLASH_EXCHANGE_TYPE:-redis}"

    if [ "$exchange_type" = "http" ]; then
        start_http_exchange
    else
        start_redis
    fi
}

# Start Redis server
start_redis() {
    log_info "Starting Redis..."

    # Check if already running
    if redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        log_info "Redis already running"
        return 0
    fi

    activate_env

    redis-server \
        --port 6379 \
        --bind 0.0.0.0 \
        --dir "$REDIS_DIR" \
        --daemonize yes \
        --logfile "$LOG_DIR/redis.log" \
        --pidfile "$REDIS_DIR/redis.pid" \
        --appendonly yes \
        --appendfilename "splash.aof"

    sleep 1

    if redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        log_info "Redis started (PID: $(cat $REDIS_DIR/redis.pid))"
    else
        log_error "Redis failed to start. Check $LOG_DIR/redis.log"
        exit 1
    fi
}

# Start HTTP exchange server
start_http_exchange() {
    log_info "Starting HTTP exchange..."

    # Check if already running
    if curl -s "http://localhost:6379/health" 2>/dev/null | grep -q "ok"; then
        log_info "HTTP exchange already running"
        return 0
    fi

    activate_env
    cd "$REPO_DIR"

    # Start HTTP exchange server in background
    # spawn_http_exchange is a regular (sync) context manager
    nohup python -c "
import signal
import sys
from academy.exchange.cloud import spawn_http_exchange

def handle_signal(sig, frame):
    sys.exit(0)

signal.signal(signal.SIGTERM, handle_signal)
signal.signal(signal.SIGINT, handle_signal)

with spawn_http_exchange(host='0.0.0.0', port=6379):
    print('[Exchange] HTTP exchange running on port 6379', flush=True)
    # Block forever
    signal.pause()
" > "$LOG_DIR/exchange.log" 2>&1 &

    local pid=$!
    echo $pid > "$LOG_DIR/exchange.pid"

    sleep 2

    if kill -0 $pid 2>/dev/null; then
        log_info "HTTP exchange started (PID: $pid)"
    else
        log_error "HTTP exchange failed to start. Check $LOG_DIR/exchange.log"
        cat "$LOG_DIR/exchange.log"
        exit 1
    fi
}

# Start agent workers
start_workers() {
    log_info "Starting agent workers..."

    activate_env
    cd "$REPO_DIR"

    export SPLASH_CONFIG="$REPO_DIR/configs/sophia_live.yaml"
    export SPLASH_AGENT_STATE_DIR="$STATE_DIR"

    # Start workers in background
    nohup python -m src.distributed_main \
        --worker \
        --agents neutronics,chemistry,quantum \
        > "$LOG_DIR/workers.log" 2>&1 &

    local pid=$!
    echo $pid > "$LOG_DIR/workers.pid"

    sleep 2

    if kill -0 $pid 2>/dev/null; then
        log_info "Workers started (PID: $pid)"
        log_info "Logs: $LOG_DIR/workers.log"
    else
        log_error "Workers failed to start. Check $LOG_DIR/workers.log"
        cat "$LOG_DIR/workers.log"
        exit 1
    fi
}

# Stop all services
stop_all() {
    log_info "Stopping services..."

    # Stop workers
    if [ -f "$LOG_DIR/workers.pid" ]; then
        local pid=$(cat "$LOG_DIR/workers.pid")
        if kill -0 $pid 2>/dev/null; then
            kill $pid
            log_info "Stopped workers (PID: $pid)"
        fi
        rm -f "$LOG_DIR/workers.pid"
    fi

    # Stop HTTP exchange
    if [ -f "$LOG_DIR/exchange.pid" ]; then
        local pid=$(cat "$LOG_DIR/exchange.pid")
        if kill -0 $pid 2>/dev/null; then
            kill $pid
            log_info "Stopped HTTP exchange (PID: $pid)"
        fi
        rm -f "$LOG_DIR/exchange.pid"
    fi

    # Stop Redis
    if [ -f "$REDIS_DIR/redis.pid" ]; then
        local pid=$(cat "$REDIS_DIR/redis.pid")
        if kill -0 $pid 2>/dev/null; then
            redis-cli -p 6379 shutdown 2>/dev/null || kill $pid
            log_info "Stopped Redis (PID: $pid)"
        fi
    fi

    log_info "All services stopped"
}

# Check status
check_status() {
    echo "=== SPLASH Status on Sophia ==="
    echo ""

    # HTTP Exchange
    echo -n "HTTP Exchange: "
    if [ -f "$LOG_DIR/exchange.pid" ]; then
        local pid=$(cat "$LOG_DIR/exchange.pid")
        if kill -0 $pid 2>/dev/null; then
            echo -e "${GREEN}RUNNING${NC} (PID: $pid)"
        else
            echo -e "${RED}STOPPED${NC} (stale PID file)"
        fi
    else
        echo -e "${YELLOW}NOT STARTED${NC}"
    fi

    # Redis (fallback)
    echo -n "Redis: "
    if redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        echo -e "${GREEN}RUNNING${NC} ($(cat $REDIS_DIR/redis.pid 2>/dev/null || echo 'PID unknown'))"
    else
        echo -e "${YELLOW}NOT RUNNING${NC}"
    fi

    # Workers
    echo -n "Workers: "
    if [ -f "$LOG_DIR/workers.pid" ]; then
        local pid=$(cat "$LOG_DIR/workers.pid")
        if kill -0 $pid 2>/dev/null; then
            echo -e "${GREEN}RUNNING${NC} (PID: $pid)"
        else
            echo -e "${RED}STOPPED${NC} (stale PID file)"
        fi
    else
        echo -e "${RED}STOPPED${NC}"
    fi

    # Agent state
    echo ""
    echo "Agent State ($STATE_DIR):"
    if [ -d "$STATE_DIR" ]; then
        ls -la "$STATE_DIR"/*.json 2>/dev/null || echo "  (no state files yet)"
    else
        echo "  (directory not created)"
    fi

    # Config
    echo ""
    echo "Config: $REPO_DIR/configs/sophia_live.yaml"
    if [ -f "$REPO_DIR/configs/sophia_live.yaml" ]; then
        echo "  Exchange host: $(grep 'host:' $REPO_DIR/configs/sophia_live.yaml | tail -1)"
        echo "  Exchange type: $(grep 'type:' $REPO_DIR/configs/sophia_live.yaml | head -1)"
    fi
}

# Clean stale Redis keys
clean_redis() {
    log_info "Cleaning stale Redis keys..."

    if ! redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        log_warn "Redis not running, nothing to clean"
        return 0
    fi

    # Delete ALL splash.* keys
    local keys=$(redis-cli -p 6379 KEYS "splash.*" 2>/dev/null)
    if [ -n "$keys" ]; then
        local count=$(echo "$keys" | wc -l)
        echo "$keys" | xargs -r redis-cli -p 6379 DEL 2>/dev/null || true
        log_info "Deleted $count splash.* keys"
    else
        log_info "No splash.* keys found"
    fi

    log_info "Redis keys cleaned"
}

# Run the distributed workflow (convenience command)
run_workflow() {
    log_info "Running distributed Beck workflow..."

    # Check Redis is running
    if ! redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        log_error "Redis not running. Start with: $0 start"
        exit 1
    fi

    # Clean stale keys first
    clean_redis

    activate_env
    cd "$REPO_DIR"

    # Determine LLM provider
    local llm_provider="${SPLASH_LLM_PROVIDER:-}"
    local provider_args=""

    if [ -n "$llm_provider" ]; then
        provider_args="--provider $llm_provider"
        log_info "Using LLM provider: $llm_provider"
    elif [ -n "$OPENAI_API_KEY" ]; then
        log_info "Using OpenAI (OPENAI_API_KEY set)"
    elif [ -n "$ANTHROPIC_API_KEY" ]; then
        log_info "Using Anthropic (ANTHROPIC_API_KEY set)"
    elif [ -f ~/.globus/app/58fdd3bc-e1c3-4ce5-80ea-8d6b87cfb944/inference_app/tokens.json ]; then
        log_info "Using Argonne ALCF (Globus tokens found)"
    else
        log_warn "No LLM credentials found. Will use mock LLM."
        log_warn "Set OPENAI_API_KEY, ANTHROPIC_API_KEY, or use Argonne tokens"
    fi

    export SPLASH_CONFIG="$REPO_DIR/configs/sophia_live.yaml"

    echo ""
    echo "=== Starting Distributed Workflow ==="
    echo ""
    echo "This will run:"
    echo "  1. Runner (Coordinator + ExpGeneration + Evaluator + Orchestrator + Data agents)"
    echo "  2. Worker (Neutronics + Chemistry + Quantum agents)"
    echo ""
    echo "Config: $SPLASH_CONFIG"
    if [ -n "$llm_provider" ]; then
        echo "LLM Provider: $llm_provider"
    fi
    echo ""

    # IMPORTANT: Start runner FIRST - it registers the orchestrator in Redis
    # Then worker finds the orchestrator and registers physics agents

    log_info "Starting runner in background..."
    python -m src.distributed_main \
        --config "$SPLASH_CONFIG" \
        --beck \
        $provider_args \
        > "$LOG_DIR/runner.log" 2>&1 &
    local runner_pid=$!
    echo $runner_pid > "$LOG_DIR/runner.pid"

    # Wait for orchestrator to be registered in Redis
    log_info "Waiting for orchestrator to register..."
    local max_wait=30
    local waited=0
    while [ $waited -lt $max_wait ]; do
        if redis-cli -p 6379 GET splash.orchestrator 2>/dev/null | grep -q "uid"; then
            log_info "Orchestrator registered in Redis"
            break
        fi

        # Check if runner died
        if ! kill -0 $runner_pid 2>/dev/null; then
            log_error "Runner died before registering orchestrator"
            cat "$LOG_DIR/runner.log"
            exit 1
        fi

        sleep 1
        waited=$((waited + 1))
    done

    if [ $waited -ge $max_wait ]; then
        log_error "Timeout waiting for orchestrator. Check $LOG_DIR/runner.log"
        cat "$LOG_DIR/runner.log"
        kill $runner_pid 2>/dev/null || true
        exit 1
    fi

    # Now start the worker - it will find the orchestrator
    log_info "Starting worker in background..."
    python -m src.distributed.worker \
        --config "$SPLASH_CONFIG" \
        --agents neutronics,chemistry,quantum \
        > "$LOG_DIR/worker_run.log" 2>&1 &
    local worker_pid=$!
    echo $worker_pid > "$LOG_DIR/worker_run.pid"

    sleep 2

    if ! kill -0 $worker_pid 2>/dev/null; then
        log_error "Worker failed to start. Check $LOG_DIR/worker_run.log"
        cat "$LOG_DIR/worker_run.log"
        kill $runner_pid 2>/dev/null || true
        exit 1
    fi

    log_info "Worker started (PID: $worker_pid)"
    log_info "Runner PID: $runner_pid"
    echo ""
    log_info "Tailing runner output (Ctrl+C to stop)..."
    echo ""

    # Tail the runner log until runner exits
    tail -f "$LOG_DIR/runner.log" &
    local tail_pid=$!

    # Wait for runner to complete
    wait $runner_pid
    local exit_code=$?

    # Stop tailing
    kill $tail_pid 2>/dev/null || true

    # Clean up worker
    if kill -0 $worker_pid 2>/dev/null; then
        log_info "Stopping worker..."
        kill $worker_pid 2>/dev/null || true
    fi
    rm -f "$LOG_DIR/worker_run.pid"
    rm -f "$LOG_DIR/runner.pid"

    if [ $exit_code -eq 0 ]; then
        log_info "Workflow completed successfully"
    else
        log_error "Workflow failed with exit code $exit_code"
    fi

    return $exit_code
}

# Show connection info for local client
show_connection_info() {
    local hostname=$(get_hostname)
    echo ""
    echo "=== Running on Same Node ==="
    echo ""
    echo "If running everything on this login node:"
    echo ""
    echo "  Terminal 1 (Runner):"
    echo "    export SPLASH_CONFIG=$REPO_DIR/configs/sophia_live.yaml"
    echo "    python -m src.distributed_main --beck"
    echo ""
    echo "  Terminal 2 (Worker):"
    echo "    export SPLASH_CONFIG=$REPO_DIR/configs/sophia_live.yaml"
    echo "    python -m src.distributed.worker --agents neutronics,chemistry,quantum"
    echo ""
    echo "  Or use the convenience command:"
    echo "    $0 run"
    echo ""
    echo "=== Cross-Node Setup ==="
    echo ""
    echo "For running worker on different node, regenerate config with:"
    echo "  SPLASH_USE_HOSTNAME=1 $0 config"
    echo ""
}

# Preflight checks - validate environment before running
preflight_check() {
    echo "=== SPLASH Preflight Check ==="
    echo ""
    local errors=0
    local warnings=0

    # 1. Check conda environment
    echo -n "1. Conda environment: "
    if [ -d "$CONDA_ENV" ]; then
        echo -e "${GREEN}OK${NC} ($CONDA_ENV)"
        activate_env
    else
        echo -e "${RED}FAIL${NC} - Environment not found: $CONDA_ENV"
        ((errors++))
    fi

    # 2. Check Python
    echo -n "2. Python: "
    if command -v python &>/dev/null; then
        local pyver=$(python --version 2>&1)
        echo -e "${GREEN}OK${NC} ($pyver)"
    else
        echo -e "${RED}FAIL${NC} - Python not found"
        ((errors++))
    fi

    # 3. Check required Python packages
    echo "3. Python packages:"
    for pkg in academy redis globus_compute_sdk; do
        echo -n "   - $pkg: "
        if python -c "import $pkg" 2>/dev/null; then
            echo -e "${GREEN}OK${NC}"
        else
            echo -e "${RED}FAIL${NC} - Not installed"
            ((errors++))
        fi
    done

    # 4. Check Redis connection
    echo -n "4. Redis connection: "
    if redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        echo -e "${GREEN}OK${NC} (localhost:6379)"

        # Check for stale keys
        local stale_keys=$(redis-cli -p 6379 KEYS "splash.*" 2>/dev/null | wc -l | tr -d ' ')
        if [ "$stale_keys" -gt 0 ] 2>/dev/null; then
            echo -e "   ${YELLOW}WARNING${NC}: $stale_keys stale splash.* keys found. Run '$0 clean' first."
            ((warnings++))
        fi
    else
        echo -e "${RED}FAIL${NC} - Redis not running. Run '$0 start' first."
        ((errors++))
    fi

    # 5. Check config file
    echo -n "5. Config file: "
    local config_file="$REPO_DIR/configs/sophia_live.yaml"
    if [ -f "$config_file" ]; then
        echo -e "${GREEN}OK${NC} ($config_file)"

        # Check exchange host
        local exchange_host=$(grep -A2 "^exchange:" "$config_file" | grep "host:" | awk '{print $2}')
        echo -n "   - Exchange host: "
        if [ "$exchange_host" = "localhost" ]; then
            echo -e "${GREEN}OK${NC} (localhost)"
        else
            echo -e "${YELLOW}WARNING${NC} - Using '$exchange_host' instead of 'localhost'"
            echo "     Academy+Redis can hang with full hostnames. Run '$0 config' to fix."
            ((warnings++))
        fi
    else
        echo -e "${RED}FAIL${NC} - Config not found. Run '$0 config' first."
        ((errors++))
    fi

    # 6. Check LLM API key (OpenAI, Anthropic, or Argonne Globus tokens)
    echo -n "6. LLM API key: "
    local globus_tokens="$HOME/.globus/app/58fdd3bc-e1c3-4ce5-80ea-8d6b87cfb944/inference_app/tokens.json"
    if [ -n "$OPENAI_API_KEY" ]; then
        echo -e "${GREEN}OK${NC} (OPENAI_API_KEY set)"

        # Validate key format
        if [[ ! "$OPENAI_API_KEY" =~ ^sk- ]]; then
            echo -e "   ${YELLOW}WARNING${NC}: Key doesn't start with 'sk-', may be invalid"
            ((warnings++))
        fi
    elif [ -n "$ANTHROPIC_API_KEY" ]; then
        echo -e "${GREEN}OK${NC} (ANTHROPIC_API_KEY set)"
    elif [ -f "$globus_tokens" ]; then
        echo -e "${GREEN}OK${NC} (Argonne Globus tokens found)"
    elif [ -n "$SPLASH_LLM_PROVIDER" ] && [ "$SPLASH_LLM_PROVIDER" = "mock" ]; then
        echo -e "${GREEN}OK${NC} (using mock provider)"
    else
        echo -e "${RED}FAIL${NC} - No LLM credentials found"
        echo "     Options:"
        echo "       - Argonne: python inference_auth_token.py authenticate"
        echo "       - OpenAI: export OPENAI_API_KEY='sk-...'"
        echo "       - Mock: export SPLASH_LLM_PROVIDER=mock"
        ((errors++))
    fi

    # 7. Test LLM connectivity (quick check)
    echo -n "7. LLM connectivity: "
    if [ -n "$OPENAI_API_KEY" ]; then
        local llm_test=$(python -c "
try:
    from openai import OpenAI
    client = OpenAI(timeout=5.0)
    client.models.list()
    print('OK')
except Exception as e:
    print(f'FAIL: {e}')
" 2>&1)
        if [[ "$llm_test" == "OK" ]]; then
            echo -e "${GREEN}OK${NC}"
        else
            echo -e "${RED}FAIL${NC} - $llm_test"
            ((errors++))
        fi
    elif [ -f "$globus_tokens" ]; then
        # Test Argonne LLM via llm_fallback status
        local llm_test=$(python -c "
from src.llm_fallback import check_llm_status
status = check_llm_status(test_connection=True)
if status.get('argonne', {}).get('working'):
    print('OK')
else:
    err = status.get('argonne', {}).get('error', 'unknown error')
    print(f'FAIL: {err}')
" 2>&1)
        if [[ "$llm_test" == "OK" ]]; then
            echo -e "${GREEN}OK${NC} (Argonne)"
        else
            echo -e "${RED}FAIL${NC} - $llm_test"
            ((errors++))
        fi
    elif [ -n "$SPLASH_LLM_PROVIDER" ] && [ "$SPLASH_LLM_PROVIDER" = "mock" ]; then
        echo -e "${GREEN}OK${NC} (using mock)"
    else
        echo -e "${YELLOW}SKIP${NC} (no credentials)"
    fi

    # 8. Check Globus Compute authentication
    echo -n "8. Globus Compute auth: "
    local gc_test=$(python -c "
try:
    from globus_compute_sdk import Client
    c = Client()
    print('OK')
except Exception as e:
    print(f'FAIL: {e}')
" 2>&1)
    if [[ "$gc_test" == "OK" ]]; then
        echo -e "${GREEN}OK${NC}"
    else
        echo -e "${YELLOW}WARNING${NC} - $gc_test"
        echo "     Run 'globus-compute-endpoint login' if using remote compute"
        ((warnings++))
    fi

    # 9. Check repository state
    echo -n "9. Repository: "
    if [ -d "$REPO_DIR/.git" ]; then
        cd "$REPO_DIR"
        local branch=$(git branch --show-current 2>/dev/null)
        local status=$(git status --porcelain 2>/dev/null | wc -l)
        echo -e "${GREEN}OK${NC} (branch: $branch, uncommitted: $status)"
    else
        echo -e "${YELLOW}WARNING${NC} - Not a git repository"
        ((warnings++))
    fi

    # Summary
    echo ""
    echo "=== Summary ==="
    if [ $errors -eq 0 ] && [ $warnings -eq 0 ]; then
        echo -e "${GREEN}All checks passed!${NC} Ready to run workflow."
        echo ""
        echo "Next: $0 run"
        return 0
    elif [ $errors -eq 0 ]; then
        echo -e "${YELLOW}$warnings warning(s)${NC}, but can proceed."
        echo ""
        echo "Next: $0 run"
        return 0
    else
        echo -e "${RED}$errors error(s)${NC}, $warnings warning(s). Fix errors before running."
        return 1
    fi
}

# Print MACE-LAMMPS / CP2K build recipe pointers (no builds run here)
build_notes() {
    cat <<'EOF'
[sophia] Build recipe POINTERS (multi-hour builds — NOT run by this script):

  MACE-LAMMPS (Kokkos/CUDA, DGX A100 = sm_80):
    - Recipe: https://mace-docs.readthedocs.io/en/latest/guide/lammps.html
    - Build LAMMPS with -DKokkos_ENABLE_CUDA=ON -DKokkos_ARCH_AMPERE80=ON
      and the MACE pair style (pair_style mace).
    - CONSTRAINT: single GPU per MACE-LAMMPS job — multi-rank MACE is broken
      (ACEsuit/mace#1294). SPLASH parallelises at the flow level instead
      (endpoint available_accelerators: 8, by-gpu queue).
    - Note: Sophia is primarily an LLM/inference host; the MLP pipeline
      here is optional.

  CP2K (CUDA self-build):
    - Toolchain: ./install_cp2k_toolchain.sh --enable-cuda --gpu-ver=A100
    - CP2K_COMMAND (set in endpoint worker_init):
      mpiexec -n 4 --ppn 4 $SPLASH_ROOT/cp2k/exe/local_cuda/cp2k_shell.psmp
EOF
}

# Stage MACE foundation checkpoints on the login node (compute has no internet)
stage_checkpoints() {
    mkdir -p "$CHECKPOINT_DIR"
    local dest="$CHECKPOINT_DIR/mace-mpa-0.model"
    if [ -f "$dest" ]; then
        log_info "checkpoint already staged: $dest"
    else
        log_info "downloading MACE MPA-0 (MIT license) -> $dest"
        curl -fL --retry 3 -o "$dest" "$MACE_MPA0_URL"
    fi
    log_warn "LICENSING: MPA-0/MP-0b are MIT. Never stage ASL-licensed OMAT/MATPES checkpoints without review."
}

# Write + start the Globus Compute endpoint from the shared template registry
setup_endpoint() {
    activate_env
    cd "$REPO_DIR"
    local cfg
    cfg=$(python -c "from src.compute.endpoint_config import write_endpoint_config; print(write_endpoint_config('sophia'))")
    sed -i "s|\${ALCF_PROJECT}|${ALCF_PROJECT:-APSDataAnalysis}|g" "$cfg"
    log_info "wrote $cfg"
    if command -v globus-compute-endpoint >/dev/null 2>&1; then
        globus-compute-endpoint start splash-sophia
        globus-compute-endpoint list
    else
        log_warn "globus-compute-endpoint not on PATH; pip install globus-compute-endpoint"
    fi
}

# Main
case "${1:-full}" in
    full)
        log_info "=== Full SPLASH Setup on Sophia ==="
        setup_directories
        setup_repo
        activate_env
        install_deps
        update_config
        start_exchange
        check_status
        show_connection_info
        ;;
    install)
        activate_env
        install_deps
        ;;
    start)
        setup_directories
        activate_env
        update_config
        start_exchange
        check_status
        show_connection_info
        ;;
    stop)
        stop_all
        clean_redis
        ;;
    status)
        activate_env
        check_status
        ;;
    config)
        activate_env
        update_config
        show_connection_info
        ;;
    clean)
        clean_redis
        ;;
    build-notes)
        build_notes
        ;;
    stage-checkpoints)
        stage_checkpoints
        ;;
    endpoint)
        setup_endpoint
        ;;
    preflight)
        preflight_check
        ;;
    run)
        # Run preflight checks first
        if ! preflight_check; then
            log_error "Preflight checks failed. Fix errors above before running."
            exit 1
        fi
        echo ""
        run_workflow
        ;;
    *)
        echo "Usage: $0 {full|install|start|stop|status|config|clean|preflight|run|build-notes|stage-checkpoints|endpoint}"
        echo ""
        echo "Commands:"
        echo "  full      - Complete setup (clone, install, start Redis)"
        echo "  install   - Install Python dependencies only"
        echo "  start     - Start Redis and generate config"
        echo "  stop      - Stop all services and clean Redis"
        echo "  status    - Check service status"
        echo "  config    - Regenerate config (use SPLASH_USE_HOSTNAME=1 for cross-node)"
        echo "  clean     - Clear stale Redis keys (run before each workflow)"
        echo "  preflight - Validate environment before running (API keys, Redis, etc.)"
        echo "  run       - Run the distributed Beck workflow (runs preflight first)"
        echo ""
        echo "Environment variables:"
        echo "  SPLASH_LLM_PROVIDER  - Force LLM provider (openai, anthropic, argonne, mock)"
        echo "  SPLASH_LLM_MODEL     - Override LLM model name"
        echo "  OPENAI_API_KEY       - OpenAI API key"
        echo "  ANTHROPIC_API_KEY    - Anthropic API key"
        echo "  SPLASH_USE_HOSTNAME  - Set to 1 for cross-node Redis"
        echo ""
        echo "Examples:"
        echo "  SPLASH_LLM_PROVIDER=argonne $0 run   # Force Argonne LLM"
        echo "  SPLASH_LLM_PROVIDER=mock $0 run      # Use mock LLM (no API key)"
        exit 1
        ;;
esac
