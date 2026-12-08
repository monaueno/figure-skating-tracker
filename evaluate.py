"""How well do the detected features match the coach's labels?

Usage:
    .venv/bin/python evaluate.py

1. Total revolutions per spin vs. the coach's count (revolution_accuracy view).
2. Positions and revolutions held in each of the coach's position segments,
   including whether both agree on the 2-revolution rule.
3. Predicted levels vs. true levels, and each checked feature vs. the coach's.
Run compute_features.py and predict.py first.

Each section is reported separately for the tuning set (clips used to develop
the system) and the held-out set (the honest test). --dataset picks one.
"""

import argparse
import os
from collections import Counter

import psycopg
from dotenv import load_dotenv

import positions
import rotation

MIN_REVS_IN_POSITION = 2  # ISU 2026-27: a position or difficult variation counts after 2 revolutions

SUMMARY = """
select count(*)                                  as spins,
       round(avg(abs_error)::numeric, 2)         as mean_abs_error,
       count(*) filter (where abs_error = 0)     as exact,
       count(*) filter (where abs_error <= 1)    as within_one,
       round(avg(error)::numeric, 2)             as mean_signed_error
from revolution_accuracy
where coalesce(clip_quality, 'good') <> 'unusable' and dataset = %(ds)s
"""

BREAKDOWN = """
select {group}                                   as grp,
       count(*)                                  as spins,
       round(avg(abs_error)::numeric, 2)         as mean_abs_error,
       count(*) filter (where abs_error <= 1)    as within_one
from revolution_accuracy
where coalesce(clip_quality, 'good') <> 'unusable' and dataset = %(ds)s
group by 1
order by mean_abs_error desc
"""

PER_SPIN = """
select spin_id, file, spin_type, coalesce(clip_quality, 'unrated'), feature_version,
       true_revolutions, detected_revolutions, error
from revolution_accuracy
where dataset = %(ds)s
order by abs_error desc, spin_id
"""


DATASET_NAMES = {"tuning": "TUNING SET (used to develop the system)",
                 "heldout": "HELD-OUT SET (never used for tuning: the honest test)"}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", choices=["tuning", "heldout"], help="only this set")
    args = parser.parse_args()
    load_dotenv(".env")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        present = [d for (d,) in conn.execute("select distinct dataset from videos order by 1 desc")]
        for ds in [args.dataset] if args.dataset else present:
            print(f"\n{'=' * 70}\n{DATASET_NAMES[ds]}\n{'=' * 70}")
            evaluate_dataset(conn, ds)


def evaluate_dataset(conn, ds):
    p = {"ds": ds}
    if True:
        spins, mae, exact, within, signed = conn.execute(SUMMARY, p).fetchone()
        if not spins:
            print("No labeled spins with revolution counts in this set yet.")
            return
        versions = [r[0] for r in conn.execute("select distinct feature_version from revolution_accuracy where dataset = %(ds)s", p)]
        print(f"Revolution counter ({', '.join(versions)}) vs. coach counts, usable clips")
        print(f"  {spins} spins · mean error {mae} revolutions · exact {exact} · within ±1: {within} "
              f"· average bias {signed:+} (positive = overcounting)")

        for label, group in [("By spin type", "spin_type"),
                             ("By clip quality", "coalesce(clip_quality, 'unrated')"),
                             ("Cropped?", "case when cropped then 'cropped' else 'full frame' end")]:
            print(f"\n{label}:")
            for grp, n, m, w in conn.execute(BREAKDOWN.format(group=group), p):
                print(f"  {grp:14} {n:>2} spins · mean error {m} · within ±1: {w}")

        print("\nPer spin, worst first:")
        print(f"  {'spin':>4} {'file':24} {'type':12} {'quality':9} {'coach':>5} {'detected':>8} {'error':>6}")
        for sid, f, t, q, v, truth, det, err in conn.execute(PER_SPIN, p):
            print(f"  {sid:>4} {f[:24]:24} {t:12} {q:9} {truth:>5g} {det:>8g} {err:>+6g}")

        evaluate_positions(conn, ds)
        evaluate_levels(conn, ds)


def evaluate_positions(conn, ds):
    """Compare detected positions and revolutions with the coach's segments."""
    segs = conn.execute(
        """select g.spin_id, g.position, coalesce(g.variation, ''), g.start_frame, g.end_frame, g.revolutions
           from coach_position_segments g
           join spins s on s.id = g.spin_id
           join videos v on v.id = s.video_id
           where g.position <> 'transition' and coalesce(v.clip_quality, 'good') <> 'unusable'
             and v.dataset = %s
           order by g.spin_id, g.start_frame""", (ds,)
    ).fetchall()
    if not segs:
        print("\nNo coach position segments to compare with.")
        return
    spin_ids = sorted({g[0] for g in segs})
    frame_pos = dict(conn.execute(
        """select spin_id::text || ':' || frame_no::text, position from frames
           where spin_id = any(%s) and position is not null""", (spin_ids,)).fetchall())
    clocks = {s["id"]: positions.revolution_clock(rotation.revolutions(s)[2])
              for s in rotation.load_spins() if s["id"] in spin_ids}

    print(f"\nPositions ({positions.VERSION}) vs. coach segments ({len(segs)} segments in {len(spin_ids)} spins)")
    frames_right = frames_total = 0
    rule_agree = rule_total = 0
    rev_errors = []
    print(f"  {'spin':>4} {'coach segment':30} {'frames':>9} {'detected as':16} {'coach revs':>10} {'detected':>8}  2-rev rule")
    for sid, pos, var, a, b, coach_revs in segs:
        truth = "upright" if pos == "layback" else pos
        detected = [frame_pos.get(f"{sid}:{n}") for n in range(a, b + 1)]
        votes = Counter(d for d in detected if d)
        right = votes[truth]
        frames_right += right
        frames_total += b - a + 1
        main = votes.most_common(1)[0][0] if votes else "?"
        det_revs = positions.revolutions_between(clocks.get(sid), a, b)
        rule = ""
        if coach_revs is not None and det_revs is not None:
            rev_errors.append(abs(det_revs - coach_revs))
            coach_ok, det_ok = coach_revs >= MIN_REVS_IN_POSITION, det_revs >= MIN_REVS_IN_POSITION
            rule_total += 1
            rule_agree += coach_ok == det_ok
            rule = ("both pass" if coach_ok else "both fail") if coach_ok == det_ok else \
                   ("MISSED (coach passes)" if coach_ok else "FALSE PASS")
        label = f"{pos}{' (' + var + ')' if var else ''}"[:30]
        print(f"  {sid:>4} {label:30} {a:>4}-{b:<4} {main:7} {right / (b - a + 1):4.0%}   "
              f"{'' if coach_revs is None else f'{coach_revs:g}':>10} {'' if det_revs is None else f'{det_revs:.1f}':>8}  {rule}")
    print(f"  Frames in the right position: {frames_right}/{frames_total} ({frames_right / frames_total:.0%})")
    if rev_errors:
        print(f"  Revolutions per segment: mean error {sum(rev_errors) / len(rev_errors):.2f} over {len(rev_errors)} segments")
        print(f"  Agrees with the coach on the {MIN_REVS_IN_POSITION}-revolution rule: {rule_agree}/{rule_total}")


def evaluate_levels(conn, ds):
    name = lambda l: "Base" if l == 0 else f"L{l}"
    results = {}
    for assisted in (False, True):
        results[assisted] = conn.execute(
            """select spin_id, file, true_level, predicted_level, error, level_if_borderline_counts, rule_version, model_version
               from level_accuracy where assisted = %s and coalesce(clip_quality, 'good') <> 'unusable'
                 and dataset = %s
               order by spin_id""", (assisted, ds)).fetchall()
    auto, assisted = results[False], results[True]
    if not auto:
        print("\nNo predictions yet. Run predict.py.")
        return

    print(f"\nLevels ({auto[0][6]}, {auto[0][7]}) vs. true levels, {len(auto)} spins")
    print("  automatic = only what the system detects; assisted = plus features the coach confirmed")
    for label, rows in (("automatic", auto), ("assisted", assisted)):
        if not rows:
            continue
        errs = [r[4] for r in rows]
        print(f"  {label:9}: exact {sum(e == 0 for e in errs)} · within one level {sum(abs(e) <= 1 for e in errs)}"
              f" · too low {sum(e < 0 for e in errs)} · too high {sum(e > 0 for e in errs)}")
    by_spin = {r[0]: r for r in assisted}
    print(f"  {'spin':>4} {'file':22} {'true':>5} {'automatic':>10} {'assisted':>9}")
    for sid, f, t, p, e, pb, _, _ in auto:
        a = by_spin.get(sid)
        auto_text = name(p) + (f" ({name(pb)}?)" if pb != p else "")
        print(f"  {sid:>4} {f[:22]:22} {name(t):>5} {auto_text:>10} {name(a[3]) if a else '':>9}{'  ✓' if a and a[4] == 0 else ''}")

    # Feature by feature (automatic only): does the system find a feature exactly when the coach marked it?
    codes = [c for (c,) in conn.execute("select code from level_features where detection is not null order by display_order")]
    for code in codes:
        pairs = conn.execute(
            """select la.spin_id,
                      exists (select 1 from coach_label_features f where f.spin_id = la.spin_id and f.feature_code = %(c)s),
                      exists (select 1 from predictions p, jsonb_array_elements(p.explanation -> 'counted') x
                              where p.spin_id = la.spin_id and p.rule_version = la.rule_version and not p.assisted
                                and p.model_version = la.model_version and x ->> 'feature' = %(c)s),
                      exists (select 1 from predictions p, jsonb_array_elements(p.explanation -> 'borderline') x
                              where p.spin_id = la.spin_id and p.rule_version = la.rule_version and not p.assisted
                                and p.model_version = la.model_version and x ->> 'feature' = %(c)s)
               from level_accuracy la
               where not la.assisted and coalesce(la.clip_quality, 'good') <> 'unusable'
                 and la.dataset = %(ds)s""", {"c": code, "ds": ds}).fetchall()
        tp = sum(c and d for _, c, d, _ in pairs)
        fp = sum(d and not c for _, c, d, _ in pairs)
        fn = [sid for sid, c, d, b in pairs if c and not d]
        bl = [sid for sid, c, d, b in pairs if b]
        print(f"  {code}: coach marked {sum(c for _, c, _, _ in pairs)}, found {tp} of them, {fp} false alarms"
              + (f"; missed in spins {fn}" if fn else "") + (f"; borderline in spins {bl}" if bl else ""))

if __name__ == "__main__":
    main()
