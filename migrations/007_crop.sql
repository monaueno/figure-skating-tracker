-- Crop box per video. Pose estimation runs on just this box, which helps a lot
-- when the skater is small in the frame (MediaPipe shrinks the whole frame to
-- about 256 px before looking for people). Keypoints are still stored as
-- fractions of the full frame. All four columns are set together or not at all.

begin;

alter table videos
    add column crop_x int check (crop_x >= 0),
    add column crop_y int check (crop_y >= 0),
    add column crop_w int check (crop_w > 0),
    add column crop_h int check (crop_h > 0),
    add constraint videos_crop_all_or_none check (
        (crop_x is null) = (crop_y is null)
        and (crop_y is null) = (crop_w is null)
        and (crop_w is null) = (crop_h is null));

-- Skater size is now measured against the height that was actually analyzed
-- (the crop, if there is one), since that's what the model saw.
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
motion as (
    select *,
           sqrt(power(vx, 2) + power(vy, 2)) / nullif(torso, 0) as step,
           sqrt(power(vx - lag(vx) over w, 2) + power(vy - lag(vy) over w, 2))
               / nullif(torso, 0) as jerk
    from velocity
    window w as (partition by spin_id order by frame_no)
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
