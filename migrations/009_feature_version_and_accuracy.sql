-- Track which method produced each spin's features, and compare the revolution
-- counter with the coach's hand counts.

begin;

alter table spin_features
    add column feature_version text not null default 'unknown',
    add column computed_at     timestamptz not null default now();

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
       v.crop_w is not null                    as cropped
from spins s
join videos v         on v.id = s.video_id
join spin_features sf on sf.spin_id = s.id
join coach_labels cl  on cl.spin_id = s.id
where cl.true_revolutions is not null
  and sf.revolutions is not null;

commit;
