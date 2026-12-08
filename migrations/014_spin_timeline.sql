-- spin_timeline: each spin's detected positions in order, using window functions.
-- One row per position segment with the previous position, revolutions so far,
-- share of the spin, and speed per segment with the change from the previous
-- segment (the raw material for the "clear increase of speed" feature).

begin;

create view spin_timeline with (security_invoker = true) as
with seg as (
    select ps.spin_id,
           row_number() over w                         as segment_no,
           lag(ps.position) over w                     as previous_position,
           ps.position,
           ps.start_frame,
           ps.end_frame,
           (ps.end_frame - ps.start_frame + 1) / v.fps as seconds,
           ps.revolutions,
           sum(ps.revolutions) over (w rows between unbounded preceding and current row) as revolutions_so_far,
           ps.revolutions / nullif(sum(ps.revolutions) over (partition by ps.spin_id), 0) as share_of_spin,
           ps.revolutions * 60 * v.fps / (ps.end_frame - ps.start_frame + 1) as rpm
    from position_segments ps
    join spins s  on s.id = ps.spin_id
    join videos v on v.id = s.video_id
    window w as (partition by ps.spin_id order by ps.start_frame)
)
select spin_id, segment_no, previous_position, position, start_frame, end_frame,
       round(seconds::numeric, 2)             as seconds,
       revolutions,
       round(revolutions_so_far::numeric, 2)  as revolutions_so_far,
       round((share_of_spin * 100)::numeric)  as percent_of_spin,
       round(rpm::numeric)                    as rpm,
       round((rpm - lag(rpm) over (partition by spin_id order by segment_no))::numeric) as rpm_change
from seg;

commit;
