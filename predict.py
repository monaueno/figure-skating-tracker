"""Predict each spin's level with an explanation and save it to predictions.

Usage:
    .venv/bin/python predict.py                        # every spin, default rules
    .venv/bin/python predict.py --rules isu-2026-27-v1 --spin 7

Reads position_segments (run compute_features.py first) and re-detects
raised-leg variations. One prediction per spin, model version and rule version:
rerunning replaces it.
"""

import argparse
import os

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

import positions
import rotation
import rules

DEFAULT_RULES = "isu-2026-27-v1"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rules", default=DEFAULT_RULES, help="rule version")
    parser.add_argument("--spin", type=int, help="only this spin id")
    args = parser.parse_args()

    model_version = f"{rotation.VERSION}+{positions.VERSION}+{positions.VARIATION_VERSION}"
    spins = rotation.load_spins(args.spin)
    pose = positions.load_frames(args.spin)

    load_dotenv(".env")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        ruleset = rules.load_rules(conn, args.rules)
        for spin in spins:
            sid = spin["id"]
            segs = conn.execute(
                """select position, start_frame, end_frame, revolutions
                   from position_segments where spin_id = %s order by start_frame""", (sid,)).fetchall()
            clock = positions.revolution_clock(rotation.revolutions(spin)[2])
            holds = positions.raised_leg_holds(pose[sid], clock) if sid in pose else []
            level, explanation = rules.judge(segs, holds, ruleset)
            conn.execute(
                """insert into predictions (spin_id, model_version, rule_version, predicted_level, explanation)
                   values (%s, %s, %s, %s, %s)
                   on conflict (spin_id, model_version, rule_version) do update set
                       predicted_level = excluded.predicted_level,
                       explanation = excluded.explanation,
                       created_at = now()""",
                (sid, model_version, args.rules, level, Jsonb(explanation)),
            )
            print(f"spin {sid:>3}  {spin['file'][:22]:22} {explanation['summary']}")
    print(f"Saved predictions for {len(spins)} spin(s): {model_version}, rules {args.rules}.")


if __name__ == "__main__":
    main()
