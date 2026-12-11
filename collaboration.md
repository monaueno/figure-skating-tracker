# Collaboration Report

CS 452 Final Project: Figure Skating Spin Level Detector

## Who I worked with

I worked with Ethan. We sat side by side and worked on our own final projects at the same time. When one of us had a question or got stuck, we stopped and talked it through together.

## What we did

- **Explained our projects to each other.** We each walked through what we were building and how the backend worked. For me that meant the pipeline from video to pose model, joint keypoints, features and a level, and how everything is stored in Postgres. Explaining my design out loud made me check that it actually made sense. Hearing how Ethan set up his backend gave me a different way of looking at mine.
- **Worked alongside each other.** Having someone next to me working on a similar kind of project kept me focused. I didn't stay stuck for long, because I could just turn and ask.
- **Talked through problems.** When either of us hit a wall, we described the problem to the other person. Often just explaining it was enough to see the next step. When it wasn't, the other person could ask questions or suggest something to try.

## How Ethan contributed to my project

The biggest thing Ethan helped with was changing the direction of my project. I was so focused on predicting the final spin level that I was trying to solve everything at once: revolutions, positions, difficult variations and the level rules. Ethan suggested I narrow it down and focus on **positions** first (upright, camel, sit). Once positions were detected reliably, leveling would be much easier, because most of the level features depend on knowing which position the skater is in and how long they hold it.

That advice shaped the rest of the project:

- I built position detection (`positions.py`) as its own step, with rules taken straight from the ISU position definitions.
- I made coach-labeled position segments (`coach_position_segments`) the ground truth, so I could measure position accuracy separately from level accuracy.
- Position detection reached **95% of frames correct** on the tuning set, and revolutions counted within each position had a mean error of only 0.29.
- After that, the level rules (`rules.py`) were mostly a matter of counting features on top of positions that already worked, just as Ethan predicted.

Without that suggestion I think I would have kept trying to fix the final level directly, without knowing which part of the pipeline was causing the errors.

## How I contributed to Ethan's project

I listened as Ethan explained his project and backend, asked questions about his design, and helped him talk through the problems he ran into while we worked. Explaining my own database design (constraints, versioned rules, the job queue) also gave him another example to compare against while he worked on his.


## What I took away

Collaboration helped even though we each had a solo project. Explaining my work to someone outside the problem showed me when I was overcomplicating it. The most useful feedback I got all project was a simple suggestion to narrow my scope, and I wouldn't have thought of it on my own.
