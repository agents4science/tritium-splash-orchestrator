#!/usr/bin/env python3
"""Generate the SPLASH comprehensive architecture figure.

Recreates the hand-drawn campaign-loop diagram (VISTA-UI / VISTA-Backend /
Coordinator / Exp. Generation / Evaluator / parallel inner flows) and extends
it with the documented architecture structures: the inner-loop hub-and-spoke
(Docs/architecture.md), the execution backends (local executor, Globus
Compute, Genesis Runner MCP), the pluggable physics codes per service, and
the MLP composition pipeline.

Outputs (written next to this script):
    splash-architecture-diagram.pdf   vector, exact 157 x 125 mm page
    splash-architecture-diagram.png   300 dpi raster

Usage:
    python3 Docs/splash-architecture-diagram.py                # regenerate outputs
    python3 Docs/splash-architecture-diagram.py --debug        # 10 mm grid + overflow report
    python3 Docs/splash-architecture-diagram.py --review DIR   # extra 150 dpi review PNG
    python3 Docs/splash-architecture-diagram.py --baseline P   # also render the faithful
                                                               # remake of the original sketch
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Arc, Ellipse, FancyArrowPatch, Rectangle

matplotlib.use("Agg")
matplotlib.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.sans-serif": ["Helvetica", "Arial"],
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "text.color": "black",
    }
)

MM = 1 / 25.4
PAGE_W, PAGE_H = 180.0, 140.0  # mm; data units == printed mm

FS = {"name": 8.0, "sub": 7.0, "note": 6.0, "fine": 5.5, "micro": 5.0}
LW = {"main": 0.9, "fine": 0.5, "heavy": 2.0}
GRAY = "0.35"
FILL_BAND = "#EFEFEF"
FILL_SUBSTRATE = "#F7F7F7"
FILL_BUS = "#E4E4E4"

# (text artist, containing rect in data coords) pairs for --debug overflow checks
_CHECKS: list[tuple] = []


def new_canvas(x0=0.0, y0=0.0, x1=PAGE_W, y1=PAGE_H):
    fig = plt.figure(figsize=((x1 - x0) * MM, (y1 - y0) * MM))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("equal")
    ax.axis("off")
    return fig, ax


def txt(ax, x, y, s, fs, color="black", ha="center", va="center", rotation=0,
        style="normal", weight="normal", ls=1.15, zorder=5, bbox_rect=None):
    t = ax.text(x, y, s, fontsize=fs, color=color, ha=ha, va=va,
                rotation=rotation, fontstyle=style, fontweight=weight,
                linespacing=ls, zorder=zorder)
    if bbox_rect is not None:
        _CHECKS.append((t, bbox_rect))
    return t


def box(ax, x, y, w, h, title=None, sub=None, title_fs=FS["name"],
        sub_fs=FS["fine"], lw=LW["main"], fc="white", ec="black",
        linestyle="-", zorder=2, sub_color=GRAY):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec,
                           linewidth=lw, linestyle=linestyle, zorder=zorder))
    rect = (x, y, w, h)
    cx = x + w / 2
    if title and sub:
        txt(ax, cx, y + h * 0.62, title, title_fs, bbox_rect=rect, zorder=zorder + 2)
        txt(ax, cx, y + h * 0.27, sub, sub_fs, color=sub_color, bbox_rect=rect,
            zorder=zorder + 2)
    elif title:
        txt(ax, cx, y + h / 2, title, title_fs, bbox_rect=rect, zorder=zorder + 2)
    return rect


def band(ax, x, y, w, h, fc, label=None, label_xy=None, zorder=0):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=fc, edgecolor="none",
                           zorder=zorder))
    if label:
        lx, ly = label_xy if label_xy else (x + 1.5, y + 0.8)
        txt(ax, lx, ly, label, FS["note"], color=GRAY, ha="left", va="bottom",
            zorder=zorder + 1)


def arrow(ax, p1, p2, lw=LW["main"], ms=7, style="-|>", color="black",
          linestyle="-", zorder=3):
    ax.add_patch(FancyArrowPatch(p1, p2, arrowstyle=style, mutation_scale=ms,
                                 linewidth=lw, color=color, linestyle=linestyle,
                                 shrinkA=0, shrinkB=0, zorder=zorder,
                                 joinstyle="miter", capstyle="butt"))


def polyline(ax, pts, lw=LW["main"], color="black", zorder=3, linestyle="-"):
    xs, ys = zip(*pts)
    ax.add_line(Line2D(xs, ys, linewidth=lw, color=color, zorder=zorder,
                       linestyle=linestyle, solid_joinstyle="miter",
                       solid_capstyle="butt"))


def elbow(ax, pts, lw=LW["main"], ms=7, color="black", zorder=3):
    """Orthogonal polyline whose final segment carries the arrowhead."""
    if len(pts) > 2:
        polyline(ax, pts[:-1], lw=lw, color=color, zorder=zorder)
    arrow(ax, pts[-2], pts[-1], lw=lw, ms=ms, color=color, zorder=zorder)


def cylinder(ax, cx, cy_bottom, w, h, lw=LW["fine"], zorder=4):
    """Standard datastore symbol: body, bottom arc, full top ellipse."""
    rx, ry = w / 2, w / 6.5
    top = cy_bottom + h
    ax.add_line(Line2D([cx - rx, cx - rx], [cy_bottom, top], lw=lw, color="black",
                       zorder=zorder))
    ax.add_line(Line2D([cx + rx, cx + rx], [cy_bottom, top], lw=lw, color="black",
                       zorder=zorder))
    ax.add_patch(Arc((cx, cy_bottom), w, 2 * ry, theta1=180, theta2=360,
                     lw=lw, color="black", zorder=zorder))
    ax.add_patch(Ellipse((cx, top), w, 2 * ry, facecolor="white",
                         edgecolor="black", lw=lw, zorder=zorder))


def monitor(ax, cx, cy_bottom, w, h, lw=LW["fine"], zorder=4):
    """Minimal monitor pictogram: bezel, screen, stand — no interior imagery."""
    stand_h, base_w = h * 0.14, w * 0.5
    ax.add_line(Line2D([cx - base_w / 2, cx + base_w / 2],
                       [cy_bottom, cy_bottom], lw=lw, color="black", zorder=zorder))
    ax.add_line(Line2D([cx, cx], [cy_bottom, cy_bottom + stand_h], lw=lw,
                       color="black", zorder=zorder))
    bezel_y = cy_bottom + stand_h
    bezel_h = h - stand_h
    ax.add_patch(Rectangle((cx - w / 2, bezel_y), w, bezel_h, facecolor="white",
                           edgecolor="black", lw=lw, zorder=zorder))
    pad = w * 0.07
    ax.add_patch(Rectangle((cx - w / 2 + pad, bezel_y + pad), w - 2 * pad,
                           bezel_h - 2 * pad, facecolor="white",
                           edgecolor="black", lw=lw * 0.9, zorder=zorder))


def flow_glyph(ax, x, y, w=12.0, h=14.0, lw=LW["fine"], zorder=2):
    """Inner-flow pictogram: three stacked steps with a cyclic return edge."""
    ax.add_patch(Rectangle((x, y), w, h, facecolor="white", edgecolor="black",
                           lw=lw, zorder=zorder))
    sq_w, sq_h, gap = 5.0, 2.8, 1.35
    sx = x + w / 2 - sq_w / 2 + 1.0
    total = 3 * sq_h + 2 * gap
    sy0 = y + (h - total) / 2
    tops = []
    for i in range(3):
        by = sy0 + (2 - i) * (sq_h + gap)
        tops.append(by)
        ax.add_patch(Rectangle((sx, by), sq_w, sq_h, facecolor="white",
                               edgecolor="black", lw=lw, zorder=zorder + 1))
    cx = sx + sq_w / 2
    for i in range(2):
        arrow(ax, (cx, tops[i]), (cx, tops[i] - gap + 0.05), lw=lw, ms=3,
              zorder=zorder + 1)
    # return edge: bottom step -> left channel -> top step
    lx = x + 1.2
    polyline(ax, [(sx, sy0 + sq_h / 2), (lx, sy0 + sq_h / 2),
                  (lx, tops[0] + sq_h / 2)], lw=lw, zorder=zorder + 1)
    arrow(ax, (lx, tops[0] + sq_h / 2), (sx, tops[0] + sq_h / 2), lw=lw, ms=3,
          zorder=zorder + 1)


def zoom_lines(ax, p_top, p_bot, q_top, q_bot):
    for p, q in ((p_top, q_top), (p_bot, q_bot)):
        polyline(ax, [p, q], lw=0.6, color="0.3", linestyle=(0, (2, 1.4)),
                 zorder=1)


# ---------------------------------------------------------------------------
# Extended figure
# ---------------------------------------------------------------------------

def draw_extended(ax):
    # --- Layer 1: VISTA steering -------------------------------------------
    r = box(ax, 8, 116, 44, 16)
    monitor(ax, 18, 118.5, 12, 11)
    txt(ax, 37, 126.5, "VISTA-UI", FS["name"], bbox_rect=r)
    txt(ax, 37, 122.5, "campaign monitoring UI", FS["fine"], color=GRAY, bbox_rect=r)

    r = box(ax, 94, 116, 52, 16)
    cylinder(ax, 136, 120.5, 10, 7.2)
    txt(ax, 112, 126.5, "VISTA-Backend", FS["name"], bbox_rect=r)
    txt(ax, 112, 122.5, "stub | responses API", FS["fine"], color=GRAY, bbox_rect=r)

    arrow(ax, (52, 124), (94, 124), lw=LW["heavy"], ms=14, style="<|-|>")

    # --- Layer 2: Academy campaign band ------------------------------------
    band(ax, 8, 78, 138, 32, FILL_BAND,
         label="ACADEMY CAMPAIGN LAYER — OUTER LOOP", label_xy=(9.5, 78.4))
    box(ax, 14, 95, 36, 12, title="Academy\nCoordinator")
    box(ax, 100, 95, 40, 12, title="Academy\nExp. Generation")
    box(ax, 14, 81, 36, 11, title="Academy\nEvaluator")

    arrow(ax, (22, 116), (22, 107))
    txt(ax, 24.5, 111.5, "initial query\n[search space]", FS["note"],
        ha="left")
    arrow(ax, (42, 107), (42, 116))
    txt(ax, 44.5, 111.5, "results /\nmonitoring", FS["note"], ha="left")

    arrow(ax, (110, 107), (110, 116))
    arrow(ax, (118, 116), (118, 107))
    txt(ax, 120.5, 111.5, "identify target\nparameters", FS["note"], ha="left")

    arrow(ax, (50, 101), (100, 101))
    txt(ax, 75, 102.6, "generate_and_launch(search space, history, N)",
        FS["fine"], color=GRAY, style="italic", va="bottom")

    arrow(ax, (32, 92), (32, 95))
    txt(ax, 34.5, 93.5, "decision: continue | converge", FS["fine"], color=GRAY,
        ha="left")

    # --- Layer 3: execution backends ---------------------------------------
    band(ax, 8, 54, 138, 20, FILL_BAND,
         label="FLOWRUNNERCLIENT — EXECUTION BACKENDS", label_xy=(9.5, 54.6))
    box(ax, 12, 57, 40, 11, title="LocalExecutor",
        sub="in-process persistent agent stacks", title_fs=FS["sub"])
    box(ax, 58, 57, 40, 11, title="Globus Compute",
        sub="remote HPC endpoints", title_fs=FS["sub"])
    box(ax, 104, 57, 40, 11, title="MCPGenesisRunner",
        sub="Slurm jobs via Genesis Runner MCP", title_fs=FS["sub"])

    # ExpGen -> distribution rail -> runner boxes
    polyline(ax, [(120, 95), (120, 71), (32, 71)])
    polyline(ax, [(120, 71), (124, 71)])
    for x in (32, 78, 124):
        arrow(ax, (x, 71), (x, 68), ms=6)
    txt(ax, 55, 71.8, "submit_flow(params) × N", FS["fine"], color=GRAY,
        va="bottom")

    # --- Launch rail into the parallel flows --------------------------------
    for x in (32, 78, 124):
        polyline(ax, [(x, 57), (x, 53)])
    polyline(ax, [(18, 53), (124, 53)])
    for cx in (18, 32, 46, 68):
        arrow(ax, (cx, 53), (cx, 38.4), ms=6)
    txt(ax, 98, 50.8, "launch N parallel inner flows", FS["note"], color=GRAY)

    # parallel inner-flow glyphs
    for gx in (12, 26, 40, 62):
        flow_glyph(ax, gx, 24)
    txt(ax, 55.5, 31, ". . .", FS["name"])

    # results return rail: glyph bottoms -> collector -> left margin -> Evaluator
    for cx in (18, 32, 46, 68):
        polyline(ax, [(cx, 24), (cx, 22)])
    elbow(ax, [(68, 22), (4.5, 22), (4.5, 86.5), (14, 86.5)])
    txt(ax, 2.7, 57, "per-flow results", FS["note"], color=GRAY, rotation=90)

    # magnified inner-flow panel
    box(ax, 80, 16, 50, 33, lw=LW["main"])
    txt(ax, 82, 47.2, "INNER FLOW (DETAIL)", FS["note"], color=GRAY, ha="left")
    box(ax, 93, 40, 24, 5.5, title="OrchestratorAgent", title_fs=6.5)
    box(ax, 83, 29.5, 12.5, 7, title="Quantum", sub="PySCF",
        title_fs=FS["note"], sub_fs=FS["micro"])
    box(ax, 97, 29.5, 16, 7, title="Neutronics", sub="OpenMC | SHIFT",
        title_fs=FS["note"], sub_fs=FS["micro"])
    box(ax, 114.5, 29.5, 14.5, 7, title="Chemistry", sub="MACE",
        title_fs=FS["note"], sub_fs=FS["micro"])
    box(ax, 93, 20.5, 24, 6, title="DataAgent", sub="Materials Project API",
        title_fs=FS["note"], sub_fs=FS["micro"])
    for p, q in [((98, 40), (89.25, 36.5)), ((105, 40), (105, 36.5)),
                 ((112, 40), (121.75, 36.5))]:
        arrow(ax, p, q, lw=LW["fine"], ms=5)
    for p, q in [((89.25, 29.5), (99, 26.5)), ((105, 29.5), (105, 26.5)),
                 ((121.75, 29.5), (111, 26.5))]:
        arrow(ax, p, q, lw=LW["fine"], ms=5)
    # DataAgent feedback to Orchestrator, routed around the Quantum box
    elbow(ax, [(93, 23.5), (81.5, 23.5), (81.5, 42.75), (93, 42.75)],
          lw=LW["fine"], ms=5)
    txt(ax, 105, 18, "surrogate backend available for every service",
        FS["micro"], color=GRAY)

    zoom_lines(ax, (74, 38), (74, 24), (80, 49), (80, 16))

    # chemistry blow-up: the MLP pipeline
    box(ax, 133.5, 16, 19, 33, lw=LW["main"])
    txt(ax, 143, 47.5, "CHEMISTRY", FS["fine"], color=GRAY)
    txt(ax, 143, 45.7, "MLP PIPELINE", FS["fine"], color=GRAY)
    chain = [("DFT", "CP2K | VASP"), ("MLFF", "MACE fine-tune"),
             ("MD", "LAMMPS | OpenMM"), ("Δ corr.", "MP2 | ORNL")]
    cy = 38.7
    for i, (name, codes) in enumerate(chain):
        box(ax, 135, cy, 16, 5.5, title=name, sub=codes, title_fs=FS["note"],
            sub_fs=FS["micro"])
        if i < 3:
            arrow(ax, (143, cy), (143, cy - 1.8), lw=LW["fine"], ms=5)
        cy -= 7.3

    zoom_lines(ax, (129, 36.5), (129, 29.5), (133.5, 49), (133.5, 16))


# ---------------------------------------------------------------------------
# Faithful remake of the original hand-drawn sketch (process artifact)
# ---------------------------------------------------------------------------

def draw_baseline(ax):
    r = box(ax, 12, 96, 44, 36)
    monitor(ax, 30, 101, 26, 22)
    txt(ax, 15.5, 114, "VISTA-UI", FS["name"], rotation=90, bbox_rect=r)

    r = box(ax, 88, 103, 54, 27)
    cylinder(ax, 115, 108, 12, 9)
    txt(ax, 115, 125, "VISTA-Backend", FS["name"], bbox_rect=r)

    arrow(ax, (56, 114), (88, 114), lw=LW["heavy"], ms=14, style="<|-|>")

    box(ax, 20, 65, 36, 14, title="Academy\nCoordinator")
    box(ax, 90, 65, 40, 14, title="Academy\nExp. Generation")
    box(ax, 20, 36, 36, 14, title="Academy\nEvaluator")

    arrow(ax, (26, 79), (26, 96))
    txt(ax, 24, 87.5, "Results/\nMonitoring", FS["note"], ha="right")
    arrow(ax, (40, 96), (40, 79))
    txt(ax, 42, 87.5, "Initial Query\n[Search Space]", FS["note"], ha="left")

    arrow(ax, (104, 103), (104, 79))
    arrow(ax, (112, 79), (112, 103))
    txt(ax, 115, 91, "Identify Target param's", FS["note"], ha="left")

    arrow(ax, (56, 72), (90, 72))
    arrow(ax, (38, 50), (38, 65))

    polyline(ax, [(110, 65), (110, 58)])
    txt(ax, 112, 60.5, "Launch Flows w/ Genesis Runner", FS["note"], ha="left",
        va="bottom")
    glyph_cx = [65, 82, 99, 116, 137]
    polyline(ax, [(65, 58), (137, 58)])
    for cx in glyph_cx:
        arrow(ax, (cx, 58), (cx, 48.4), ms=6)
        flow_glyph(ax, cx - 7, 30, w=14, h=18)
        polyline(ax, [(cx, 30), (cx, 24)])
    txt(ax, 126.5, 39, ". . .", FS["name"])
    polyline(ax, [(28, 24), (137, 24)])
    elbow(ax, [(28, 24), (28, 36)])

    txt(ax, 153.5, 39, "w/ Genesis Runner", FS["note"], rotation=90)
    arrow(ax, (150, 39), (144.2, 39), ms=6)


# ---------------------------------------------------------------------------
# Debug helpers
# ---------------------------------------------------------------------------

def debug_grid(ax):
    (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
    for x in range(0, int(x1) + 1, 10):
        ax.add_line(Line2D([x, x], [y0, y1], lw=0.2, color="#66aaff",
                           zorder=10))
    for y in range(0, int(y1) + 1, 10):
        ax.add_line(Line2D([x0, x1], [y, y], lw=0.2, color="#66aaff",
                           zorder=10))


def report_overflows(fig, ax):
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    tol = fig.dpi / 25.4 * 0.4  # 0.4 mm tolerance in pixels
    bad = 0
    for t, (x, y, w, h) in _CHECKS:
        tb = t.get_window_extent(renderer)
        (x0, y0), (x1, y1) = ax.transData.transform([(x, y), (x + w, y + h)])
        if (tb.x0 < x0 - tol or tb.x1 > x1 + tol or tb.y0 < y0 - tol
                or tb.y1 > y1 + tol):
            bad += 1
            print(f"OVERFLOW: {t.get_text()[:40]!r} exceeds box "
                  f"({x:.1f},{y:.1f},{w:.1f},{h:.1f})")
    (vx0, vx1), (vy0, vy1) = ax.get_xlim(), ax.get_ylim()
    for t in ax.texts:
        tb = t.get_window_extent(renderer)
        (cx0, cy0), (cx1, cy1) = ax.transData.transform(
            [(vx0, vy0), (vx1, vy1)])
        if (tb.x0 < cx0 - tol or tb.x1 > cx1 + tol or tb.y0 < cy0 - tol
                or tb.y1 > cy1 + tol):
            bad += 1
            print(f"OFF-CANVAS: {t.get_text()[:40]!r}")
    print(f"overflow check: {bad} violation(s), {len(_CHECKS)} boxed texts")


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--review", metavar="DIR")
    ap.add_argument("--baseline", metavar="PATH")
    args = ap.parse_args()

    out_dir = Path(__file__).resolve().parent
    stem = "splash-architecture-diagram"

    if args.baseline:
        fig, ax = new_canvas()
        draw_baseline(ax)
        if args.debug:
            debug_grid(ax)
        fig.savefig(args.baseline, dpi=150, bbox_inches=None)
        plt.close(fig)
        print(f"wrote {args.baseline}")
        _CHECKS.clear()

    fig, ax = new_canvas(0, 11, 157, 136)
    draw_extended(ax)
    if args.debug:
        debug_grid(ax)
        report_overflows(fig, ax)
    if args.review:
        rp = Path(args.review) / f"{stem}-review.png"
        fig.savefig(rp, dpi=150, bbox_inches=None)
        print(f"wrote {rp}")
    if not args.debug:
        fig.savefig(out_dir / f"{stem}.pdf", bbox_inches=None)
        fig.savefig(out_dir / f"{stem}.png", dpi=300, bbox_inches=None)
        print(f"wrote {out_dir / (stem + '.pdf')}")
        print(f"wrote {out_dir / (stem + '.png')}")
    plt.close(fig)


if __name__ == "__main__":
    main()
