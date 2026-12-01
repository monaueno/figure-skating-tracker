-- fps: iPhone clips run at non-integer rates (e.g. 30.28), and speed_rpm depends on it.
-- z: MediaPipe's relative depth, same scale as x. Nullable; not used by the
-- revolution counter yet, but needed for the depth-based facing angle.

begin;

alter table videos    alter column fps type real;
alter table keypoints add column z real;

commit;
