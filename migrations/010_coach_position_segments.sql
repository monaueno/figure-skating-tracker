-- The coach's position segments: ground truth for position detection and for
-- revolutions held in each position ("held for 3 revolutions").
--
-- Segments of the same spin may not overlap. An exclusion constraint enforces
-- that in the database itself: btree_gist lets one GiST index compare spin_id
-- with = and the frame ranges with && (overlaps).

begin;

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
    check (end_frame > start_frame),
    constraint coach_segments_no_overlap exclude using gist (
        spin_id with =,
        int4range(start_frame, end_frame, '[]') with &&
    )
);

alter table coach_position_segments enable row level security;

commit;
