"""How well does the revolution counter match the coach's hand counts?

Usage:
    .venv/bin/python evaluate.py

Reads the revolution_accuracy view. Run compute_features.py first.
"""

import os

import psycopg
from dotenv import load_dotenv

SUMMARY = """
select count(*)                                  as spins,
       round(avg(abs_error)::numeric, 2)         as mean_abs_error,
       count(*) filter (where abs_error = 0)     as exact,
       count(*) filter (where abs_error <= 1)    as within_one,
       round(avg(error)::numeric, 2)             as mean_signed_error
from revolution_accuracy
where coalesce(clip_quality, 'good') <> 'unusable'
"""

BREAKDOWN = """
select {group}                                   as grp,
       count(*)                                  as spins,
       round(avg(abs_error)::numeric, 2)         as mean_abs_error,
       count(*) filter (where abs_error <= 1)    as within_one
from revolution_accuracy
where coalesce(clip_quality, 'good') <> 'unusable'
group by 1
order by mean_abs_error desc
"""

PER_SPIN = """
select spin_id, file, spin_type, coalesce(clip_quality, 'unrated'), feature_version,
       true_revolutions, detected_revolutions, error
from revolution_accuracy
order by abs_error desc, spin_id
"""


def main():
    load_dotenv(".env")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        spins, mae, exact, within, signed = conn.execute(SUMMARY).fetchone()
        if not spins:
            raise SystemExit("Nothing to evaluate. Run compute_features.py and enter true revolutions.")
        versions = [r[0] for r in conn.execute("select distinct feature_version from revolution_accuracy")]
        print(f"Revolution counter ({', '.join(versions)}) vs. coach counts, usable clips")
        print(f"  {spins} spins · mean error {mae} revolutions · exact {exact} · within ±1: {within} "
              f"· average bias {signed:+} (positive = overcounting)")

        for label, group in [("By spin type", "spin_type"),
                             ("By clip quality", "coalesce(clip_quality, 'unrated')"),
                             ("Cropped?", "case when cropped then 'cropped' else 'full frame' end")]:
            print(f"\n{label}:")
            for grp, n, m, w in conn.execute(BREAKDOWN.format(group=group)):
                print(f"  {grp:14} {n:>2} spins · mean error {m} · within ±1: {w}")

        print("\nPer spin, worst first:")
        print(f"  {'spin':>4} {'file':24} {'type':12} {'quality':9} {'coach':>5} {'detected':>8} {'error':>6}")
        for sid, f, t, q, v, truth, det, err in conn.execute(PER_SPIN):
            print(f"  {sid:>4} {f[:24]:24} {t:12} {q:9} {truth:>5g} {det:>8g} {err:>+6g}")


if __name__ == "__main__":
    main()
