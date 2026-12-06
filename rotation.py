"""Revolution counting from shoulder keypoints. Shared by compute_features.py
and plot_rotation.py so both count turns the same way.

Signal: signed shoulder width (right shoulder x - left shoulder x), divided by
the spin's median torso length. It swings positive (facing the camera) to
negative (back to the camera) once per revolution.
"""

import math
import os
import statistics

import psycopg
from dotenv import load_dotenv

# Bump this whenever the counting method or its settings change, so stored
# features and evaluations can be traced to the method that produced them.
VERSION = "rev-v2"

# Settings, calibrated on the first 11 labeled spins (see README):
#   rev-v1: 5-frame median, hysteresis 0.2  -> mean error 1.36 revolutions
#   rev-v2: 0.23 s median, hysteresis 0.1   -> mean error 1.00 (also 1.00 in
#           leave-one-out testing). Shoulders only: adding the hip line was worse.
SMOOTHING_SECONDS = 0.23  # median filter width; 7 frames at 30 fps
HYSTERESIS = 0.1          # in torso lengths: a swing must pass +/- this to count


def smoothing_frames(fps):
    """Smoothing width in frames for this frame rate (odd, at least 1), so a
    60 fps clip is smoothed over the same time span as a 30 fps one."""
    n = max(1, round(SMOOTHING_SECONDS * fps))
    return n if n % 2 else n + 1

QUERY = """
select s.id, split_part(v.file_url, '/', 2) as file, s.spin_type, s.start_frame, s.end_frame,
       v.fps, v.width, v.height, v.clip_quality, cl.true_revolutions,
       f.frame_no,
       max(k.x) filter (where k.joint = 'left_shoulder')  as lsx,
       max(k.y) filter (where k.joint = 'left_shoulder')  as lsy,
       max(k.x) filter (where k.joint = 'right_shoulder') as rsx,
       max(k.y) filter (where k.joint = 'right_shoulder') as rsy,
       max(k.x) filter (where k.joint = 'left_hip')       as lhx,
       max(k.y) filter (where k.joint = 'left_hip')       as lhy,
       max(k.x) filter (where k.joint = 'right_hip')      as rhx,
       max(k.y) filter (where k.joint = 'right_hip')      as rhy
from spins s
join videos v on v.id = s.video_id
left join coach_labels cl on cl.spin_id = s.id
join frames f on f.spin_id = s.id and f.frame_no between s.start_frame and s.end_frame
left join keypoints k on k.frame_id = f.id
where %(spin_id)s::bigint is null or s.id = %(spin_id)s::bigint
group by s.id, v.id, cl.spin_id, f.frame_no
order by s.id, f.frame_no
"""
SPIN_COLUMNS = ["id", "file", "spin_type", "start_frame", "end_frame",
                "fps", "width", "height", "clip_quality", "true_revolutions"]


def load_spins(spin_id=None):
    """Each spin with its frames (inside the window) and shoulder/hip positions."""
    load_dotenv(".env")
    spins = {}
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        cur = conn.execute(QUERY, {"spin_id": spin_id})
        cols = [d.name for d in cur.description]
        for row in cur:
            r = dict(zip(cols, row))
            spin = spins.setdefault(r["id"], {k: r[k] for k in SPIN_COLUMNS} | {"frames": []})
            spin["frames"].append(r)
    return list(spins.values())


def signed_width(spin):
    """[(frame_no, signed width in torso lengths or None if no pose)]."""
    W, H = spin["width"], spin["height"]
    raw, torsos = [], []
    for f in spin["frames"]:
        if f["lsx"] is None:
            raw.append((f["frame_no"], None))
            continue
        dx = (f["rsx"] - f["lsx"]) * W
        sx, sy = (f["lsx"] + f["rsx"]) / 2 * W, (f["lsy"] + f["rsy"]) / 2 * H
        hx, hy = (f["lhx"] + f["rhx"]) / 2 * W, (f["lhy"] + f["rhy"]) / 2 * H
        torsos.append(math.dist((sx, sy), (hx, hy)))
        raw.append((f["frame_no"], dx))
    # The spin's median torso, not each frame's: folded positions shrink it on screen.
    scale = statistics.median(torsos) if torsos else 1
    return [(n, None if dx is None else dx / scale) for n, dx in raw]


def smooth(signal, width):
    """Rolling median over `width` frames, skipping frames with no pose."""
    if width <= 1:
        return signal
    values = [v for _, v in signal]
    half = width // 2
    out = []
    for i, (n, v) in enumerate(signal):
        if v is None:
            out.append((n, None))
            continue
        nearby = [x for x in values[max(0, i - half): i + half + 1] if x is not None]
        out.append((n, statistics.median(nearby)))
    return out


def count_turns(signal, hysteresis=HYSTERESIS):
    """Frames where the signal swings from clearly negative to clearly positive:
    one per revolution. Gaps (no pose) keep the last state."""
    turns, state = [], None
    for n, v in signal:
        if v is None:
            continue
        if v > hysteresis:
            if state == "neg":
                turns.append(n)
            state = "pos"
        elif v < -hysteresis:
            state = "neg"
    return turns


def revolutions(spin):
    """Counted revolutions, average speed (rpm, None if no turns) and turn frames."""
    turns = count_turns(smooth(signed_width(spin), smoothing_frames(spin["fps"])))
    seconds = (spin["end_frame"] - spin["start_frame"] + 1) / spin["fps"]
    rpm = len(turns) / seconds * 60 if turns else None
    return len(turns), rpm, turns
