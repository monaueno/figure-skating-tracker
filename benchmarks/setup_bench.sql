-- Benchmark schema: copies of the real spins, scaled up, in a separate schema
-- so experiments never touch real data. Tables start with primary keys only;
-- run_benchmarks.py adds indexes stage by stage.
-- Remove afterwards with: drop schema bench cascade;
-- Note: run the VACUUM statements separately (they can't run in a transaction);
-- run_benchmarks.py does this.

drop schema if exists bench cascade;
create schema bench;

create table bench.spins (
    id          bigint primary key,
    start_frame int not null,
    end_frame   int not null
);

create table bench.frames (
    id       bigint primary key,
    spin_id  bigint not null references bench.spins (id) on delete cascade,
    frame_no int    not null,
    position text
);

create table bench.keypoints (
    id         bigint primary key,
    frame_id   bigint not null references bench.frames (id) on delete cascade,
    joint      text   not null,
    x          real   not null,
    y          real   not null,
    z          real,
    visibility real   not null
);

-- 15 copies of every real spin. Ids are offset per copy so they stay unique.
insert into bench.spins
select c * 1000 + s.id, s.start_frame, s.end_frame
from public.spins s, generate_series(1, 15) c;

insert into bench.frames
select c * 10000000 + f.id, c * 1000 + f.spin_id, f.frame_no, f.position
from public.frames f, generate_series(1, 15) c;

-- Interleave copies (order by frame, then copy) so a spin's rows are spread
-- through the table like they would be after many uploads.
insert into bench.keypoints
select c * 100000000 + k.id, c * 10000000 + k.frame_id, k.joint, k.x, k.y, k.z, k.visibility
from public.keypoints k, generate_series(1, 15) c
order by k.frame_id, c;

vacuum analyze bench.spins;
vacuum analyze bench.frames;
vacuum analyze bench.keypoints;
