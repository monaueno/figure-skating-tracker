"""Per-frame body measurements for position detection, from the ISU definitions:

  camel:   free leg backwards with the knee higher than the hip level
  sit:     the upper part of the skating leg at least parallel to the ice
  upright: skating leg extended or slightly bent, not a camel
           (layback, Biellmann and similar are upright variations)

All measurements are in pixels (x and y are stored as fractions of the frame)
and normalized by body size, so they don't depend on distance to the camera.
"""

import math
import os
import statistics

import psycopg
from dotenv import load_dotenv

JOINTS = ["nose", "left_shoulder", "right_shoulder", "left_hip", "right_hip",
          "left_knee", "right_knee", "left_ankle", "right_ankle"]

QUERY = """
select s.id, s.start_frame, s.end_frame, v.fps, v.width, v.height,
       f.frame_no, k.joint, k.x, k.y
from spins s
join videos v on v.id = s.video_id
join frames f on f.spin_id = s.id and f.frame_no between s.start_frame and s.end_frame
join keypoints k on k.frame_id = f.id and k.joint = any(%(joints)s)
where %(spin_id)s::bigint is null or s.id = %(spin_id)s::bigint
order by s.id, f.frame_no
"""


def load_frames(spin_id=None):
    """{spin_id: {"fps", "start_frame", "end_frame", "frames": {frame_no: {joint: (x_px, y_px)}}}}"""
    load_dotenv(".env")
    spins = {}
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        for sid, a, b, fps, W, H, n, joint, x, y in conn.execute(
                QUERY, {"joints": JOINTS, "spin_id": spin_id}):
            spin = spins.setdefault(sid, {"fps": fps, "start_frame": a, "end_frame": b, "frames": {}})
            spin["frames"].setdefault(n, {})[joint] = (x * W, y * H)
    return spins


def mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def measure(frames):
    """Per-frame measurements for one spin: {frame_no: {...}}.

    knee_above_hip  how far the free knee is above the hips, in leg lengths
                    (> 0 means higher than the hips: camel or a raised free leg)
    hip_drop        vertical hip-to-skating-ankle distance, in leg lengths
                    (about 1 standing straight, about 0.5 with the thigh level: sit)
    torso_tilt      angle of the torso from vertical, degrees (0 upright, 90 flat)
    foot_above_head how far the free ankle is above the nose, in leg lengths
                    (> 0: raised-leg variations such as catch-foot or Biellmann)
    """
    # Leg length: the longest the skater's leg appears during the spin. A
    # frame's own leg can look short when it points toward the camera.
    lengths = []
    for j in frames.values():
        for side in ("left", "right"):
            hip, knee, ankle = j[f"{side}_hip"], j[f"{side}_knee"], j[f"{side}_ankle"]
            lengths.append(math.dist(hip, knee) + math.dist(knee, ankle))
    lengths.sort()
    leg = lengths[int(len(lengths) * 0.9)] if lengths else 1

    out = {}
    for n, j in frames.items():
        # The skating foot is the lower one (larger y is lower in the image).
        skate, free = ("left", "right") if j["left_ankle"][1] >= j["right_ankle"][1] else ("right", "left")
        hips = mid(j["left_hip"], j["right_hip"])
        shoulders = mid(j["left_shoulder"], j["right_shoulder"])
        dx, dy = shoulders[0] - hips[0], hips[1] - shoulders[1]   # dy > 0: shoulders above hips
        out[n] = {
            "knee_above_hip": (hips[1] - j[f"{free}_knee"][1]) / leg,
            "hip_drop": (j[f"{skate}_ankle"][1] - hips[1]) / leg,
            "torso_tilt": math.degrees(math.atan2(abs(dx), dy)) if (dx or dy) else 0.0,
            "foot_above_head": (j["nose"][1] - j[f"{free}_ankle"][1]) / leg,
        }
    return out


# ---------------------------------------------------------------------------
# Classification and segments
# ---------------------------------------------------------------------------

# Bump when the rules or settings change (see README for results per version).
VERSION = "pos-v2"
# pos-v1: splinters under 0.3 s merged (spin 8 came out as 10 segments)
# pos-v2: also merges runs held under 1 revolution

SIT_HIP_DROP = 0.5        # hips within half a leg length of the skate: thigh level
CAMEL_TILT = 45           # torso tilted more than this from vertical, degrees
CAMEL_KNEE = -0.15        # ...and free knee at least about at hip level
SMOOTHING_SECONDS = 0.3   # majority vote over this window removes flicker
MIN_SEGMENT_SECONDS = 0.3 # shorter runs are merged into their neighbors
MIN_SEGMENT_REVS = 1.0    # ...as are runs held under one revolution


def classify(m):
    """One frame's basic position from its measurements (ISU definitions)."""
    if m["hip_drop"] < SIT_HIP_DROP:
        return "sit"
    if m["torso_tilt"] > CAMEL_TILT and m["knee_above_hip"] > CAMEL_KNEE:
        return "camel"
    return "upright"


def frame_positions(spin):
    """{frame_no: position} for every frame in the spin window. Frames with no
    pose take the position around them."""
    m = measure(spin["frames"])
    window = range(spin["start_frame"], spin["end_frame"] + 1)
    raw = {n: classify(m[n]) for n in window if n in m}
    if not raw:
        return {}
    width = max(1, round(SMOOTHING_SECONDS * spin["fps"])) | 1  # odd
    seen = sorted(raw)
    out = {}
    for i, n in enumerate(seen):
        votes = [raw[f] for f in seen[max(0, i - width // 2): i + width // 2 + 1]]
        out[n] = max(set(votes), key=votes.count)
    # Fill frames without a pose from the nearest frame that has one.
    last = out[seen[0]]
    for n in window:
        last = out.setdefault(n, last)
    return out


def segments(labels, fps, clock=None):
    """[(position, start_frame, end_frame)] with splinters merged away.

    A run is a splinter if it lasts under MIN_SEGMENT_SECONDS or, when a
    revolution clock is given, holds under MIN_SEGMENT_REVS revolutions. A
    position held that briefly can't count, and splinters break real holds
    into pieces. Splinters are merged into the neighbor holding more.
    """
    runs = []
    for n in sorted(labels):
        if runs and runs[-1][0] == labels[n] and runs[-1][2] == n - 1:
            runs[-1][2] = n
        else:
            runs.append([labels[n], n, n])

    min_frames = max(1, round(MIN_SEGMENT_SECONDS * fps))

    def size(run):
        if clock is not None:
            return revolutions_between(clock, run[1], run[2])
        return (run[2] - run[1] + 1) / min_frames  # in units of the minimum

    def too_short(run):
        if run[2] - run[1] + 1 < min_frames:
            return True
        return clock is not None and size(run) < MIN_SEGMENT_REVS

    while len(runs) > 1:
        short = [i for i, r in enumerate(runs) if too_short(r)]
        if not short:
            break
        i = min(short, key=lambda i: size(runs[i]))  # smallest splinter first
        neighbors = [j for j in (i - 1, i + 1) if 0 <= j < len(runs)]
        j = max(neighbors, key=lambda j: size(runs[j]))
        lo, hi = min(i, j), max(i, j)
        runs[lo] = [runs[j][0], runs[lo][1], runs[hi][2]]
        del runs[hi]
        # Neighbors may now share a position: join them.
        joined = [runs[0]]
        for r in runs[1:]:
            if r[0] == joined[-1][0]:
                joined[-1][2] = r[2]
            else:
                joined.append(r)
        runs = joined
    return [tuple(r) for r in runs]


def revolution_clock(turns):
    """A function frame_no -> revolutions completed so far, interpolated between
    detected turns (turn k completes revolution k). None if under 2 turns."""
    if len(turns) < 2:
        return None

    def clock(n):
        if n <= turns[0]:
            k, (a, b) = 1, (turns[0], turns[1])
        elif n >= turns[-1]:
            k, (a, b) = len(turns), (turns[-2], turns[-1])
            return max(0.0, k + (n - b) / (b - a))
        else:
            i = next(i for i in range(1, len(turns)) if turns[i] >= n)
            a, b = turns[i - 1], turns[i]
            return i + (n - a) / (b - a)
        return max(0.0, k - (a - n) / (b - a) if n < a else k)

    return clock


def revolutions_between(clock, start, end):
    """Revolutions from the start of frame `start` to the end of frame `end`."""
    if clock is None:
        return None
    return round(max(0.0, clock(end + 1) - clock(start)), 2)


# ---------------------------------------------------------------------------
# Difficult variations
# ---------------------------------------------------------------------------

VARIATION_VERSION = "var-v1"  # raised-leg variations only
RAISED_LEG_GAP_FRAMES = 3     # brief dropouts inside a hold are bridged


def raised_leg_holds(spin, clock):
    """[(start_frame, end_frame, revolutions)] where the free foot is above the
    head (catch-foot, Biellmann, I-position and similar raised-leg variations)."""
    m = measure(spin["frames"])
    runs = []
    for n in range(spin["start_frame"], spin["end_frame"] + 1):
        if n in m and m[n]["foot_above_head"] > 0:
            if runs and n - runs[-1][1] <= RAISED_LEG_GAP_FRAMES + 1:
                runs[-1][1] = n
            else:
                runs.append([n, n])
    return [(a, b, revolutions_between(clock, a, b)) for a, b in runs]
