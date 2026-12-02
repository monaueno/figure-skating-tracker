"""Plot shoulder-based rotation signals from extract_pose.py output.

Usage:
    .venv/bin/python plot_shoulders.py output/<video name>

Saves shoulder_angle.png in that folder and prints a rough revolution count.
"""

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

BLUE = "#2a78d6"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
GRID = "#e6e5e1"
SURFACE = "#fcfcfb"

# Signed width must swing past +/- this before a crossing counts, so jitter
# around zero (skater side-on to the camera) isn't counted as a turn.
HYSTERESIS = 0.2


def load(out_dir):
    joints = defaultdict(dict)
    with open(out_dir / "keypoints.csv") as f:
        for row in csv.DictReader(f):
            joints[int(row["frame_no"])][row["joint"]] = row
    return joints


def video_size(out_dir):
    cap = cv2.VideoCapture(str(out_dir / "annotated.mp4"))
    size = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    cap.release()
    return size, fps


def signals(joints, width, height):
    """Per frame: shoulder facing angle (deg) and signed shoulder width.

    Coordinates are normalized 0-1, so x and y are scaled back to pixels before
    measuring. MediaPipe's z is on roughly the same scale as x.
    """
    def px(row):
        return float(row["x"]) * width, float(row["y"]) * height

    frames, angle, sw = [], [], []
    for f in sorted(joints):
        j = joints[f]
        (lx, ly), (rx, ry) = px(j["left_shoulder"]), px(j["right_shoulder"])
        (lhx, lhy), (rhx, rhy) = px(j["left_hip"]), px(j["right_hip"])
        dx = rx - lx
        dz = (float(j["right_shoulder"]["z"]) - float(j["left_shoulder"]["z"])) * width

        # Torso length (shoulder midpoint to hip midpoint) makes the width
        # independent of how far the skater is from the camera.
        torso = math.dist(((lx + rx) / 2, (ly + ry) / 2), ((lhx + rhx) / 2, (lhy + rhy) / 2))

        frames.append(f)
        angle.append(math.degrees(math.atan2(dz, dx)))
        sw.append(dx / torso)
    return frames, angle, sw


def count_turns(frames, sw):
    """Count minus-to-plus swings of the signed width. One per revolution."""
    turns, state = [], None
    for f, v in zip(frames, sw):
        if v > HYSTERESIS:
            if state == "neg":
                turns.append(f)
            state = "pos"
        elif v < -HYSTERESIS:
            state = "neg"
    return turns


def style(ax):
    ax.set_facecolor(SURFACE)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
    ax.tick_params(colors=INK_2, labelsize=9)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dir", type=Path)
    args = parser.parse_args()

    (width, height), fps = video_size(args.out_dir)
    frames, angle, sw = signals(load(args.out_dir), width, height)
    turns = count_turns(frames, sw)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 6.5), sharex=True, facecolor=SURFACE)

    ax1.scatter(frames, angle, s=10, color=BLUE, linewidths=0)
    ax1.set_ylim(-180, 180)
    ax1.set_yticks([-180, -90, 0, 90, 180])
    ax1.set_ylabel("degrees", color=INK_2, fontsize=9)
    ax1.set_title("Shoulder facing angle (from x and z)", loc="left", color=INK, fontsize=11)

    ax2.axhline(0, color=MUTED, linewidth=1)
    ax2.plot(frames, sw, color=BLUE, linewidth=2)
    for f in turns:
        ax2.axvline(f, color=MUTED, linewidth=0.8, linestyle=":")
    ax2.set_ylabel("width / torso length", color=INK_2, fontsize=9)
    ax2.set_title(
        f"Signed shoulder width  (+ = right shoulder on image right; "
        f"dotted = completed turn, {len(turns)} total)",
        loc="left", color=INK, fontsize=11,
    )
    ax2.set_xlabel(f"frame  ({fps:.2f} fps)", color=INK_2, fontsize=9)

    for ax in (ax1, ax2):
        style(ax)
    fig.tight_layout()

    path = args.out_dir / "shoulder_angle.png"
    fig.savefig(path, dpi=150)
    print(f"Saved {path}")
    if turns:
        secs = (turns[-1] - turns[0]) / fps
        rate = (len(turns) - 1) / secs * 60 if secs else 0
        print(f"{len(turns)} turns detected, frames {turns[0]}-{turns[-1]}, about {rate:.0f} rpm")
        print("Turn frames:", turns)


if __name__ == "__main__":
    main()
