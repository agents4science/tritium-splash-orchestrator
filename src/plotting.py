"""Plotting utilities for Beck campaign visualization.

Provides functions to visualize:
- Pareto fronts (multi-objective trade-offs)
- Optimization progress over cycles
- Species distribution comparisons
- Backend comparison plots

Usage:
    python -m src.plotting campaigns/campaign-*.json
    python -m src.plotting --compare surrogate.json mace.json
"""

import json
import sys
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.ticker import MaxNLocator
import numpy as np


def load_campaign(path: str | Path) -> dict:
    """Load campaign JSON file."""
    with open(path) as f:
        return json.load(f)


def plot_pareto_front(campaign: dict, ax: plt.Axes | None = None, label: str = "") -> plt.Axes:
    """Plot the Pareto front from a campaign.

    Shows TBR vs Heat Transport, with marker size indicating neutron shielding.
    """
    if ax is None:
        fig, ax = plt.subplots(figsize=(8, 6))

    # Always use history to show all cycles, not just Pareto-optimal
    history = campaign.get("history", [])
    pareto = [
        {
            "scores": h.get("result", {}).get("outputs", {}),
            "cycle": h.get("iteration", i+1)
        }
        for i, h in enumerate(history)
    ]
    if not pareto:
        pareto = campaign.get("pareto_front", [])

    tbr = []
    heat = []
    leakage = []
    cycles = []

    for point in pareto:
        scores = point.get("scores", point)
        tbr.append(scores.get("tritium_production", scores.get("tbr", 1.0)))
        heat.append(scores.get("heat_transport", scores.get("heat_transport_efficiency", 0.7)))
        leakage.append(scores.get("neutron_shielding", scores.get("neutron_leakage", 0.07)))
        cycles.append(point.get("cycle", point.get("iteration", len(cycles)+1)))

    # Identify Pareto-optimal points (not dominated by any other point)
    # For maximizing both TBR and heat transport
    pareto_mask = []
    for i, (t, h) in enumerate(zip(tbr, heat)):
        dominated = False
        for j, (t2, h2) in enumerate(zip(tbr, heat)):
            if i != j and t2 >= t and h2 >= h and (t2 > t or h2 > h):
                dominated = True
                break
        pareto_mask.append(not dominated)

    # Keep the original scale through 0.1 and leave higher-leakage points visible.
    sizes = [50 + 200 * max(0.1 - value, 0) / 0.1 for value in leakage]

    # Plot non-Pareto points in light blue
    non_pareto_tbr = [t for t, p in zip(tbr, pareto_mask) if not p]
    non_pareto_heat = [h for h, p in zip(heat, pareto_mask) if not p]
    non_pareto_sizes = [s for s, p in zip(sizes, pareto_mask) if not p]
    if non_pareto_tbr:
        ax.scatter(non_pareto_tbr, non_pareto_heat, s=non_pareto_sizes, alpha=0.5,
                   color='lightsteelblue', edgecolor='steelblue', linewidth=1)

    # Plot Pareto-optimal points in orange with star marker
    pareto_tbr = [t for t, p in zip(tbr, pareto_mask) if p]
    pareto_heat = [h for h, p in zip(heat, pareto_mask) if p]
    pareto_sizes = [s * 1.5 for s, p in zip(sizes, pareto_mask) if p]
    if pareto_tbr:
        ax.scatter(pareto_tbr, pareto_heat, s=pareto_sizes, alpha=0.9,
                   color='darkorange', edgecolor='red', linewidth=2, marker='*',
                   label='Pareto optimal')

    # Add cycle annotations with alternating offsets to avoid overlap
    offsets = [(5, 5), (-15, -10), (5, -10), (-15, 5), (5, 5)]
    for i, (x, y, c) in enumerate(zip(tbr, heat, cycles)):
        offset = offsets[i % len(offsets)]
        ax.annotate(f"C{c}", (x, y), textcoords="offset points", xytext=offset, fontsize=9, fontweight='bold')

    ax.set_xlabel("Tritium Breeding Ratio (TBR)")
    ax.set_ylabel("Heat Transport Efficiency")
    ax.set_title("Pareto Front: TBR vs Heat Transport\n(larger markers indicate lower leakage)")
    ax.axvline(x=1.0, color='r', linestyle='--', alpha=0.5, label="TBR = 1.0 (self-sufficient)")
    ax.grid(True, alpha=0.3)

    # Add margin to show all points
    if heat:
        y_margin = (max(heat) - min(heat)) * 0.15 or 0.01
        ax.set_ylim(min(heat) - y_margin, max(heat) + y_margin)

    return ax


def plot_optimization_progress(campaign: dict, ax: plt.Axes | None = None) -> plt.Axes:
    """Plot optimization metrics over cycles."""
    if ax is None:
        fig, ax = plt.subplots(figsize=(10, 6))

    history = campaign.get("history", [])

    cycles = []
    tbr = []
    heat = []
    t2_yield = []

    for h in history:
        cycles.append(h.get("iteration", len(cycles)+1))
        outputs = h.get("result", {}).get("outputs", {})
        tbr.append(outputs.get("tbr", 1.0))
        heat.append(outputs.get("heat_transport_efficiency", 0.7))
        t2_yield.append(outputs.get("t2_yield", 0.5))

    ax.plot(cycles, tbr, 'o-', label="TBR", linewidth=2, markersize=8)
    ax.plot(cycles, heat, 's-', label="Heat Transport", linewidth=2, markersize=8)
    ax.plot(cycles, t2_yield, '^-', label="T2 Yield", linewidth=2, markersize=8)

    ax.axhline(y=1.0, color='r', linestyle='--', alpha=0.5, label="TBR = 1.0")
    ax.axhline(y=0.85, color='g', linestyle='--', alpha=0.5, label="T2 threshold")

    ax.set_xlabel("Cycle")
    ax.set_ylabel("Metric Value")
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_title(f"Optimization Progress - Campaign {campaign.get('id', 'Unknown')[:8]}")
    ax.legend(loc="best")
    ax.grid(True, alpha=0.3)
    ax.set_xticks(cycles)

    return ax


def plot_species_distribution(campaign: dict, cycle: int = -1, ax: plt.Axes | None = None) -> plt.Axes:
    """Plot tritium species distribution for a specific cycle."""
    if ax is None:
        fig, ax = plt.subplots(figsize=(8, 6))

    history = campaign.get("history", [])
    if not history:
        return ax

    h = history[cycle]
    stage_results = h.get("result", {}).get("stage_results", {})

    # Get before (chemistry) and after (additives) distributions
    chem = stage_results.get("chemistry", {}).get("outputs", {})
    add = stage_results.get("additives", {}).get("outputs", {})

    species_before = chem.get("species_distribution", {})
    species_after = add.get("species_distribution", species_before)

    species_names = ["T2", "TF", "T+", "T0"]
    before = [species_before.get(s, 0) for s in species_names]
    after = [species_after.get(s, 0) for s in species_names]

    x = np.arange(len(species_names))
    width = 0.35

    bars1 = ax.bar(x - width/2, before, width, label="Before Be additive", color='steelblue')
    bars2 = ax.bar(x + width/2, after, width, label="After Be additive", color='darkorange')

    ax.set_xlabel("Tritium Species")
    ax.set_ylabel("Fraction")
    ax.set_title(f"Species Distribution - Cycle {h.get('iteration', cycle+1)}")
    ax.set_xticks(x)
    ax.set_xticklabels(species_names)
    ax.legend()
    ax.set_ylim(0, 1.0)
    ax.grid(True, alpha=0.3, axis='y')

    # Add value labels
    for bar in bars1:
        height = bar.get_height()
        if height > 0.02:
            ax.annotate(f'{height:.1%}', xy=(bar.get_x() + bar.get_width()/2, height),
                       xytext=(0, 3), textcoords="offset points", ha='center', fontsize=8)
    for bar in bars2:
        height = bar.get_height()
        if height > 0.02:
            ax.annotate(f'{height:.1%}', xy=(bar.get_x() + bar.get_width()/2, height),
                       xytext=(0, 3), textcoords="offset points", ha='center', fontsize=8)

    return ax


def plot_backend_comparison(campaigns: list[dict], labels: list[str], save_path: str | None = None):
    """Create a multi-panel comparison of different backend runs."""
    fig, axes = plt.subplots(2, 2, figsize=(14, 10))

    colors = plt.cm.tab10(np.linspace(0, 1, len(campaigns)))

    # Panel 1: Pareto fronts overlaid
    ax1 = axes[0, 0]
    for camp, label, color in zip(campaigns, labels, colors):
        pareto = camp.get("pareto_front", [])
        if not pareto:
            pareto = [{"scores": h.get("result", {}).get("outputs", {})}
                     for h in camp.get("history", [])]

        tbr = [p.get("scores", p).get("tritium_production", p.get("scores", p).get("tbr", 1.0)) for p in pareto]
        heat = [p.get("scores", p).get("heat_transport", p.get("scores", p).get("heat_transport_efficiency", 0.7)) for p in pareto]

        ax1.scatter(tbr, heat, s=100, alpha=0.7, label=label, color=color)

    ax1.axvline(x=1.0, color='r', linestyle='--', alpha=0.5)
    ax1.set_xlabel("TBR")
    ax1.set_ylabel("Heat Transport")
    ax1.set_title("Pareto Front Comparison")
    ax1.legend()
    ax1.grid(True, alpha=0.3)

    # Panel 2: T2 yield over cycles
    ax2 = axes[0, 1]
    linestyles = ['-', '--', ':']
    markers = ['o', 's', '^']
    for idx, (camp, label, color) in enumerate(zip(campaigns, labels, colors)):
        history = camp.get("history", [])
        cycles = [h.get("iteration", i+1) for i, h in enumerate(history)]
        t2 = []
        for h in history:
            add_out = h.get("result", {}).get("stage_results", {}).get("additives", {}).get("outputs", {})
            t2.append(add_out.get("improved_t2_yield", add_out.get("t2_yield", 0.5)))
        ls = linestyles[idx % len(linestyles)]
        mk = markers[idx % len(markers)]
        ax2.plot(cycles, t2, f'{mk}{ls}', label=label, color=color, linewidth=2, markersize=8)

    ax2.axhline(y=0.85, color='g', linestyle='--', alpha=0.5, label="Threshold")
    ax2.set_xlabel("Cycle")
    ax2.set_ylabel("T2 Yield (after additives)")
    ax2.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax2.set_title("T2 Yield Progress")
    ax2.legend()
    ax2.grid(True, alpha=0.3)

    # Panel 3: Species distribution comparison (last cycle)
    ax3 = axes[1, 0]
    species_names = ["T2", "TF", "T+", "T0"]
    x = np.arange(len(species_names))
    width = 0.8 / len(campaigns)

    for i, (camp, label, color) in enumerate(zip(campaigns, labels, colors)):
        history = camp.get("history", [])
        if history:
            add_out = history[-1].get("result", {}).get("stage_results", {}).get("additives", {}).get("outputs", {})
            species = add_out.get("species_distribution", {})
            values = [species.get(s, 0) for s in species_names]
            ax3.bar(x + i*width - (len(campaigns)-1)*width/2, values, width, label=label, color=color)

    ax3.set_xlabel("Tritium Species")
    ax3.set_ylabel("Fraction")
    ax3.set_title("Final Species Distribution")
    ax3.set_xticks(x)
    ax3.set_xticklabels(species_names)
    ax3.legend()
    ax3.grid(True, alpha=0.3, axis='y')

    # Panel 4: Accuracy comparison
    ax4 = axes[1, 1]
    linestyles = ['-', '--', ':']
    markers = ['s', 'o', '^']
    for idx, (camp, label, color) in enumerate(zip(campaigns, labels, colors)):
        history = camp.get("history", [])
        cycles = [h.get("iteration", j+1) for j, h in enumerate(history)]
        accuracy = []
        for h in history:
            chem_out = h.get("result", {}).get("stage_results", {}).get("chemistry", {}).get("outputs", {})
            accuracy.append(chem_out.get("accuracy", 0.85))
        ls = linestyles[idx % len(linestyles)]
        mk = markers[idx % len(markers)]
        ax4.plot(cycles, accuracy, f'{mk}{ls}', label=label, color=color, linewidth=2, markersize=8)

    ax4.axhline(y=0.95, color='r', linestyle='--', alpha=0.5, label="DFT threshold")
    ax4.set_xlabel("Cycle")
    ax4.set_ylabel("DFT/ML Accuracy")
    ax4.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax4.set_title("Chemistry Accuracy Over Cycles")
    ax4.legend()
    ax4.grid(True, alpha=0.3)
    ax4.set_ylim(0.8, 1.0)

    plt.tight_layout()

    if save_path:
        plt.savefig(save_path, dpi=150, bbox_inches='tight')
        print(f"Saved comparison plot to {save_path}")

    return fig


def plot_single_campaign(campaign: dict, save_path: str | None = None):
    """Create a comprehensive visualization for a single campaign."""
    fig, axes = plt.subplots(2, 2, figsize=(14, 10))

    # Panel 1: Pareto front
    plot_pareto_front(campaign, axes[0, 0])

    # Panel 2: Optimization progress
    plot_optimization_progress(campaign, axes[0, 1])

    # Panel 3: Species distribution (first cycle)
    if campaign.get("history"):
        plot_species_distribution(campaign, 0, axes[1, 0])
        axes[1, 0].set_title("Species Distribution - Cycle 1")

    # Panel 4: Species distribution (last cycle)
    if campaign.get("history") and len(campaign["history"]) > 1:
        plot_species_distribution(campaign, -1, axes[1, 1])
        axes[1, 1].set_title(f"Species Distribution - Cycle {len(campaign['history'])}")

    plt.suptitle(f"Campaign {campaign.get('id', 'Unknown')[:8]} - {campaign.get('status', 'unknown').upper()}",
                 fontsize=14, fontweight='bold')
    plt.tight_layout()

    if save_path:
        plt.savefig(save_path, dpi=150, bbox_inches='tight')
        print(f"Saved plot to {save_path}")

    return fig


def main():
    """CLI entry point for plotting."""
    import argparse

    parser = argparse.ArgumentParser(description="Plot Beck campaign results")
    parser.add_argument("campaigns", nargs="+", help="Campaign JSON files to plot")
    parser.add_argument("--compare", action="store_true", help="Compare multiple campaigns")
    parser.add_argument("--labels", nargs="+", help="Labels for comparison")
    parser.add_argument("-o", "--output", help="Output file path (PNG/PDF)")
    parser.add_argument("--show", action="store_true", help="Show plot interactively")

    args = parser.parse_args()

    campaigns = [load_campaign(p) for p in args.campaigns]

    if args.compare or len(campaigns) > 1:
        labels = args.labels or [Path(p).stem for p in args.campaigns]
        fig = plot_backend_comparison(campaigns, labels, args.output)
    else:
        fig = plot_single_campaign(campaigns[0], args.output)

    if args.show:
        plt.show()
    elif not args.output:
        # Default: save to campaigns/plots/
        plots_dir = Path("campaigns/plots")
        plots_dir.mkdir(exist_ok=True)
        if len(campaigns) == 1:
            out = plots_dir / f"{campaigns[0].get('id', 'campaign')[:8]}.png"
        else:
            out = plots_dir / "comparison.png"
        plt.savefig(out, dpi=150, bbox_inches='tight')
        print(f"Saved plot to {out}")


if __name__ == "__main__":
    main()
