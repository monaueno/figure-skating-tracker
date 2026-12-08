# Figure Skating Spin Level Detector

CS 452 Final Project, initial proposal

## 1. Project purpose and goals

**What it is:** A web app where you upload a video of a figure skating spin. Computer vision extracts the skater's joint positions, the system counts the features that define a spin level (revolutions, position changes, difficult variations), and it returns a **predicted level with an explanation**, for example: "Level 2: 3 revolutions in camel + 1 difficult variation."

**Why I'm building it:** I coach figure skating. Spin levels are defined by countable features, but skaters usually only get feedback from a judge or a coach's eye. I want a tool that is explainable and that learns how accurate it is from coach corrections.

**Goals**
- Upload a spin video and get a predicted level with a reason.
- Store every layer of the data (video, spin, frames, joint keypoints, features, predictions) in a well-designed relational database.
- Let a coach enter the true level, then measure model accuracy by rule version.
- Keep the level criteria in a database table instead of hard-coded, so rules are editable and versioned.
- Stretch: find similar spins with pgvector.

**Approach:** pose estimation plus explicit rules, instead of training an end-to-end model. Rules are explainable and need no large labeled dataset.

```
Video  →  Pose model  →  Joint keypoints  →  Feature extraction  →  Level rules  →  Predicted level + explanation
                                                                                          ↓
                                                                          Coach enters true level → accuracy tracking
```

## 2. ERD

Updated from the initial proposal to match [`schema.sql`](schema.sql). Changes to the live database are in [`migrations/`](migrations/).

```mermaid
erDiagram
  SKATERS |o--o{ VIDEOS : "optionally records"
  VIDEOS ||--|| SPINS : contains
  SPINS ||--o{ FRAMES : has
  FRAMES ||--o{ KEYPOINTS : has
  SPINS ||--o{ POSITION_SEGMENTS : "broken into"
  SPINS ||--o| SPIN_FEATURES : "extracted features"
  SPINS ||--o{ PREDICTIONS : predicted
  SPINS ||--o| COACH_LABELS : "labeled by coach"
  SPINS ||--o| SPIN_EMBEDDINGS : "optional"
  SPINS |o--o{ JOBS : "produced by"
  RULE_VERSIONS ||--o{ RULE_PARAMETERS : "settings for"
  RULE_VERSIONS ||--o{ PREDICTIONS : "applied in"
  COACH_LABELS ||--o{ COACH_LABEL_FEATURES : "features present"
  LEVEL_FEATURES ||--o{ COACH_LABEL_FEATURES : "labeled as"
  SPINS ||--o{ COACH_POSITION_SEGMENTS : "labeled by coach"

  SKATERS {
    bigint id PK
    text name
    int current_level
  }
  VIDEOS {
    bigint id PK
    bigint skater_id FK "nullable"
    text file_url "UNIQUE"
    real fps
    int width
    int height
    text clip_quality "nullable"
    text dataset "tuning or heldout"
    int crop_x "crop box, all four or none"
    int crop_y
    int crop_w
    int crop_h
    timestamptz recorded_at
    timestamptz uploaded_at
  }
  SPINS {
    bigint id PK
    bigint video_id FK "UNIQUE"
    text spin_type
    int start_frame
    int end_frame
  }
  FRAMES {
    bigint id PK
    bigint spin_id FK
    int frame_no "UNIQUE with spin_id"
    real rotation_angle
    text position
  }
  KEYPOINTS {
    bigint id PK
    bigint frame_id FK
    text joint "UNIQUE with frame_id"
    real x
    real y
    real z
    real visibility
  }
  POSITION_SEGMENTS {
    bigint id PK
    bigint spin_id FK
    text position
    int start_frame
    int end_frame
    real revolutions
  }
  SPIN_FEATURES {
    bigint spin_id PK, FK
    real revolutions
    int position_changes
    int difficult_variations
    real speed_rpm
    text feature_version
    timestamptz computed_at
  }
  RULE_VERSIONS {
    text rule_version PK
    timestamptz created_at
    text notes
  }
  RULE_PARAMETERS {
    text rule_version PK, FK
    text name PK
    real value
    text description
  }
  PREDICTIONS {
    bigint id PK
    bigint spin_id FK
    text model_version
    text rule_version FK
    int predicted_level
    bool assisted
    jsonb explanation
    timestamptz created_at
  }
  COACH_LABELS {
    bigint spin_id PK, FK
    int true_level
    int attempted_level "nullable"
    real true_revolutions
    text notes
    timestamptz labeled_at
  }
  COACH_POSITION_SEGMENTS {
    bigint id PK
    bigint spin_id FK
    text position
    text variation "nullable"
    int start_frame
    int end_frame
    real revolutions
    bool counted "nullable"
    text fail_reason "nullable"
    text note "nullable"
  }
  LEVEL_FEATURES {
    text code PK
    text name
    int display_order "UNIQUE"
    int max_per_spin
    bool qualifies_for_level_4
    text detection "nullable"
  }
  COACH_LABEL_FEATURES {
    bigint spin_id PK, FK
    text feature_code PK, FK
    int count
  }
  JOBS {
    bigint id PK
    text file_url
    text spin_type
    text status "queued, running, done, failed"
    int attempts
    text worker
    text error
    bigint spin_id FK "nullable"
  }
  SPIN_EMBEDDINGS {
    bigint spin_id PK, FK
    vector embedding
  }
```

**Notes**
- One video holds one spin (a combination spin is still one spin). `UNIQUE (video_id)` enforces this. Different positions live in `position_segments`.
- `frames` stores per-frame data once. `keypoints` stores one joint in one frame: 13 of MediaPipe's 33 landmarks (nose, shoulders, elbows, wrists, hips, knees, ankles).
- `keypoints.visibility` is MediaPipe's likelihood that a joint is unoccluded, not a measure of position accuracy. On test footage it was meaningful for limbs but stayed near 1.0 for torso joints even with the skater's back to the camera.
- `videos.fps` is `real` because phone clips record at non-integer rates (e.g. 30.28 fps), and spin speed is computed from it.
- Levels are stored as integers: 0 = Base, 1–4 = Level 1–4, enforced with CHECK constraints.
- `level_features` holds the 15 ISU spin level features (2026-27). A level is the number of valid features, capped at 4, and Level 4 also needs a feature with `qualifies_for_level_4`. `coach_label_features` records which features the coach saw in each spin (difficult variations can count twice), so detection can be scored feature by feature, not just on the final level. `coach_labels.true_revolutions` is the coach's hand count, the ground truth for the revolution counter.
- `predictions` can have many rows per spin (one per model and rule version). `coach_labels` has at most one true level per spin.
- Rules are versioned through `rule_versions`. Their settings (minimum revolutions, the borderline margin, 8 revolutions, the cap without a Level 4 qualifier) are rows in `rule_parameters`, so a rule change is a new rule version, not a code change; the counting logic is in `rules.py`. `level_features.detection` says how the system checks each feature, or is NULL if it can't yet. Both `rule_parameters` and `predictions` reference `rule_versions`, so a prediction can't cite a rule set that doesn't exist. (The original `level_rules` table stored a threshold per level, which doesn't match how levels are counted; it was dropped in migration 012.) The `level_accuracy` view puts each spin's latest prediction next to the coach's level.
- Skaters are optional: a video can be analyzed without saying whose it is (`videos.skater_id` is nullable). Requiring them again is one migration once every video has a skater.
- Clip quality has two parts: `videos.clip_quality` is the coach's rating (good, poor, unusable; empty = not reviewed), and the `spin_quality` view measures each spin from its keypoints (share of frames with a pose, skater size, skeleton jumps between frames, jitter) using `LAG` window functions. Unusable clips are kept but left out of accuracy. The view uses `security_invoker` so it obeys row level security.
- `videos.crop_*` is an optional box (pixels) that pose estimation ran inside. MediaPipe shrinks the whole frame to about 256 px before finding people, so a skater filmed from far away is easily missed or confused with others; cropping to where the skater spins fixed this on test footage (pose found in 30% of frames uncropped, 98% cropped). Keypoints are still stored as fractions of the full frame, so cropped and uncropped clips are comparable, and reprocessing with a crop replaces only `keypoints`, keeping frames, windows and labels.
- `spin_features.feature_version` records which counting method produced the values (`rotation.VERSION`, e.g. `rev-v1`). The `revolution_accuracy` view lines detected revolutions up with the coach's hand counts; `evaluate.py` summarizes it.
- `coach_position_segments` is the coach's ground truth for positions: frame ranges with a position, an optional variation (catch-foot, Biellmann…) and the revolutions held. An exclusion constraint (`btree_gist`) stops two segments of one spin from overlapping, enforced by the database rather than application code. `position_segments` is the detector's version of the same thing, so the two can be compared. `counted` and `fail_reason` record whether an attempted variation counted and why not (not held long enough, position not reached, not difficult, repeated), and `coach_labels.attempted_level` records the planned level, so the rules can be checked on their reasoning, not just the final level.
- `videos.dataset` marks each clip as `tuning` (used to develop the system) or `heldout` (only for the honest test). New videos default to held-out; `evaluate.py` and both accuracy views report the two sets separately.
- `jobs` is the processing queue (see section 8).
- Deleting a skater or video cascades to everything derived from it.
- Row Level Security is enabled on every table with no policies, so Supabase's public Data API can't read or write them. The backend connects as `postgres`, which bypasses RLS.
- Videos are stored in object storage. The database holds only the URL.

## 3. Rough system design

```mermaid
flowchart LR
  subgraph Public
    A[Web app<br/>React]
  end
  subgraph Private backend
    B[API<br/>FastAPI + JWT auth]
    C[(Object storage<br/>raw videos)]
    D[(Postgres + pgvector<br/>all tables + job queue)]
    E[Pose worker<br/>MediaPipe + level rules]
  end
  A -->|upload, view results| B
  B -->|presigned upload| C
  B -->|spin + job row| D
  E -->|polls jobs, writes results| D
  E -->|reads video| C
```

**Technology choices**

| Tool | Job | Why |
|---|---|---|
| React | Upload and results screens | Simple UI for coaches |
| FastAPI (Python) | API | Same language as the CV libraries |
| Supabase Storage / S3 | Video files | Videos are too large for the database |
| Postgres (Supabase) | All relational data and the job queue | Foreign keys, constraints, JSONB, window functions |
| pgvector | Similar-spin search (stretch) | Vectors inside Postgres, no second database |
| MediaPipe Pose | Joint positions from video | Free, runs on CPU, needs no training data |
| Pose worker | Background analysis | Analysis is slow, so it runs apart from the UI |

**Security boundaries:** only the browser is public. The DB, storage, and worker are private. Auth uses JWT. Uploads go through presigned URLs with file type and size checks. Videos may include minors, so they stay private and deletion cascades.

**Scaling:** about 3,900 keypoint rows per spin (13 joints × ~300 frames for a 10-second clip at 30 fps), so 1,000 spins is about 3.9M rows. The `UNIQUE (frame_id, joint)` constraint on `keypoints` doubles as the composite index that keeps per-frame lookups fast. Pose extraction is the bottleneck, so add more stateless workers. If needed later: partition `keypoints`, or move to TimescaleDB.

**Cost:** about $0 for the prototype (free tiers, worker on my laptop). Roughly $25–$50/month for a small deployment. 1,000 spins at about 20 MB each is about 20 GB of storage, under $1/month.

## 4. Initial daily goals

Dates are flexible; each day is about 1–2 hours of the 30–40 hour budget.

**Week 1: foundation**
- Day 1: Create the repo and Supabase project. Write the schema (core tables) and constraints.
- Day 2: Run MediaPipe on one sample spin video and look at the joint output.
- Day 3: Script that loads keypoints into `frames` and `keypoints`. Use bulk inserts.
- Day 4: Gather 10–15 spin videos and label their true levels (`coach_labels`).
- Day 5: Compute rotation angle per frame and count revolutions. This is the hardest feature.

**Week 2: rules and results**
- Day 6: Classify positions (upright, camel, sit) from joint angles and fill `position_segments`.
- Day 7: Build `spin_features` and the `level_rules` table. Predict a level and write `predictions` with an explanation.
- Day 8: FastAPI endpoints: upload, status, results.
- Day 9: Background worker that polls the job queue.
- Day 10: Accuracy queries (`predictions` vs `coach_labels` by `rule_version`).

**Week 3: UI and polish**
- Day 11: React upload and results screens.
- Day 12: Coach correction form.
- Day 13: Indexes and `EXPLAIN ANALYZE` before and after. Add a view and a window-function progress query.
- Day 14: Stretch: embeddings and pgvector similar-spin search.
- Day 15: Final testing, README, demo prep.

## 5. Optional UX sketch

```
+------------------------------------------+
|  Upload a spin video      [ Choose file ]|
+------------------------------------------+
|  Result                                  |
|  Predicted level: 2                      |
|  Why: 3 revolutions in camel,            |
|       1 difficult variation              |
|  Similar spins: [clip] [clip] [clip]     |
|                                          |
|  Coach: true level [ 3 v ]   [ Save ]    |
+------------------------------------------+
```
## 6. Results so far

Test set: 11 spins from 9 phone videos (clips from the stands cropped around the skater), labeled by the coach under the ISU 2026-27 rules. All 11 have a true level, features, a revolution count and a quality rating; 5 also have position segments. Run `compute_features.py` then `evaluate.py` to reproduce.

**Pose tracking.** On footage filmed from the stands, MediaPipe often missed the skater or tracked spectators (pose found in as few as 30% of frames). Cropping to where the skater spins raised it to 82-99% on every clip.

**Revolution counter** (`rotation.py`): counts swings of the signed shoulder width (right minus left shoulder x, in torso lengths).

| Version | Change | Mean error vs. coach (11 spins) | Within ±1 |
|---|---|---|---|
| none | raw signal | 4.3 revolutions | — |
| rev-v1 | 5-frame median smoothing | 1.36 | 7 |
| rev-v2 | 0.23 s smoothing, lower threshold | **1.00** (1.00 leave-one-out) | 8 |

Tried and rejected: adding the hip line (noisier than the shoulders), and counting the width's magnitude to survive left/right swaps (fixed one clip, hurt the rest). Known limitation: in catch-foot and arms-overhead positions MediaPipe can swap left and right when the back faces the camera, losing half-turns.

**Positions** (`positions.py`): three rules straight from the ISU definitions, using body measurements normalized by leg length:

- sit: hips within half a leg length of the skate (thigh at least level with the ice)
- camel: torso tilted over 45 degrees and free knee at about hip level or higher
- otherwise upright (layback and Biellmann are upright variations)

| Version | Change | Frames in the right position (5 spins) | Revolutions per segment |
|---|---|---|---|
| pos-v1 | rules + 0.3 s majority smoothing | 93% | mean error 0.29 |
| pos-v2 | merge runs held under 1 revolution | **95%** | mean error 0.29 |

The detector agrees with the coach on whether a position was held 2 revolutions in 7 of 12 segments; 4 of the 5 disagreements are holds the coach counted as 2 and the detector measured at 1.6-1.9. Holds near 2 revolutions will be reported as borderline rather than forced into pass or fail.

**Caveats.** The thresholds above were chosen while looking at these same spins, so these numbers are optimistic. Leave-one-out testing helps for the revolution counter; a held-out set of new clips is still needed for a fair final number. Sit is underrepresented (one labeled sit segment with poses, in one spin).

**Levels** (`rules.py`, `predict.py`, rule version `isu-2026-27-v1`, model `rev-v2+pos-v2+var-v1`). The system checks two features: raised-leg difficult variations (free foot above the head for 2+ revolutions) and 8 revolutions. Holds within 0.25 revolutions of a threshold are borderline. Every explanation lists the features it can't check, so a prediction is a lower bound with reasons.

| Result (11 spins) | |
|---|---|
| Exact level | 3 (5 if borderline holds count) |
| Within one level | 6 |
| Predicted too high | **0**: the prediction never overstated a level |
| Raised-leg difficult variation | found in 6 of the coach's 8, no false alarms |
| 8 revolutions | 0 of 3 (one borderline at 8.1; one in a sit variation the system can't see) |

Most of the gap is features the system can't see. If the coach's uncheckable features (entrances, exit, edge, jump, difficult change of position) are added to what the system found, 5 of 11 levels match exactly; the remaining misses are other variation types (layback, layover, broken leg) and camel revolutions undercounted.

**Assisted levels.** Each spin also gets an assisted prediction: what the system detects, plus the features the coach confirmed that the system can't check (entrance, exit, edge, jump, difficult change of position, variation types it doesn't recognize). Coach confirmations also settle borderline calls; detectable features are never taken from the coach, the system has to measure them. Because this uses the coach's own feature labels, it measures how well the system handles the parts it does check, not an independent prediction.

| Mode | Exact | Within one level | Too high |
|---|---|---|---|
| Automatic | 3 / 11 | 6 / 11 | 0 |
| Assisted | **9 / 11** | **11 / 11** | 0 |

Both assisted misses (spins 12 and 15) are the 8-revolutions feature, which the system measures itself: one is held in a sit variation it can't see, the other is a camel counted at 6.2 revolutions.

**Held-out test.** Everything above was tuned on the same 11 spins, so those numbers are optimistic. Two new spins (a combination and a layback, both phone screen recordings) were labeled and then run once through the unchanged system (rev-v2, pos-v2, var-v1, rules isu-2026-27-v1). Nothing was adjusted afterwards.

| Measure | Tuning set (11 spins) | Held-out (2 spins) |
|---|---|---|
| Total revolutions, mean error | 1.00 | 2.5 (-3, +2) |
| Revolutions per position segment, mean error | 0.29 | **0.14** |
| Agrees on the 2-revolution rule | 7 / 12 | 3 / 4 (miss: 1.9 vs. 2) |
| Frames in the right position | 90% | **55%** |
| Level exact, automatic | 3 / 11 | 1 / 2 |
| Level exact, assisted | 9 / 11 | 2 / 2 |
| Level predicted too high | 0 | 0 |

What held up: revolutions counted inside a position, assisted levels, and never overstating a level. What didn't: position detection on variations the tuning set didn't contain. A back camel (upper body arched up) was read as upright for the whole segment, and a back pancake sit (body folded over the leg) mostly as camel, because the position rules assume a forward-tilted torso for camel and dropped hips for sit. A front tuck sit (100%) and a layback (upright, 100%) were fine.

Two spins is a very small test: this is an early signal, not a final accuracy. If position detection is improved, these two clips become tuning clips for that version, and it will need new held-out clips. Screen recordings also have an irregular frame rate (about 34-39 fps here), so speeds on these clips are approximate; revolution and position counts are unaffected.

## 7. Performance

Reproduce with `benchmarks/` (`setup_bench.sql`, `run_benchmarks.py`, `copy_vs_insert.py`); full plans and tables are in `benchmarks/results/`. Index tests ran on a separate `bench` schema with 15 copies of the real spins (1,033,695 keypoints, about the README's 1,000-spin estimate), dropped afterwards.

**Indexes** (EXPLAIN ANALYZE, median of 5 warm runs):

| Query | A: primary keys only | B: production indexes | C: + covering index |
|---|---|---|---|
| Load a spin's joints (pipeline read) | 150 ms, seq scans | **7.3 ms**, index scans | 6.5 ms, index-only scan |
| Pose coverage per frame | 202 ms | **6.0 ms** | 6.0 ms |
| Delete a spin (cascade through 297 frames) | **22.2 s** | **44 ms** | 26 ms |
| Insert one spin's keypoints (8,593 rows) | 118 ms | 172 ms | 181 ms |
| Index size | 42 MB | 84 MB | 102 MB |

- Production's unique constraints, `frames (spin_id, frame_no)` and `keypoints (frame_id, joint)`, already create the indexes that matter: reads are 20-35x faster.
- The biggest effect is the cascading delete. Postgres doesn't index foreign-key columns automatically, so without an index on `keypoints.frame_id` each of the 297 deleted frames triggers a full scan of a million keypoints (22 seconds). The unique index covers that column, making it 500x faster.
- Indexes cost about 45% more time per insert, which is fine for this read-heavy workload.
- A covering index (`INCLUDE (x, y, z, visibility)`) enables index-only scans but saves under 1 ms here while adding 18 MB, because the data fits in memory. Not worth it at this size; production keeps option B.

**COPY vs. INSERT** (one spin, 3,861 keypoints, laptop to Supabase, 31 ms round trip):

| Method | Time | vs. COPY |
|---|---|---|
| One INSERT per row | 114.7 s | 640x slower |
| executemany (pipelined) | 0.32 s | 1.8x |
| Multi-row INSERT, 1,000 per statement | 0.46 s | 2.6x |
| **COPY** (used by `load_pose.py`) | **0.18 s** | — |

One INSERT per row pays a network round trip per row (3,861 x 31 ms ≈ 2 minutes). COPY streams everything in one command.

**Window functions.** The `spin_timeline` view walks each spin's detected positions in order with `ROW_NUMBER`, `LAG` (previous position, speed change) and a running `SUM` (revolutions so far), plus each segment's share of the spin and speed. The `spin_quality` view uses `LAG` for frame-to-frame motion and `percentile_cont` for medians.

**Other database features used:** an exclusion constraint (`btree_gist`) so a spin's position segments can't overlap; CHECK constraints including all-or-nothing crop columns; cascading deletes; versioned rules stored as data (`rule_versions`, `rule_parameters`); `security_invoker` views and row level security on every table; transactional loading so a failed upload leaves nothing behind.

## 8. Running it

```bash
.venv/bin/uvicorn app.main:app --reload     # the labeling page: http://127.0.0.1:8000
.venv/bin/python worker.py                  # in a second terminal: processes queued videos
```

The **Results** page (http://127.0.0.1:8000/results) shows level, revolution and position accuracy for the tuning and held-out sets, the database benchmarks, and the job queue live, all read from the database views.

Uploading a video (or clicking Process on files already in `videos/`) only inserts a `queued` row in `jobs` and returns; the page shows live status. `worker.py` claims the oldest queued job, runs pose estimation, loading, features and predictions, and marks the job `done` (with the new spin) or `failed` (with the error). A new video appears on the page with its predicted level.

Workers claim jobs with one atomic statement:

```sql
update jobs set status = 'running', worker = $1, attempts = attempts + 1, started_at = now()
where id = (select id from jobs where status = 'queued'
            order by created_at for update skip locked limit 1)
returning id, file_url, spin_type;
```

`FOR UPDATE` locks the chosen row; `SKIP LOCKED` makes other workers skip rows that are already locked instead of waiting. Several workers can run at once (start `worker.py` in more terminals) without ever taking the same job; tested with two workers started simultaneously, each claimed a different job. Supporting pieces: a partial index on queued jobs only, a partial unique index so a file can't be queued twice at once, and jobs left `running` by a stopped worker are requeued (immediately on Ctrl+C, or after 15 minutes if the worker crashed).

Command-line pipeline, without the page: `extract_pose.py` → `load_pose.py` → `compute_features.py` → `predict.py` → `evaluate.py`.
