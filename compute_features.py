"""Compute spin features and save them to spin_features.

Usage:
    .venv/bin/python compute_features.py            # every spin
    .venv/bin/python compute_features.py --spin 7   # one spin

Currently fills revolutions and speed_rpm (average over the spin window).
position_changes and difficult_variations come later (Days 6-7).
"""

import argparse
import os

import psycopg
from dotenv import load_dotenv

import rotation


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spin", type=int, help="only this spin id")
    args = parser.parse_args()

    spins = rotation.load_spins(args.spin)
    if not spins:
        raise SystemExit("No spins found.")

    rows = []
    for spin in spins:
        revs, rpm, _ = rotation.revolutions(spin)
        rows.append((spin["id"], revs, rpm, rotation.VERSION))
        print(f"spin {spin['id']:>3}  {spin['file'][:24]:24} {revs:>3} revolutions"
              + (f"  {rpm:5.0f} rpm" if rpm else ""))

    load_dotenv(".env")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.cursor().executemany(
            """insert into spin_features (spin_id, revolutions, speed_rpm, feature_version)
               values (%s, %s, %s, %s)
               on conflict (spin_id) do update set
                   revolutions = excluded.revolutions,
                   speed_rpm = excluded.speed_rpm,
                   feature_version = excluded.feature_version,
                   computed_at = now()""",
            rows,
        )
    print(f"Saved features for {len(rows)} spin(s) with {rotation.VERSION}.")


if __name__ == "__main__":
    main()
