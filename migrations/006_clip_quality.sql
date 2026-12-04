-- Clip quality: a coach rating on each video, plus measured quality per spin.
--
-- width/height: needed to measure distances in pixels (x and y are stored as
-- fractions of the frame, and portrait video is 720 wide but 1280 tall).
-- clip_quality: the coach's call. NULL means not reviewed yet.

begin;

alter table videos
    add column width        int  check (width > 0),
    add column height       int  check (height > 0),
    add column clip_quality text check (clip_quality in ('good', 'poor', 'unusable'));

-- Measured quality within each spin's window:
--   pose_found_rate  share of frames where MediaPipe found a person
--   skater_size      median height (or width, if larger) of the skeleton, as a
--                    fraction of frame height. Small skaters give noisy joints.
--   skeleton_jumps   frames where the hip midpoint moved more than half a torso
--                    length in one frame: usually the skeleton switching people
--   jitter           median frame-to-frame change in hip velocity, in torso
--                    lengths. Smooth motion is near 0; blur and noise raise it.
-- security_invoker makes the view obey the tables' row level security, so
-- Supabase's public API can't read keypoints through it.
create view spin_quality with (security_invoker = true) as
with win as (
    select s.id as spin_id, f.id as frame_id, f.frame_no, v.width, v.height
    from spins s
    join videos v on v.id = s.video_id
    join frames f on f.spin_id = s.id
    where f.frame_no between s.start_frame and s.end_frame
),
per_frame as (
    select w.spin_id, w.frame_no,
           count(k.id) > 0 as pose_found,
           greatest((max(k.x) - min(k.x)) * w.width, (max(k.y) - min(k.y)) * w.height)
               / w.height as size,
           avg(k.x) filter (where k.joint in ('left_hip', 'right_hip')) * w.width  as hip_x,
           avg(k.y) filter (where k.joint in ('left_hip', 'right_hip')) * w.height as hip_y,
           sqrt(power((avg(k.x) filter (where k.joint in ('left_shoulder', 'right_shoulder'))
                     - avg(k.x) filter (where k.joint in ('left_hip', 'right_hip'))) * w.width, 2)
              + power((avg(k.y) filter (where k.joint in ('left_shoulder', 'right_shoulder'))
                     - avg(k.y) filter (where k.joint in ('left_hip', 'right_hip'))) * w.height, 2))
               as torso
    from win w
    left join keypoints k on k.frame_id = w.frame_id
    group by w.spin_id, w.frame_no, w.width, w.height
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
