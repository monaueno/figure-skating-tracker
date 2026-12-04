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
  RULE_VERSIONS ||--o{ LEVEL_RULES : defines
  RULE_VERSIONS ||--o{ PREDICTIONS : "applied in"
  COACH_LABELS ||--o{ COACH_LABEL_FEATURES : "features present"
  LEVEL_FEATURES ||--o{ COACH_LABEL_FEATURES : "labeled as"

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
  LEVEL_RULES {
    bigint id PK
    text rule_version FK
    int level
    text spin_type
    text required_feature
    real threshold
  }
  PREDICTIONS {
    bigint id PK
    bigint spin_id FK
    text model_version
    text rule_version FK
    int predicted_level
    jsonb explanation
    timestamptz created_at
  }
  COACH_LABELS {
    bigint spin_id PK, FK
    int true_level
    real true_revolutions
    text notes
    timestamptz labeled_at
  }
  LEVEL_FEATURES {
    text code PK
    text name
    int display_order "UNIQUE"
    int max_per_spin
    bool qualifies_for_level_4
  }
  COACH_LABEL_FEATURES {
    bigint spin_id PK, FK
    text feature_code PK, FK
    int count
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
- `level_rules` is a lookup table, versioned through `rule_versions`, so rules can change without redeploying code. Both `level_rules` and `predictions` reference `rule_versions`, so a prediction can't cite a rule set that doesn't exist.
- Skaters are optional: a video can be analyzed without saying whose it is (`videos.skater_id` is nullable). Requiring them again is one migration once every video has a skater.
- Clip quality has two parts: `videos.clip_quality` is the coach's rating (good, poor, unusable; empty = not reviewed), and the `spin_quality` view measures each spin from its keypoints (share of frames with a pose, skater size, skeleton jumps between frames, jitter) using `LAG` window functions. Unusable clips are kept but left out of accuracy. The view uses `security_invoker` so it obeys row level security.
- `videos.crop_*` is an optional box (pixels) that pose estimation ran inside. MediaPipe shrinks the whole frame to about 256 px before finding people, so a skater filmed from far away is easily missed or confused with others; cropping to where the skater spins fixed this on test footage (pose found in 30% of frames uncropped, 98% cropped). Keypoints are still stored as fractions of the full frame, so cropped and uncropped clips are comparable, and reprocessing with a crop replaces only `keypoints`, keeping frames, windows and labels.
- `spin_features.feature_version` records which counting method produced the values (`rotation.VERSION`, e.g. `rev-v1`). The `revolution_accuracy` view lines detected revolutions up with the coach's hand counts; `evaluate.py` summarizes it.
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