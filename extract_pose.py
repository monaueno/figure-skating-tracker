"""Run MediaPipe Pose on one spin video and save the joint positions.

Usage:
    .venv/bin/python extract_pose.py videos/my_spin.mp4
    .venv/bin/python extract_pose.py videos/my_spin.mp4 --crop 216,370,540,540

--crop x,y,width,height (pixels) runs the model on just that box, which helps a
lot when the skater is small in the frame. Joint positions are still saved as
fractions of the full frame, so cropped and uncropped clips can be compared.

Writes to output/<video name>/:
    keypoints.csv   one row per joint per frame (all 33 MediaPipe landmarks)
    frames.csv      one row per frame, including frames where no pose was found
    annotated.mp4   the video with the skeleton drawn on
"""

import argparse
import csv
from collections import namedtuple
from pathlib import Path

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions, vision

DEFAULT_MODEL = Path("models/pose_landmarker_heavy.task")

# Names match the joint values in schema.sql, e.g. "left_shoulder".
JOINT_NAMES = [lm.name.lower() for lm in vision.PoseLandmark]
CONNECTIONS = vision.PoseLandmarksConnections.POSE_LANDMARKS

# BGR colors. Left and right sides get different colors so you can spot
# frames where MediaPipe swaps them as the skater turns away from the camera.
LEFT_COLOR = (255, 128, 0)    # blue
RIGHT_COLOR = (0, 128, 255)   # orange
CENTER_COLOR = (200, 200, 200)
CROP_COLOR = (0, 220, 255)    # yellow

# A landmark in full-frame coordinates (x, y as fractions of the full frame).
Landmark = namedtuple("Landmark", "x y z visibility presence")


def side_color(joint_name):
    if joint_name.startswith("left_"):
        return LEFT_COLOR
    if joint_name.startswith("right_"):
        return RIGHT_COLOR
    return CENTER_COLOR


def draw_pose(image, landmarks, frame_no):
    h, w = image.shape[:2]
    points = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]

    for conn in CONNECTIONS:
        color = side_color(JOINT_NAMES[conn.start])
        cv2.line(image, points[conn.start], points[conn.end], color, 2)

    for name, point, lm in zip(JOINT_NAMES, points, landmarks):
        # Low-visibility joints are drawn hollow.
        thickness = -1 if lm.visibility >= 0.5 else 1
        cv2.circle(image, point, 5, side_color(name), thickness)

    label = f"frame {frame_no}"
    cv2.putText(image, label, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)


def to_full_frame(landmarks, crop, width, height):
    """Convert MediaPipe landmarks (fractions of the crop) to fractions of the full frame."""
    cx, cy, cw, ch = crop or (0, 0, width, height)
    return [
        Landmark(
            x=(cx + lm.x * cw) / width,
            y=(cy + lm.y * ch) / height,
            z=lm.z * cw / width,  # z is on the same scale as x
            visibility=lm.visibility,
            presence=lm.presence,
        )
        for lm in landmarks
    ]


def extract(video, model=DEFAULT_MODEL, out_root=Path("output"), crop=None, log=print):
    """Run pose estimation on one video. Returns the output folder and frame counts.

    crop: optional (x, y, width, height) in pixels; only that box is analyzed.
    Raises ValueError if the file can't be read or the crop doesn't fit.
    """
    video = Path(video)
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError(f"Could not open {video} as a video")

    out_dir = Path(out_root) / video.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    fps = cap.get(cv2.CAP_PROP_FPS)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    log(f"{video}: {total} frames, {fps:.2f} fps, {width}x{height}")
    if crop:
        cx, cy, cw, ch = (int(v) for v in crop)
        if cx < 0 or cy < 0 or cw < 32 or ch < 32 or cx + cw > width or cy + ch > height:
            cap.release()
            raise ValueError(f"Crop {crop} doesn't fit inside the {width}x{height} frame")
        crop = (cx, cy, cw, ch)
        log(f"Cropping to {cw}x{ch} at ({cx}, {cy})")

    options = vision.PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(model)),
        running_mode=vision.RunningMode.VIDEO,
        num_poses=1,
    )

    # H.264 ("avc1") so QuickTime and browsers can play it. OpenCV's common
    # "mp4v" example writes MPEG-4 Part 2, which macOS won't open.
    writer = cv2.VideoWriter(
        str(out_dir / "annotated.mp4"), cv2.VideoWriter_fourcc(*"avc1"), fps, (width, height)
    )

    frame_no = 0
    last_ts = -1
    missing = []

    with (
        vision.PoseLandmarker.create_from_options(options) as landmarker,
        open(out_dir / "keypoints.csv", "w", newline="") as kp_file,
        open(out_dir / "frames.csv", "w", newline="") as fr_file,
    ):
        kp_csv = csv.writer(kp_file)
        fr_csv = csv.writer(fr_file)
        kp_csv.writerow(["frame_no", "timestamp_ms", "joint", "x", "y", "z", "visibility", "presence"])
        fr_csv.writerow(["frame_no", "timestamp_ms", "pose_found"])

        while True:
            ok, frame = cap.read()
            if not ok:
                break

            # Use the video's real timestamps: iPhone frame rates vary slightly,
            # so frame_no / fps drifts. MediaPipe needs them strictly increasing.
            ts = int(cap.get(cv2.CAP_PROP_POS_MSEC))
            ts = max(ts, last_ts + 1)
            last_ts = ts

            # OpenCV reads BGR; MediaPipe expects RGB.
            region = frame[crop[1]:crop[1] + crop[3], crop[0]:crop[0] + crop[2]] if crop else frame
            rgb = cv2.cvtColor(region, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            result = landmarker.detect_for_video(image, ts)

            found = bool(result.pose_landmarks)
            fr_csv.writerow([frame_no, ts, found])

            if crop:
                cv2.rectangle(frame, crop[:2], (crop[0] + crop[2], crop[1] + crop[3]), CROP_COLOR, 2)

            if found:
                landmarks = to_full_frame(result.pose_landmarks[0], crop, width, height)
                for name, lm in zip(JOINT_NAMES, landmarks):
                    kp_csv.writerow([
                        frame_no, ts, name,
                        round(lm.x, 5), round(lm.y, 5), round(lm.z, 5),
                        round(lm.visibility, 4), round(lm.presence, 4),
                    ])
                draw_pose(frame, landmarks, frame_no)
            else:
                missing.append(frame_no)
                cv2.putText(frame, f"frame {frame_no}: NO POSE", (10, 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)

            writer.write(frame)
            frame_no += 1
            if frame_no % 50 == 0:
                log(f"  {frame_no}/{total}")

    cap.release()
    writer.release()

    if frame_no == 0:
        raise ValueError(f"{video} has no readable frames")

    log(f"Done: {frame_no} frames, pose found in {frame_no - len(missing)}")
    if missing:
        log(f"No pose in {len(missing)} frames: {missing}")
    log(f"Output in {out_dir}/")
    return {"out_dir": out_dir, "frames": frame_no, "missing": missing}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("video", type=Path)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--out", type=Path, default=Path("output"))
    parser.add_argument("--crop", help="x,y,width,height in pixels")
    args = parser.parse_args()
    crop = tuple(int(v) for v in args.crop.split(",")) if args.crop else None
    try:
        extract(args.video, args.model, args.out, crop=crop)
    except ValueError as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
