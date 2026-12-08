"""Local labeling page: upload spins, enter their true level, compare with predictions.

Run from the project root:
    .venv/bin/uvicorn app.main:app --reload

Then open http://127.0.0.1:8000. It only listens on your own machine.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from extract_pose import extract
from compute_features import compute
from load_pose import SPIN_TYPES, load, replace_keypoints
from predict import predict

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"

load_dotenv(ROOT / ".env")
DATABASE_URL = os.environ["DATABASE_URL"]

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 GB

app = FastAPI(title="Spin labeler")


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


POSITIONS = ["upright", "layback", "camel", "sit", "transition"]


class SegmentIn(BaseModel):
    position: Literal[tuple(POSITIONS)]
    variation: str | None = None
    start_frame: int = Field(ge=0)
    end_frame: int = Field(ge=0)
    revolutions: float | None = Field(default=None, ge=0)
    # Did this variation count as a feature? None = not trying to be one.
    counted: bool | None = None
    fail_reason: Literal["not_held", "position_not_reached", "not_difficult",
                         "repeated", "other"] | None = None
    note: str | None = None


class LabelIn(BaseModel):
    spin_type: Literal[tuple(SPIN_TYPES)] | None = None
    # The coach's rating of the footage; None = not reviewed yet.
    clip_quality: Literal["good", "poor", "unusable"] | None = None
    # Tuning clips were used to develop the system; held-out clips test it.
    dataset: Literal["tuning", "heldout"] | None = None
    start_frame: int = Field(ge=0)
    end_frame: int = Field(ge=0)
    true_level: int | None = Field(default=None, ge=0, le=4)
    attempted_level: int | None = Field(default=None, ge=0, le=4)
    true_revolutions: float | None = Field(default=None, ge=0)
    notes: str | None = None
    # feature code -> how many times it occurs (0 or missing = not present)
    features: dict[str, int] = {}
    # The coach's position segments; None leaves the saved ones unchanged.
    segments: list[SegmentIn] | None = None


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/features")
def features():
    with connect() as conn:
        return conn.execute(
            """select code, name, max_per_spin, qualifies_for_level_4
               from level_features order by display_order"""
        ).fetchall()


@app.get("/api/spins")
def spins():
    with connect() as conn:
        return conn.execute(
            """
            select s.id, s.spin_type, s.start_frame, s.end_frame,
                   v.id as video_id, v.file_url, v.fps, v.clip_quality, v.dataset, v.width, v.height,
                   v.crop_x, v.crop_y, v.crop_w, v.crop_h,
                   q.pose_found_rate, q.skater_size, q.skeleton_jumps, q.jitter,
                   (select count(*) from frames f where f.spin_id = s.id) as n_frames,
                   cl.true_level, cl.attempted_level, cl.true_revolutions, cl.notes, cl.labeled_at,
                   coalesce(lf.features, '{}'::json) as features,
                   coalesce(seg.segments, '[]'::json) as segments,
                   p.predicted_level, p.explanation, p.model_version, p.rule_version,
                   pa.predicted_level as assisted_level, pa.explanation as assisted_explanation
            from spins s
            join videos v on v.id = s.video_id
            left join spin_quality q on q.spin_id = s.id
            left join coach_labels cl on cl.spin_id = s.id
            left join lateral (
                select json_object_agg(feature_code, count) as features
                from coach_label_features where spin_id = s.id
            ) lf on true
            left join lateral (
                select json_agg(json_build_object(
                           'position', position, 'variation', variation,
                           'start_frame', start_frame, 'end_frame', end_frame,
                           'revolutions', revolutions, 'counted', counted,
                           'fail_reason', fail_reason, 'note', note) order by start_frame) as segments
                from coach_position_segments where spin_id = s.id
            ) seg on true
            left join lateral (
                select predicted_level, explanation, model_version, rule_version
                from predictions where spin_id = s.id and not assisted
                order by created_at desc limit 1
            ) p on true
            left join lateral (
                select predicted_level, explanation
                from predictions where spin_id = s.id and assisted
                order by created_at desc limit 1
            ) pa on true
            order by s.id
            """
        ).fetchall()


@app.put("/api/spins/{spin_id}")
def save_label(spin_id: int, label: LabelIn):
    if label.end_frame <= label.start_frame:
        raise HTTPException(400, "End frame must be after start frame.")

    with connect() as conn:
        n_frames = conn.execute(
            "select count(*) as n from frames where spin_id = %s", (spin_id,)
        ).fetchone()["n"]
        if n_frames == 0:
            raise HTTPException(404, f"Spin {spin_id} not found.")
        if label.end_frame >= n_frames:
            raise HTTPException(400, f"End frame must be at most {n_frames - 1}.")

        limits = {
            r["code"]: r["max_per_spin"]
            for r in conn.execute("select code, max_per_spin from level_features")
        }
        chosen = {code: n for code, n in label.features.items() if n > 0}
        for seg in label.segments or []:
            if seg.end_frame <= seg.start_frame:
                raise HTTPException(400, f"A {seg.position} segment ends before it starts.")
            if seg.fail_reason and seg.counted is not False:
                raise HTTPException(400, f"A reason why it didn't count needs 'counted: no' ({seg.position} segment).")
            if seg.start_frame < label.start_frame or seg.end_frame > label.end_frame:
                raise HTTPException(
                    400, f"The {seg.position} segment ({seg.start_frame}-{seg.end_frame}) is outside "
                         f"the spin window ({label.start_frame}-{label.end_frame}).")
        for code, n in chosen.items():
            if code not in limits:
                raise HTTPException(400, f"Unknown feature: {code}")
            if n > limits[code]:
                raise HTTPException(400, f"{code} counts at most {limits[code]} per spin.")

        # All of this commits together, or not at all.
        try:
            with conn.transaction():
                conn.execute(
                    """update spins set start_frame = %s, end_frame = %s,
                                        spin_type = coalesce(%s, spin_type)
                       where id = %s""",
                    (label.start_frame, label.end_frame, label.spin_type, spin_id),
                )
                conn.execute(
                    """update videos set clip_quality = %s, dataset = coalesce(%s, dataset)
                       where id = (select video_id from spins where id = %s)""",
                    (label.clip_quality, label.dataset, spin_id),
                )
                if label.true_level is None:
                    # No level means no label; feature labels go with it (cascade).
                    conn.execute("delete from coach_labels where spin_id = %s", (spin_id,))
                else:
                    conn.execute(
                        """insert into coach_labels (spin_id, true_level, attempted_level,
                                                    true_revolutions, notes)
                           values (%s, %s, %s, %s, %s)
                           on conflict (spin_id) do update set
                               true_level = excluded.true_level,
                               attempted_level = excluded.attempted_level,
                               true_revolutions = excluded.true_revolutions,
                               notes = excluded.notes,
                               labeled_at = now()""",
                        (spin_id, label.true_level, label.attempted_level,
                         label.true_revolutions, label.notes or None),
                    )
                    conn.execute("delete from coach_label_features where spin_id = %s", (spin_id,))
                    if chosen:
                        conn.cursor().executemany(
                            """insert into coach_label_features (spin_id, feature_code, count)
                               values (%s, %s, %s)""",
                            [(spin_id, code, n) for code, n in chosen.items()],
                        )
                # Position segments belong to the spin, not the level label,
                # so they're kept even if the level is cleared.
                if label.segments is not None:
                    conn.execute("delete from coach_position_segments where spin_id = %s", (spin_id,))
                    if label.segments:
                        conn.cursor().executemany(
                            """insert into coach_position_segments
                                   (spin_id, position, variation, start_frame, end_frame, revolutions,
                                    counted, fail_reason, note)
                               values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                            [(spin_id, g.position, (g.variation or "").strip() or None,
                              g.start_frame, g.end_frame, g.revolutions,
                              g.counted, g.fail_reason, (g.note or "").strip() or None)
                             for g in label.segments],
                        )
        except psycopg.errors.ExclusionViolation:
            raise HTTPException(400, "Two position segments overlap. Each frame can be in only one segment.")
    return {"ok": True}


@app.get("/video/{spin_id}")
def video(spin_id: int):
    """The annotated video for a spin. The path comes from the database, not the URL."""
    with connect() as conn:
        row = conn.execute(
            "select v.file_url from spins s join videos v on v.id = s.video_id where s.id = %s",
            (spin_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Spin not found.")
    path = ROOT / "output" / Path(row["file_url"]).stem / "annotated.mp4"
    if not path.exists():
        raise HTTPException(404, f"No annotated video at {path.relative_to(ROOT)}. Run extract_pose.py.")
    return FileResponse(path, media_type="video/mp4")


def unique_stem(filename):
    """A safe, unused name for an uploaded clip, e.g. 'IMG 1234 (2).MOV' -> 'IMG_1234_2'."""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(filename).stem).strip("_") or "clip"
    candidate, n = stem, 2
    # Check both folders: output/ is keyed by stem, so IMG_1.mov and IMG_1.mp4 would collide.
    while any((ROOT / "videos").glob(candidate + ".*")) or (ROOT / "output" / candidate).exists():
        candidate, n = f"{stem}_{n}", n + 1
    return candidate


@app.post("/api/upload")
def upload(file: UploadFile, spin_type: str = Form(...)):
    """Save a clip and queue it for the worker. The spin window starts as the
    whole clip; set the real start and end on the labeling page."""
    if spin_type not in SPIN_TYPES:
        raise HTTPException(400, f"Spin type must be one of {', '.join(SPIN_TYPES)}.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in VIDEO_EXTENSIONS:
        raise HTTPException(400, f"Only {', '.join(sorted(VIDEO_EXTENSIONS))} files are supported.")

    stem = unique_stem(file.filename)
    video = Path("videos") / (stem + ext)  # relative, like the paths load_pose.py stores
    (ROOT / "videos").mkdir(exist_ok=True)

    try:
        size = 0
        with open(ROOT / video, "wb") as f:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Video is larger than 1 GB.")
                f.write(chunk)
    except BaseException:
        # Don't leave a partial copy behind.
        (ROOT / video).unlink(missing_ok=True)
        raise
    return enqueue(video, spin_type)


def enqueue(video, spin_type):
    """Queue a video for worker.py. Returns at once; the page polls the job."""
    with connect() as conn:
        try:
            job = conn.execute(
                "insert into jobs (file_url, spin_type) values (%s, %s) returning id",
                (str(video), spin_type)).fetchone()
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, f"{video.name} is already queued or being processed.")
    return {"job_id": job["id"], "file": video.name}


JOB_FIELDS = """id, split_part(file_url, '/', 2) as file, spin_type, status, attempts, worker,
                error, spin_id, created_at, started_at, finished_at,
                extract(epoch from coalesce(finished_at, now()) - coalesce(started_at, now())) as seconds"""


@app.get("/api/jobs")
def jobs():
    """The 20 most recent jobs, newest first."""
    with connect() as conn:
        return conn.execute(f"select {JOB_FIELDS} from jobs order by id desc limit 20").fetchall()


@app.get("/api/jobs/{job_id}")
def job(job_id: int):
    with connect() as conn:
        row = conn.execute(f"select {JOB_FIELDS} from jobs where id = %s", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Job not found.")
    return row


def unprocessed_files():
    """Video files sitting directly in videos/ that aren't in the database yet
    and aren't already queued or being processed."""
    with connect() as conn:
        loaded = {r["file_url"] for r in conn.execute(
            """select file_url from videos
               union select file_url from jobs where status in ('queued', 'running')""")}
    files = []
    for p in sorted((ROOT / "videos").iterdir()):
        rel = f"videos/{p.name}"
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS and rel not in loaded:
            files.append(p.name)
    return files


class FolderFile(BaseModel):
    file: str
    spin_type: Literal[tuple(SPIN_TYPES)]


@app.get("/api/folder")
def folder():
    return [{"file": name, "size_mb": round((ROOT / "videos" / name).stat().st_size / 1e6, 1)}
            for name in unprocessed_files()]


@app.post("/api/folder/process")
def process_folder_file(item: FolderFile):
    # Only accept names from the folder listing, never arbitrary paths.
    if item.file not in unprocessed_files():
        raise HTTPException(400, f"{item.file} isn't an unprocessed video in videos/.")
    return enqueue(Path("videos") / item.file, item.spin_type)


@app.get("/preview/{name}")
def preview(name: str):
    """A small H.264 copy of a waiting clip, so it plays in any browser (phone clips
    are often 10-bit HDR HEVC). Made on first request and cached in output/previews/."""
    if name not in unprocessed_files():
        raise HTTPException(404, f"{name} isn't a waiting video in videos/.")
    source = ROOT / "videos" / name
    cached = ROOT / "output" / "previews" / (Path(name).stem + ".mp4")
    if not cached.exists() or cached.stat().st_mtime < source.stat().st_mtime:
        cached.parent.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(".tmp.mp4")
        done = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-an",
             "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)],
            capture_output=True, text=True,
        )
        if done.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise HTTPException(500, f"Couldn't make a preview: {done.stderr.strip()[:200]}")
        tmp.replace(cached)
    return FileResponse(cached, media_type="video/mp4")


class Crop(BaseModel):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    w: int = Field(ge=32)
    h: int = Field(ge=32)


class CropIn(BaseModel):
    crop: Crop | None  # None removes the crop


@app.put("/api/spins/{spin_id}/crop")
def reprocess_with_crop(spin_id: int, body: CropIn):
    """Re-run pose estimation inside a crop box and replace this spin's keypoints.
    The window, labels and quality rating are kept: cropping doesn't change frames."""
    with connect() as conn:
        row = conn.execute(
            """select v.file_url, v.width, v.height
               from spins s join videos v on v.id = s.video_id where s.id = %s""",
            (spin_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Spin not found.")
    crop = None
    if body.crop:
        c = body.crop
        if c.x + c.w > row["width"] or c.y + c.h > row["height"]:
            raise HTTPException(400, f"The box goes outside the {row['width']}x{row['height']} frame.")
        crop = (c.x, c.y, c.w, c.h)

    video = ROOT / row["file_url"]
    final_dir = ROOT / "output" / video.stem
    tmp_root = ROOT / "output" / "_reprocess"
    shutil.rmtree(tmp_root, ignore_errors=True)
    try:
        # Extract into a scratch folder first, so a failure leaves the spin untouched.
        result = extract(video, ROOT / "models" / "pose_landmarker_heavy.task", tmp_root,
                         crop=crop, log=lambda *_: None)
        replace_keypoints(spin_id, tmp_root / video.stem, crop, log=lambda *_: None)
    except ValueError as e:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise HTTPException(400, str(e))
    except Exception as e:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise HTTPException(500, f"Reprocessing failed: {e}")

    # The database now matches the new extraction; swap the files in to match.
    old_dir = final_dir.with_name(final_dir.name + "._old")
    shutil.rmtree(old_dir, ignore_errors=True)
    if final_dir.exists():
        final_dir.rename(old_dir)
    (tmp_root / video.stem).rename(final_dir)
    shutil.rmtree(old_dir, ignore_errors=True)
    shutil.rmtree(tmp_root, ignore_errors=True)

    # New keypoints mean new features and predictions.
    compute(spin_id, log=lambda *_: None)
    predict(spin_id, log=lambda *_: None)

    return {"frames": result["frames"], "frames_without_pose": len(result["missing"])}


# ---------------------------------------------------------------------------
# Results dashboard
# ---------------------------------------------------------------------------

@app.get("/results")
def results_page():
    return FileResponse(STATIC / "results.html")


def markdown_table(path):
    """Rows of the first markdown table in a benchmarks/results file."""
    if not path.exists():
        return []
    rows = [line.strip().strip("|").split("|") for line in path.read_text().splitlines()
            if line.startswith("|") and not line.startswith("|---")]
    header, *body = [[c.strip() for c in r] for r in rows] or [[]]
    return [dict(zip(header, r)) for r in body]


@app.get("/api/results")
def results():
    """Everything the results page shows, read live from the database views."""
    with connect() as conn:
        totals = conn.execute(
            """select (select count(*) from videos) as videos,
                      (select count(*) from spins) as spins,
                      (select count(*) from frames) as frames,
                      (select count(*) from keypoints) as keypoints,
                      (select count(*) from coach_labels) as labeled,
                      (select count(*) from coach_position_segments) as segments,
                      (select count(*) from predictions) as predictions,
                      pg_size_pretty(pg_database_size(current_database())) as db_size"""
        ).fetchone()

        levels = conn.execute(
            """select spin_id, file, spin_type, dataset, assisted, true_level, predicted_level, error,
                      level_if_borderline_counts, rule_version, model_version
               from level_accuracy where coalesce(clip_quality, 'good') <> 'unusable'
               order by dataset desc, spin_id, assisted"""
        ).fetchall()

        revolutions = conn.execute(
            """select spin_id, file, spin_type, dataset, true_revolutions, detected_revolutions, error, feature_version
               from revolution_accuracy where coalesce(clip_quality, 'good') <> 'unusable'
               order by dataset desc, spin_id"""
        ).fetchall()

        # Per labeled frame: the coach's position vs. the detected one.
        positions = conn.execute(
            """select v.dataset,
                      case g.position when 'layback' then 'upright' else g.position end as truth,
                      coalesce(f.position, 'none') as detected,
                      count(*) as frames
               from coach_position_segments g
               join spins s  on s.id = g.spin_id
               join videos v on v.id = s.video_id
               join frames f on f.spin_id = g.spin_id and f.frame_no between g.start_frame and g.end_frame
               where g.position <> 'transition' and coalesce(v.clip_quality, 'good') <> 'unusable'
               group by 1, 2, 3"""
        ).fetchall()

        not_checked = [r["name"] for r in conn.execute(
            "select name from level_features where detection is null order by display_order")]
        checked = conn.execute(
            "select name, detection from level_features where detection is not null order by display_order").fetchall()
        rules = conn.execute(
            "select name, value, description from rule_parameters order by name").fetchall()

    bench = ROOT / "benchmarks" / "results"
    return {
        "totals": totals,
        "levels": levels,
        "revolutions": revolutions,
        "positions": positions,
        "checked_features": checked,
        "not_checked": not_checked,
        "rules": rules,
        "index_benchmark": markdown_table(bench / "index_stages.md"),
        "copy_benchmark": markdown_table(bench / "copy_vs_insert.md"),
    }
