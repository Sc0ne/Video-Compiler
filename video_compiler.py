#!/usr/bin/env python3
"""
video_compiler.py — Compile MP4 files in a directory into a single video.

Usage:
    python video_compiler.py --chronological
    python video_compiler.py --random -c 5
    python video_compiler.py --chronological -c 10 -o my_compilation.mp4
    python video_compiler.py --random -d /path/to/videos
"""

import argparse
import json
import os
import random
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Dependency check / auto-install
# ---------------------------------------------------------------------------

try:
    from tqdm import tqdm
except ImportError:
    print("tqdm not found — installing...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "tqdm"])
    from tqdm import tqdm  # type: ignore


# ---------------------------------------------------------------------------
# FFmpeg helpers
# ---------------------------------------------------------------------------

def check_ffmpeg() -> None:
    """Ensure ffmpeg and ffprobe are available on PATH."""
    for tool in ("ffmpeg", "ffprobe"):
        try:
            subprocess.run(
                [tool, "-version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
        except (FileNotFoundError, subprocess.CalledProcessError):
            print(f"Error: '{tool}' not found on PATH.")
            print("Install FFmpeg from https://ffmpeg.org/download.html and make sure it is on your PATH.")
            sys.exit(1)


def probe_file(filepath: Path) -> dict:
    """Return ffprobe JSON data for a file (streams + format)."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-print_format", "json",
            "-show_streams",
            "-show_format",
            str(filepath),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed for '{filepath}':\n{result.stderr.strip()}")
    return json.loads(result.stdout)


def get_duration(probe_data: dict) -> float:
    """Extract duration in seconds from probe data."""
    fmt_duration = probe_data.get("format", {}).get("duration")
    if fmt_duration:
        return float(fmt_duration)
    for stream in probe_data.get("streams", []):
        if "duration" in stream:
            return float(stream["duration"])
    return 0.0


def has_audio(probe_data: dict) -> bool:
    """Return True if the file contains at least one audio stream."""
    return any(
        s.get("codec_type") == "audio"
        for s in probe_data.get("streams", [])
    )


# ---------------------------------------------------------------------------
# File collection
# ---------------------------------------------------------------------------

def collect_mp4_files(directory: str) -> list[Path]:
    """
    Return unique .mp4 files from *directory* (case-insensitive on all
    platforms).
    """
    d = Path(directory).resolve()
    if not d.is_dir():
        print(f"Error: '{directory}' is not a directory.")
        sys.exit(1)

    seen: set[Path] = set()
    files: list[Path] = []
    for pattern in ("*.mp4", "*.MP4", "*.Mp4", "*.mP4", "*.mov", "*.MOV", "*.Mov"):
        for f in d.glob(pattern):
            resolved = f.resolve()
            if resolved not in seen:
                seen.add(resolved)
                files.append(f)
    return files


# ---------------------------------------------------------------------------
# Core compilation
# ---------------------------------------------------------------------------

def compile_videos(
    video_files: list[Path],
    probe_data: list[dict],
    output_path: Path,
    total_duration: float,
) -> bool:
    """
    Encode *video_files* into *output_path* using ffmpeg's concat filter.

    All clips are normalised to 1920×1080 @ 30 fps with letterbox/pillarbox
    padding and stereo 44100 Hz audio.  Clips that have no audio track
    receive a silent replacement so the concat always has matching streams.
    """
    n = len(video_files)
    TARGET_W, TARGET_H, TARGET_FPS, TARGET_SR = 1920, 1080, 60, 44100

    # ----- build filter_complex -----
    filter_parts: list[str] = []

    for i, (f, info) in enumerate(zip(video_files, probe_data)):
        # Video: scale-to-fit then pad to exact target size
        filter_parts.append(
            f"[{i}:v]"
            f"scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=decrease,"
            f"pad={TARGET_W}:{TARGET_H}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps={TARGET_FPS},setsar=1"
            f"[v{i}]"
        )

        # Audio: normalise existing track or synthesise silence
        if has_audio(info):
            filter_parts.append(
                f"[{i}:a]aformat=sample_rates={TARGET_SR}:channel_layouts=stereo[a{i}]"
            )
        else:
            dur = get_duration(info)
            filter_parts.append(
                f"aevalsrc=0:channel_layout=stereo:sample_rate={TARGET_SR}"
                f":duration={dur:.6f}[a{i}]"
            )

    v_inputs = "".join(f"[v{i}]" for i in range(n))
    a_inputs = "".join(f"[a{i}]" for i in range(n))
    filter_parts.append(f"{v_inputs}{a_inputs}concat=n={n}:v=1:a=1[outv][outa]")

    filter_complex = ";".join(filter_parts)

    # ----- assemble ffmpeg command -----
    input_args: list[str] = []
    for f in video_files:
        input_args += ["-i", str(f)]

    cmd = [
        "ffmpeg", "-y",
        *input_args,
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "[outa]",
        "-c:v", "libx264",
        "-crf", "18",
        "-preset", "medium",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        "-progress", "pipe:1",   # machine-readable progress to stdout
        "-nostats",
        str(output_path),
    ]

    print(f"\nEncoding {n} clip(s) → {output_path.name}")
    print(f"Total source duration : {total_duration:.1f} s  ({total_duration / 60:.1f} min)\n")

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    # Progress bar tracks microseconds encoded vs total
    total_us = max(int(total_duration * 1_000_000), 1)
    with tqdm(
        total=total_us,
        desc="Encoding",
        unit="s",
        unit_scale=True,
        unit_divisor=1_000_000,
        bar_format="{l_bar}{bar}| {n:.1f}s / {total:.1f}s  [elapsed {elapsed} — ETA {remaining}]",
    ) as pbar:
        current_us = 0
        while True:
            line = process.stdout.readline()
            if not line:
                if process.poll() is not None:
                    break
                continue
            key, _, value = line.strip().partition("=")
            if key == "out_time_us":
                try:
                    new_us = int(value)
                    if new_us > current_us:
                        pbar.update(new_us - current_us)
                        current_us = new_us
                except ValueError:
                    pass

    returncode = process.wait()
    if returncode != 0:
        stderr_output = process.stderr.read()
        print(f"\nFFmpeg error:\n{stderr_output}", file=sys.stderr)
        return False
    return True


# ---------------------------------------------------------------------------
# Output verification
# ---------------------------------------------------------------------------

def verify_output(output_path: Path) -> None:
    """Print a summary of the output file's streams and confirm audio is present."""
    print("\nVerifying output…")
    info = probe_file(output_path)
    streams = info.get("streams", [])

    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    duration   = get_duration(info)
    size_mb    = output_path.stat().st_size / (1024 ** 2)

    print(f"  File     : {output_path.name}  ({size_mb:.1f} MB)")
    print(f"  Duration : {duration:.2f} s  ({duration / 60:.1f} min)")

    if v_streams:
        vs = v_streams[0]
        print(
            f"  Video    : {vs.get('codec_name', '?')}  "
            f"{vs.get('width')}×{vs.get('height')}  "
            f"{vs.get('r_frame_rate', '?')} fps"
        )
    else:
        print("  Video    : *** NO VIDEO STREAM DETECTED ***")

    if a_streams:
        a = a_streams[0]
        print(
            f"  Audio    : {a.get('codec_name', '?')}  "
            f"{a.get('sample_rate', '?')} Hz  "
            f"{a.get('channel_layout', '?')}  ✓ present"
        )
    else:
        print("  Audio    : *** NO AUDIO STREAM DETECTED ***")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compile MP4 files in a directory into a single video.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python video_compiler.py --chronological
  python video_compiler.py --random -c 5
  python video_compiler.py --chronological -c 10 -o my_compilation.mp4
  python video_compiler.py --random -d C:/Videos
        """,
    )

    order_group = parser.add_mutually_exclusive_group(required=True)
    order_group.add_argument(
        "--chronological",
        action="store_true",
        help="Include videos ordered by modification time (oldest first).",
    )
    order_group.add_argument(
        "--random",
        action="store_true",
        help="Include videos in a random order.",
    )

    parser.add_argument(
        "-c",
        type=int,
        default=None,
        metavar="COUNT",
        help="Number of videos to include (default: all).",
    )
    parser.add_argument(
        "-o", "--output",
        type=str,
        default="compilation.mp4",
        metavar="FILE",
        help="Output file name (default: compilation.mp4).",
    )
    parser.add_argument(
        "-d", "--directory",
        type=str,
        default=".",
        metavar="DIR",
        help="Directory to scan for MP4 files (default: current directory).",
    )

    args = parser.parse_args()

    # ---- dependency check ----
    check_ffmpeg()

    # ---- collect files ----
    all_files = collect_mp4_files(args.directory)
    if not all_files:
        print(f"No MP4 files found in '{Path(args.directory).resolve()}'.")
        sys.exit(1)

    print(f"Found {len(all_files)} MP4 file(s) in '{Path(args.directory).resolve()}'")

    # ---- apply ordering ----
    if args.chronological:
        all_files.sort(key=lambda f: f.stat().st_mtime)
        print("Order : chronological (oldest → newest)")
    else:
        random.shuffle(all_files)
        print("Order : random")

    # ---- apply count limit ----
    if args.c is not None:
        if args.c <= 0:
            print("Error: -c must be a positive integer.")
            sys.exit(1)
        if args.c > len(all_files):
            print(
                f"Warning: -c {args.c} exceeds available files "
                f"({len(all_files)}); using all."
            )
        else:
            all_files = all_files[: args.c]
            print(f"Using   : {len(all_files)} file(s) (as requested by -c)")

    # ---- list selected files ----
    print(f"\nFiles selected ({len(all_files)}):")
    for idx, f in enumerate(all_files, 1):
        print(f"  {idx:>3}. {f.name}")

    # ---- probe all files (single pass) ----
    print("\nAnalysing clips…")
    probe_results: list[dict] = []
    total_duration = 0.0
    missing_audio_count = 0

    for f in tqdm(all_files, desc="Probing", unit="file"):
        info = probe_file(f)
        probe_results.append(info)
        total_duration += get_duration(info)
        if not has_audio(info):
            missing_audio_count += 1

    print(f"Total duration : {total_duration:.1f} s  ({total_duration / 60:.1f} min)")
    if missing_audio_count:
        print(
            f"Note: {missing_audio_count} clip(s) have no audio — "
            "silent audio will be inserted for those segments."
        )

    # ---- confirm output path ----
    output_path = Path(args.output)
    if output_path.exists():
        ans = input(f"\n'{output_path}' already exists. Overwrite? [y/N] ").strip().lower()
        if ans != "y":
            print("Aborted.")
            sys.exit(0)

    # ---- compile ----
    success = compile_videos(all_files, probe_results, output_path, total_duration)

    if success:
        verify_output(output_path)
        print(f"\nDone! Saved to: {output_path.resolve()}")
    else:
        print("\nCompilation failed. See FFmpeg output above for details.")
        sys.exit(1)


if __name__ == "__main__":
    main()
