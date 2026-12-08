-- Figure Skating Spin Level Detector: schema
-- Run in the Supabase SQL editor or with psql. Wrapped in a transaction,
-- so if any statement fails, nothing is created and you can fix and rerun.
--
-- Level convention used throughout: 0 = Base, 1-4 = Level 1-4.

begin;

-- ---------------------------------------------------------------------------
-- People and raw uploads
-- ---------------------------------------------------------------------------

create table skaters (
    id            bigint generated always as identity primary key,
    name          text not null,
    current_level int check (current_level between 0 and 4)
);

create table videos (
    id          bigint generated always as identity primary key,
    -- Optional for now (see migrations/004). Deleting a skater deletes their
    -- videos and everything derived from them.
    skater_id   bigint references skaters (id) on delete cascade,
    file_url    text   not null unique,
    fps         real   not null check (fps > 0),
    width       int    check (width > 0),   -- pixels; x and y are stored as fractions
    height      int    check (height > 0),
    -- Coach's rating of the footage. NULL = not reviewed yet.
    clip_quality text  check (clip_quality in ('good', 'poor', 'unusable')),
    -- tuning: used to develop the system. heldout: only for the honest test.
    dataset     text   not null default 'heldout' check (dataset in ('tuning', 'heldout')),
    -- Optional crop box (pixels). Pose estimation ran on just this box; keypoints
    -- are still fractions of the full frame. All four set together, or none.
    crop_x      int    check (crop_x >= 0),
    crop_y      int    check (crop_y >= 0),
    crop_w      int    check (crop_w > 0),
    crop_h      int    check (crop_h > 0),
    recorded_at timestamptz,
    uploaded_at timestamptz not null default now(),
    constraint videos_crop_all_or_none check (
        (crop_x is null) = (crop_y is null)
        and (crop_y is null) = (crop_w is null)
        and (crop_w is null) = (crop_h is null))
);

-- Postgres does not index foreign keys automatically.
create index videos_skater_id_idx on videos (skater_id);

-- ---------------------------------------------------------------------------
-- Spins and per-frame pose data
-- ---------------------------------------------------------------------------

create table spins (
    id          bigint generated always as identity primary key,
    -- One video holds exactly one spin.
    video_id    bigint not null unique references videos (id) on delete cascade,
    spin_type   text   not null
                check (spin_type in ('upright', 'layback', 'camel', 'sit', 'combination')),
    start_frame int    not null check (start_frame >= 0),
    end_frame   int    not null,
    check (end_frame > start_frame)
);

create table frames (
    id             bigint generated always as identity primary key,
    spin_id        bigint not null references spins (id) on delete cascade,
    frame_no       int    not null check (frame_no >= 0),
    rotation_angle real,   -- filled in on Day 5
    position       text    -- filled in on Day 6
                   check (position in ('upright', 'layback', 'camel', 'sit', 'transition')),
    unique (spin_id, frame_no)
);

create table keypoints (
    id         bigint generated always as identity primary key,
    frame_id   bigint not null references frames (id) on delete cascade,
    -- Subset of MediaPipe Pose's 33 landmarks. Edit this list after Day 2.
    joint      text   not null check (joint in (
                   'nose',
                   'left_shoulder', 'right_shoulder',
                   'left_elbow',    'right_elbow',
                   'left_wrist',    'right_wrist',
                   'left_hip',      'right_hip',
                   'left_knee',     'right_knee',
                   'left_ankle',    'right_ankle')),
    x          real   not null,
    y          real   not null,
    z          real,   -- MediaPipe relative depth, same scale as x
    -- MediaPipe visibility: likelihood the joint is unoccluded, not position
    -- accuracy. Meaningful for limbs; near 1.0 for torso joints even when hidden.
    visibility real   not null check (visibility between 0 and 1),
    -- One row per joint per frame. Also serves as the (frame_id, joint) index.
    unique (frame_id, joint)
);

-- ---------------------------------------------------------------------------
-- Derived features
-- ---------------------------------------------------------------------------

create table position_segments (
    id          bigint generated always as identity primary key,
    spin_id     bigint not null references spins (id) on delete cascade,
    position    text   not null
                check (position in ('upright', 'layback', 'camel', 'sit', 'transition')),
    start_frame int    not null check (start_frame >= 0),
    end_frame   int    not null,
    revolutions real   check (revolutions >= 0),
    check (end_frame > start_frame),
    unique (spin_id, start_frame)
);

create table spin_features (
    spin_id              bigint primary key references spins (id) on delete cascade,
    revolutions          real check (revolutions >= 0),
    position_changes     int  check (position_changes >= 0),
    difficult_variations int  check (difficult_variations >= 0),
    speed_rpm            real check (speed_rpm > 0),
    -- Which method produced these values (e.g. rev-v1, see rotation.py).
    feature_version      text not null default 'unknown',
    computed_at          timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Rules, predictions, and ground truth
-- ---------------------------------------------------------------------------

-- One row per rule set, so rule_parameters and predictions can both reference it.
create table rule_versions (
    rule_version text primary key,
    created_at   timestamptz not null default now(),
    notes        text
);

create table rule_parameters (
    rule_version text not null references rule_versions (rule_version) on delete cascade,
    name         text not null,
    value        real not null,
    description  text not null,
    primary key (rule_version, name)
);

create table predictions (
    id              bigint generated always as identity primary key,
    spin_id         bigint not null references spins (id) on delete cascade,
    model_version   text   not null,
    rule_version    text   not null references rule_versions (rule_version),
    predicted_level int    not null check (predicted_level between 0 and 4),
    explanation     jsonb  not null,
    created_at      timestamptz not null default now(),
    -- false: only what the system detects. true: plus features the coach
    -- confirmed that the system can't check.
    assisted        boolean not null default false,
    -- Rerunning the same model + rules on a spin updates, not duplicates.
    constraint predictions_one_per_version unique (spin_id, model_version, rule_version, assisted)
);

create table coach_labels (
    spin_id    bigint primary key references spins (id) on delete cascade,
    true_level int    not null check (true_level between 0 and 4),
    true_revolutions real check (true_revolutions >= 0),
    -- The level the spin was planned or attempted at. Optional.
    attempted_level  int  check (attempted_level between 0 and 4),
    notes      text,
    labeled_at timestamptz not null default now()
);

-- The coach's position segments: ground truth for position detection and for
-- revolutions held in each position. Segments of one spin can't overlap; the
-- exclusion constraint needs btree_gist to combine = and && in one index.
create extension if not exists btree_gist with schema extensions;

create table coach_position_segments (
    id          bigint generated always as identity primary key,
    spin_id     bigint not null references spins (id) on delete cascade,
    position    text   not null
                check (position in ('upright', 'layback', 'camel', 'sit', 'transition')),
    -- Optional detail for difficult variations, e.g. 'catch-foot', 'biellmann',
    -- 'broken leg', 'layover'. Free text for now; Day 7 decides what counts.
    variation   text,
    start_frame int    not null check (start_frame >= 0),
    end_frame   int    not null,
    revolutions real   check (revolutions >= 0),
    -- Did the variation count as a feature, and if not, why? counted is NULL
    -- for plain positions that weren't trying to be a feature.
    counted     boolean,
    fail_reason text   check (fail_reason in
                    ('not_held', 'position_not_reached', 'not_difficult', 'repeated', 'other')),
    note        text,
    check (end_frame > start_frame),
    constraint coach_segments_reason_only_if_not_counted
        check (fail_reason is null or counted is false),
    constraint coach_segments_no_overlap exclude using gist (
        spin_id with =,
        int4range(start_frame, end_frame, '[]') with &&
    )
);

-- 2026-27 ISU spin level features. Level = number of valid features (max 4);
-- Level 4 needs at least one feature with qualifies_for_level_4.
create table level_features (
    code                  text primary key,
    name                  text not null,
    display_order         int  not null unique,
    -- How many of this feature can count in one spin (difficult variations: 2).
    max_per_spin          int  not null default 1 check (max_per_spin between 1 and 4),
    qualifies_for_level_4 boolean not null default false,
    -- How the system checks this feature, or NULL if it can't yet.
    detection             text
);

create table coach_label_features (
    spin_id      bigint not null references coach_labels (spin_id) on delete cascade,
    feature_code text   not null references level_features (code),
    count        int    not null default 1 check (count >= 1),
    primary key (spin_id, feature_code)
);

insert into level_features (code, name, display_order, max_per_spin, qualifies_for_level_4) values
    ('difficult_variation',          'Difficult spin variation',            1, 2, false),
    ('difficult_entrance',           'Difficult entrance',                  2, 1, false),
    ('difficult_exit',               'Difficult exit',                      3, 1, true),
    ('change_foot_jump',             'Change of foot executed by a jump',   4, 1, false),
    ('jump_same_foot',               'Jump within the spin (same foot)',    5, 1, false),
    ('difficult_change_of_position', 'Difficult change of position',        6, 1, false),
    ('change_of_edge',               'Clear change of edge',                7, 1, true),
    ('both_directions',              'Both directions',                     8, 1, true),
    ('increase_of_speed',            'Clear increase of speed',             9, 1, true),
    ('eight_revolutions',            'At least 8 revolutions (camel, layback or difficult variation)', 10, 1, false),
    ('difficult_flying_entry',       'Difficult flying entry variation',   11, 1, true),
    ('difficult_blade_feature',      'Difficult blade feature',            12, 1, false),
    ('windmills',                    'Windmills',                          13, 1, true),
    ('layback_position_change',      'Layback position change',            14, 1, false),
    ('biellmann_after_layback',      'Biellmann after layback',            15, 1, false);

-- Stretch goal (Day 14). The vector extension is already enabled.
-- Set the dimension once you know your embedding size.
-- create table spin_embeddings (
--     spin_id   bigint primary key references spins (id) on delete cascade,
--     embedding vector(64) not null
-- );

-- Measured quality within each spin's window:
--   pose_found_rate  share of frames where MediaPipe found a person
--   skater_size      median height (or width, if larger) of the skeleton, as a
--                    fraction of frame height. Small skaters give noisy joints.
--   skeleton_jumps   frames where the hip midpoint moved more than half a torso
--                    length in one frame: usually the skeleton switching people.
--                    Torso length is the spin's median, since folded positions
--                    shrink it on screen.
--   jitter           median frame-to-frame change in hip velocity, in torso
--                    lengths. Smooth motion is near 0; blur and noise raise it.
-- security_invoker makes the view obey the tables' row level security, so
-- Supabase's public API can't read keypoints through it.
create view spin_quality with (security_invoker = true) as
with win as (
    select s.id as spin_id, f.id as frame_id, f.frame_no, v.width, v.height,
           coalesce(v.crop_h, v.height) as analyzed_height
    from spins s
    join videos v on v.id = s.video_id
    join frames f on f.spin_id = s.id
    where f.frame_no between s.start_frame and s.end_frame
),
per_frame as (
    select w.spin_id, w.frame_no,
           count(k.id) > 0 as pose_found,
           greatest((max(k.x) - min(k.x)) * w.width, (max(k.y) - min(k.y)) * w.height)
               / w.analyzed_height as size,
           avg(k.x) filter (where k.joint in ('left_hip', 'right_hip')) * w.width  as hip_x,
           avg(k.y) filter (where k.joint in ('left_hip', 'right_hip')) * w.height as hip_y,
           sqrt(power((avg(k.x) filter (where k.joint in ('left_shoulder', 'right_shoulder'))
                     - avg(k.x) filter (where k.joint in ('left_hip', 'right_hip'))) * w.width, 2)
              + power((avg(k.y) filter (where k.joint in ('left_shoulder', 'right_shoulder'))
                     - avg(k.y) filter (where k.joint in ('left_hip', 'right_hip'))) * w.height, 2))
               as torso
    from win w
    left join keypoints k on k.frame_id = w.frame_id
    group by w.spin_id, w.frame_no, w.width, w.height, w.analyzed_height
),
velocity as (
    select *,
           hip_x - lag(hip_x) over w as vx,
           hip_y - lag(hip_y) over w as vy
    from per_frame
    window w as (partition by spin_id order by frame_no)
),
-- Measure movement against the skater's typical torso length for the whole
-- spin, not each frame's: in folded positions the torso looks tiny on screen,
-- which made small wobbles count as jumps.
scale as (
    select spin_id, percentile_cont(0.5) within group (order by torso) as torso
    from per_frame
    where torso > 0
    group by spin_id
),
motion as (
    select v.*,
           sqrt(power(vx, 2) + power(vy, 2)) / nullif(sc.torso, 0) as step,
           sqrt(power(vx - lag(vx) over w, 2) + power(vy - lag(vy) over w, 2))
               / nullif(sc.torso, 0) as jerk
    from velocity v
    join scale sc using (spin_id)
    window w as (partition by v.spin_id order by v.frame_no)
)
select spin_id,
       count(*)                                                    as frames_in_window,
       avg(pose_found::int)::real                                  as pose_found_rate,
       (percentile_cont(0.5) within group (order by size))::real   as skater_size,
       count(*) filter (where step > 0.5)::int                     as skeleton_jumps,
       (percentile_cont(0.5) within group (order by jerk))::real   as jitter
from motion
group by spin_id;

-- One row per spin that has both a detected and a hand-counted revolution total.
-- error > 0 means the detector counted too many. Unusable clips are included but
-- flagged, so summaries can leave them out.
create view revolution_accuracy with (security_invoker = true) as
select s.id                                    as spin_id,
       split_part(v.file_url, '/', 2)          as file,
       s.spin_type,
       v.clip_quality,
       sf.feature_version,
       cl.true_revolutions,
       sf.revolutions                          as detected_revolutions,
       sf.revolutions - cl.true_revolutions    as error,
       abs(sf.revolutions - cl.true_revolutions) as abs_error,
       v.crop_w is not null                    as cropped,
       v.dataset
from spins s
join videos v         on v.id = s.video_id
join spin_features sf on sf.spin_id = s.id
join coach_labels cl  on cl.spin_id = s.id
where cl.true_revolutions is not null
  and sf.revolutions is not null;

-- Latest automatic and assisted prediction per spin next to the coach's true level.
create view level_accuracy with (security_invoker = true) as
select p.spin_id,
       split_part(v.file_url, '/', 2) as file,
       s.spin_type,
       v.clip_quality,
       p.assisted,
       p.rule_version,
       p.model_version,
       cl.true_level,
       p.predicted_level,
       p.predicted_level - cl.true_level as error,
       (p.explanation ->> 'level_if_borderline_counts')::int as level_if_borderline_counts,
       v.dataset
from (
    select distinct on (spin_id, assisted) *
    from predictions
    order by spin_id, assisted, created_at desc
) p
join spins s         on s.id = p.spin_id
join videos v        on v.id = s.video_id
join coach_labels cl on cl.spin_id = p.spin_id;

-- spin_timeline: each spin's detected positions in order, using window functions.
-- One row per position segment with the previous position, revolutions so far,
-- share of the spin, and speed per segment with the change from the previous
-- segment (the raw material for the "clear increase of speed" feature).

create view spin_timeline with (security_invoker = true) as
with seg as (
    select ps.spin_id,
           row_number() over w                         as segment_no,
           lag(ps.position) over w                     as previous_position,
           ps.position,
           ps.start_frame,
           ps.end_frame,
           (ps.end_frame - ps.start_frame + 1) / v.fps as seconds,
           ps.revolutions,
           sum(ps.revolutions) over (w rows between unbounded preceding and current row) as revolutions_so_far,
           ps.revolutions / nullif(sum(ps.revolutions) over (partition by ps.spin_id), 0) as share_of_spin,
           ps.revolutions * 60 * v.fps / (ps.end_frame - ps.start_frame + 1) as rpm
    from position_segments ps
    join spins s  on s.id = ps.spin_id
    join videos v on v.id = s.video_id
    window w as (partition by ps.spin_id order by ps.start_frame)
)
select spin_id, segment_no, previous_position, position, start_frame, end_frame,
       round(seconds::numeric, 2)             as seconds,
       revolutions,
       round(revolutions_so_far::numeric, 2)  as revolutions_so_far,
       round((share_of_spin * 100)::numeric)  as percent_of_spin,
       round(rpm::numeric)                    as rpm,
       round((rpm - lag(rpm) over (partition by spin_id order by segment_no))::numeric) as rpm_change
from seg;

-- Job queue for video processing, kept in Postgres.
--
-- The web app only inserts a 'queued' row and returns. Worker processes
-- (worker.py) claim jobs with SELECT ... FOR UPDATE SKIP LOCKED: each worker
-- locks the oldest queued row, and other workers skip locked rows instead of
-- waiting, so several workers can run at once without ever taking the same job.

create table jobs (
    id          bigint generated always as identity primary key,
    file_url    text   not null,             -- e.g. videos/IMG_1234.mov
    spin_type   text   not null
                check (spin_type in ('upright', 'layback', 'camel', 'sit', 'combination')),
    status      text   not null default 'queued'
                check (status in ('queued', 'running', 'done', 'failed')),
    attempts    int    not null default 0 check (attempts >= 0),
    worker      text,                        -- which worker claimed it
    error       text,
    spin_id     bigint references spins (id) on delete set null,
    created_at  timestamptz not null default now(),
    started_at  timestamptz,
    finished_at timestamptz,
    -- A failed job says why. (A done job's spin_id can become NULL later, when
    -- its video is deleted, so "done" can't require a spin.)
    check (status <> 'failed' or error is not null)
);

-- Workers look for the oldest queued job constantly; this partial index holds
-- only queued rows, so it stays tiny no matter how many jobs have finished.
create index jobs_queued on jobs (created_at) where status = 'queued';

-- Only one live job per file: the same video can't be queued twice at once.
create unique index jobs_one_active_per_file on jobs (file_url)
    where status in ('queued', 'running');

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------
-- Supabase exposes the public schema through its Data API. With RLS on and no
-- policies, that API can't read or write anything. The FastAPI backend connects
-- as postgres, which bypasses RLS, so it is unaffected.

alter table skaters           enable row level security;
alter table videos            enable row level security;
alter table spins             enable row level security;
alter table frames            enable row level security;
alter table keypoints         enable row level security;
alter table position_segments enable row level security;
alter table spin_features     enable row level security;
alter table rule_versions     enable row level security;
alter table predictions       enable row level security;
alter table coach_labels      enable row level security;
alter table level_features    enable row level security;
alter table coach_label_features enable row level security;
alter table coach_position_segments enable row level security;
alter table rule_parameters   enable row level security;
alter table jobs              enable row level security;

commit;
