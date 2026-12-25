#!/usr/bin/env python3
"""Main entry point for Splash workflow execution.

Usage:
    # Run the golden example
    python -m src.main

    # Run a specific composition
    python -m src.main path/to/composition.json

    # Run with parameter overrides
    python -m src.main --param temperature_kelvin=800

    # Generate a workflow from an objective (planning mode)
    python -m src.main --plan "maximize TBR for Li4SiO4 blanket"

    # Run and analyze results with LLM
    python -m src.main --analyze

    # Run autonomous optimization campaign
    python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from .workflows.runner import (
    plan_workflow,
    print_analysis,
    print_beck_summary,
    print_execution_summary,
    run_coordinator_campaign,
    run_composition_file,
    run_with_analysis,
)


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Execute Splash workflow compositions with optional AI assistance",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    # Run the golden example tritium breeding workflow
    python -m src.main

    # Run a custom composition
    python -m src.main my-workflow.json

    # Override parameters at runtime
    python -m src.main --param temperature_kelvin=800

    # Generate a workflow from an objective
    python -m src.main --plan "maximize TBR with Li2TiO3"

    # Run and analyze results with LLM
    python -m src.main --analyze

    # Run autonomous optimization campaign
    python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5

    # Resume a paused campaign
    python -m src.main --resume campaigns/campaign-abc123.json
        """,
    )

    parser.add_argument(
        "composition",
        nargs="?",
        default="examples/golden/tritium-breeding-workflow.json",
        help="Path to composition JSON file (default: golden example)",
    )

    # Configuration
    parser.add_argument(
        "--config", "-c",
        metavar="FILE",
        help="Path to config file (default: splash.yaml or ~/.splash/config.yaml)",
    )

    # Execution backend options
    parser.add_argument(
        "--execution-backend",
        choices=["local", "globus-compute", "mcp-genesis"],
        help="Candidate flow execution backend",
    )
    parser.add_argument("--site", help="Execution site name from config")
    parser.add_argument(
        "--monitor-agent",
        choices=["none", "general"],
        help="Campaign monitoring agent (general is reserved for diagnosis and steering)",
    )
    parser.add_argument("--globus-endpoint", metavar="UUID", help="Globus Compute endpoint UUID")
    parser.add_argument("--mcp-server-url", metavar="URL", help="Genesis Runner MCP server URL")
    parser.add_argument(
        "--agent-placement",
        action="append",
        metavar="AGENT=SITE",
        help="Place an Academy agent on a site (repeatable)",
    )
    parser.add_argument(
        "--remote-agents",
        metavar="AGENT[,AGENT...]",
        help="Place listed agents on --site",
    )
    parser.add_argument(
        "--exchange",
        choices=["local", "redis", "http", "cloud"],
        help="Academy exchange type override",
    )
    parser.add_argument("--exchange-url", metavar="URL", help="Academy HTTP/cloud exchange URL")
    parser.add_argument("--account", help="Remote allocation/account override")
    parser.add_argument("--queue", help="Remote queue override")
    parser.add_argument("--partition", help="Remote partition override")
    parser.add_argument("--config-key", help="Remote worker initialization/config key override")

    parser.add_argument(
        "--inner-loop-json",
        help=argparse.SUPPRESS,
    )

    # Remote whole-flow jobs write their result JSON here (see
    # MCPGenesisRunner); stdout remains a fallback channel only.
    parser.add_argument(
        "--result-json",
        dest="result_json",
        help=argparse.SUPPRESS,
    )

    # Basic options
    parser.add_argument(
        "--param",
        action="append",
        metavar="KEY=VALUE",
        help="Override composition parameter (can be used multiple times)",
    )

    parser.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON instead of human-readable summary",
    )

    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate composition without executing",
    )

    # Intelligence modes
    parser.add_argument(
        "--plan",
        metavar="OBJECTIVE",
        help="Generate a workflow composition from a high-level objective",
    )

    parser.add_argument(
        "--analyze",
        action="store_true",
        help="Run workflow and analyze results with LLM",
    )

    parser.add_argument(
        "--campaign",
        metavar="OBJECTIVE",
        help="Run autonomous optimization campaign for objective",
    )

    parser.add_argument(
        "--max-iterations",
        type=int,
        default=10,
        help="Maximum iterations for campaign (default: 10)",
    )

    parser.add_argument(
        "--resume",
        metavar="PATH",
        help="Resume a paused campaign from state file",
    )

    parser.add_argument(
        "--campaign-dir",
        default="campaigns",
        help="Directory for campaign state files (default: campaigns)",
    )

    # Beck's cyclic workflow
    parser.add_argument(
        "--beck",
        action="store_true",
        help="Run Beck's cyclic tritium breeding optimization workflow",
    )

    # max-cycles/preset/parallel default to None so an explicitly passed
    # flag is distinguishable from the built-in default: explicit CLI value
    # > campaign-config value > built-in default.
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        help="Maximum cycles for Beck workflow (default: 10)",
    )

    parser.add_argument(
        "--preset",
        choices=["default", "AL"],
        default=None,
        help="Beck workflow preset: 'default' (original Li2BeF4) or 'AL' (Atomic Landscape - variable FLiBe composition study)",
    )

    parser.add_argument(
        "--inner-composition",
        choices=["beck", "mlp"],
        dest="inner_composition",
        help=(
            "Inner-loop composition: 'beck' (heuristic surrogate flow) or 'mlp' "
            "(collaborator-code pipeline: SHIFT neutronics, MACE fine-tuning with "
            "active learning, MD transport). Default: workflow.composition from config"
        ),
    )

    parser.add_argument(
        "--campaign-config",
        metavar="FILE",
        dest="campaign_config",
        help=(
            "JSON/YAML campaign config submitted by the scientist (typically the "
            "search space derived from VISTA exploration): search_space, objectives, "
            "constraints, composition, preset, max_cycles, parallel"
        ),
    )

    parser.add_argument(
        "--parallel", "-j",
        type=int,
        default=None,
        metavar="N",
        help="Number of parallel evaluations to run (default: 1)",
    )

    parser.add_argument(
        "--flow-timeout",
        type=float,
        default=None,
        dest="flow_timeout",
        metavar="SECONDS",
        help=(
            "Per-flow timeout in seconds; overrides campaign-config and "
            "execution.flow_timeout_s (default: 36000 for mlp, 3600 for beck)"
        ),
    )

    parser.add_argument(
        "--check-sites",
        action="store_true",
        help="Probe HPC sites at startup to check availability (uses short timeout)",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help=(
            "Validate remote execution config, report agent placement, and "
            "probe endpoints without launching agents or submitting jobs"
        ),
    )

    parser.add_argument(
        "--plot",
        action="store_true",
        help="Generate timeline visualization after run completes",
    )

    # Telemetry
    parser.add_argument(
        "--telemetry",
        action="store_true",
        help="Enable OpenTelemetry tracing (also settable via SPLASH_TELEMETRY=true)",
    )

    parser.add_argument(
        "--otel-endpoint",
        metavar="URL",
        help="OpenTelemetry collector endpoint (default: http://localhost:4317)",
    )

    # LLM logging
    parser.add_argument(
        "--log-llm",
        action="store_true",
        help="Enable logging of LLM prompts and responses (disabled by default)",
    )

    parser.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="Minimal output (disables verbose and LLM logging)",
    )

    # LLM provider options
    parser.add_argument(
        "--provider", "-p",
        choices=["openai", "anthropic", "argonne", "lmstudio", "mock", "exaserve", "amsc"],
        help="Force a specific LLM provider (exaserve and amsc are reserved)",
    )
    parser.add_argument(
        "--model",
        help="Override LLM model name",
    )

    return parser.parse_args()


def load_campaign_config(path: str | Path) -> dict:
    """Load a scientist-submitted campaign config (JSON or YAML).

    This is the campaign entry point for VISTA-derived search spaces: the
    scientist explores compositions in VISTA and submits the resulting
    search space here. Recognized keys: search_space, objectives,
    constraints, composition, preset, max_cycles, parallel.
    """
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Campaign config not found: {config_path}")

    text = config_path.read_text()
    if config_path.suffix.lower() in (".yaml", ".yml"):
        import yaml

        data = yaml.safe_load(text) or {}
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Campaign config must be a mapping, got {type(data).__name__}")
    return data


def resolve_campaign_setting(cli_value, campaign_config: dict, key: str, default):
    """Resolve a campaign setting: explicit CLI flag > campaign-config > default.

    CLI flags using this helper must declare ``default=None`` in argparse so
    "explicitly passed" is detectable.
    """
    if cli_value is not None:
        return cli_value
    return campaign_config.get(key, default)


def parse_parameters(param_args: list[str] | None) -> dict:
    """Parse --param KEY=VALUE arguments into a dict."""
    if not param_args:
        return {}

    params = {}
    for param in param_args:
        if "=" not in param:
            print(f"Invalid parameter format: {param} (expected KEY=VALUE)")
            sys.exit(1)

        key, value = param.split("=", 1)

        # Try to parse as JSON for numbers/booleans
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            pass  # Keep as string

        params[key] = value

    return params


async def main() -> int:
    """Main entry point."""
    from .llm_fallback import validate_provider

    args = parse_args()
    try:
        validate_provider(args.provider or os.getenv("SPLASH_LLM_PROVIDER"))
    except NotImplementedError as e:
        print(f"Configuration error: {e}")
        return 1

    # Set config file if specified
    if args.config:
        os.environ["SPLASH_CONFIG"] = args.config

    # Set LLM provider/model if specified (picked up by create_llm())
    if args.provider:
        os.environ["SPLASH_LLM_PROVIDER"] = args.provider
    if args.model:
        os.environ["SPLASH_LLM_MODEL"] = args.model

    # Hidden remote job entrypoint. It must print one JSON object to stdout.
    if args.inner_loop_json:
        from .inner_loop import execute_inner_flow_json

        result = await execute_inner_flow_json(args.inner_loop_json)
        if args.result_json:
            result_path = Path(args.result_json)
            result_path.parent.mkdir(parents=True, exist_ok=True)
            result_path.write_text(json.dumps(result, default=str))
        print(json.dumps(result, default=str))
        return 0 if result.get("status") == "completed" else 1

    try:
        from .config import update_config_from_cli

        update_config_from_cli(args)
    except Exception as e:
        print(f"Configuration error: {e}")
        return 1

    # Configure telemetry if requested
    from . import telemetry
    if args.telemetry or telemetry.should_enable_from_env():
        telemetry.configure(
            enabled=True,
            endpoint=args.otel_endpoint,
        )

    # Parse parameter overrides
    parameters = parse_parameters(args.param)
    if parameters:
        print(f"Parameter overrides: {parameters}")

    # Mode 1: Planning - generate composition from objective
    if args.plan:
        return await handle_plan(args)

    # Mode 2: Beck's cyclic workflow
    if args.beck:
        return await handle_beck(args, parameters)

    # Mode 3: Campaign - autonomous optimization
    if args.campaign:
        return await handle_campaign(args, parameters)

    # Mode 3: Resume campaign
    if args.resume:
        return await handle_resume(args)

    # Check composition file exists for other modes
    composition_path = Path(args.composition)
    if not composition_path.exists():
        print(f"Error: Composition file not found: {composition_path}")
        return 1

    # Validate only mode
    if args.validate_only:
        return handle_validate(composition_path)

    # Mode 4: Run with analysis
    if args.analyze:
        return await handle_analyze(args, composition_path, parameters)

    # Mode 5: Standard execution
    return await handle_execute(args, composition_path, parameters)


async def handle_plan(args: argparse.Namespace) -> int:
    """Handle --plan mode: generate workflow from objective."""
    print(f"\n[Main] Planning workflow for: {args.plan}")

    verbose = not args.quiet
    log_llm = args.log_llm

    try:
        result = await plan_workflow(
            objective=args.plan,
            constraints=parse_parameters(args.param),
            verbose=verbose,
            log_llm=log_llm,
        )

        if result.get("status") != "success":
            print(f"Error: {result.get('error', 'Unknown error')}")
            if "raw_response" in result:
                print(f"Raw LLM response:\n{result['raw_response']}")
            return 1

        composition = result["composition"]

        if args.json:
            print(json.dumps(composition, indent=2))
        else:
            print("\n" + "=" * 60)
            print("GENERATED COMPOSITION")
            print("=" * 60)
            print(f"Name: {composition.get('name', 'unnamed')}")
            print(f"Description: {composition.get('description', 'N/A')}")
            print(f"Steps: {[s['id'] for s in composition.get('steps', [])]}")
            print("\nFull composition:")
            print(json.dumps(composition, indent=2))

        return 0

    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return 1


def _beck_config_notes(config, parallel: int, constraints: dict) -> list[str]:
    """Explain settings that the current campaign path cannot honor."""
    notes = []
    if config.workflow.always_run_quantum:
        notes.append("workflow.always_run_quantum is unused. The composition sets quantum steps.")
    width = config.execution.max_parallel_flows
    if width != 1 and width != parallel:
        notes.append(
            f"execution.max_parallel_flows={width} does not set the Beck batch width. "
            f"Using {parallel} from --parallel, campaign parallel or the default."
        )
    minimum = config.execution.min_successful_flows
    if minimum != 1 and minimum != constraints.get("min_successful_flows", 1):
        notes.append(
            "execution.min_successful_flows is unused. "
            "Set constraints.min_successful_flows in the campaign file."
        )
    for role in ("coordinator", "exp_generation", "evaluator", "director"):
        if getattr(config.agents, role) != "local":
            notes.append(f"agents.{role} placement is ignored by the local campaign loop.")
    if any(site.transfer_collection for site in config.sites.values()):
        notes.append(
            "The default artifact store labels new manifests local. Cross-site retrieval "
            "requires distinct source and destination sites."
        )
    return notes


async def handle_beck(args: argparse.Namespace, parameters: dict) -> int:
    """Handle --beck mode: Beck's cyclic tritium optimization."""
    from .config import load_config, _find_config_file
    from .llm_fallback import check_llm_status

    # Print config file and parameters at startup
    config_path = _find_config_file()
    config = load_config()
    print("\n" + "=" * 60)
    print("SPLASH: Self-driving Plasma Laboratory for Accelerated Scientific Hypotheses")
    print("BECK:   Bridging Energy, Computation, and Knowledge")
    print("=" * 60)
    print(f"Config file: {config_path or '(none - using defaults)'}")
    print(f"Arguments:")
    print(f"  --beck: True")
    print(f"  --parallel: {args.parallel if args.parallel is not None else '(campaign-config or 1)'}")
    print(f"  --max-cycles: {args.max_cycles if args.max_cycles is not None else '(campaign-config or 10)'}")
    print(f"  --preset: {args.preset if args.preset is not None else '(campaign-config or default)'}")
    print(f"  --inner-composition: {args.inner_composition or config.workflow.composition}")
    print(f"  --campaign-config: {args.campaign_config or '(none)'}")
    print(f"  --check-sites: {args.check_sites}")
    print(f"  --plot: {args.plot}")
    print(f"  --quiet: {args.quiet}")
    print(f"  --log-llm: {args.log_llm}")
    print(f"  --campaign-dir: {args.campaign_dir}")
    print(f"  --execution-backend: {config.execution.backend}")
    print(f"  --site: {config.execution.default_site}")
    if parameters:
        print(f"  --param overrides: {parameters}")

    # Display config settings
    print(f"\nBackend settings:")
    print(f"  neutronics: type={config.neutronics.type}, site={config.neutronics.site}")
    print(f"  chemistry: type={config.chemistry.type}, site={config.chemistry.site}")
    print(f"  quantum: type={config.quantum.type}, site={config.quantum.site}")
    print(f"  data: type={config.data.type}, site={config.data.site}")

    # Check LLM/API key status (without slow connection tests)
    llm_status = check_llm_status(test_connection=False)
    print(f"\nAPI keys:")
    for provider in ["openai", "anthropic", "argonne"]:
        s = llm_status[provider]
        if s["configured"]:
            source = s.get("source", "unknown")
            key_prefix = s.get("key_prefix", "***")
            expires = f" (expires: {s['token_expires']})" if s.get("token_expires") else ""
            print(f"  {provider}: {key_prefix} from {source}{expires}")
        else:
            print(f"  {provider}: not configured")

    # Check Materials Project API key
    mp_api_key = os.environ.get("MP_API_KEY")
    if mp_api_key:
        key_prefix = mp_api_key[:8] + "..." if len(mp_api_key) > 8 else "***"
        print(f"  materials_project: {key_prefix} from MP_API_KEY env var")
    else:
        print(f"  materials_project: not configured")

    # Check HPC site availability if requested
    if args.check_sites:
        from .config import check_site_availability, get_fallback_site
        print(f"\nHPC site availability:")
        site_results = check_site_availability(timeout=30.0, verbose=False)
        any_available = False
        for site_name, result in site_results.items():
            endpoint_short = result["endpoint"][:8] if result.get("endpoint") else "N/A"
            if result["available"]:
                print(f"  {site_name} [{endpoint_short}]: OK ({result['latency_ms']}ms)")
                any_available = True
            else:
                error = result.get("error", "unknown")
                print(f"  {site_name} [{endpoint_short}]: UNAVAILABLE - {error}")

        if not any_available and site_results:
            print(f"\nERROR: No HPC sites available. Cannot proceed.")
            print(f"Check your Globus Compute endpoints and network connectivity.")
            return 1
    else:
        # Show configured sites without probing
        if config.sites:
            print(f"\nHPC sites (use --check-sites to probe):")
            for site_name, site_config in config.sites.items():
                endpoint_short = site_config.endpoint[:8] + "..." if site_config.endpoint else "N/A"
                print(f"  {site_name}: [{endpoint_short}]")

    # Determine which LLM will be used
    forced_provider = args.provider or os.environ.get("SPLASH_LLM_PROVIDER")
    if forced_provider:
        selected_llm = forced_provider
        selected_model = args.model or llm_status.get(forced_provider, {}).get("model", "default")
    else:
        # Auto-selection: first available in fallback order
        selected_llm = llm_status["_summary"]["default"]
        selected_model = llm_status.get(selected_llm, {}).get("model", "mock")
    print(f"\nLLM: {selected_llm} ({selected_model})")

    # Check if Argonne token is expired
    if selected_llm == "argonne":
        argonne_info = llm_status.get("argonne", {})
        if argonne_info.get("token_expires") == "EXPIRED":
            print("\nERROR: Argonne LLM token has expired.")
            print("Renew with: python inference_auth_token.py authenticate")
            print("=" * 60)
            return 1
        elif not argonne_info.get("configured"):
            print("\nERROR: Argonne LLM not configured.")
            print("Set up with: python inference_auth_token.py authenticate")
            print("=" * 60)
            return 1

    print("=" * 60)

    print("\n[Main] Starting cyclic tritium breeding optimization")

    # Scientist-submitted campaign config (VISTA-derived search space etc.)
    campaign_config = {}
    if args.campaign_config:
        try:
            campaign_config = load_campaign_config(args.campaign_config)
        except (OSError, ValueError) as e:
            print(f"Error loading campaign config: {e}")
            return 1
        print(f"[Main] Campaign config: {args.campaign_config}")

    # Build multi-objective specification from parameters if provided
    multi_objective = campaign_config.get("objectives")
    if "objectives" in parameters:
        multi_objective = {"objectives": parameters.pop("objectives")}
        if "aggregation" in parameters:
            multi_objective["aggregation"] = parameters.pop("aggregation")

    constraints = {
        "max_cycles": resolve_campaign_setting(args.max_cycles, campaign_config, "max_cycles", 10),
        **campaign_config.get("constraints", {}),
        **parameters,
    }

    # Per-flow timeout: explicit CLI > campaign-config top level > the
    # campaign-config constraints value already merged above > execution
    # config / composition default (applied downstream).
    flow_timeout = resolve_campaign_setting(args.flow_timeout, campaign_config, "flow_timeout_s", None)
    if flow_timeout is not None:
        constraints["flow_timeout_s"] = float(flow_timeout)

    # Determine logging settings
    verbose = not args.quiet
    log_llm = args.log_llm
    parallel = resolve_campaign_setting(args.parallel, campaign_config, "parallel", 1)
    for note in _beck_config_notes(config, parallel, constraints):
        print(f"[Config] {note}", file=sys.stderr)

    if parallel > 1:
        print(f"[Main] Running with {parallel} parallel evaluations")

    try:
        result = await run_coordinator_campaign(
            search_space=campaign_config.get("search_space"),
            objectives=multi_objective,
            constraints=constraints,
            campaign_dir=args.campaign_dir,
            n_parallel=parallel,
            preset=resolve_campaign_setting(args.preset, campaign_config, "preset", "default"),
            composition=args.inner_composition or campaign_config.get("composition"),
            verbose=verbose,
            log_llm=log_llm,
            execution_backend=config.execution.backend,
            dry_run=args.dry_run,
        )

        if result.get("status") == "dry_run":
            print(json.dumps(result, indent=2, default=str))
            return 0

        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            print_beck_summary(result)

        # Print computation metrics
        from .metrics import get_metrics
        metrics = get_metrics()
        if metrics.get_all_agents():
            metrics.print_summary()
            # Save metrics alongside campaign state
            campaign_id = result.get('campaign_id', 'unknown')[:8]
            metrics_path = Path(args.campaign_dir) / f"metrics-{campaign_id}.json"
            metrics.save(metrics_path)

            # Generate timeline plot if requested
            if args.plot:
                from .metrics import generate_timeline_plot
                plot_path = Path(args.campaign_dir) / f"timeline-{campaign_id}.png"
                generate_timeline_plot(metrics_path, plot_path)

        return 0 if result.get("campaign_status") in ("converged", "completed") else 1

    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return 1


async def handle_campaign(args: argparse.Namespace, parameters: dict) -> int:
    """Handle --campaign mode: autonomous optimization."""
    constraints = {
        "max_cycles": args.max_iterations,
        "objective_description": args.campaign,
        **parameters,
    }
    if args.flow_timeout is not None:
        constraints["flow_timeout_s"] = float(args.flow_timeout)

    print(f"\n[Main] Starting campaign: {args.campaign}")
    print(f"[Main] Constraints: {constraints}")

    verbose = not args.quiet
    log_llm = args.log_llm

    try:
        result = await run_coordinator_campaign(
            constraints=constraints,
            campaign_dir=args.campaign_dir,
            n_parallel=1,
            composition=args.inner_composition,
            verbose=verbose,
            log_llm=log_llm,
            execution_backend=args.execution_backend,
        )

        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            print_beck_summary(result)

        return 0 if result.get("campaign_status") in ("converged", "completed") else 1

    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return 1


async def handle_resume(args: argparse.Namespace) -> int:
    """Handle --resume mode: continue paused campaign."""
    from .campaign import CampaignState

    state_path = Path(args.resume)
    if not state_path.exists():
        print(f"Error: Campaign state file not found: {state_path}")
        return 1

    try:
        campaign = CampaignState.load(state_path)
        print(f"\n[Main] Resuming campaign: {campaign.id}")
        print(f"[Main] Objective: {campaign.objective}")
        print(f"[Main] Current iteration: {campaign.iteration}")

        # Only caller-explicit overrides travel; the saved campaign state is
        # the base (merged inside CoordinatorAgent.start_campaign).
        constraints: dict = {}
        if args.max_cycles is not None:
            constraints["max_cycles"] = args.max_cycles
        if args.flow_timeout is not None:
            constraints["flow_timeout_s"] = float(args.flow_timeout)

        # Default the campaign dir to where the state file actually lives so
        # the resumed run appends to the same campaign JSON.
        campaign_dir = args.campaign_dir
        if campaign_dir == "campaigns" and state_path.parent != Path("campaigns"):
            campaign_dir = str(state_path.parent)

        result = await run_coordinator_campaign(
            constraints=constraints or None,
            campaign_dir=campaign_dir,
            n_parallel=resolve_campaign_setting(args.parallel, {}, "parallel", 1),
            preset=(campaign.constraints or {}).get("preset", "default"),
            composition=args.inner_composition,
            verbose=not args.quiet,
            log_llm=args.log_llm,
            execution_backend=args.execution_backend,
            resume_from=state_path,
        )

        return 0 if result.get("campaign_status") in ("converged", "completed") else 1

    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return 1


def handle_validate(composition_path: Path) -> int:
    """Handle --validate-only mode."""
    print(f"Validating: {composition_path}")
    try:
        with open(composition_path) as f:
            composition = json.load(f)
        print("✓ Valid JSON")
        print(f"  Name: {composition.get('name', 'unnamed')}")
        print(f"  Version: {composition.get('version', 'unknown')}")
        print(f"  Steps: {len(composition.get('steps', []))}")
        return 0
    except json.JSONDecodeError as e:
        print(f"✗ Invalid JSON: {e}")
        return 1


async def handle_analyze(
    args: argparse.Namespace,
    composition_path: Path,
    parameters: dict,
) -> int:
    """Handle --analyze mode: run and analyze with LLM."""
    try:
        with open(composition_path) as f:
            composition = json.load(f)

        result = await run_with_analysis(
            composition=composition,
            parameters=parameters,
            objective=composition.get("description", "Analyze the results"),
        )

        execution = result["execution"]
        analysis = result["analysis"]

        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            print_execution_summary(execution)
            print_analysis(analysis)

        return 0 if execution.get("status") == "completed" else 1

    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return 1


async def handle_execute(
    args: argparse.Namespace,
    composition_path: Path,
    parameters: dict,
) -> int:
    """Handle standard execution mode."""
    try:
        result = await run_composition_file(composition_path, parameters)

        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            print_execution_summary(result)

        return 0 if result.get("status") == "completed" else 1

    except Exception as e:
        print(f"Error: {e}")
        if not args.json:
            import traceback
            traceback.print_exc()
        return 1


def cli():
    """CLI entry point."""
    from . import telemetry
    try:
        result = asyncio.run(main())
    finally:
        telemetry.shutdown()
    sys.exit(result)


if __name__ == "__main__":
    cli()
