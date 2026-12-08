"""Compute spin features and save them to the database.

Usage:
    .venv/bin/python compute_features.py            # every spin
    .venv/bin/python compute_features.py --spin 7   # one spin

For each spin (inside its start-end window):
  spin_features      revolutions, average speed_rpm, position_changes
  frames.position    upright / sit / camel per frame (positions.py)
  position_segments  runs of one position, with revolutions held in each
difficult_variations comes later (Day 7).
"""

import argparse
import os

import psycopg
from dotenv import load_dotenv

import positions
import rotation


def compute(spin_id=None, log=print):
    """Compute and save features for one spin (or all). Returns the spin count."""
    spins = rotation.load_spins(spin_id)
    if not spins:
        raise ValueError("No spins found.")
    pose = positions.load_frames(spin_id)
    version = f"{rotation.VERSION}+{positions.VERSION}"

    load_dotenv(".env")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        for spin in spins:
            sid = spin["id"]
            revs, rpm, turns = rotation.revolutions(spin)
            clock = positions.revolution_clock(turns)
            labels = positions.frame_positions(pose[sid]) if sid in pose else {}
            segs = positions.segments(labels, spin["fps"], clock) if labels else []
            # Frame positions follow the final segments, so both always agree.
            labels = {n: pos for pos, a, b in segs for n in range(a, b + 1)}
            seg_rows = [(sid, pos, a, b, positions.revolutions_between(clock, a, b))
                        for pos, a, b in segs]

            # One transaction per spin: features, frame positions and segments
            # always describe the same computation.
            with conn.transaction():
                conn.execute(
                    """insert into spin_features
                           (spin_id, revolutions, speed_rpm, position_changes, feature_version)
                       values (%s, %s, %s, %s, %s)
                       on conflict (spin_id) do update set
                           revolutions = excluded.revolutions,
                           speed_rpm = excluded.speed_rpm,
                           position_changes = excluded.position_changes,
                           feature_version = excluded.feature_version,
                           computed_at = now()""",
                    (sid, revs, rpm, max(0, len(segs) - 1), version),
                )
                conn.execute("update frames set position = null where spin_id = %s", (sid,))
                if labels:
                    frame_nos = sorted(labels)
                    conn.execute(
                        """update frames f set position = v.position
                           from unnest(%s::int[], %s::text[]) as v(frame_no, position)
                           where f.spin_id = %s and f.frame_no = v.frame_no""",
                        (frame_nos, [labels[n] for n in frame_nos], sid),
                    )
                conn.execute("delete from position_segments where spin_id = %s", (sid,))
                if seg_rows:
                    conn.cursor().executemany(
                        """insert into position_segments
                               (spin_id, position, start_frame, end_frame, revolutions)
                           values (%s, %s, %s, %s, %s)""",
                        seg_rows,
                    )

            seg_text = ", ".join(f"{p} {r if r is not None else '?'}" for _, p, _, _, r in seg_rows)
            log(f"spin {sid:>3}  {spin['file'][:22]:22} {revs:>3} revs"
                  + (f" {rpm:4.0f} rpm" if rpm else "") + f" | {seg_text}")
    log(f"Saved features for {len(spins)} spin(s) with {version}.")
    return len(spins)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spin", type=int, help="only this spin id")
    args = parser.parse_args()
    try:
        compute(args.spin)
    except ValueError as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
