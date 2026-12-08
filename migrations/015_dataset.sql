-- Which set each video belongs to, so accuracy on clips used for tuning is
-- never mixed with accuracy on held-out clips (the honest test).
-- Existing videos were used for tuning; new ones default to held-out.

begin;

alter table videos
    add column dataset text not null default 'tuning'
        check (dataset in ('tuning', 'heldout'));
alter table videos alter column dataset set default 'heldout';

-- Both accuracy views report the dataset (new columns go at the end).
create or replace view revolution_accuracy with (security_invoker = true) as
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

create or replace view level_accuracy with (security_invoker = true) as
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

commit;
