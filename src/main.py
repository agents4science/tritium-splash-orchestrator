#!/usr/bin/env python3
"""Main entry point for Splash workflow execution.

Usage:
    # Run the golden example
    python -m src.main

    # Run a specific composition
    python -m src.main path/to/composition.json

    # Run with parameter overrides
    python -m src.main --param temperature_kelvin=800 --param blanket_material=Li2TiO3
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .workflows.runner import print_execution_summary, run_composition_file


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Execute Splash workflow compositions",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    # Run the golden example tritium breeding workflow
    python -m src.main

    # Run a custom composition
    python -m src.main my-workflow.json

    # Override parameters at runtime
    python -m src.main --param temperature_kelvin=800

    # Output results as JSON
    python -m src.main --json
        """,
    )

    parser.add_argument(
        "composition",
        nargs="?",
        default="examples/golden/tritium-breeding-workflow.json",
        help="Path to composition JSON file (default: golden example)",
    )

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

    return parser.parse_args()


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
    args = parse_args()

    # Check composition file exists
    composition_path = Path(args.composition)
    if not composition_path.exists():
        print(f"Error: Composition file not found: {composition_path}")
        return 1

    # Parse parameter overrides
    parameters = parse_parameters(args.param)
    if parameters:
        print(f"Parameter overrides: {parameters}")

    # Validate only mode
    if args.validate_only:
        print(f"Validating: {composition_path}")
        try:
            with open(composition_path) as f:
                composition = json.load(f)
            print(f"✓ Valid JSON")
            print(f"  Name: {composition.get('name', 'unnamed')}")
            print(f"  Version: {composition.get('version', 'unknown')}")
            print(f"  Steps: {len(composition.get('steps', []))}")
            return 0
        except json.JSONDecodeError as e:
            print(f"✗ Invalid JSON: {e}")
            return 1

    # Run the workflow
    try:
        result = await run_composition_file(composition_path, parameters)

        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            print_execution_summary(result)

        # Return non-zero if execution failed
        return 0 if result.get("status") == "completed" else 1

    except Exception as e:
        print(f"Error: {e}")
        if not args.json:
            import traceback
            traceback.print_exc()
        return 1


def cli():
    """CLI entry point."""
    sys.exit(asyncio.run(main()))


if __name__ == "__main__":
    cli()
