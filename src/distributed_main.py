#!/usr/bin/env python3
"""Distributed entry point for SPLASH with Academy agents on HPC.

This entry point enables running physics agents (Neutronics, Chemistry, Quantum)
on HPC systems while keeping Director and Orchestrator local. Agents communicate
via a Redis exchange running on the HPC login node.

Usage:
    # Start local orchestration (connects to HPC agents via Redis)
    python -m src.distributed_main --config configs/distributed.yaml --beck

    # Start HPC worker (run on Sophia)
    python -m src.distributed_main --worker --agents neutronics,chemistry,quantum

    # Test connection to exchange
    python -m src.distributed_main --test-connection

Examples:
    # Full distributed workflow
    # 1. On Sophia login node: start Redis
    #    ./scripts/hpc/start_redis.sh
    #
    # 2. On Sophia compute node: start workers
    #    python -m src.distributed_main --worker --agents neutronics,chemistry,quantum
    #
    # 3. Locally: run workflow
    #    python -m src.distributed_main --config configs/distributed.yaml --beck
"""

import argparse
import asyncio
import os
import sys


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Distributed SPLASH execution with Academy agents on HPC",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    # Mode selection
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--beck",
        action="store_true",
        help="Run Beck's multi-objective optimization workflow",
    )
    mode_group.add_argument(
        "--worker",
        action="store_true",
        help="Run as HPC worker hosting physics agents",
    )
    mode_group.add_argument(
        "--test-connection",
        action="store_true",
        help="Test connection to Redis exchange",
    )

    # Worker options
    parser.add_argument(
        "--agents",
        help="Comma-separated list of agents to launch (for --worker mode)",
    )

    # Configuration
    parser.add_argument(
        "--config", "-c",
        metavar="FILE",
        help="Path to config file (default: configs/distributed.yaml)",
    )

    # Output options
    parser.add_argument(
        "--quiet", "-q",
        action="store_true",
        help="Reduce output verbosity",
    )
    parser.add_argument(
        "--no-log-llm",
        action="store_true",
        help="Don't log LLM prompts and responses",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="Don't wait for remote agents (discover on-demand instead)",
    )

    # Campaign options
    parser.add_argument(
        "--campaign-dir",
        default="campaigns",
        help="Directory for campaign state persistence (default: campaigns)",
    )

    # LLM options
    parser.add_argument(
        "--provider", "-p",
        choices=["openai", "anthropic", "argonne", "mock"],
        help="Force specific LLM provider (overrides auto-detection)",
    )
    parser.add_argument(
        "--model", "-m",
        help="Override LLM model name",
    )

    return parser.parse_args()


async def test_connection(config):
    """Test connection to Redis exchange."""
    from .config import get_config

    config = get_config()
    exchange_config = config.exchange

    if exchange_config.type != "redis":
        print(f"Exchange type is '{exchange_config.type}', expected 'redis'")
        return False

    print(f"Testing Redis connection to {exchange_config.host}:{exchange_config.port}...")

    try:
        import redis
        r = redis.Redis(
            host=exchange_config.host,
            port=exchange_config.port,
            socket_timeout=5,
        )
        result = r.ping()
        if result:
            print("Connection successful!")
            return True
        else:
            print("Connection failed: no response")
            return False
    except redis.ConnectionError as e:
        print(f"Connection failed: {e}")
        return False
    except ImportError:
        print("Error: redis package not installed. Run: pip install redis")
        return False


async def run_worker(agents: list[str]):
    """Run as HPC worker hosting physics agents."""
    from .distributed.worker import start_agent_worker

    await start_agent_worker(agents)


async def run_beck_workflow(verbose: bool, log_llm: bool, campaign_dir: str, wait_for_agents: bool = True):
    """Run Beck workflow with distributed agents."""
    from .distributed.runner import run_distributed_beck_workflow

    result = await run_distributed_beck_workflow(
        verbose=verbose,
        log_llm=log_llm,
        campaign_dir=campaign_dir,
        wait_for_agents=wait_for_agents,
    )

    print("\n" + "=" * 60)
    print("WORKFLOW COMPLETE")
    print("=" * 60)

    if "error" in result:
        print(f"Error: {result['error']}")
        return 1

    print(f"Status: {result.get('status', 'unknown')}")
    if "final_parameters" in result:
        print("\nOptimized Parameters:")
        for key, value in result["final_parameters"].items():
            print(f"  {key}: {value}")

    return 0


async def main() -> int:
    """Main entry point."""
    args = parse_args()

    # Set config file if specified
    if args.config:
        os.environ["SPLASH_CONFIG"] = args.config
    elif not os.environ.get("SPLASH_CONFIG"):
        # Default to distributed config
        default_config = "configs/distributed.yaml"
        if os.path.exists(default_config):
            os.environ["SPLASH_CONFIG"] = default_config

    # Set LLM provider/model if specified (picked up by create_llm())
    if args.provider:
        os.environ["SPLASH_LLM_PROVIDER"] = args.provider
    if args.model:
        os.environ["SPLASH_LLM_MODEL"] = args.model

    # Handle different modes
    if args.test_connection:
        from .config import get_config
        config = get_config()
        success = await test_connection(config)
        return 0 if success else 1

    elif args.worker:
        if not args.agents:
            print("Error: --agents required for worker mode")
            print("Example: --worker --agents neutronics,chemistry,quantum")
            return 1

        agents = [a.strip() for a in args.agents.split(",")]
        agents = [a for a in agents if a]

        if not agents:
            print("Error: No valid agents specified")
            return 1

        print(f"Starting worker with agents: {agents}")
        await run_worker(agents)
        return 0

    elif args.beck:
        verbose = not args.quiet
        log_llm = not args.no_log_llm
        wait_for_agents = not args.no_wait
        return await run_beck_workflow(verbose, log_llm, args.campaign_dir, wait_for_agents)

    else:
        print("No mode specified. Use --beck, --worker, or --test-connection")
        print("Run with --help for usage information")
        return 1


def cli_main():
    """CLI entry point."""
    try:
        exit_code = asyncio.run(main())
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\nInterrupted")
        sys.exit(130)


if __name__ == "__main__":
    cli_main()
