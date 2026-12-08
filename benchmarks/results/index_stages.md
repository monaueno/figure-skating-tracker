# Index benchmarks

bench schema: 1,033,695 keypoints, 15 copies of the 11 real spins. Median of 5 warm runs
(Q3: one run, rolled back). Full plans: `plans_stage_*.txt`.

| Stage | Query | Time (ms) | Plan / triggers | Index size |
|---|---|---|---|---|
| A: primary keys only | Q1 load a spin's joints | 150.4 | Index Scan on spins, Seq Scan on frames, Seq Scan on keypoints | 42 MB |
| A: primary keys only | Q2 pose coverage per frame | 202.2 | Seq Scan on frames, Seq Scan on keypoints | 42 MB |
| A: primary keys only | Q3 delete a spin (cascade) | 22,244.6 | RI_ConstraintTrigger_a_21530 8 ms (1 calls), RI_ConstraintTrigger_a_21542 22227 ms (297 calls) | 42 MB |
| A: primary keys only | W insert one spin's keypoints (8,593 rows) | 118.1 |  | 42 MB |
| B: indexes from production's unique constraints | Q1 load a spin's joints | 7.3 | Index Scan on frames, Index Scan on keypoints, Index Scan on spins | 84 MB |
| B: indexes from production's unique constraints | Q2 pose coverage per frame | 6.0 | Index Scan on frames, Index Scan on keypoints | 84 MB |
| B: indexes from production's unique constraints | Q3 delete a spin (cascade) | 44.2 | RI_ConstraintTrigger_a_21530 8 ms (1 calls), RI_ConstraintTrigger_a_21542 33 ms (297 calls) | 84 MB |
| B: indexes from production's unique constraints | W insert one spin's keypoints (8,593 rows) | 171.7 |  | 84 MB |
| C: covering keypoints index | Q1 load a spin's joints | 6.5 | Index Only Scan on keypoints, Index Scan on frames, Index Scan on spins | 102 MB |
| C: covering keypoints index | Q2 pose coverage per frame | 6.0 | Index Scan on frames, Index Scan on keypoints | 102 MB |
| C: covering keypoints index | Q3 delete a spin (cascade) | 26.1 | RI_ConstraintTrigger_a_21530 5 ms (1 calls), RI_ConstraintTrigger_a_21542 19 ms (297 calls) | 102 MB |
| C: covering keypoints index | W insert one spin's keypoints (8,593 rows) | 181.3 |  | 102 MB |
