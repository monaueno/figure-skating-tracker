"""Load one extract_pose.py output folder into Postgres.

Usage:
    .venv/bin/python load_pose.py output/<video name> --spin-type upright --start 26 --end 210

Fills videos, spins, frames (every frame of the clip) and keypoints (13 joints
per frame) in one transaction, so a failure leaves nothing half-loaded.
Use --replace to reload a video that is already in the database.
"""

import argparse
import csv
import os
import time
from pathlib import Path

import cv2
import psycopg
from dotenv import load_dotenv

# Must match the joint CHECK constraint on keypoints in schema.sql.
JOINTS = {
    "nose",
    "left_shoulder", "right_shoulder",
    "left_elbow", "right_elbow",
    "left_wrist", "right_wrist",
    "left_hip", "right_hip",
    "left_knee", "right_knee",
    "left_ankle", "right_ankle",
}
SPIN_TYPES = ["upright", "layback", "camel", "sit", "combination"]


def find_video(out_dir):
    """The source clip in videos/ with the same name as the output folder."""
    matches = sorted(Path("videos").glob(out_dir.name + ".*"))
    if not matches:
        raise SystemExit(f"No video named {out_dir.name}.* in videos/")
    return matches[0]


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def load(out_dir, spin_type, start, end, video=None, replace=False, log=print):
    """Load one extract_pose.py output folder. Returns the new video and spin ids.

    Raises ValueError for bad input or if the video is already loaded
    (unless replace=True).
    """
    out_dir = Path(out_dir)
    video = Path(video) if video else find_video(out_dir)
    if spin_type not in SPIN_TYPES:
        raise ValueError(f"spin type must be one of {', '.join(SPIN_TYPES)}")

    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()

    frames = read_csv(out_dir / "frames.csv")
    keypoints = [r for r in read_csv(out_dir / "keypoints.csv") if r["joint"] in JOINTS]

    last_frame = len(frames) - 1
    if not 0 <= start < end <= last_frame:
        raise ValueError(f"start/end must satisfy 0 <= start < end <= {last_frame}")

    log(f"{video}: {len(frames)} frames, {len(keypoints)} keypoints, {fps:.2f} fps")

    load_dotenv(".env")
    timings = {}

    # The with-block commits on success and rolls back if anything raises.
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        if replace:
            cur.execute("delete from videos where file_url = %s", (str(video),))
            if cur.rowcount:
                log("Replaced the existing copy of this video")

        try:
            cur.execute(
                """insert into videos (file_url, fps, width, height)
                   values (%s, %s, %s, %s) returning id""",
                (str(video), fps, width, height),
            )
        except psycopg.errors.UniqueViolation:
            raise ValueError(f"{video} is already loaded. Rerun with --replace to reload it.")
        video_id = cur.fetchone()[0]

        cur.execute(
            """insert into spins (video_id, spin_type, start_frame, end_frame)
               values (%s, %s, %s, %s) returning id""",
            (video_id, spin_type, start, end),
        )
        spin_id = cur.fetchone()[0]

        t = time.perf_counter()
        with cur.copy("copy frames (spin_id, frame_no) from stdin") as copy:
            for row in frames:
                copy.write_row((spin_id, int(row["frame_no"])))
        timings["frames"] = time.perf_counter() - t

        # COPY can't return ids, so look up which id each frame_no received.
        cur.execute("select frame_no, id from frames where spin_id = %s", (spin_id,))
        frame_ids = dict(cur.fetchall())

        t = time.perf_counter()
        with cur.copy(
            "copy keypoints (frame_id, joint, x, y, z, visibility) from stdin"
        ) as copy:
            for row in keypoints:
                copy.write_row((
                    frame_ids[int(row["frame_no"])], row["joint"],
                    float(row["x"]), float(row["y"]), float(row["z"]),
                    float(row["visibility"]),
                ))
        timings["keypoints"] = time.perf_counter() - t

        cur.execute(
            """select count(distinct f.id), count(k.id)
               from frames f left join keypoints k on k.frame_id = f.id
               where f.spin_id = %s""",
            (spin_id,),
        )
        n_frames, n_keypoints = cur.fetchone()

    log(f"Loaded video {video_id}, spin {spin_id} ({spin_type}, frames {start}-{end})")
    log(f"  frames:    {n_frames} rows in {timings['frames'] * 1000:.0f} ms")
    log(f"  keypoints: {n_keypoints} rows in {timings['keypoints'] * 1000:.0f} ms")
    if n_frames != len(frames) or n_keypoints != len(keypoints):
        log("  WARNING: row counts don't match the CSVs")
    return {"video_id": video_id, "spin_id": spin_id, "frames": n_frames}


def replace_keypoints(spin_id, out_dir, crop=None, log=print):
    """Swap a loaded spin's keypoints for a fresh extraction (e.g. with a crop),
    keeping its frames, window, labels and quality rating. Frame numbers don't
    change when cropping, so everything that refers to frames stays valid."""
    out_dir = Path(out_dir)
    frames = read_csv(out_dir / "frames.csv")
    keypoints = [r for r in read_csv(out_dir / "keypoints.csv") if r["joint"] in JOINTS]

    load_dotenv(".env")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute("select frame_no, id from frames where spin_id = %s", (spin_id,))
        frame_ids = dict(cur.fetchall())
        if len(frame_ids) != len(frames):
            raise ValueError(
                f"Spin {spin_id} has {len(frame_ids)} frames but the new extraction has {len(frames)}")

        cur.execute(
            "delete from keypoints where frame_id in (select id from frames where spin_id = %s)",
            (spin_id,),
        )
        with cur.copy(
            "copy keypoints (frame_id, joint, x, y, z, visibility) from stdin"
        ) as copy:
            for row in keypoints:
                copy.write_row((
                    frame_ids[int(row["frame_no"])], row["joint"],
                    float(row["x"]), float(row["y"]), float(row["z"]),
                    float(row["visibility"]),
                ))
        cx, cy, cw, ch = crop or (None, None, None, None)
        cur.execute(
            """update videos set crop_x = %s, crop_y = %s, crop_w = %s, crop_h = %s
               where id = (select video_id from spins where id = %s)""",
            (cx, cy, cw, ch, spin_id),
        )
    log(f"Spin {spin_id}: replaced keypoints with {len(keypoints)} new rows")
    return len(keypoints)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dir", type=Path, help="folder written by extract_pose.py")
    parser.add_argument("--spin-type", required=True, choices=SPIN_TYPES)
    parser.add_argument("--start", type=int, required=True, help="first frame of the spin")
    parser.add_argument("--end", type=int, required=True, help="last frame of the spin")
    parser.add_argument("--replace", action="store_true",
                        help="delete this video (and everything under it) first")
    args = parser.parse_args()
    try:
        load(args.out_dir, args.spin_type, args.start, args.end, replace=args.replace)
    except ValueError as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
