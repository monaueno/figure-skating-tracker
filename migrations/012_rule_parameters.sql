-- Level rules, redesigned to match how ISU levels actually work.
--
-- The original level_rules table stored a threshold per level ("Level 2 needs
-- revolutions >= X"). Real levels count features (max 4, and Level 4 needs a
-- qualifying feature), so it never fit and was never used. It's replaced by:
--   rule_parameters        named settings per rule version (min revolutions, ...)
--   level_features.detection  how the system checks a feature, or NULL if it can't
-- The counting logic itself is in rules.py.

begin;

drop table level_rules;

create table rule_parameters (
    rule_version text not null references rule_versions (rule_version) on delete cascade,
    name         text not null,
    value        real not null,
    description  text not null,
    primary key (rule_version, name)
);

alter table level_features add column detection text;

update level_features set detection = 'free foot above the head held 2+ revolutions (raised-leg variations: catch-foot, Biellmann, I-position)'
where code = 'difficult_variation';
update level_features set detection = '8+ revolutions in one camel segment or one raised-leg variation'
where code = 'eight_revolutions';

insert into rule_versions (rule_version, notes) values
    ('isu-2026-27-v1', 'ISU Technical Panel Handbook 2026-27. Detects raised-leg difficult variations and 8 revolutions; other features are reported as not checked.');

insert into rule_parameters (rule_version, name, value, description) values
    ('isu-2026-27-v1', 'min_revs_in_position', 2,    'A basic position or difficult variation counts after this many revolutions (handbook p. 14, 20)'),
    ('isu-2026-27-v1', 'borderline_margin',    0.25, 'Holds within this many revolutions of a threshold are reported as borderline, not pass or fail'),
    ('isu-2026-27-v1', 'eight_revs',           8,    'Revolutions for the "at least 8 revolutions" feature'),
    ('isu-2026-27-v1', 'max_difficult_variations', 2, 'Only this many difficult variations count in one spin'),
    ('isu-2026-27-v1', 'max_level',            4,    'Highest level'),
    ('isu-2026-27-v1', 'max_level_without_qualifier', 3, 'Level 4 needs one of the qualifying features (qualifies_for_level_4)');

alter table rule_parameters enable row level security;

-- Latest prediction per spin next to the coach's true level.
create view level_accuracy with (security_invoker = true) as
select p.spin_id,
       split_part(v.file_url, '/', 2) as file,
       s.spin_type,
       v.clip_quality,
       p.rule_version,
       p.model_version,
       cl.true_level,
       p.predicted_level,
       p.predicted_level - cl.true_level as error,
       (p.explanation ->> 'level_if_borderline_counts')::int as level_if_borderline_counts
from (
    select distinct on (spin_id) *
    from predictions
    order by spin_id, created_at desc
) p
join spins s         on s.id = p.spin_id
join videos v        on v.id = s.video_id
join coach_labels cl on cl.spin_id = p.spin_id;

commit;
