-- Assisted predictions: what the system detects, plus the features the coach
-- confirmed that the system can't check (entrance, exit, edge, other variation
-- types). Stored next to automatic predictions so both can be compared.

begin;

alter table predictions add column assisted boolean not null default false;

alter table predictions drop constraint predictions_spin_id_model_version_rule_version_key;
alter table predictions add constraint predictions_one_per_version
    unique (spin_id, model_version, rule_version, assisted);

-- Now one row per spin and kind (automatic / assisted): the latest of each.
drop view level_accuracy;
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
       (p.explanation ->> 'level_if_borderline_counts')::int as level_if_borderline_counts
from (
    select distinct on (spin_id, assisted) *
    from predictions
    order by spin_id, assisted, created_at desc
) p
join spins s         on s.id = p.spin_id
join videos v        on v.id = s.video_id
join coach_labels cl on cl.spin_id = p.spin_id;

commit;
