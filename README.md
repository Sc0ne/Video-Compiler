# Video Compiler

A command-line Python script that compiles MP4 and MOV files from a directory into a single video.

## Prerequisites

### FFmpeg
FFmpeg must be installed and available on your system PATH.
Download it from https://ffmpeg.org/download.html.

To verify it's installed correctly:
```
ffmpeg -version
```

### Python dependencies
```
pip install -r requirements.txt
```

## Usage

```
python video_compiler.py (--chronological | --random) [-c COUNT] [-d DIR] [-o FILE]
```

One of `--chronological` or `--random` is **required**.

## Arguments

| Argument | Description |
|---|---|
| `--chronological` | Order clips by file modification time, oldest first |
| `--random` | Order clips randomly |
| `-c COUNT` | Number of clips to include (default: all) |
| `-d DIR` | Directory to scan for MP4/MOV files (default: current directory) |
| `-o FILE` | Output file name (default: `compilation.mp4`) |

## Examples

Compile all MP4s in the current directory, chronologically:
```
python video_compiler.py --chronological
```

Pick 5 random clips from the current directory:
```
python video_compiler.py --random -c 5
```

Compile 10 clips from a specific folder with a custom output name:
```
python video_compiler.py --chronological -c 10 -d C:\Videos -o my_compilation.mp4
```

## Output

All clips are normalised to a consistent format regardless of their source properties:

- **Resolution:** 1920×1080 (letterbox/pillarbox padding applied as needed)
- **Frame rate:** 60 fps (lower fps sources have frames duplicated — no speed change)
- **Audio:** Stereo, 44100 Hz; clips with no audio track receive a silent replacement

After encoding, the script automatically verifies the output file and confirms that both video and audio streams are present.

## Notes

- The script will prompt before overwriting an existing output file.
- Clips with no audio are handled gracefully — silence is inserted so the final video always has a complete audio track.
- `--chronological` and `--random` are mutually exclusive; you must specify exactly one.
