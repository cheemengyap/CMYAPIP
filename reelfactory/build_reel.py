#!/usr/bin/env python3
"""reelfactory: build a vertical (1080x1920) short video from a JSON storyboard.

Pipeline
  1. Read storyboard JSON (title, scenes, optional audio).
  2. Render each scene as a 1080x1920 PNG card with Pillow:
       - default layout: step tag, large headline, body, subtitle band
       - phone layout (scene has "screenshot"): a phone frame holding the
         screenshot, with headline and subtitle below it
  3. Turn each card into a clip with ffmpeg (fade in/out, exact duration).
  4. Build one audio track: each scene's "voice" file (padded or trimmed to
     the scene length) or silence, then concatenate with the clips.
     A top-level "audio" file replaces the per-scene track.
  5. Concatenate clips and export an H.264/AAC MP4.

Usage
  python3 build_reel.py storyboard.json [-o out.mp4] [--workdir DIR]

Storyboard format
  {
    "title": "My reel",
    "audio": "voice.mp3",                     # optional whole-reel track
    "tts": "zh-CN",                           # optional: gTTS-narrate scenes that have no voice file
    "voice_speed": 1.5,                       # optional: narration speed, 0.5 to 2.0 (default 1.0)
    "font": "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",   # optional
    "scenes": [
      {"tag": "01 · 打開", "headline": "打開 Claude",
       "body": "下載桌面版並登入", "duration": 3.0,
       "voice": "voice/01.wav",                 # optional per-scene voiceover
       "screenshot": "shots/01.png",            # optional phone layout
       "subtitle": "字幕文字"}                   # optional, defaults to body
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
PHONE_BODY = (12, 12, 12)
DEFAULT_FONT = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
FPS = 30
SAMPLE_RATE = 48000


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


def draw_subtitle_band(d, scene, font_path, max_w, band_top):
    f_body = load_font(font_path, 56)
    d.rectangle([0, band_top, W, band_top + 200], fill=(0, 0, 0))
    sub = scene.get("subtitle", scene.get("body", ""))
    sy = band_top + 40
    for line in wrap_text(d, sub, f_body, max_w)[:2]:
        lw = d.textlength(line, font=f_body)
        d.text(((W - lw) / 2, sy), line, font=f_body, fill=WHITE)
        sy += 80


def draw_progress(d, index, total, margin):
    bar_y = H - 90
    d.rectangle([margin, bar_y, W - margin, bar_y + 8], fill=PANEL)
    frac = (index + 1) / total
    d.rectangle([margin, bar_y, margin + (W - 2 * margin) * frac, bar_y + 8],
                fill=ACCENT)


def draw_phone(img, screenshot_path, box):
    """Draw a rounded phone frame in `box` and fit the screenshot inside it."""
    x0, y0, x1, y1 = box
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box, radius=64, fill=PHONE_BODY, outline=ACCENT, width=6)
    inset = 22
    sx0, sy0, sx1, sy1 = x0 + inset, y0 + inset, x1 - inset, y1 - inset
    screen_w, screen_h = sx1 - sx0, sy1 - sy0
    d.rounded_rectangle((sx0, sy0, sx1, sy1), radius=44, fill=(18, 18, 18))
    if screenshot_path and os.path.exists(screenshot_path):
        shot = Image.open(screenshot_path).convert("RGB")
        scale = min(screen_w / shot.width, screen_h / shot.height)
        shot = shot.resize((int(shot.width * scale), int(shot.height * scale)))
        ox = sx0 + (screen_w - shot.width) // 2
        oy = sy0 + (screen_h - shot.height) // 2
        mask = Image.new("L", shot.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, shot.width - 1, shot.height - 1), radius=36, fill=255)
        img.paste(shot, (ox, oy), mask)
    else:
        # Placeholder screen so the layout is still visible without a shot.
        f = load_font(DEFAULT_FONT, 48)
        msg = "screenshot"
        tw = ImageDraw.Draw(img).textlength(msg, font=f)
        ImageDraw.Draw(img).text((sx0 + (screen_w - tw) / 2,
                                  sy0 + screen_h / 2 - 24),
                                 msg, font=f, fill=MUTED)


def render_card_phone(scene, index, total, font_path, out_png, title):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_small = load_font(font_path, 36)
    f_tag = load_font(font_path, 44)
    f_head = load_font(font_path, 96)
    f_body = load_font(font_path, 52)
    margin = 90
    max_w = W - 2 * margin

    d.text((margin, 110), title, font=f_small, fill=MUTED)
    counter = f"{index + 1:02d} / {total:02d}"
    cw = d.textlength(counter, font=f_small)
    d.text((W - margin - cw, 110), counter, font=f_small, fill=MUTED)

    tag = scene.get("tag", "")
    if tag:
        d.text((margin, 230), tag, font=f_tag, fill=ACCENT)

    draw_phone(img, scene.get("screenshot"), (270, 310, 810, 1230))

    d = ImageDraw.Draw(img)
    y = 1270
    for line in wrap_text(d, scene.get("headline", ""), f_head, max_w)[:1]:
        d.text((margin, y), line, font=f_head, fill=WHITE)
        y += 110
    body = scene.get("body", "")
    if body and body != scene.get("subtitle", body):
        for line in wrap_text(d, body, f_body, max_w)[:1]:
            d.text((margin, y + 10), line, font=f_body, fill=MUTED)

    draw_subtitle_band(d, scene, font_path, max_w, H - 360)
    draw_progress(d, index, total, margin)
    img.save(out_png)


def render_card(scene, index, total, font_path, out_png, title):
    if scene.get("screenshot"):
        return render_card_phone(scene, index, total, font_path, out_png, title)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_tag = load_font(font_path, 44)
    f_head = load_font(font_path, 120)
    f_body = load_font(font_path, 56)
    f_small = load_font(font_path, 36)
    margin = 90
    max_w = W - 2 * margin

    d.text((margin, 110), title, font=f_small, fill=MUTED)
    counter = f"{index + 1:02d} / {total:02d}"
    cw = d.textlength(counter, font=f_small)
    d.text((W - margin - cw, 110), counter, font=f_small, fill=MUTED)

    top = 560
    d.rounded_rectangle([margin - 30, top - 60, W - margin + 30, top + 900],
                        radius=36, fill=PANEL)
    d.rectangle([margin - 30, top - 60, margin - 14, top + 900], fill=ACCENT)

    tag = scene.get("tag", "")
    if tag:
        d.text((margin, top), tag, font=f_tag, fill=ACCENT)

    y = top + 90
    for line in wrap_text(d, scene.get("headline", ""), f_head, max_w):
        d.text((margin, y), line, font=f_head, fill=WHITE)
        y += 140

    y += 40
    for line in wrap_text(d, scene.get("body", ""), f_body, max_w):
        d.text((margin, y), line, font=f_body, fill=MUTED)
        y += 80

    draw_subtitle_band(d, scene, font_path, max_w, H - 360)
    draw_progress(d, index, total, margin)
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


def make_voice_segment(voice_path, duration, out_wav):
    """Pad or trim a voice file to exactly `duration` seconds, stereo 48 kHz."""
    if voice_path and os.path.exists(voice_path):
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", voice_path,
               "-af", "apad", "-t", f"{duration:.3f}",
               "-ar", str(SAMPLE_RATE), "-ac", "2", out_wav]
    else:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
               "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
               "-t", f"{duration:.3f}", out_wav]
    run(cmd)


def synthesize(text, lang, out_mp3):
    """Generate speech with gTTS (needs translate.google.com access)."""
    try:
        from gtts import gTTS
    except ImportError:
        sys.exit("text-to-speech needs gTTS: pip install gTTS")
    gTTS(text, lang=lang).save(out_mp3)
    return out_mp3


def build(storyboard_path, out_path, workdir):
    spec = json.loads(Path(storyboard_path).read_text(encoding="utf-8"))
    scenes = spec["scenes"]
    if not scenes:
        sys.exit("storyboard has no scenes")
    font_path = spec.get("font", DEFAULT_FONT)
    title = spec.get("title", "reel")
    tts_lang = spec.get("tts")  # e.g. "zh-CN": narrate every scene without a voice file
    voice_speed = float(spec.get("voice_speed", 1.0))  # e.g. 1.5 speeds all narration up
    if not 0.5 <= voice_speed <= 2.0:
        sys.exit("voice_speed must be between 0.5 and 2.0")
    base = Path(storyboard_path).resolve().parent

    def resolve(p):
        if not p:
            return None
        q = Path(p)
        return str(q if q.is_absolute() else (base / q))

    work = Path(workdir)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    clips, segments = [], []
    durations = []
    voiced_count = 0
    for i, scene in enumerate(scenes):
        scene = dict(scene)
        scene["screenshot"] = resolve(scene.get("screenshot"))
        voice = resolve(scene.get("voice"))
        speak = scene.get("speak")
        if not voice and tts_lang and not speak and scene.get("subtitle", scene.get("body")):
            speak = scene.get("subtitle", scene.get("body"))
        if not voice and speak:
            voice = synthesize(speak, tts_lang or "zh-CN", str(work / f"tts_{i:02d}.mp3"))
        if voice and voice_speed != 1.0:
            sped = work / f"voice_fast_{i:02d}.wav"
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", voice,
                 "-filter:a", f"atempo={voice_speed}",
                 "-ar", str(SAMPLE_RATE), "-ac", "2", str(sped)])
            voice = str(sped)

        dur = float(scene.get("duration", 3.0))
        if voice:
            # Never cut narration short: stretch the scene to fit it plus a pause.
            spoken = float(subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", voice],
                capture_output=True, text=True, check=True).stdout.strip())
            dur = max(dur, spoken + 0.4)
        durations.append(dur)
        voiced_count += bool(voice)

        png = work / f"card_{i:02d}.png"
        mp4 = work / f"clip_{i:02d}.mp4"
        wav = work / f"voice_{i:02d}.wav"
        render_card(scene, i, len(scenes), font_path, png, title)
        make_clip(str(png), dur, str(mp4))
        make_voice_segment(voice, dur, str(wav))
        clips.append(mp4)
        segments.append(wav)

    listing = work / "clips.txt"
    listing.write_text("".join(f"file '{c.resolve()}'\n" for c in clips),
                       encoding="utf-8")
    video = work / "video.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-c", "copy", str(video)])

    audio_list = work / "voices.txt"
    audio_list.write_text("".join(f"file '{s.resolve()}'\n" for s in segments),
                          encoding="utf-8")
    voice_track = work / "voice.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(audio_list), "-c", "copy", str(voice_track)])

    whole = resolve(spec.get("audio"))
    audio_in = whole if whole else str(voice_track)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
         "-i", audio_in, "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", out_path])

    total = sum(durations)
    print(f"wrote {out_path} ({len(scenes)} scenes, {total:.1f}s, {W}x{H}, "
          f"{voiced_count} voiced scene(s))")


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
