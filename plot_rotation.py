"""Plot the shoulder rotation signal for every spin, with the coach's revolution count.

Usage:
    .venv/bin/python plot_rotation.py

Reads keypoints from the database (only frames inside each spin's window),
counts turns the same way compute_features.py does (rotation.py), and saves
output/rotation.png. The line shows the smoothed signal that is counted.
Prints a table of coach count vs. detector count.
"""

import math
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from rotation import VERSION, count_turns, load_spins, signed_width, smooth, smoothing_frames

BLUE = "#2a78d6"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
GRID = "#e6e5e1"
SURFACE = "#fcfcfb"

def style(ax):
    ax.set_facecolor(SURFACE)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
    ax.tick_params(colors=INK_2, labelsize=8)


def main():
    spins = load_spins()
    cols = 3
    rows = math.ceil(len(spins) / cols)
    fig, axes = plt.subplots(rows, cols, figsize=(15, 3.1 * rows), facecolor=SURFACE)
    axes = axes.flatten()

    print(f"{'spin':>4}  {'file':22} {'type':12} {'quality':9} {'coach':>5} {'detector':>8} {'error':>6}")
    for ax, spin in zip(axes, spins):
        signal = smooth(signed_width(spin), smoothing_frames(spin["fps"]))
        turns = count_turns(signal)
        truth = spin["true_revolutions"]
        err = None if truth is None else len(turns) - truth

        xs = [n for n, v in signal]
        ys = [v if v is not None else float("nan") for n, v in signal]
        ax.axhline(0, color=MUTED, linewidth=0.8)
        ax.plot(xs, ys, color=BLUE, linewidth=1.2)
        for n in turns:
            ax.axvline(n, color=MUTED, linewidth=0.6, linestyle=":")
        ax.set_ylim(-1.2, 1.2)
        style(ax)

        verdict = "" if err is None else ("  ✓" if err == 0 else f"  (off by {err:+g})")
        ax.set_title(
            f"spin {spin['id']} · {spin['file'][:18]} · {spin['spin_type']}\n"
            f"coach {truth:g} · detector {len(turns)}{verdict}" if truth is not None else
            f"spin {spin['id']} · {spin['file'][:18]} · {spin['spin_type']}\n"
            f"no coach count · detector {len(turns)}",
            loc="left", color=INK, fontsize=9,
        )
        print(f"{spin['id']:>4}  {spin['file'][:22]:22} {spin['spin_type']:12} {str(spin['clip_quality']):9} "
              f"{'' if truth is None else f'{truth:g}':>5} {len(turns):>8} {'' if err is None else f'{err:+g}':>6}")

    for ax in axes[len(spins):]:
        ax.set_visible(False)
    fig.suptitle(f"Smoothed signed shoulder width (torso lengths) inside each spin window · dotted = detected turn · {VERSION}",
                 x=0.01, ha="left", color=INK, fontsize=11)
    fig.tight_layout()
    os.makedirs("output", exist_ok=True)
    fig.savefig("output/rotation.png", dpi=130)
    print("Saved output/rotation.png")


if __name__ == "__main__":
    main()
