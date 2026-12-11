# Final Report: Figure Skating Spin Level Detector

CS 452 Final Project

## Project summary

You upload a phone video of a figure skating spin. The system uses MediaPipe pose estimation to find the skater's joints in every frame. From those joints it counts revolutions, finds positions (upright, camel, sit) and spots difficult variations. It then applies the ISU 2026-27 level rules, which are stored as data in Postgres, and returns a predicted level with an explanation. A coach can enter the true level, and the database tracks how accurate each rule version is.

## Diagrams

### System design

```mermaid
flowchart LR
  subgraph Browser
    A[Labeling page<br/>+ Results page]
  end
  subgraph Backend
    B[FastAPI<br/>app/main.py]
    W1[worker.py #1]
    W2[worker.py #2..n]
    F[(Video files<br/>videos/, output/)]
  end
  D[(Supabase Postgres<br/>16 tables, views,<br/>jobs queue)]
  A -->|upload, label, view| B
  B -->|save file| F
  B -->|insert queued job| D
  W1 -->|claim job<br/>FOR UPDATE SKIP LOCKED| D
  W2 -->|claim job| D
  W1 -->|read video, write annotated.mp4| F
  W1 -->|COPY keypoints, features, predictions| D
```

### Processing pipeline

```mermaid
flowchart LR
  V[Video] --> P[extract_pose.py<br/>MediaPipe Pose<br/>13 joints/frame]
  P --> L[load_pose.py<br/>COPY into frames + keypoints]
  L --> C[compute_features.py<br/>rotation.py: revolutions<br/>positions.py: positions]
  C --> R[predict.py + rules.py<br/>rules read from rule_parameters]
  R --> O[Predicted level<br/>+ JSON explanation]
  O --> E[evaluate.py / views<br/>vs coach_labels]
```

### ERD

```mermaid
erDiagram
  SKATERS |o--o{ VIDEOS : "optionally records"
  VIDEOS ||--|| SPINS : contains
  SPINS ||--o{ FRAMES : has
  FRAMES ||--o{ KEYPOINTS : has
  SPINS ||--o{ POSITION_SEGMENTS : "detected"
  SPINS ||--o{ COACH_POSITION_SEGMENTS : "labeled by coach"
  SPINS ||--o| SPIN_FEATURES : "extracted features"
  SPINS ||--o{ PREDICTIONS : predicted
  SPINS ||--o| COACH_LABELS : "true level"
  SPINS |o--o{ JOBS : "produced by"
  RULE_VERSIONS ||--o{ RULE_PARAMETERS : "settings for"
  RULE_VERSIONS ||--o{ PREDICTIONS : "applied in"
  COACH_LABELS ||--o{ COACH_LABEL_FEATURES : "features present"
  LEVEL_FEATURES ||--o{ COACH_LABEL_FEATURES : "labeled as"
```

The full ERD with every column is in [README.md §2](README.md#2-erd), and the DDL is in [`schema.sql`](schema.sql) plus [`migrations/`](migrations/).

### Revolution counter output

Each panel plots one spin's signed shoulder width over time. Each dotted line marks a turn the counter detected, and the title compares that count with the coach's hand count.

![Revolution detection across 11 spins](docs/rotation.png)

## Demo

![Pose tracking on a camel spin](docs/demo.gif)

*Six seconds of a camel spin (spin 15) with MediaPipe's skeleton drawn over the skater. The full annotated clips are in `output/<clip>/annotated.mp4`.*

<!-- TODO: add a screen recording of the web app: upload → job queued → worker processes → predicted level appears → coach saves a label → /results page -->

## What did you learn?

1. **For explainable predictions on a small dataset, rules beat training a model.** I had 13 labeled spins, far too few to train a classifier end to end. Measuring things the ISU rulebook already defines (revolutions, held positions, a raised free leg) let every prediction say *why* it got its level. It also lets the system list what it can't check. The automatic prediction never placed a spin above its true level.
2. **Evaluating honestly is harder than building.** I tuned the thresholds on the same 11 spins I measured them on, so those numbers were optimistic. Testing on held-out clips showed the gap. Revolutions within a position were *more* accurate on new clips (0.14 mean error vs 0.29). Position detection dropped from 90% to 55% of frames because of variations the tuning set didn't include (back camel, pancake sit). I added a `videos.dataset` column so tuning and held-out results are always reported separately.
3. **Postgres doesn't index foreign keys for you, and that matters most on deletes.** With 1M keypoints and no index on `keypoints.frame_id`, deleting one spin took **22 seconds**, because the cascade scanned the whole table once for each of its 297 frames. The `UNIQUE (frame_id, joint)` constraint already creates the index that cuts this to **44 ms**.
4. **Bulk loading changes everything.** Inserting one spin's 3,861 keypoints with one INSERT per row took **115 s**, because every row paid a 31 ms network round trip. `COPY` took **0.18 s**.
5. **Garbage in, garbage out for pose models.** MediaPipe shrinks each frame to about 256 px before it looks for people. On footage shot from the stands it found the skater in as few as 30% of frames, and sometimes tracked spectators instead. Storing a crop box per video raised that to 82–99%.
6. **The database can enforce correctness itself.** An exclusion constraint stops the coach's position segments from overlapping. CHECK constraints keep level values valid and make the crop columns all-or-nothing. Rules are stored as versioned rows. All of this caught bugs that application code would have let through.

## Does your project integrate with AI?

**Yes. It uses computer vision, not a language model.**

- **MediaPipe Pose Landmarker (heavy model)** is a pretrained neural network that finds 33 body landmarks in each video frame. I keep 13 of them (nose, shoulders, elbows, wrists, hips, knees, ankles) with x/y/z and a visibility score, and store them in the `keypoints` table.
- Everything after the pose model is **deterministic and explainable**. Revolutions are counted from swings of the signed shoulder width. Positions come from joint angles normalized by leg length. Levels come from versioned ISU rules. Each prediction stores a JSONB explanation, for example "Level 2: 3 revolutions in camel + 1 difficult variation", and lists the features it couldn't check.
- **The feedback loop:** coaches enter true levels, true revolution counts and position segments. The `level_accuracy` and `revolution_accuracy` views then score each rule version against those labels. Each new rule version is measured, not guessed.
- I chose not to use an end-to-end model. It would need a large labeled dataset and couldn't explain its answers, which is the reason the tool exists.

## How did you use AI to build your project?

<!-- Fill in / adjust to match what you actually did. -->

- **Claude Code** was my pair programmer throughout. I used it to write and refactor the pipeline scripts, debug MediaPipe output and design migrations.
- **Supabase agent skills** (`supabase`, `supabase-postgres-best-practices`, tracked in `skills-lock.json`) gave the assistant Postgres best practices. These influenced the indexing, row level security, `security_invoker` views and the `FOR UPDATE SKIP LOCKED` job queue.
- **Iterating on the signal processing:** I used AI to propose and test changes to the revolution counter and the position rules. Each change got a version tag (`rev-v1` → `rev-v2`, `pos-v1` → `pos-v2`) and was kept only if it lowered error against my labels. Ideas that made things worse were rejected and recorded in the README, such as adding the hip line or counting the magnitude of the shoulder width.
- **Benchmarks:** AI helped write the `benchmarks/` scripts (EXPLAIN ANALYZE at three index stages, and COPY vs INSERT).
- **What I did myself:** labeling every spin under the ISU rules (levels, features, revolution counts, position segments), deciding which features the system should try to detect, and checking the results with a coach's eye.

## Why this project is interesting to you

I coach figure skating. Spin levels are defined by features you can count: revolutions, position changes, difficult variations. Even so, skaters usually only find out their level from a judge at a competition or from a coach watching live. A spin happens fast, and it's easy to miss whether a position was held for 2 full revolutions. I wanted a tool that gives skaters the same kind of reasoning a judge uses, explains itself, and improves in ways I can measure as coaches correct it. The project also brought together two things I care about: the sport, and building a database where every layer of data (video → frames → joints → features → predictions → labels) is stored, linked and queryable.

## Failover, scaling, performance, authentication, concurrency

### Concurrency

Uploads are separate from processing. `POST /api/upload` only inserts a `queued` row in `jobs` and returns. Workers claim jobs with one atomic statement:

```sql
update jobs set status = 'running', worker = $1, attempts = attempts + 1, started_at = now()
where id = (select id from jobs where status = 'queued'
            order by created_at for update skip locked limit 1)
returning id, file_url, spin_type;
```

`FOR UPDATE` locks the chosen row. `SKIP LOCKED` makes other workers move past it instead of waiting, so any number of workers can run without two of them taking the same job. I tested this with two workers started at the same moment: each claimed a different job. A **partial unique index** prevents the same file from being queued twice at once.

### Failover

- **Worker crash:** jobs left `running` for more than 15 minutes are requeued when a worker starts.
- **Worker stopped (Ctrl+C):** the job goes back to `queued` right away.
- **Pipeline error:** the job is marked `failed` with its error message, the attempt counter goes up, and any half-written output is deleted. Loading runs in a transaction, so a failed load leaves no partial rows in the database.
- **Database:** Supabase manages Postgres with automated backups. The app has no read replica or multi-region failover. That isn't needed at this scale, but it would be the next step for a production service.

### Scaling

- **Data volume:** about 3,900 keypoint rows per spin, so 1,000 spins is about 3.9M rows. The benchmark used 1.03M keypoints, and the indexed reads still took 6–7 ms.
- **Compute:** pose estimation is the bottleneck, at roughly real time on a laptop CPU. Workers are stateless and share only the database queue, so scaling out means starting more `worker.py` processes on more machines.
- **Later:** partition `keypoints` by spin, move video files to object storage (Supabase Storage or S3), and add pgvector similar-spin search.

### Performance

The full results are in [README.md §7](README.md#7-performance) and [`benchmarks/results/`](benchmarks/results/).

| Query (1M keypoints) | No indexes | Production indexes |
|---|---|---|
| Load a spin's joints | 150 ms | **7.3 ms** |
| Pose coverage per frame | 202 ms | **6.0 ms** |
| Delete a spin (cascade) | 22.2 s | **44 ms** |

| Load one spin (3,861 rows) | Time |
|---|---|
| One INSERT per row | 114.7 s |
| executemany | 0.32 s |
| **COPY** | **0.18 s** |

I tested a covering index (`INCLUDE (x, y, z, visibility)`) and rejected it. It saved under 1 ms and added 18 MB, because the data already fits in memory.

### Authentication and security

- **Database:** row level security is enabled on every table with no policies. Supabase's public Data API therefore can't read or write anything, and only the backend can, through its `DATABASE_URL`. Views use `security_invoker`, so they follow the same rules.
- **Secrets:** the connection string lives in `.env`, which is gitignored.
- **Privacy:** videos can show minors, so they stay out of git (`videos/` and `output/` are ignored). Deleting a skater or video cascades to every row derived from it.
- **Not yet built:** user login. The app currently runs on localhost for a single coach. The planned design is JWT authentication in FastAPI (for example Supabase Auth), with presigned upload URLs that check file type and size, and per-coach RLS policies so each coach sees only their own skaters.
