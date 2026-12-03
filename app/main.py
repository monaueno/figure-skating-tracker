"""Local labeling page: watch each spin, enter its true level, compare with predictions.

Run from the project root:
    .venv/bin/uvicorn app.main:app --reload

Then open http://127.0.0.1:8000. It only listens on your own machine.
"""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"

load_dotenv(ROOT / ".env")
DATABASE_URL = os.environ["DATABASE_URL"]

app = FastAPI(title="Spin labeler")


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


class LabelIn(BaseModel):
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
                   v.id as video_id, v.file_url, v.fps,
                   (select count(*) from frames f where f.spin_id = s.id) as n_frames,
                   cl.true_level, cl.true_revolutions, cl.notes, cl.labeled_at,
                   coalesce(lf.features, '{}'::json) as features,
                   p.predicted_level, p.explanation, p.model_version, p.rule_version
            from spins s
            join videos v on v.id = s.video_id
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
                "update spins set start_frame = %s, end_frame = %s where id = %s",
                (label.start_frame, label.end_frame, spin_id),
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
