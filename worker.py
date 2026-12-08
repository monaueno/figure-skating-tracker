"""Background worker: processes queued videos from the jobs table.

Usage (from the project root, next to the running web app):
    .venv/bin/python worker.py            # run until stopped (Ctrl+C)
    .venv/bin/python worker.py --once     # process at most one job, then exit

For each job: pose estimation, loading, features and predictions, so a new
video shows up on the labeling page with a predicted level. Several workers can
run at once: each claims jobs with FOR UPDATE SKIP LOCKED, so no two workers
ever take the same job.
"""

import argparse
import contextlib
import os
import shutil
import socket
import time
import traceback
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

from compute_features import compute
from extract_pose import extract
from load_pose import load
from predict import predict

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / "models" / "pose_landmarker_heavy.task"
POLL_SECONDS = 2
STALE_MINUTES = 15  # a running job this old belongs to a worker that died

# Lock the oldest queued job; rows other workers have locked are skipped, not
# waited on. The UPDATE claims it in the same statement, so the claim is atomic.
CLAIM = """
update jobs set status = 'running', worker = %(worker)s, attempts = attempts + 1,
                started_at = now(), error = null
where id = (
    select id from jobs
    where status = 'queued'
    order by created_at
    for update skip locked
    limit 1
)
returning id, file_url, spin_type
"""

REQUEUE_STALE = """
update jobs set status = 'queued', worker = null
where status = 'running' and started_at < now() - make_interval(mins => %s)
returning id
"""


@contextlib.contextmanager
def quiet_native_logs():
    """MediaPipe's C++ code prints dozens of startup lines straight to the
    process's stderr. Point stderr at /dev/null while it runs, then restore it,
    so the worker's own messages and real errors still show."""
    saved = os.dup(2)
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(devnull)
        os.close(saved)


def process(job, log):
    """Run the whole pipeline for one job. Returns the new spin id."""
    video = Path(job["file_url"])
    out_dir = ROOT / "output" / video.stem
    try:
        log("pose estimation")
        with quiet_native_logs():
            result = extract(ROOT / video, MODEL, ROOT / "output", log=lambda *_: None)
        log(f"loading {result['frames']} frames")
        loaded = load(out_dir, job["spin_type"], 0, result["frames"] - 1, video=video,
                      log=lambda *_: None)
    except Exception:
        # Leave nothing half-processed; the video file itself is kept for a retry.
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    spin_id = loaded["spin_id"]
    log(f"features and predictions for spin {spin_id}")
    compute(spin_id, log=lambda *_: None)
    predict(spin_id, log=lambda *_: None)
    return spin_id


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="process at most one job, then exit")
    args = parser.parse_args()

    os.chdir(ROOT)  # load_pose.py and friends use paths relative to the project
    load_dotenv(ROOT / ".env")
    name = f"{socket.gethostname().split('.')[0]}-{os.getpid()}"
    print(f"worker {name} started; waiting for jobs (Ctrl+C to stop)")

    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row) as conn:
        stale = conn.execute(REQUEUE_STALE, (STALE_MINUTES,)).fetchall()
        if stale:
            print(f"requeued {len(stale)} job(s) left running by a stopped worker")
        while True:
            job = conn.execute(CLAIM, {"worker": name}).fetchone()
            if not job:
                if args.once:
                    print("no queued jobs")
                    return
                time.sleep(POLL_SECONDS)
                continue

            started = time.perf_counter()
            log = lambda msg: print(f"[job {job['id']}] {msg}", flush=True)
            log(f"claimed {job['file_url']} ({job['spin_type']})")
            try:
                spin_id = process(job, log)
                conn.execute(
                    "update jobs set status = 'done', spin_id = %s, finished_at = now() where id = %s",
                    (spin_id, job["id"]))
                log(f"done in {time.perf_counter() - started:.0f}s: spin {spin_id}")
            except KeyboardInterrupt:
                # Stopped mid-job: put it back in the queue for the next worker.
                conn.execute("update jobs set status = 'queued', worker = null where id = %s", (job["id"],))
                log("stopped; job returned to the queue")
                raise
            except Exception as e:
                message = str(e) or e.__class__.__name__
                traceback.print_exc()
                conn.execute(
                    "update jobs set status = 'failed', error = %s, finished_at = now() where id = %s",
                    (message[:500], job["id"]))
                log(f"failed: {message}")
            if args.once:
                return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nworker stopped")
