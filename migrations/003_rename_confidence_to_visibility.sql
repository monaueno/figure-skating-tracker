-- MediaPipe reports visibility (how likely a joint is unoccluded), not position
-- accuracy. Name the column for what it holds. Postgres renames the column in its
-- CHECK constraint automatically.

alter table keypoints rename column confidence to visibility;
