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

## 2. Initial ERD

```mermaid
erDiagram
  SKATERS ||--o{ VIDEOS : records
  VIDEOS ||--|| SPINS : contains
  SPINS ||--o{ FRAMES : has
  FRAMES ||--o{ KEYPOINTS : has
  SPINS ||--o{ POSITION_SEGMENTS : "broken into"
  SPINS ||--|| SPIN_FEATURES : "extracted features"
  SPINS ||--o{ PREDICTIONS : predicted
  SPINS ||--o| COACH_LABELS : "labeled by coach"
  SPINS ||--o| SPIN_EMBEDDINGS : "optional"

  SKATERS {
    int id PK
    string name
    int current_level
  }
  VIDEOS {
    int id PK
    int skater_id FK
    string file_url
    int fps
    timestamp recorded_at
  }
  SPINS {
    int id PK
    int video_id FK "UNIQUE"
    string spin_type
    int start_frame
    int end_frame
  }
  FRAMES {
    int id PK
    int spin_id FK
    int frame_no
    float rotation_angle
    string position
  }
  KEYPOINTS {
    int id PK
    int frame_id FK
    string joint
    float x
    float y
    float confidence
  }
  POSITION_SEGMENTS {
    int id PK
    int spin_id FK
    string position
    int start_frame
    int end_frame
    float revolutions
  }
  SPIN_FEATURES {
    int spin_id PK
    float revolutions
    int position_changes
    bool difficult_variation
    float speed_rpm
  }
  PREDICTIONS {
    int id PK
    int spin_id FK
    string model_version
    string rule_version
    int predicted_level
    jsonb explanation
  }
  COACH_LABELS {
    int spin_id PK
    int true_level
    string notes
  }
  SPIN_EMBEDDINGS {
    int spin_id PK
    vector embedding
  }
  LEVEL_RULES {
    int id PK
    string rule_version
    int level
    string spin_type
    string required_feature
    float threshold
  }
```

**Notes**
- One video holds one spin (a combination spin is still one spin). `UNIQUE (video_id)` enforces this. Different positions live in `position_segments`.
- `frames` stores per-frame data once. `keypoints` stores one joint in one frame (about 10 joints per frame).
- `predictions` can have many rows per spin (one per model or rule version). `coach_labels` has at most one true level per spin.
- `level_rules` is a lookup table, versioned by `rule_version`, so rules can change without redeploying code.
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

**Scaling:** about 1,500 keypoint rows per spin (10 joints × 150 frames), so 1,000 spins is about 1.5M rows. A composite index on `keypoints (frame_id, joint)` keeps queries fast. Pose extraction is the bottleneck, so add more stateless workers. If needed later: partition `keypoints`, or move to TimescaleDB.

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