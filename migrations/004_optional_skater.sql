-- Skaters are optional for now: a video can be analyzed without saying whose it is.
-- To make them required again, first assign a skater to every video:
--   update videos set skater_id = ... where skater_id is null;
--   alter table videos alter column skater_id set not null;

alter table videos alter column skater_id drop not null;
