#!/bin/bash
# Setup script for running SPLASH on Perlmutter @ NERSC
#
# Usage:
#   ./scripts/hpc/setup_perlmutter.sh          # Full setup
#   ./scripts/hpc/setup_perlmutter.sh install  # Install dependencies only
#   ./scripts/hpc/setup_perlmutter.sh start    # Start Redis + generate config
#   ./scripts/hpc/setup_perlmutter.sh stop     # Stop everything
#   ./scripts/hpc/setup_perlmutter.sh status   # Check status
#   ./scripts/hpc/setup_perlmutter.sh clean    # Clear stale Redis keys
#   ./scripts/hpc/setup_perlmutter.sh preflight # Validate environment before running
#   ./scripts/hpc/setup_perlmutter.sh run      # Run workflow (runs preflight first)
#
# IMPORTANT: When running everything on the same login node, use localhost
# for Redis. The full hostname can cause Academy+Redis to hang.
#
# Differences from Sophia setup:
#   - SLURM scheduler (not PBS)
#   - /pscratch or /global/cfs filesystem (not /eagle)
#   - module load conda (no "module use /soft/modulefiles" needed)
#   - No Argonne LLM: use OPENAI_API_KEY or ANTHROPIC_API_KEY

set -e

# Configuration
NERSC_USER="${USER}"
SPLASH_ROOT="${PSCRATCH}/splash"
REPO_DIR="$SPLASH_ROOT/tritium-splash-orchestrator"
STATE_DIR="$SPLASH_ROOT/agent_state"
REDIS_DIR="$SPLASH_ROOT/redis"
LOG_DIR="$SPLASH_ROOT/logs"
CONDA_ENV="$SPLASH_ROOT/envs/splash"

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
        log_error "Run '$0 install' first"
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
    mkdir -p "$SPLASH_ROOT/envs"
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

    # Create conda environment if it doesn't exist
    if [ ! -d "$CONDA_ENV" ]; then
        log_info "Creating conda environment at $CONDA_ENV..."
        module load conda
        conda create -p "$CONDA_ENV" python=3.11 -y
    fi

    activate_env

    # Install from requirements file if available
    if [ -f "$REPO_DIR/requirements-hpc.txt" ]; then
        pip install --quiet -r "$REPO_DIR/requirements-hpc.txt"
    else
        pip install --quiet academy-py redis globus-compute-sdk mp-api
    fi

    # Also install globus-compute-endpoint for running the endpoint on Perlmutter
    pip install --quiet globus-compute-endpoint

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

    # Create a perlmutter-specific live config
    cat > "$REPO_DIR/configs/perlmutter_live.yaml" << EOF
# Auto-generated config for Perlmutter @ NERSC
# Generated: $(date)
# Node: $full_hostname
# Redis: $redis_host (use SPLASH_USE_HOSTNAME=1 for cross-node)
#
# KNOWN ISSUES:
# - Using full hostname instead of localhost can cause Academy+Redis to hang
# - Always clear stale keys before starting: ./setup_perlmutter.sh clean
# - Ensure OPENAI_API_KEY or ANTHROPIC_API_KEY is set for Director LLM calls
# - No Argonne LLM service at NERSC

workflow:
  always_run_quantum: true
  dft_accuracy_threshold: 0.95

backends:
  neutronics:
    type: real
    site: perlmutter
  chemistry:
    type: real
    site: perlmutter
  quantum:
    type: real
    site: perlmutter
  data:
    type: real
    site: local

agents:
  director: local
  orchestrator: local
  data: local
  neutronics: perlmutter
  chemistry: perlmutter
  quantum: perlmutter

exchange:
  type: redis
  host: $redis_host
  port: 6379

sites:
  perlmutter:
    endpoint: "9cd5e058-4ded-4f68-bb34-7e9df7efccee"
    account: "${NERSC_ACCOUNT:-m2845}"
    queue: "gpu"
    config_key: "module load conda; conda activate $CONDA_ENV"
EOF

    log_info "Config written to configs/perlmutter_live.yaml"
    log_info "Redis host: $redis_host:6379"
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

    # Stop runner
    if [ -f "$LOG_DIR/runner.pid" ]; then
        local pid=$(cat "$LOG_DIR/runner.pid")
        if kill -0 $pid 2>/dev/null; then
            kill $pid
            log_info "Stopped runner (PID: $pid)"
        fi
        rm -f "$LOG_DIR/runner.pid"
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
    echo "=== SPLASH Status on Perlmutter ==="
    echo ""

    # Redis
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

    # Config
    echo ""
    echo "Config: $REPO_DIR/configs/perlmutter_live.yaml"
    if [ -f "$REPO_DIR/configs/perlmutter_live.yaml" ]; then
        echo "  Exchange host: $(grep 'host:' $REPO_DIR/configs/perlmutter_live.yaml | tail -1)"
    fi
}

# Clean stale Redis keys
clean_redis() {
    log_info "Cleaning stale Redis keys..."

    if ! redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        log_warn "Redis not running, nothing to clean"
        return 0
    fi

    local keys=$(redis-cli -p 6379 KEYS "splash.*" 2>/dev/null)
    if [ -n "$keys" ]; then
        local count=$(echo "$keys" | wc -l)
        echo "$keys" | xargs -r redis-cli -p 6379 DEL 2>/dev/null || true
        log_info "Deleted $count splash.* keys"
    else
        log_info "No splash.* keys found"
    fi
}

# Preflight checks
preflight_check() {
    echo "=== SPLASH Preflight Check (Perlmutter) ==="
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
        echo "     Run '$0 install' first"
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
        local stale_keys=$(redis-cli -p 6379 KEYS "splash.*" 2>/dev/null | wc -l | tr -d ' ')
        if [ "$stale_keys" -gt 0 ] 2>/dev/null; then
            echo -e "   ${YELLOW}WARNING${NC}: $stale_keys stale splash.* keys. Run '$0 clean' first."
            ((warnings++))
        fi
    else
        echo -e "${RED}FAIL${NC} - Redis not running. Run '$0 start' first."
        ((errors++))
    fi

    # 5. Check config file
    echo -n "5. Config file: "
    local config_file="$REPO_DIR/configs/perlmutter_live.yaml"
    if [ -f "$config_file" ]; then
        echo -e "${GREEN}OK${NC} ($config_file)"
        local exchange_host=$(grep -A2 "^exchange:" "$config_file" | grep "host:" | awk '{print $2}')
        echo -n "   - Exchange host: "
        if [ "$exchange_host" = "localhost" ]; then
            echo -e "${GREEN}OK${NC} (localhost)"
        else
            echo -e "${YELLOW}WARNING${NC} - Using '$exchange_host' (full hostname can hang)"
            ((warnings++))
        fi
    else
        echo -e "${RED}FAIL${NC} - Config not found. Run '$0 start' first."
        ((errors++))
    fi

    # 6. Check LLM API key (OpenAI or Anthropic; no Argonne at NERSC)
    echo -n "6. LLM API key: "
    if [ -n "$OPENAI_API_KEY" ]; then
        echo -e "${GREEN}OK${NC} (OPENAI_API_KEY set)"
        if [[ ! "$OPENAI_API_KEY" =~ ^sk- ]]; then
            echo -e "   ${YELLOW}WARNING${NC}: Key doesn't start with 'sk-', may be invalid"
            ((warnings++))
        fi
    elif [ -n "$ANTHROPIC_API_KEY" ]; then
        echo -e "${GREEN}OK${NC} (ANTHROPIC_API_KEY set)"
    elif [ -n "$SPLASH_LLM_PROVIDER" ] && [ "$SPLASH_LLM_PROVIDER" = "mock" ]; then
        echo -e "${GREEN}OK${NC} (using mock provider)"
    else
        echo -e "${RED}FAIL${NC} - No LLM credentials found"
        echo "     Options:"
        echo "       - OpenAI:    export OPENAI_API_KEY='sk-...'"
        echo "       - Anthropic: export ANTHROPIC_API_KEY='sk-ant-...'"
        echo "       - Mock:      export SPLASH_LLM_PROVIDER=mock"
        ((errors++))
    fi

    # 7. Check Globus Compute authentication
    echo -n "7. Globus Compute auth: "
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

    # 8. Check NERSC account is set
    echo -n "8. NERSC account: "
    if [ -n "$NERSC_ACCOUNT" ]; then
        echo -e "${GREEN}OK${NC} ($NERSC_ACCOUNT)"
    else
        echo -e "${YELLOW}WARNING${NC} - NERSC_ACCOUNT not set (default 'm0000' in config)"
        echo "     Set with: export NERSC_ACCOUNT=<your-allocation>"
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

# Run the distributed workflow
run_workflow() {
    log_info "Running distributed Beck workflow on Perlmutter..."

    if ! redis-cli -p 6379 ping 2>/dev/null | grep -q PONG; then
        log_error "Redis not running. Start with: $0 start"
        exit 1
    fi

    clean_redis

    activate_env
    cd "$REPO_DIR"

    local llm_provider="${SPLASH_LLM_PROVIDER:-}"
    local provider_args=""

    if [ -n "$llm_provider" ]; then
        provider_args="--provider $llm_provider"
        log_info "Using LLM provider: $llm_provider"
    elif [ -n "$OPENAI_API_KEY" ]; then
        log_info "Using OpenAI (OPENAI_API_KEY set)"
    elif [ -n "$ANTHROPIC_API_KEY" ]; then
        log_info "Using Anthropic (ANTHROPIC_API_KEY set)"
    else
        log_warn "No LLM credentials found. Will use mock LLM."
        log_warn "Set OPENAI_API_KEY or ANTHROPIC_API_KEY"
    fi

    export SPLASH_CONFIG="$REPO_DIR/configs/perlmutter_live.yaml"

    echo ""
    echo "=== Starting Distributed Workflow ==="
    echo "Config: $SPLASH_CONFIG"
    echo ""

    # Start runner FIRST - registers orchestrator in Redis
    log_info "Starting runner in background..."
    python -m src.distributed_main \
        --config "$SPLASH_CONFIG" \
        --beck \
        $provider_args \
        > "$LOG_DIR/runner.log" 2>&1 &
    local runner_pid=$!
    echo $runner_pid > "$LOG_DIR/runner.pid"

    # Wait for orchestrator to register
    log_info "Waiting for orchestrator to register..."
    local max_wait=30
    local waited=0
    while [ $waited -lt $max_wait ]; do
        if redis-cli -p 6379 GET splash.orchestrator 2>/dev/null | grep -q "uid"; then
            log_info "Orchestrator registered in Redis"
            break
        fi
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

    # Start worker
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

    tail -f "$LOG_DIR/runner.log" &
    local tail_pid=$!

    wait $runner_pid
    local exit_code=$?

    kill $tail_pid 2>/dev/null || true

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

# Show connection info
show_connection_info() {
    echo ""
    echo "=== Perlmutter Connection Info ==="
    echo ""
    echo "  Terminal 1 (Runner - Director + Orchestrator):"
    echo "    export SPLASH_CONFIG=$REPO_DIR/configs/perlmutter_live.yaml"
    echo "    export OPENAI_API_KEY=sk-..."
    echo "    python -m src.distributed_main --beck"
    echo ""
    echo "  Terminal 2 (Worker - Physics agents):"
    echo "    export SPLASH_CONFIG=$REPO_DIR/configs/perlmutter_live.yaml"
    echo "    python -m src.distributed.worker --agents neutronics,chemistry,quantum"
    echo ""
    echo "  Or use the convenience command:"
    echo "    $0 run"
    echo ""
    echo "  For cross-node setup:"
    echo "    SPLASH_USE_HOSTNAME=1 $0 config"
    echo ""
}

# Main
case "${1:-full}" in
    full)
        log_info "=== Full SPLASH Setup on Perlmutter ==="
        setup_directories
        setup_repo
        install_deps
        update_config
        start_redis
        check_status
        show_connection_info
        ;;
    install)
        setup_directories
        install_deps
        ;;
    start)
        setup_directories
        activate_env
        update_config
        start_redis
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
    preflight)
        preflight_check
        ;;
    run)
        if ! preflight_check; then
            log_error "Preflight checks failed. Fix errors above before running."
            exit 1
        fi
        echo ""
        run_workflow
        ;;
    *)
        echo "Usage: $0 {full|install|start|stop|status|config|clean|preflight|run}"
        echo ""
        echo "Commands:"
        echo "  full      - Complete setup (clone, install, start Redis)"
        echo "  install   - Install Python dependencies and create conda env"
        echo "  start     - Start Redis and generate config"
        echo "  stop      - Stop all services and clean Redis"
        echo "  status    - Check service status"
        echo "  config    - Regenerate config (use SPLASH_USE_HOSTNAME=1 for cross-node)"
        echo "  clean     - Clear stale Redis keys (run before each workflow)"
        echo "  preflight - Validate environment before running"
        echo "  run       - Run the distributed Beck workflow (runs preflight first)"
        echo ""
        echo "Environment variables:"
        echo "  NERSC_ACCOUNT        - Your NERSC project allocation (e.g. m1234)"
        echo "  OPENAI_API_KEY       - OpenAI API key (recommended)"
        echo "  ANTHROPIC_API_KEY    - Anthropic API key (alternative)"
        echo "  SPLASH_LLM_PROVIDER  - Force LLM provider (openai, anthropic, mock)"
        echo "  SPLASH_USE_HOSTNAME  - Set to 1 for cross-node Redis"
        echo ""
        echo "Examples:"
        echo "  NERSC_ACCOUNT=m1234 $0 full        # Full first-time setup"
        echo "  OPENAI_API_KEY=sk-... $0 run        # Run with OpenAI"
        echo "  SPLASH_LLM_PROVIDER=mock $0 run     # Run with mock LLM"
        exit 1
        ;;
esac
