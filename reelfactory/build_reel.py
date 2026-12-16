#!/usr/bin/env python3
"""reelfactory: build a vertical (1080x1920) animated short video from a JSON storyboard.

Pipeline
  1. Read storyboard JSON (title, scenes, narration settings).
  2. Render each scene frame by frame with Pillow:
       - moving grid, drifting particles and scanlines (tech background)
       - content that slides in and fades (step tag types itself)
       - pulsing HUD corner brackets, subtitle band that slides up
       - progress bar that fills during the scene
     Phone layout (scene has "screenshot") puts the image in a phone frame.
  3. Pipe frames into ffmpeg to get an H.264 clip per scene.
  4. Build one audio track: per-scene narration (recorded "voice" file, or
     gTTS "speak"/"tts"), sped up with "voice_speed", padded or trimmed to the
     scene length. Scenes are stretched so narration is never cut off.
  5. Concatenate clips and export an H.264/AAC MP4.

Usage
  python3 build_reel.py storyboard.json [-o out.mp4] [--workdir DIR]

Storyboard format
  {
    "title": "My reel",
    "audio": "voice.mp3",                     # optional whole-reel track
    "tts": "zh-CN",                           # optional: gTTS-narrate scenes without a voice file
    "voice_speed": 1.5,                       # optional: narration speed, 0.5 to 2.0
    "voice_pitch": -4,                        # optional: semitones, -8 to 8 (negative = deeper)
    "font": "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",   # optional
    "scenes": [
      {"tag": "01 · 打開", "headline": "打開 Claude",
       "body": "下載桌面版並登入", "duration": 3.0,
       "voice": "voice/01.wav",                 # optional recorded narration
       "speak": "text to narrate",              # optional, overrides subtitle for gTTS
       "screenshot": "shots/01.png",            # optional phone layout
       "subtitle": "字幕文字"}                   # optional, defaults to body
    ]
  }
"""
import argparse
import json
import math
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

W, H = 1080, 1920
BG = (10, 12, 14)            # near-black
PANEL = (28, 30, 32)
ACCENT = (200, 255, 80)      # neon green
WHITE = (245, 245, 245)
MUTED = (165, 170, 160)
GRID = (200, 255, 80)
PHONE_BODY = (12, 12, 12)
DEFAULT_FONT = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
FPS = 30
SAMPLE_RATE = 48000
MARGIN = 90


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


def ease_out(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def scale_alpha(layer, k):
    """Multiply an RGBA layer's alpha by k (0..1)."""
    k = max(0.0, min(1.0, k))
    lut = [int(v * k) for v in range(256)]
    r, g, b, a = layer.split()
    return Image.merge("RGBA", (r, g, b, a.point(lut)))


def shifted(layer, dy):
    """Move a full-frame RGBA layer vertically by dy pixels."""
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    out.paste(layer, (0, int(round(dy))))
    return out


# ---------- static layers, drawn once per scene ----------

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
        f = load_font(DEFAULT_FONT, 48)
        msg = "screenshot"
        tw = d.textlength(msg, font=f)
        d.text((sx0 + (screen_w - tw) / 2, sy0 + screen_h / 2 - 24),
               msg, font=f, fill=MUTED)


def build_content(scene, index, total, font_path, title):
    """Return (main_layer, band_layer, tag_pos, tag_font) as RGBA layers.

    main_layer holds the top bar, panel, headline and body (animated as one).
    band_layer holds the subtitle band (animated separately).
    The step tag is drawn per frame so it can type out.
    """
    main = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    md = ImageDraw.Draw(main)
    f_small = load_font(font_path, 36)
    f_head = load_font(font_path, 120)
    f_body = load_font(font_path, 56)
    f_tag = load_font(font_path, 44)
    max_w = W - 2 * MARGIN

    md.text((MARGIN, 110), title, font=f_small, fill=MUTED)
    counter = f"{index + 1:02d} / {total:02d}"
    cw = md.textlength(counter, font=f_small)
    md.text((W - MARGIN - cw, 110), counter, font=f_small, fill=MUTED)

    if scene.get("screenshot"):
        # Phone layout: tag above the phone, headline and body below it.
        tag_pos = (MARGIN, 230)
        draw_phone(main, scene.get("screenshot"), (270, 310, 810, 1230))
        md = ImageDraw.Draw(main)
        f_head = load_font(font_path, 96)
        y = 1270
        for line in wrap_text(md, scene.get("headline", ""), f_head, max_w)[:1]:
            md.text((MARGIN, y), line, font=f_head, fill=WHITE)
            y += 110
        body = scene.get("body", "")
        if body and body != scene.get("subtitle", body):
            for line in wrap_text(md, body, f_body, max_w)[:1]:
                md.text((MARGIN, y + 10), line, font=f_body, fill=MUTED)
    else:
        top = 560
        md.rounded_rectangle([MARGIN - 30, top - 60, W - MARGIN + 30, top + 900],
                             radius=36, fill=PANEL + (235,))
        md.rectangle([MARGIN - 30, top - 60, MARGIN - 14, top + 900], fill=ACCENT)
        tag_pos = (MARGIN, top)
        y = top + 90
        for line in wrap_text(md, scene.get("headline", ""), f_head, max_w):
            md.text((MARGIN, y), line, font=f_head, fill=WHITE)
            y += 140
        y += 40
        for line in wrap_text(md, scene.get("body", ""), f_body, max_w):
            md.text((MARGIN, y), line, font=f_body, fill=MUTED)
            y += 80

    # Subtitle band (animated separately)
    bd = ImageDraw.Draw(band)
    band_top = H - 360
    bd.rectangle([0, band_top, W, band_top + 200], fill=(0, 0, 0, 225))
    sub = scene.get("subtitle", scene.get("body", ""))
    sy = band_top + 40
    for line in wrap_text(bd, sub, f_body, max_w)[:2]:
        lw = bd.textlength(line, font=f_body)
        bd.text(((W - lw) / 2, sy), line, font=f_body, fill=WHITE)
        sy += 80
    return main, band, tag_pos, f_tag


def build_background_seed(seed):
    rnd = random.Random(seed)
    particles = []
    for _ in range(60):
        particles.append([rnd.uniform(0, W), rnd.uniform(0, H),
                          rnd.uniform(1.5, 4.0), rnd.uniform(0.4, 1.0)])
    return particles


def scanline_overlay():
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for y in range(0, H, 4):
        d.line([(0, y), (W, y)], fill=(0, 0, 0, 60))
    return layer


# ---------- per-frame drawing ----------

def draw_background(t, particles, scanlines):
    bg = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(bg)
    step = 80
    offset = int(t * 40) % step
    for x in range(0, W + step, step):
        d.line([(x, 0), (x, H)], fill=GRID + (14,), width=1)
    for y in range(-step + offset, H + step, step):
        d.line([(0, y), (W, y)], fill=GRID + (14,), width=1)
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for p in particles:
        px = p[0]
        py = (p[1] - t * 60 * p[3]) % H
        r = p[2]
        alpha = int(110 + 90 * math.sin(t * 2 + p[0]))
        od.ellipse([px - r, py - r, px + r, py + r], fill=ACCENT + (alpha,))
    bg = Image.alpha_composite(bg, overlay)
    return Image.alpha_composite(bg, scanlines)


def draw_hud(t, dur):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    pulse = 0.55 + 0.45 * math.sin(t * 3.2)
    alpha = int(70 + 150 * pulse)
    inset, arm = 40, 70
    corners = [
        (inset, inset, 1, 1), (W - inset, inset, -1, 1),
        (inset, H - inset, 1, -1), (W - inset, H - inset, -1, -1),
    ]
    for x, y, sx, sy in corners:
        d.line([(x, y), (x + sx * arm, y)], fill=ACCENT + (alpha,), width=5)
        d.line([(x, y), (x, y + sy * arm)], fill=ACCENT + (alpha,), width=5)
    return layer


def draw_progress(t, dur, index, total):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    bar_y = H - 90
    d.rectangle([MARGIN, bar_y, W - MARGIN, bar_y + 8], fill=PANEL + (255,))
    frac_before = index / total
    frac_now = (index + min(1.0, t / dur)) / total
    x1 = MARGIN + (W - 2 * MARGIN) * frac_now
    x0 = MARGIN + (W - 2 * MARGIN) * frac_before
    d.rectangle([x0, bar_y, x1, bar_y + 8], fill=ACCENT + (255,))
    return layer


def draw_tag(t, tag, pos, font):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if not tag:
        return layer
    d = ImageDraw.Draw(layer)
    n = int(len(tag) * min(1.0, t / 0.6))
    shown = tag[:n]
    d.text(pos, shown, font=font, fill=ACCENT + (255,))
    if n < len(tag) or int(t * 2) % 2 == 0:
        cx = pos[0] + d.textlength(shown, font=font) + 6
        d.rectangle([cx, pos[1] + 4, cx + 14, pos[1] + 44], fill=ACCENT + (255,))
    return layer


def render_clip(scene, index, total, font_path, title, dur, out_mp4, seed):
    main, band, tag_pos, f_tag = build_content(scene, index, total, font_path, title)
    tag = scene.get("tag", "")
    particles = build_background_seed(seed)
    scanlines = scanline_overlay()
    n_frames = max(1, int(round(dur * FPS)))
    fade_out = min(0.35, dur / 3)

    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-pix_fmt", "yuv420p", out_mp4]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for f in range(n_frames):
            t = f / FPS
            frame = draw_background(t, particles, scanlines)
            # Main content slides up and fades in over 0.5 s
            k = ease_out(t / 0.5)
            frame = Image.alpha_composite(frame, scale_alpha(shifted(main, (1 - k) * 70), k))
            # Subtitle band slides up after 0.25 s
            kb = ease_out((t - 0.25) / 0.4)
            frame = Image.alpha_composite(frame, scale_alpha(shifted(band, (1 - kb) * 220), kb))
            frame = Image.alpha_composite(frame, draw_tag(t, tag, tag_pos, f_tag))
            frame = Image.alpha_composite(frame, draw_hud(t, dur))
            frame = Image.alpha_composite(frame, draw_progress(t, dur, index, total))
            remaining = dur - t
            if remaining < fade_out:
                frame = ImageEnhance.Brightness(frame.convert("RGB")).enhance(
                    max(0.0, remaining / fade_out)).convert("RGBA")
            proc.stdin.write(frame.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
    if rc != 0:
        sys.exit(f"ffmpeg failed rendering scene {index + 1}")


def run(cmd):
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.exit(f"ffmpeg failed:\n{' '.join(cmd)}\n{res.stderr[-2000:]}")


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
    tts_lang = spec.get("tts")
    voice_speed = float(spec.get("voice_speed", 1.0))
    if not 0.5 <= voice_speed <= 2.0:
        sys.exit("voice_speed must be between 0.5 and 2.0")
    voice_pitch = float(spec.get("voice_pitch", 0))  # semitones; negative = deeper
    if not -8 <= voice_pitch <= 8:
        sys.exit("voice_pitch must be between -8 and 8 semitones")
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

    clips, segments, durations = [], [], []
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
        if voice and (voice_speed != 1.0 or voice_pitch != 0):
            # Pitch first (resample trick), then tempo back to voice_speed.
            factor = 2 ** (voice_pitch / 12)          # e.g. -4 semitones -> 0.79
            tempo = voice_speed / factor
            # Resample first: asetrate must know the true input rate (gTTS is 24 kHz).
            filters = [f"aresample={SAMPLE_RATE}"]
            if voice_pitch != 0:
                filters.append(f"asetrate={SAMPLE_RATE}*{factor:.6f}")
                filters.append(f"aresample={SAMPLE_RATE}")
            while tempo > 2.0:
                filters.append("atempo=2.0")
                tempo /= 2.0
            while tempo < 0.5:
                filters.append("atempo=0.5")
                tempo /= 0.5
            filters.append(f"atempo={tempo:.6f}")
            sped = work / f"voice_fast_{i:02d}.wav"
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", voice,
                 "-filter:a", ",".join(filters),
                 "-ar", str(SAMPLE_RATE), "-ac", "2", str(sped)])
            voice = str(sped)

        dur = float(scene.get("duration", 3.0))
        if voice:
            spoken = float(subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", voice],
                capture_output=True, text=True, check=True).stdout.strip())
            dur = max(dur, spoken + 0.4)
        durations.append(dur)
        voiced_count += bool(voice)

        mp4 = work / f"clip_{i:02d}.mp4"
        wav = work / f"voice_{i:02d}.wav"
        render_clip(scene, i, len(scenes), font_path, title, dur, str(mp4), seed=i + 1)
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
