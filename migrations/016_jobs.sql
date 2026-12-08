-- Job queue for video processing, kept in Postgres.
--
-- The web app only inserts a 'queued' row and returns. Worker processes
-- (worker.py) claim jobs with SELECT ... FOR UPDATE SKIP LOCKED: each worker
-- locks the oldest queued row, and other workers skip locked rows instead of
-- waiting, so several workers can run at once without ever taking the same job.

begin;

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

alter table jobs enable row level security;

commit;
