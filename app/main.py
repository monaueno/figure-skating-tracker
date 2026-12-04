"""Local labeling page: upload spins, enter their true level, compare with predictions.

Run from the project root:
    .venv/bin/uvicorn app.main:app --reload

Then open http://127.0.0.1:8000. It only listens on your own machine.
"""

import os
import re
import shutil
from pathlib import Path
from typing import Literal

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from extract_pose import extract
from load_pose import SPIN_TYPES, load

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"

load_dotenv(ROOT / ".env")
DATABASE_URL = os.environ["DATABASE_URL"]

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 GB

app = FastAPI(title="Spin labeler")


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


class LabelIn(BaseModel):
    spin_type: Literal[tuple(SPIN_TYPES)] | None = None
    # The coach's rating of the footage; None = not reviewed yet.
    clip_quality: Literal["good", "poor", "unusable"] | None = None
    start_frame: int = Field(ge=0)
    end_frame: int = Field(ge=0)
    true_level: int | None = Field(default=None, ge=0, le=4)
    true_revolutions: float | None = Field(default=None, ge=0)
    notes: str | None = None
    # feature code -> how many times it occurs (0 or missing = not present)
    features: dict[str, int] = {}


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
                   v.id as video_id, v.file_url, v.fps, v.clip_quality,
                   q.pose_found_rate, q.skater_size, q.skeleton_jumps, q.jitter,
                   (select count(*) from frames f where f.spin_id = s.id) as n_frames,
                   cl.true_level, cl.true_revolutions, cl.notes, cl.labeled_at,
                   coalesce(lf.features, '{}'::json) as features,
                   p.predicted_level, p.explanation, p.model_version, p.rule_version
            from spins s
            join videos v on v.id = s.video_id
            left join spin_quality q on q.spin_id = s.id
            left join coach_labels cl on cl.spin_id = s.id
            left join lateral (
                select json_object_agg(feature_code, count) as features
                from coach_label_features where spin_id = s.id
            ) lf on true
            left join lateral (
                select predicted_level, explanation, model_version, rule_version
                from predictions where spin_id = s.id
                order by created_at desc limit 1
            ) p on true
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
        for code, n in chosen.items():
            if code not in limits:
                raise HTTPException(400, f"Unknown feature: {code}")
            if n > limits[code]:
                raise HTTPException(400, f"{code} counts at most {limits[code]} per spin.")

        # All of this commits together, or not at all.
        with conn.transaction():
            conn.execute(
                """update spins set start_frame = %s, end_frame = %s,
                                    spin_type = coalesce(%s, spin_type)
                   where id = %s""",
                (label.start_frame, label.end_frame, label.spin_type, spin_id),
            )
            conn.execute(
                """update videos set clip_quality = %s
                   where id = (select video_id from spins where id = %s)""",
                (label.clip_quality, spin_id),
            )
            if label.true_level is None:
                # No level means no label; feature labels go with it (cascade).
                conn.execute("delete from coach_labels where spin_id = %s", (spin_id,))
            else:
                conn.execute(
                    """insert into coach_labels (spin_id, true_level, true_revolutions, notes)
                       values (%s, %s, %s, %s)
                       on conflict (spin_id) do update set
                           true_level = excluded.true_level,
                           true_revolutions = excluded.true_revolutions,
                           notes = excluded.notes,
                           labeled_at = now()""",
                    (spin_id, label.true_level, label.true_revolutions, label.notes or None),
                )
                conn.execute("delete from coach_label_features where spin_id = %s", (spin_id,))
                if chosen:
                    conn.cursor().executemany(
                        """insert into coach_label_features (spin_id, feature_code, count)
                           values (%s, %s, %s)""",
                        [(spin_id, code, n) for code, n in chosen.items()],
                    )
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
    """Save a clip, run pose estimation, and load it. The spin window starts as the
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
    # An uploaded file is our own copy, so remove it too if processing fails.
    return process_video(video, spin_type, keep_video_on_error=False)


def process_video(video, spin_type, keep_video_on_error):
    """Run pose estimation on videos/<name> and load it, with the window set to
    the whole clip. On failure, nothing is left half-processed."""
    out_dir = ROOT / "output" / video.stem
    try:
        result = extract(ROOT / video, ROOT / "models" / "pose_landmarker_heavy.task",
                         ROOT / "output", log=lambda *_: None)
        loaded = load(out_dir, spin_type, 0, result["frames"] - 1, video=video,
                      log=lambda *_: None)
    except Exception as e:
        shutil.rmtree(out_dir, ignore_errors=True)
        if not keep_video_on_error:
            (ROOT / video).unlink(missing_ok=True)
        if isinstance(e, ValueError):
            raise HTTPException(400, str(e))
        raise HTTPException(500, f"Processing failed: {e}")

    return {
        "spin_id": loaded["spin_id"],
        "file": video.name,
        "frames": result["frames"],
        "frames_without_pose": len(result["missing"]),
    }


def unprocessed_files():
    """Video files sitting directly in videos/ that aren't in the database yet."""
    with connect() as conn:
        loaded = {r["file_url"] for r in conn.execute("select file_url from videos")}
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
    # This is the user's own file: keep it even if processing fails.
    return process_video(Path("videos") / item.file, item.spin_type, keep_video_on_error=True)
