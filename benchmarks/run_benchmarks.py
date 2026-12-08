"""Index benchmarks on the bench schema (see setup_bench.sql).

Usage:
    .venv/bin/python benchmarks/run_benchmarks.py

Runs the same queries at three index stages and records EXPLAIN ANALYZE:
  A  primary keys only
  B  the indexes production gets from its unique constraints:
     frames (spin_id, frame_no) and keypoints (frame_id, joint)
  C  B, but the keypoints index also INCLUDEs x, y, z, visibility (covering)

Writes benchmarks/results/index_stages.md and the full plans per stage.
Everything that modifies data runs in a transaction that is rolled back.
"""

import json
import os
import statistics
from pathlib import Path

import psycopg
from dotenv import load_dotenv

RESULTS = Path(__file__).parent / "results"
SPIN = 8008       # copy 8 of real spin 8 (one of the longer spins)
DELETE_SPIN = 2002  # copy 2 of real spin 2 (297 frames)
RUNS = 5

JOINTS = "array['nose','left_shoulder','right_shoulder','left_hip','right_hip','left_knee','right_knee','left_ankle','right_ankle']"

QUERIES = {
    "Q1 load a spin's joints": f"""
        select f.frame_no, k.joint, k.x, k.y
        from bench.spins s
        join bench.frames f on f.spin_id = s.id and f.frame_no between s.start_frame and s.end_frame
        join bench.keypoints k on k.frame_id = f.id and k.joint = any({JOINTS})
        where s.id = {SPIN}""",
    "Q2 pose coverage per frame": f"""
        select f.frame_no, count(k.id) as joints_found
        from bench.frames f
        left join bench.keypoints k on k.frame_id = f.id
        where f.spin_id = {SPIN}
        group by f.frame_no""",
}
DELETE = f"delete from bench.spins where id = {DELETE_SPIN}"
# The rows to insert are staged in a temp table once, so W times only the insert
# and its index maintenance, not finding the rows.
STAGE_WRITE_ROWS = f"""
    create temp table write_rows as
    select k.id + 900000000000 as id, k.frame_id, k.joint, k.x, k.y, k.z, k.visibility
    from bench.keypoints k join bench.frames f on f.id = k.frame_id
    where f.spin_id = {SPIN}"""
WRITE = "insert into bench.keypoints select * from write_rows"

STAGES = {
    "A": ("primary keys only", []),
    "B": ("indexes from production's unique constraints", [
        "create index frames_spin_frame on bench.frames (spin_id, frame_no)",
        "create index keypoints_frame_joint on bench.keypoints (frame_id, joint)",
    ]),
    "C": ("covering keypoints index", [
        "drop index bench.keypoints_frame_joint",
        "create index keypoints_frame_joint_covering on bench.keypoints (frame_id, joint) include (x, y, z, visibility)",
    ]),
}


def explain(conn, sql, rollback=False):
    """EXPLAIN ANALYZE: (execution ms, plan json). Rolled back if rollback."""
    if rollback:
        with conn.transaction(force_rollback=True):
            plan = conn.execute(f"explain (analyze, buffers, format json) {sql}").fetchone()[0][0]
    else:
        plan = conn.execute(f"explain (analyze, buffers, format json) {sql}").fetchone()[0][0]
    # Execution Time already includes trigger time (e.g. cascading deletes).
    return plan["Execution Time"], plan


def node_types(plan):
    """Scan types used, e.g. ['Seq Scan on keypoints', 'Index Only Scan on keypoints']."""
    found = []

    def walk(n):
        if "Scan" in n["Node Type"]:
            found.append(f"{n['Node Type']} on {n.get('Relation Name', '?')}")
        for child in n.get("Plans", []):
            walk(child)

    walk(plan["Plan"])
    return sorted(set(found))


def text_plan(conn, sql, rollback=False):
    q = f"explain (analyze, buffers) {sql}"
    if rollback:
        with conn.transaction(force_rollback=True):
            return "\n".join(r[0] for r in conn.execute(q))
    return "\n".join(r[0] for r in conn.execute(q))


def main():
    load_dotenv(".env")
    RESULTS.mkdir(exist_ok=True)
    rows = []
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        conn.execute("set statement_timeout = '10min'")
        conn.execute(STAGE_WRITE_ROWS)
        write_rows = conn.execute("select count(*) from write_rows").fetchone()[0]
        for sql in ("drop index if exists bench.frames_spin_frame",
                    "drop index if exists bench.keypoints_frame_joint",
                    "drop index if exists bench.keypoints_frame_joint_covering"):
            conn.execute(sql)

        for stage, (desc, ddl) in STAGES.items():
            for sql in ddl:
                conn.execute(sql)
            conn.execute("vacuum analyze bench.frames")
            conn.execute("vacuum analyze bench.keypoints")  # visibility map, for index-only scans
            index_size = conn.execute(
                "select pg_size_pretty(pg_indexes_size('bench.keypoints') + pg_indexes_size('bench.frames'))").fetchone()[0]
            plans = []

            for name, sql in QUERIES.items():
                explain(conn, sql)  # warm the cache
                times = [explain(conn, sql)[0] for _ in range(RUNS)]
                _, plan = explain(conn, sql)
                rows.append((stage, name, statistics.median(times), ", ".join(node_types(plan)), index_size))
                plans.append(f"-- {name}\n{text_plan(conn, sql)}")
                print(f"{stage} {name:28} {statistics.median(times):10.1f} ms  {node_types(plan)}")

            ms, plan = explain(conn, DELETE, rollback=True)
            triggers = ", ".join(f"{t['Trigger Name']} {t['Time']:.0f} ms ({t['Calls']} calls)" for t in plan.get("Triggers", []))
            rows.append((stage, "Q3 delete a spin (cascade)", ms, triggers, index_size))
            print(f"{stage} {'Q3 delete a spin (cascade)':28} {ms:10.1f} ms  {triggers}")

            times = [explain(conn, WRITE, rollback=True)[0] for _ in range(3)]
            rows.append((stage, f"W insert one spin's keypoints ({write_rows:,} rows)", statistics.median(times), "", index_size))
            print(f"{stage} {'W insert one spins keypoints':28} {statistics.median(times):10.1f} ms")
            plans.append(f"-- W insert one spin's keypoints (rolled back)\n{text_plan(conn, WRITE, rollback=True)}")

            (RESULTS / f"plans_stage_{stage}.txt").write_text(f"Stage {stage}: {desc}\n\n" + "\n\n".join(plans) + "\n")

        count = conn.execute("select count(*) from bench.keypoints").fetchone()[0]

    lines = [
        "# Index benchmarks",
        "",
        f"bench schema: {count:,} keypoints, 15 copies of the 11 real spins. Median of {RUNS} warm runs",
        "(Q3: one run, rolled back). Full plans: `plans_stage_*.txt`.",
        "",
        "| Stage | Query | Time (ms) | Plan / triggers | Index size |",
        "|---|---|---|---|---|",
    ]
    for stage, name, ms, detail, size in rows:
        lines.append(f"| {stage}: {STAGES[stage][0]} | {name} | {ms:,.1f} | {detail} | {size} |")
    (RESULTS / "index_stages.md").write_text("\n".join(lines) + "\n")
    print(f"Wrote {RESULTS / 'index_stages.md'}")


if __name__ == "__main__":
    main()
