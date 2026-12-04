-- spin_quality: measure skeleton jumps and jitter against each spin's median
-- torso length instead of the current frame's. Folded positions (sit, forward
-- lean, camel facing the camera) shrink the on-screen torso and inflated both.

begin;

create or replace view spin_quality with (security_invoker = true) as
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



commit;
