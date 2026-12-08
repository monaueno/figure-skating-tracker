# COPY vs. INSERT

Loading one spin's keypoints (3,861 rows, 13 joints x 297 frames) from a laptop to Supabase
(network round trip 31.0 ms) into a table with the production (frame_id, joint) unique index.
Median of 3 runs (1 run for one-INSERT-per-row).

| Method | Time | Rows per second | vs. COPY |
|---|---|---|---|
| 1. one INSERT per row | 114.65 s | 34 | 620x |
| 2. executemany (pipelined) | 0.32 s | 11,978 | 2x |
| 3. multi-row INSERT, 1,000 per statement | 0.46 s | 8,391 | 2x |
| 4. COPY | 0.18 s | 20,894 | 1x |
