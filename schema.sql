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
    recorded_at timestamptz,
    uploaded_at timestamptz not null default now()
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
    speed_rpm            real check (speed_rpm > 0)
);

-- ---------------------------------------------------------------------------
-- Rules, predictions, and ground truth
-- ---------------------------------------------------------------------------

-- One row per rule set, so level_rules and predictions can both reference it.
create table rule_versions (
    rule_version text primary key,
    created_at   timestamptz not null default now(),
    notes        text
);

create table level_rules (
    id               bigint generated always as identity primary key,
    rule_version     text not null references rule_versions (rule_version),
    level            int  not null check (level between 0 and 4),
    spin_type        text not null
                     check (spin_type in ('upright', 'layback', 'camel', 'sit', 'combination')),
    -- Must name a column in spin_features.
    required_feature text not null
                     check (required_feature in
                         ('revolutions', 'position_changes', 'difficult_variations', 'speed_rpm')),
    threshold        real not null,
    unique (rule_version, spin_type, level, required_feature)
);

create table predictions (
    id              bigint generated always as identity primary key,
    spin_id         bigint not null references spins (id) on delete cascade,
    model_version   text   not null,
    rule_version    text   not null references rule_versions (rule_version),
    predicted_level int    not null check (predicted_level between 0 and 4),
    explanation     jsonb  not null,
    created_at      timestamptz not null default now(),
    -- Rerunning the same model + rules on a spin updates, not duplicates.
    unique (spin_id, model_version, rule_version)
);

create table coach_labels (
    spin_id    bigint primary key references spins (id) on delete cascade,
    true_level int    not null check (true_level between 0 and 4),
    true_revolutions real check (true_revolutions >= 0),
    notes      text,
    labeled_at timestamptz not null default now()
);

-- 2026-27 ISU spin level features. Level = number of valid features (max 4);
-- Level 4 needs at least one feature with qualifies_for_level_4.
create table level_features (
    code                  text primary key,
    name                  text not null,
    display_order         int  not null unique,
    -- How many of this feature can count in one spin (difficult variations: 2).
    max_per_spin          int  not null default 1 check (max_per_spin between 1 and 4),
    qualifies_for_level_4 boolean not null default false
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
alter table level_rules       enable row level security;
alter table predictions       enable row level security;
alter table coach_labels      enable row level security;
alter table level_features    enable row level security;
alter table coach_label_features enable row level security;

commit;
