"""
Human-friendly report generator for Beck optimization campaigns.
"""

import json
import argparse
from pathlib import Path
from datetime import datetime
from typing import Any


def load_campaign(path: Path) -> dict[str, Any]:
    """Load a campaign JSON file."""
    with open(path) as f:
        return json.load(f)


def format_surrogate_steps(steps: dict) -> list[str]:
    """Name the steps where the requested solver did not supply the values."""
    return [
        f"  SURROGATE  {name} (requested {source['requested_backend']}, {source['reason']})"
        for name, source in steps.items()
    ]


def _surrogate_lines(result: dict) -> list[str]:
    provenance = result.get("provenance")
    if not isinstance(provenance, dict):
        return []
    return format_surrogate_steps(provenance.get("surrogate_steps") or {})


def format_duration(start: str, end: str) -> str:
    """Format duration between two ISO timestamps."""
    start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
    end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
    delta = end_dt - start_dt
    seconds = delta.total_seconds()
    if seconds < 60:
        return f"{seconds:.1f}s"
    elif seconds < 3600:
        return f"{seconds / 60:.1f}m"
    else:
        return f"{seconds / 3600:.1f}h"


def format_percent(value: float) -> str:
    """Format a decimal as percentage."""
    return f"{value * 100:.1f}%"


def format_value(value: float, decimals: int = 4) -> str:
    """Format a numeric value."""
    if value is None:
        return "N/A"
    return f"{value:.{decimals}f}"


def status_icon(status: str) -> str:
    """Get an icon for status."""
    icons = {
        "completed": "[OK]",
        "converged": "[OK]",
        "failed": "[X]",
        "running": "[..]",
    }
    return icons.get(status, "[?]")


def format_timestamp_short(iso_str: str) -> str:
    """Format ISO timestamp to short readable form."""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%H:%M:%S")
    except Exception:
        return iso_str[:19]


def generate_trace_summary(trace_log: list[dict]) -> dict:
    """Generate summary statistics from trace log."""
    llm_calls = [t for t in trace_log if t.get("entry_type") == "llm_call"]
    agent_actions = [t for t in trace_log if t.get("entry_type") == "agent_action"]
    stage_events = [t for t in trace_log if t.get("entry_type", "").startswith("stage_")]

    total_tokens = sum(t.get("token_estimate", 0) for t in llm_calls)
    total_llm_time = sum(t.get("duration_ms", 0) for t in llm_calls)
    total_agent_time = sum(t.get("duration_ms", 0) for t in agent_actions)

    return {
        "total_entries": len(trace_log),
        "llm_calls": len(llm_calls),
        "agent_actions": len(agent_actions),
        "stage_events": len(stage_events),
        "estimated_tokens": total_tokens,
        "llm_time_ms": total_llm_time,
        "agent_time_ms": total_agent_time,
    }


def generate_report(
    campaign: dict[str, Any],
    verbose: bool = False,
    show_trace: bool = False,
    show_llm: bool = False,
) -> str:
    """Generate a human-friendly report from campaign data.

    Args:
        campaign: Campaign data dict
        verbose: Include LLM reasoning summaries
        show_trace: Include agent/stage timeline
        show_llm: Include full LLM prompts and responses
    """
    lines = []

    # Header
    lines.append("=" * 70)
    lines.append(f"BECK OPTIMIZATION CAMPAIGN REPORT")
    lines.append("=" * 70)
    lines.append("")

    # Campaign summary
    lines.append(f"Campaign ID:    {campaign['id']}")
    lines.append(f"Objective:      {campaign['objective']}")
    lines.append(f"Status:         {status_icon(campaign['status'])} {campaign['status'].upper()}")
    lines.append(f"Total Cycles:   {campaign['iteration']}")

    if campaign.get("created_at") and campaign.get("updated_at"):
        duration = format_duration(campaign["created_at"], campaign["updated_at"])
        lines.append(f"Duration:       {duration}")

    lines.append("")

    # Convergence reason
    if campaign.get("convergence_reason"):
        lines.append(f"Result: {campaign['convergence_reason']}")
        lines.append("")

    # Target thresholds
    constraints = campaign.get("constraints", {})
    lines.append("-" * 70)
    lines.append("TARGET THRESHOLDS")
    lines.append("-" * 70)
    lines.append(f"  TBR threshold:      >= {constraints.get('tbr_threshold', 'N/A')}")
    lines.append(f"  T2 yield threshold: >= {format_percent(constraints.get('t2_yield_threshold', 0))}")
    lines.append(f"  DFT accuracy:       >= {format_percent(constraints.get('dft_accuracy_threshold', 0))}")
    lines.append(f"  Max cycles:         {constraints.get('max_cycles', 'N/A')}")
    lines.append("")

    # Optimization progress table
    lines.append("-" * 70)
    lines.append("OPTIMIZATION PROGRESS")
    lines.append("-" * 70)
    lines.append("")

    # Table header
    lines.append(f"{'Cycle':>5} | {'Li6':>6} | {'Temp':>6} | {'Be':>6} | {'T2 Yield':>9} | {'TBR':>6} | {'Decision':<15}")
    lines.append("-" * 72)

    history = campaign.get("history", [])
    for entry in history:
        params = entry.get("parameters", {})
        result = entry.get("result", {})
        outputs = result.get("outputs", {})
        analysis = entry.get("analysis", {})

        cycle = entry.get("iteration", "?")
        li6 = format_percent(params.get("li6_enrichment", 0))
        temp = f"{params.get('temperature_k', 0):.0f}K"
        be = f"{params.get('be_concentration', 0) * 100:.2f}%"  # Be is 0-0.01, show as %
        t2 = format_percent(outputs.get("t2_yield", 0))
        tbr = format_value(outputs.get("tbr", 0), 3)
        decision = analysis.get("decision", "unknown")

        lines.append(f"{cycle:>5} | {li6:>6} | {temp:>6} | {be:>6} | {t2:>9} | {tbr:>6} | {decision:<15}")
        lines.extend(_surrogate_lines(result))

    lines.append("")

    # Best result summary
    best = campaign.get("best_result", {})
    best_outputs = best.get("outputs", {})
    best_params = campaign.get("best_parameters", {})

    lines.append("-" * 70)
    lines.append("BEST RESULT")
    lines.append("-" * 70)
    lines.append("")
    lines.append("Parameters:")
    lines.append(f"  Li-6 enrichment:    {format_percent(best_params.get('li6_enrichment', 0))}")
    lines.append(f"  Temperature:        {best_params.get('temperature_k', 0):.0f} K")
    lines.append(f"  Be concentration:   {best_params.get('be_concentration', 0) * 100:.2f}%")
    lines.append(f"  Blanket thickness:  {best_params.get('blanket_thickness_cm', 0):.0f} cm")
    lines.append(f"  Molten salt:        {best_params.get('molten_salt', 'N/A')}")
    lines.append("")
    lines.append("Outputs:")
    lines.extend(_surrogate_lines(best))
    lines.append(f"  T2 yield:           {format_percent(best_outputs.get('t2_yield', 0))}")
    lines.append(f"  TBR:                {format_value(best_outputs.get('tbr', 0), 4)}")
    lines.append(f"  Heat transport:     {format_percent(best_outputs.get('heat_transport_efficiency', 0))}")
    lines.append(f"  Neutron leakage:    {format_percent(best_outputs.get('neutron_leakage', 0))}")
    lines.append(f"  DFT accuracy:       {format_percent(best_outputs.get('dft_accuracy', 0))}")
    lines.append(f"  Quantum applied:    {'Yes' if best_outputs.get('quantum_applied') else 'No'}")
    lines.append(f"  Additives applied:  {'Yes' if best_outputs.get('additives_applied') else 'No'}")
    lines.append("")

    # Species distribution
    species = best_outputs.get("species_distribution", {})
    if species:
        lines.append("Tritium Species Distribution:")
        for name, fraction in species.items():
            bar_len = int(fraction * 40)
            bar = "#" * bar_len + "." * (40 - bar_len)
            lines.append(f"  {name:>4}: [{bar}] {format_percent(fraction)}")
        lines.append("")

    # LLM reasoning summary (if verbose)
    if verbose:
        lines.append("-" * 70)
        lines.append("LLM REASONING (per cycle)")
        lines.append("-" * 70)
        for entry in history:
            cycle = entry.get("iteration", "?")
            analysis = entry.get("analysis", {})
            lines.append("")
            lines.append(f"Cycle {cycle}:")
            lines.append(f"  Decision: {analysis.get('decision', 'unknown')}")
            lines.append(f"  Reason:   {analysis.get('reason', 'N/A')}")

            recs = analysis.get("recommendations", [])
            if recs:
                lines.append("  Recommendations:")
                for rec in recs:
                    lines.append(f"    - {rec}")

            next_params = analysis.get("next_cycle_parameters", {})
            if next_params:
                lines.append(f"  Next params: {next_params}")
        lines.append("")

    # Pareto front
    pareto = campaign.get("pareto_front", [])
    if pareto:
        lines.append("-" * 70)
        lines.append("PARETO FRONT (non-dominated solutions)")
        lines.append("-" * 70)
        lines.append("")
        lines.append(f"{'Cycle':>5} | {'TBR':>8} | {'Heat':>8} | {'Leakage':>8}")
        lines.append("-" * 40)
        for point in pareto:
            scores = point.get("scores", {})
            lines.append(
                f"{point.get('iteration', '?'):>5} | "
                f"{format_value(scores.get('tritium_production', 0), 4):>8} | "
                f"{format_percent(scores.get('heat_transport', 0)):>8} | "
                f"{format_percent(scores.get('neutron_shielding', 0)):>8}"
            )
        lines.append("")

    # Trace log sections
    trace_log = campaign.get("trace_log", [])
    if trace_log:
        trace_summary = generate_trace_summary(trace_log)

        # Trace summary (always shown if trace exists)
        lines.append("-" * 70)
        lines.append("EXECUTION TRACE SUMMARY")
        lines.append("-" * 70)
        lines.append(f"  LLM calls:          {trace_summary['llm_calls']}")
        lines.append(f"  Agent actions:      {trace_summary['agent_actions']}")
        lines.append(f"  Stage events:       {trace_summary['stage_events']}")
        lines.append(f"  Est. tokens:        {trace_summary['estimated_tokens']:,}")
        lines.append(f"  LLM time:           {trace_summary['llm_time_ms']:.0f}ms")
        lines.append(f"  Agent time:         {trace_summary['agent_time_ms']:.0f}ms")
        lines.append("")

    # Agent/stage timeline (if show_trace)
    if show_trace and trace_log:
        lines.append("-" * 70)
        lines.append("EXECUTION TIMELINE")
        lines.append("-" * 70)
        lines.append("")
        lines.append(f"{'Time':>10} | {'Cycle':>5} | {'Type':<12} | {'Details':<40}")
        lines.append("-" * 75)

        for entry in trace_log:
            time_str = format_timestamp_short(entry.get("timestamp", ""))
            cycle = entry.get("cycle", "-")
            entry_type = entry.get("entry_type", "unknown")

            if entry_type == "stage_start":
                details = f"Stage START: {entry.get('stage', 'unknown')}"
            elif entry_type == "stage_end":
                summary = entry.get("result_summary", "")
                details = f"Stage END: {entry.get('stage', 'unknown')} -> {summary}"
            elif entry_type == "agent_action":
                action = entry.get("action", "unknown")
                duration = entry.get("duration_ms", 0)
                summary = entry.get("result_summary", "")[:25]
                details = f"{action} ({duration:.0f}ms) {summary}"
            elif entry_type == "llm_call":
                provider = entry.get("llm_provider", "unknown")
                tokens = entry.get("token_estimate", 0)
                duration = entry.get("duration_ms", 0)
                stage = entry.get("stage", "")
                details = f"LLM:{provider} ({tokens} tok, {duration:.0f}ms) [{stage}]"
            else:
                details = str(entry)[:40]

            lines.append(f"{time_str:>10} | {str(cycle):>5} | {entry_type:<12} | {details:<40}")

        lines.append("")

    # Full LLM prompts/responses (if show_llm)
    if show_llm and trace_log:
        llm_calls = [t for t in trace_log if t.get("entry_type") == "llm_call"]
        if llm_calls:
            lines.append("-" * 70)
            lines.append("LLM CALLS (full prompts and responses)")
            lines.append("-" * 70)

            for i, call in enumerate(llm_calls, 1):
                cycle = call.get("cycle", "?")
                stage = call.get("stage", "unknown")
                provider = call.get("llm_provider", "unknown")
                duration = call.get("duration_ms", 0)
                tokens = call.get("token_estimate", 0)

                lines.append("")
                lines.append(f">>> LLM Call #{i} (Cycle {cycle}, Stage: {stage})")
                lines.append(f"    Provider: {provider}, Duration: {duration:.0f}ms, Est. tokens: {tokens}")
                lines.append("")
                lines.append("    SYSTEM PROMPT:")
                lines.append("    " + "-" * 50)
                system = call.get("system_prompt", "")
                for line in system.split("\n"):
                    lines.append(f"    {line}")
                lines.append("    " + "-" * 50)
                lines.append("")
                lines.append("    USER PROMPT:")
                lines.append("    " + "-" * 50)
                user = call.get("user_prompt", "")
                for line in user.split("\n"):
                    lines.append(f"    {line}")
                lines.append("    " + "-" * 50)
                lines.append("")
                lines.append("    RESPONSE:")
                lines.append("    " + "-" * 50)
                response = call.get("response", "")
                for line in response.split("\n"):
                    lines.append(f"    {line}")
                lines.append("    " + "-" * 50)

            lines.append("")

    # Footer
    lines.append("=" * 70)
    lines.append(f"Report generated: {datetime.now().isoformat()}")
    lines.append("=" * 70)

    return "\n".join(lines)


def find_latest_campaign(campaigns_dir: Path) -> Path | None:
    """Find the most recently modified campaign file."""
    campaign_files = list(campaigns_dir.glob("campaign-*.json"))
    if not campaign_files:
        return None
    return max(campaign_files, key=lambda p: p.stat().st_mtime)


def main():
    parser = argparse.ArgumentParser(
        description="Generate human-friendly reports from Beck optimization campaigns"
    )
    parser.add_argument(
        "campaign",
        nargs="?",
        help="Campaign file or ID (defaults to latest)",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Include LLM reasoning summaries per cycle",
    )
    parser.add_argument(
        "-t", "--trace",
        action="store_true",
        help="Show execution timeline (agents, stages, LLM calls)",
    )
    parser.add_argument(
        "-l", "--show-llm",
        action="store_true",
        help="Show full LLM prompts and responses",
    )
    parser.add_argument(
        "-a", "--all",
        action="store_true",
        help="Show all details (equivalent to -v -t -l)",
    )
    parser.add_argument(
        "-o", "--output",
        help="Write report to file instead of stdout",
    )
    parser.add_argument(
        "--campaigns-dir",
        default="campaigns",
        help="Directory containing campaign files",
    )

    args = parser.parse_args()

    # Handle --all flag
    if args.all:
        args.verbose = True
        args.trace = True
        args.show_llm = True

    campaigns_dir = Path(args.campaigns_dir)

    # Find campaign file
    if args.campaign:
        if Path(args.campaign).exists():
            campaign_path = Path(args.campaign)
        else:
            # Try as campaign ID
            campaign_path = campaigns_dir / f"campaign-{args.campaign}.json"
    else:
        campaign_path = find_latest_campaign(campaigns_dir)
        if not campaign_path:
            print(f"No campaigns found in {campaigns_dir}")
            return 1

    if not campaign_path.exists():
        print(f"Campaign not found: {campaign_path}")
        return 1

    # Load and generate report
    campaign = load_campaign(campaign_path)
    report = generate_report(
        campaign,
        verbose=args.verbose,
        show_trace=args.trace,
        show_llm=args.show_llm,
    )

    # Output
    if args.output:
        with open(args.output, "w") as f:
            f.write(report)
        print(f"Report written to {args.output}")
    else:
        print(report)

    return 0


if __name__ == "__main__":
    exit(main())
