#!/usr/bin/env python3
"""reelfactory: build a vertical (1080x1920) short video from a JSON storyboard.

Pipeline
  1. Read storyboard JSON (title, scenes, optional voiceover audio).
  2. Render each scene as a 1080x1920 PNG card with Pillow:
       - step tag (e.g. "01 · 打開"), large headline, body text as subtitle,
         neon accent bar, progress bar showing position in the reel.
  3. Turn each card into a clip with ffmpeg (fade in/out, exact duration).
  4. Concatenate clips, optionally mux a voiceover track, export H.264 MP4.

Usage
  python3 build_reel.py storyboard.json [-o out.mp4] [--workdir DIR]

Storyboard format
  {
    "title": "My reel",
    "audio": "voice.mp3",            # optional, mixed in from t=0
    "font": "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",  # optional
    "scenes": [
      {"tag": "01 · 桌面版", "headline": "打開 Claude",
       "body": "下載桌面版並登入", "duration": 3.0}
    ]
  }
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
BG = (26, 26, 26)          # deep charcoal
PANEL = (45, 45, 45)
ACCENT = (200, 255, 80)    # neon green accent
WHITE = (245, 245, 245)
MUTED = (170, 170, 170)
DEFAULT_FONT = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
FPS = 30


def load_font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def wrap_text(draw, text, font, max_width):
    """Wrap by character so CJK and Latin text both break cleanly."""
    lines, line = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(line)
            line = ""
            continue
        if draw.textlength(line + ch, font=font) <= max_width:
            line += ch
        else:
            lines.append(line)
            line = ch
    if line:
        lines.append(line)
    return lines


def render_card(scene, index, total, font_path, out_png, title):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_tag = load_font(font_path, 44)
    f_head = load_font(font_path, 120)
    f_body = load_font(font_path, 56)
    f_small = load_font(font_path, 36)
    margin = 90
    max_w = W - 2 * margin

    # Top bar: reel title and counter
    d.text((margin, 110), title, font=f_small, fill=MUTED)
    counter = f"{index + 1:02d} / {total:02d}"
    cw = d.textlength(counter, font=f_small)
    d.text((W - margin - cw, 110), counter, font=f_small, fill=MUTED)

    # Centre panel
    top = 560
    d.rounded_rectangle([margin - 30, top - 60, W - margin + 30, top + 900],
                        radius=36, fill=PANEL)
    d.rectangle([margin - 30, top - 60, margin - 14, top + 900], fill=ACCENT)

    # Step tag
    tag = scene.get("tag", "")
    if tag:
        d.text((margin, top), tag, font=f_tag, fill=ACCENT)

    # Headline
    y = top + 90
    for line in wrap_text(d, scene.get("headline", ""), f_head, max_w):
        d.text((margin, y), line, font=f_head, fill=WHITE)
        y += 140

    # Body (subtitle-style text under the headline)
    y += 40
    for line in wrap_text(d, scene.get("body", ""), f_body, max_w):
        d.text((margin, y), line, font=f_body, fill=MUTED)
        y += 80

    # Lower-third subtitle band (repeats body so captions are always visible)
    band_top = H - 360
    d.rectangle([0, band_top, W, band_top + 200], fill=(0, 0, 0))
    sub = scene.get("subtitle", scene.get("body", ""))
    sy = band_top + 40
    for line in wrap_text(d, sub, f_body, max_w)[:2]:
        lw = d.textlength(line, font=f_body)
        d.text(((W - lw) / 2, sy), line, font=f_body, fill=WHITE)
        sy += 80

    # Progress bar across the bottom
    bar_y = H - 90
    d.rectangle([margin, bar_y, W - margin, bar_y + 8], fill=PANEL)
    frac = (index + 1) / total
    d.rectangle([margin, bar_y, margin + (W - 2 * margin) * frac, bar_y + 8],
                fill=ACCENT)
    img.save(out_png)


def run(cmd):
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.exit(f"ffmpeg failed:\n{' '.join(cmd)}\n{res.stderr[-2000:]}")


def make_clip(png, duration, out_mp4):
    fade = min(0.4, duration / 4)
    vf = (f"fade=t=in:st=0:d={fade:.3f},"
          f"fade=t=out:st={duration - fade:.3f}:d={fade:.3f},format=yuv420p")
    run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", png,
         "-t", f"{duration:.3f}", "-r", str(FPS), "-vf", vf,
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", out_mp4])


def build(storyboard_path, out_path, workdir):
    spec = json.loads(Path(storyboard_path).read_text(encoding="utf-8"))
    scenes = spec["scenes"]
    if not scenes:
        sys.exit("storyboard has no scenes")
    font_path = spec.get("font", DEFAULT_FONT)
    title = spec.get("title", "reel")

    work = Path(workdir)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    clips = []
    for i, scene in enumerate(scenes):
        png = work / f"card_{i:02d}.png"
        mp4 = work / f"clip_{i:02d}.mp4"
        render_card(scene, i, len(scenes), font_path, png, title)
        make_clip(str(png), float(scene.get("duration", 3.0)), str(mp4))
        clips.append(mp4)

    listing = work / "clips.txt"
    listing.write_text("".join(f"file '{c.resolve()}'\n" for c in clips),
                       encoding="utf-8")
    video = work / "video.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-c", "copy", str(video)])

    audio = spec.get("audio")
    if audio:
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
             "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
             out_path])
    else:
        # No voiceover: add a silent track so players and platforms accept it.
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
             "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
             "-shortest", out_path])

    total = sum(float(s.get("duration", 3.0)) for s in scenes)
    print(f"wrote {out_path} ({len(scenes)} scenes, {total:.1f}s, {W}x{H})")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("storyboard")
    ap.add_argument("-o", "--out", default="reel.mp4")
    ap.add_argument("--workdir", default=None,
                    help="scratch directory (default: <out>.work)")
    args = ap.parse_args()
    workdir = args.workdir or (os.path.splitext(args.out)[0] + ".work")
    build(args.storyboard, args.out, workdir)


if __name__ == "__main__":
    main()
