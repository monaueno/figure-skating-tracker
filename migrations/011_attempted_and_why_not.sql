-- What the skater attempted vs. what counted, so the rules can be checked on
-- their reasoning, not just the final level.

begin;

-- The level the spin was planned or attempted at (0 = Base .. 4). Optional.
alter table coach_labels
    add column attempted_level int check (attempted_level between 0 and 4);

-- Did this segment's variation count as a feature, and if not, why?
-- counted is NULL for plain positions that weren't trying to be a feature.
alter table coach_position_segments
    add column counted     boolean,
    add column fail_reason text check (fail_reason in
        ('not_held', 'position_not_reached', 'not_difficult', 'repeated', 'other')),
    add column note        text,
    add constraint coach_segments_reason_only_if_not_counted
        check (fail_reason is null or counted is false);

commit;
