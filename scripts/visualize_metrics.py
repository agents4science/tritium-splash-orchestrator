#!/usr/bin/env python3
"""Visualize computation metrics from a SPLASH campaign.

Usage:
    python scripts/visualize_metrics.py campaigns/metrics-unknown.json
    python scripts/visualize_metrics.py campaigns/metrics-unknown.json -o timeline.png
"""

import argparse
import json
from datetime import datetime
from pathlib import Path


def parse_timestamp(ts: str) -> datetime:
    """Parse ISO timestamp to datetime."""
    # Handle various ISO formats
    ts = ts.replace("Z", "+00:00")
    if "+" in ts:
        ts = ts.rsplit("+", 1)[0]  # Remove timezone for simplicity
    return datetime.fromisoformat(ts)


def load_metrics(path: str) -> dict:
    """Load metrics from JSON file."""
    with open(path) as f:
        return json.load(f)


def plot_timeline(metrics: dict, output_path: str | None = None):
    """Create a timeline visualization of computations."""
    try:
        import matplotlib.pyplot as plt
        import matplotlib.patches as mpatches
        from matplotlib.dates import DateFormatter, SecondLocator
    except ImportError:
        print("ERROR: matplotlib is required. Install with: pip install matplotlib")
        return

    records = metrics.get("records", [])
    if not records:
        print("No computation records found in metrics file.")
        return

    # Parse timestamps and compute end times
    events = []
    for r in records:
        start = parse_timestamp(r["timestamp"])
        duration = r["compute_time_s"]
        events.append({
            "agent": r["agent"],
            "operation": r["operation"],
            "site": r["site"],
            "start": start,
            "duration": duration,
            "success": r["success"],
        })

    # Sort by start time
    events.sort(key=lambda x: x["start"])

    # Get time range
    start_time = events[0]["start"]

    # Convert to relative seconds from start
    for e in events:
        e["rel_start"] = (e["start"] - start_time).total_seconds()

    # Agent colors
    agent_colors = {
        "chemistry": "#2ecc71",  # Green
        "quantum": "#9b59b6",    # Purple
        "neutronics": "#3498db", # Blue
        "data": "#e74c3c",       # Red
        "llm": "#f39c12",        # Orange
    }

    # Create figure
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(14, 8), height_ratios=[3, 1])

    # === Top plot: Timeline ===
    agents = list(set(e["agent"] for e in events))
    agents.sort()
    agent_y = {agent: i for i, agent in enumerate(agents)}

    bar_height = 0.6

    for e in events:
        y = agent_y[e["agent"]]
        color = agent_colors.get(e["agent"], "#95a5a6")
        alpha = 1.0 if e["success"] else 0.4

        ax1.barh(
            y,
            e["duration"],
            left=e["rel_start"],
            height=bar_height,
            color=color,
            alpha=alpha,
            edgecolor="black",
            linewidth=0.5,
        )

    ax1.set_yticks(range(len(agents)))
    ax1.set_yticklabels([a.capitalize() for a in agents])
    ax1.set_xlabel("Time (seconds from start)")
    ax1.set_ylabel("Agent")
    ax1.set_title("SPLASH Computation Timeline")
    ax1.grid(axis="x", alpha=0.3)
    ax1.set_xlim(left=0)

    # Legend
    patches = [mpatches.Patch(color=agent_colors.get(a, "#95a5a6"), label=a.capitalize())
               for a in agents]
    ax1.legend(handles=patches, loc="upper right")

    # === Bottom plot: Cumulative compute time ===
    # Build cumulative data per agent
    max_time = max(e["rel_start"] + e["duration"] for e in events)
    time_points = list(range(0, int(max_time) + 2))

    cumulative = {agent: [0] * len(time_points) for agent in agents}

    for e in events:
        agent = e["agent"]
        start_idx = int(e["rel_start"])
        for i in range(start_idx, len(time_points)):
            if i < e["rel_start"] + e["duration"]:
                cumulative[agent][i] += 1  # Active during this second

    # Stack plot
    ax2.stackplot(
        time_points,
        [cumulative[a] for a in agents],
        labels=[a.capitalize() for a in agents],
        colors=[agent_colors.get(a, "#95a5a6") for a in agents],
        alpha=0.7,
    )
    ax2.set_xlabel("Time (seconds from start)")
    ax2.set_ylabel("Concurrent jobs")
    ax2.set_title("Concurrent Computations Over Time")
    ax2.grid(axis="both", alpha=0.3)
    ax2.set_xlim(left=0, right=max_time)
    ax2.legend(loc="upper right")

    plt.tight_layout()

    # Save or show
    if output_path:
        plt.savefig(output_path, dpi=150, bbox_inches="tight")
        print(f"Saved visualization to: {output_path}")
    else:
        plt.show()


def print_summary(metrics: dict):
    """Print a text summary of the metrics."""
    print("\n" + "=" * 60)
    print("COMPUTATION METRICS SUMMARY")
    print("=" * 60)

    start = metrics.get("start_time", "N/A")
    end = metrics.get("current_time", "N/A")
    print(f"Time range: {start[:19]} to {end[:19]}")
    print(f"Total computations: {metrics.get('total_computations', 0)}")

    totals = metrics.get("totals", {})
    print(f"Total compute time: {totals.get('compute_time_s', 0):.1f}s")
    print(f"Data transferred: {totals.get('bytes_sent', 0) + totals.get('bytes_received', 0):,} bytes")
    print(f"Errors: {totals.get('errors', 0)}")

    print("\nBy agent:")
    for agent, data in metrics.get("agents", {}).items():
        print(f"  {agent}:")
        print(f"    Computations: {data.get('computation_count', 0)}")
        print(f"    Compute time: {data.get('total_compute_time_s', 0):.1f}s")
        print(f"    Avg time: {data.get('total_compute_time_s', 0) / max(data.get('computation_count', 1), 1):.2f}s")

    print("\nBy site:")
    for site, count in totals.get("by_site", {}).items():
        print(f"  {site}: {count} computations")

    print("=" * 60)


def main():
    parser = argparse.ArgumentParser(
        description="Visualize computation metrics from a SPLASH campaign",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    python scripts/visualize_metrics.py campaigns/metrics-unknown.json
    python scripts/visualize_metrics.py campaigns/metrics-*.json -o timeline.png
    python scripts/visualize_metrics.py campaigns/metrics-*.json --summary-only
""",
    )
    parser.add_argument(
        "metrics_file",
        help="Path to metrics JSON file",
    )
    parser.add_argument(
        "-o", "--output",
        help="Save plot to file instead of displaying",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Print summary only, no plot",
    )

    args = parser.parse_args()

    # Load metrics
    metrics = load_metrics(args.metrics_file)

    # Print summary
    print_summary(metrics)

    # Generate plot unless summary-only
    if not args.summary_only:
        plot_timeline(metrics, args.output)


if __name__ == "__main__":
    main()
