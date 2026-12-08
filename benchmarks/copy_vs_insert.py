"""COPY vs. INSERT: loading one spin's keypoints from this laptop into Postgres.

Usage:
    .venv/bin/python benchmarks/copy_vs_insert.py

Loads the first clip's keypoints (13 joints, like load_pose.py) four ways into
bench.kp_load, which has the same (frame_id, joint) unique index as production:
  1. one INSERT statement per row (each is a network round trip)
  2. executemany (psycopg pipelines the statements, far fewer round trips)
  3. multi-row INSERT ... VALUES, 1,000 rows per statement
  4. COPY (one streamed command; what load_pose.py uses)
Writes benchmarks/results/copy_vs_insert.md.
"""

import csv
import os
import statistics
import time
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from load_pose import JOINTS

CSV = Path("output/8AB0AFAE-2D12-44AC-A071-3F182C499A03/keypoints.csv")
RESULTS = Path(__file__).parent / "results"
INSERT = "insert into bench.kp_load (frame_id, joint, x, y, z, visibility) values (%s, %s, %s, %s, %s, %s)"


def rows():
    with open(CSV, newline="") as f:
        return [(int(r["frame_no"]), r["joint"], float(r["x"]), float(r["y"]), float(r["z"]), float(r["visibility"]))
                for r in csv.DictReader(f) if r["joint"] in JOINTS]


def one_per_row(conn, data):
    with conn.transaction():
        for r in data:
            conn.execute(INSERT, r)


def execute_many(conn, data):
    with conn.transaction():
        conn.cursor().executemany(INSERT, data)


def multi_row(conn, data, batch=1000):
    with conn.transaction():
        for i in range(0, len(data), batch):
            chunk = data[i:i + batch]
            values = ", ".join(["(%s, %s, %s, %s, %s, %s)"] * len(chunk))
            conn.execute(f"insert into bench.kp_load (frame_id, joint, x, y, z, visibility) values {values}",
                         [v for r in chunk for v in r])


def copy(conn, data):
    with conn.transaction(), conn.cursor().copy(
            "copy bench.kp_load (frame_id, joint, x, y, z, visibility) from stdin") as cp:
        for r in data:
            cp.write_row(r)


METHODS = [
    ("1. one INSERT per row", one_per_row, 1),
    ("2. executemany (pipelined)", execute_many, 3),
    ("3. multi-row INSERT, 1,000 per statement", multi_row, 3),
    ("4. COPY", copy, 3),
]


def main():
    load_dotenv(".env")
    data = rows()
    RESULTS.mkdir(exist_ok=True)
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        pings = []
        for _ in range(10):
            t = time.perf_counter()
            conn.execute("select 1")
            pings.append((time.perf_counter() - t) * 1000)
        rtt = statistics.median(pings)
        print(f"{len(data):,} rows · network round trip {rtt:.1f} ms")

        conn.execute("drop table if exists bench.kp_load")
        conn.execute("""create table bench.kp_load (
                            id bigint generated always as identity primary key,
                            frame_id bigint not null, joint text not null,
                            x real not null, y real not null, z real, visibility real not null,
                            unique (frame_id, joint))""")
        results = []
        for name, fn, runs in METHODS:
            times = []
            for _ in range(runs):
                conn.execute("truncate bench.kp_load")
                t = time.perf_counter()
                fn(conn, data)
                times.append(time.perf_counter() - t)
            n = conn.execute("select count(*) from bench.kp_load").fetchone()[0]
            assert n == len(data), f"{name} loaded {n} rows"
            sec = statistics.median(times)
            results.append((name, sec, len(data) / sec))
            print(f"{name:42} {sec:8.2f} s  {len(data) / sec:10,.0f} rows/s")
        conn.execute("drop table bench.kp_load")

    fastest = min(r[1] for r in results)
    lines = [
        "# COPY vs. INSERT",
        "",
        f"Loading one spin's keypoints ({len(data):,} rows, 13 joints x 297 frames) from a laptop to Supabase",
        f"(network round trip {rtt:.1f} ms) into a table with the production (frame_id, joint) unique index.",
        "Median of 3 runs (1 run for one-INSERT-per-row).",
        "",
        "| Method | Time | Rows per second | vs. COPY |",
        "|---|---|---|---|",
    ] + [f"| {n} | {s:.2f} s | {r:,.0f} | {s / fastest:.0f}x |" for n, s, r in results]
    (RESULTS / "copy_vs_insert.md").write_text("\n".join(lines) + "\n")
    print(f"Wrote {RESULTS / 'copy_vs_insert.md'}")


if __name__ == "__main__":
    main()
