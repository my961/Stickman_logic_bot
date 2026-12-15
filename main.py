import asyncio
import html
import json
import math
import os
import re
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone

import edge_tts
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from groq import Groq
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import requests

# MoviePy v2 & v1 compatibility
try:
    from moviepy import AudioFileClip, VideoClip, concatenate_videoclips

    MOVIEPY_V2 = True
except ImportError:
    from moviepy.editor import AudioFileClip, VideoClip, concatenate_videoclips

    MOVIEPY_V2 = False


# ---------- Settings ----------
MODE = sys.argv[1].lower() if len(sys.argv) > 1 else "short"
if MODE not in ("short", "long"):
    MODE = "short"
IS_SHORT = MODE == "short"

W, H = (1080, 1920) if IS_SHORT else (1920, 1080)
FPS = 24
CHANNEL = "Stickman Logic"
DEFAULT_TAGS = ["stickman logic", "psychology", "self improvement", "life hacks"]
PRIVACY = os.environ.get("YT_PRIVACY", "private").strip()
VOICE = os.environ.get("TTS_VOICE", "en-US-ChristopherNeural").strip()

PREFERRED_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
]
SKIP_WORDS = ("whisper", "tts", "guard", "embed", "orpheus")

# Layout (fractions of the frame)
FIG_RATIO = 0.56 if IS_SHORT else 0.48
FEET = (0.79 if IS_SHORT else 0.82) * H
CAPTION_Y = 0.14 if IS_SHORT else 0.16
BUTTON_Y = 0.86 if IS_SHORT else 0.89
UNIT = FIG_RATIO * H / 88
STROKE = max(5, int(UNIT * 0.58))
CX = W // 2
ENV_HOP = 0.02

# Scene color themes for visual variety
THEMES = [
    {"bg": "#F8FAFC", "card": "#FFFFFF", "accent": "#2563EB", "ground": "#CBD5E1"},
    {"bg": "#FEFCE8", "card": "#FFFFFF", "accent": "#D97706", "ground": "#D6D3D1"},
    {"bg": "#F0FDF4", "card": "#FFFFFF", "accent": "#059669", "ground": "#BBF7D0"},
    {"bg": "#FDF2F8", "card": "#FFFFFF", "accent": "#DB2777", "ground": "#FBCFE8"},
]

POSES = {
    "idle":      dict(ru=22,  rf=16,   lu=20,  lf=14,   rt=7,  rs=3,  lt=7,  ls=3),
    "wave":      dict(ru=142, rf=168,  lu=22,  lf=14,   rt=7,  rs=3,  lt=7,  ls=3),
    "point":     dict(ru=88,  rf=92,   lu=24,  lf=18,   rt=8,  rs=4,  lt=6,  ls=2),
    "think":     dict(ru=122, rf=-148, lu=22,  lf=16,   rt=7,  rs=3,  lt=7,  ls=3),
    "celebrate": dict(ru=130, rf=162,  lu=130, lf=162,  rt=18, rs=18, lt=18, ls=18),
    "shrug":     dict(ru=58,  rf=112,  lu=58,  lf=112,  rt=8,  rs=4,  lt=8,  ls=4),
    "walk":      dict(ru=24,  rf=14,   lu=24,  lf=14,   rt=8,  rs=4,  lt=8,  ls=4),
}


def with_fps(clip, fps):
    return clip.with_fps(fps) if MOVIEPY_V2 else clip.set_fps(fps)


def with_audio(clip, audio):
    return clip.with_audio(audio) if MOVIEPY_V2 else clip.set_audio(audio)


def load_font(size):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# ---------- Groq: pick a model and get a script ----------
def get_candidate_models(client):
    try:
        ids = [m.id for m in client.models.list().data]
    except Exception as e:
        print(f"Could not list models, using fallback list: {e}")
        return PREFERRED_MODELS
    text_models = [m for m in ids if not any(w in m.lower() for w in SKIP_WORDS)]
    preferred = [m for m in PREFERRED_MODELS if m in text_models]
    others = [m for m in text_models if m not in preferred]
    return preferred + others


def parse_json(text):
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in response")
    return json.loads(cleaned[start : end + 1])


def is_valid(d):
    if not isinstance(d, dict) or not isinstance(d.get("title"), str) or not d["title"].strip():
        return False
    scenes = d.get("scenes")
    return (
        isinstance(scenes, list)
        and 4 <= len(scenes) <= 8
        and all(
            isinstance(s, dict)
            and isinstance(s.get("caption"), str)
            and isinstance(s.get("narration"), str)
            and s["narration"].strip()
            for s in scenes
        )
    )


def build_prompt(trend_titles, length_guide):
    trends = "\n".join(f"- {t}" for t in trend_titles[:45]) or (
        "(no trend data available: pick a high-engagement psychology or self-improvement topic)"
    )
    return f"""
You write scripts for a YouTube channel called "{CHANNEL}" (psychology, self-improvement, life hacks).

Trending YouTube video titles right now:
{trends}

Task:
1. Pick ONE topic from these trends that fits the channel. If none fit closely, pick a currently popular topic and give it a strong psychology angle.
2. Write a {length_guide}.
3. Rules:
- Start with a strong 3-second hook in the first scene.
- Use 5 to 7 scenes. Write narration naturally for voice-over.
- Vary poses across scenes: wave, point, think, celebrate, shrug, walk, idle.
- The last scene must invite viewers to like and subscribe to {CHANNEL}.
- Return ONLY valid JSON in this exact structure:
{{
  "title": "Catchy curiosity title under 65 characters",
  "description": "Two concise SEO sentences explaining the insight plus 3-5 relevant hashtags",
  "tags": ["stickman logic", "psychology", "self improvement", "specific topic tag"],
  "scenes": [
    {{"caption": "2-4 WORD HOOK", "narration": "Spoken line", "pose": "point"}}
  ]
}}
"""


def generate_script(client, trend_titles):
    length_guide = (
        "35-45 second YouTube Short (about 95 words, punchy and fast-paced)"
        if IS_SHORT
        else "2 to 2.5 minute YouTube video (about 320 words, structured and engaging)"
    )
    prompt = build_prompt(trend_titles, length_guide)
    for m in get_candidate_models(client)[:12]:
        try:
            chat = client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=m,
                max_tokens=1800,
                temperature=0.85,
            )
            cand = parse_json(chat.choices[0].message.content or "")
            if not is_valid(cand):
                raise ValueError("JSON is missing required fields")
            for s in cand["scenes"]:
                if s.get("pose") not in POSES:
                    s["pose"] = "idle"
            desc = cand.get("description")
            cand["description"] = desc.strip() if isinstance(desc, str) and desc.strip() else CHANNEL
            tags = cand.get("tags")
            if isinstance(tags, list) and tags:
                cand["tags"] = [str(t).strip() for t in tags if str(t).strip()][:15] or DEFAULT_TAGS
            else:
                cand["tags"] = DEFAULT_TAGS
            print(f"Script generated with model: {m}")
            return cand
        except Exception as e:
            print(f"Skipping {m}: {e}")
    raise RuntimeError("No Groq text model returned a valid script.")


# ---------- YouTube: trends + optional upload ----------
def get_youtube():
    required = ("YT_REFRESH_TOKEN", "YT_CLIENT_ID", "YT_CLIENT_SECRET")
    if not all(os.environ.get(k, "").strip() for k in required):
        return None
    try:
        creds = Credentials(
            token=None,
            refresh_token=os.environ["YT_REFRESH_TOKEN"].strip(),
            token_uri="https://oauth2.googleapis.com/token",
            client_id=os.environ["YT_CLIENT_ID"].strip(),
            client_secret=os.environ["YT_CLIENT_SECRET"].strip(),
        )
        return build("youtube", "v3", credentials=creds, cache_discovery=False)
    except Exception as e:
        print(f"YouTube client error: {e}")
        return None


def fetch_trending_titles(youtube):
    titles = []
    queries = [
        "psychology facts self improvement",
        "overthinking habits dopamine productivity",
        "life hacks psychology mind tricks",
    ]
    if youtube is not None:
        try:
            res = youtube.videos().list(
                part="snippet", chart="mostPopular", regionCode="US", maxResults=25
            ).execute()
            titles += [i["snippet"]["title"] for i in res.get("items", [])]
        except Exception as e:
            print(f"mostPopular lookup failed: {e}")

        since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for q in queries:
            try:
                res = youtube.search().list(
                    part="snippet",
                    q=q,
                    type="video",
                    order="viewCount",
                    publishedAfter=since,
                    maxResults=10,
                    relevanceLanguage="en",
                ).execute()
                titles += [i["snippet"]["title"] for i in res.get("items", [])]
            except Exception as e:
                print(f"Search failed for '{q}': {e}")

    seen, out = set(), []
    for t in titles:
        clean = html.unescape(t).strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def format_metadata_text(data):
    tags_line = ", ".join(data.get("tags", DEFAULT_TAGS))
    return (
        f"📌 Title:\n{data['title']}\n\n"
        f"📝 Description:\n{data.get('description', CHANNEL)}\n\n"
        f"🏷️ Tags:\n{tags_line}"
    )


def send_telegram(text, file_path=None):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Telegram secrets missing; skipped.")
        return
    base = f"https://api.telegram.org/bot{token}"
    try:
        size_mb = os.path.getsize(file_path) / (1024 * 1024) if file_path and os.path.exists(file_path) else 0
        if file_path and os.path.exists(file_path) and size_mb <= 49:
            with open(file_path, "rb") as f:
                r = requests.post(
                    f"{base}/sendVideo",
                    data={"chat_id": chat, "caption": text[:1024]},
                    files={"video": f},
                    timeout=900,
                )
            print(f"Telegram sendVideo: {r.status_code} {r.text[:200]}")
            if len(text) > 1024:
                r2 = requests.post(
                    f"{base}/sendMessage",
                    data={"chat_id": chat, "text": text[:4000]},
                    timeout=60,
                )
                print(f"Telegram metadata message: {r2.status_code}")
        else:
            extra = f"\n\n⚠️ ቪዲዮው {size_mb:.1f}MB ስለሆነ በቀጥታ በቪዲዮ አልተላከም።" if file_path else ""
            r = requests.post(
                f"{base}/sendMessage",
                data={"chat_id": chat, "text": (text + extra)[:4000]},
                timeout=60,
            )
            print(f"Telegram sendMessage: {r.status_code} {r.text[:200]}")
    except Exception as e:
        print(f"Telegram send failed: {e}")


def publish_and_notify(youtube, data, output_file):
    meta_block = format_metadata_text(data)
    if youtube is None:
        msg = f"🎬 Ready ({MODE.upper()}) — YouTube keys not set, sent for review:\n\n{meta_block}"
        send_telegram(msg, output_file)
        return

    try:
        body = {
            "snippet": {
                "title": data["title"][:100],
                "description": data.get("description", CHANNEL)[:5000],
                "tags": data.get("tags", DEFAULT_TAGS)[:15],
                "categoryId": "27",
            },
            "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False},
        }
        media = MediaFileUpload(output_file, chunksize=-1, resumable=True, mimetype="video/mp4")
        resp = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()
        vid = resp["id"]
        print(f"Uploaded! https://youtu.be/{vid}")
        msg = f"✅ Uploaded to YouTube ({PRIVACY})!\nhttps://youtu.be/{vid}\n\n{meta_block}"
        send_telegram(msg, output_file)
    except Exception as e:
        print(f"YouTube upload failed: {e}")
        err = str(e)[:300]
        msg = f"⚠️ YouTube upload failed ({err})\n\n{meta_block}"
        send_telegram(msg, output_file)


# ---------- Lip sync & voice rhythm ----------
def loudness_envelope(audio_path):
    sr = 22050
    try:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", audio_path, "-f", "s16le", "-ac", "1", "-ar", str(sr), "-"],
            capture_output=True,
            check=True,
        ).stdout
        arr = np.frombuffer(raw, dtype=np.int16).astype(float) / 32768.0
        win = max(1, int(sr * ENV_HOP))
        n = len(arr) // win
        if n == 0:
            return np.zeros(1)
        rms = np.sqrt((arr[: n * win].reshape(n, win) ** 2).mean(axis=1))
        peak = rms.max()
        return rms / peak if peak > 1e-6 else rms
    except Exception as e:
        print(f"Lip-sync envelope failed, mouth stays still: {e}")
        return np.zeros(1)


def env_at(env, t):
    if len(env) <= 1:
        return float(env[0]) if len(env) == 1 else 0.0
    times = np.arange(len(env)) * ENV_HOP
    return float(np.interp(t, times, env))


# ---------- Animation & drawing ----------
def pose_angles(name, t, voice_lvl):
    p = dict(POSES.get(name, POSES["idle"]))
    gesture = 0.4 + 0.8 * voice_lvl
    if name == "wave":
        p["ru"] += math.sin(t * 7.5) * 14 * gesture
        p["rf"] += math.sin(t * 11.0) * 32 * gesture
    elif name == "point":
        p["ru"] += math.sin(t * 5.0) * 8 * gesture
        p["rf"] += math.cos(t * 5.0) * 12 * gesture
    elif name == "think":
        p["rf"] += math.sin(t * 3.5) * 8 * gesture
        p["lu"] += math.sin(t * 2.5) * 6
    elif name == "celebrate":
        p["ru"] += math.sin(t * 9.0) * 16
        p["lu"] -= math.sin(t * 9.0) * 16
        p["rf"] += math.cos(t * 9.0) * 14
        p["lf"] -= math.cos(t * 9.0) * 14
    elif name == "shrug":
        lift = abs(math.sin(t * 4.0)) * 14
        p["ru"] += lift
        p["lu"] += lift
    elif name == "walk":
        stride = math.sin(t * 2 * math.pi * 1.8) * 32
        p.update(
            rt=8 + stride,
            rs=4 + stride * 0.7,
            lt=8 - stride,
            ls=4 - stride * 0.7,
            ru=22 - stride * 0.65,
            lu=22 + stride * 0.65,
        )
    else:
        p["ru"] += math.sin(t * 3.2) * 10 * gesture
        p["lu"] -= math.sin(t * 3.2) * 8 * gesture
    return p


def figure_x(pose, t, duration):
    prog = t / max(duration, 0.1)
    if pose == "walk":
        return CX + math.sin(prog * math.pi * 2) * (W * 0.14)
    if pose == "point":
        return CX + math.sin(t * 2.0) * (W * 0.04)
    return CX + math.sin(t * 1.4) * (W * 0.025)


def draw_stickman(draw, t, duration, pose, voice_lvl, blink, accent):
    p = pose_angles(pose, t, voice_lvl)
    cx = figure_x(pose, t, duration)
    u = UNIT

    if pose == "celebrate":
        bob = -abs(math.sin(t * 6.5)) * 4.5 * u
    elif pose == "walk":
        bob = -abs(math.sin(t * 2 * math.pi * 1.8)) * 2.5 * u
    else:
        bob = -voice_lvl * 1.6 * u + math.sin(t * 2.5) * 0.8 * u

    lean = math.sin(t * 2.2) * 2.2 * u + (voice_lvl - 0.3) * 1.8 * u
    hip = (cx, FEET - 40 * u + bob)
    shoulder = (cx + lean, hip[1] - 30 * u)
    head_nod = voice_lvl * 1.4 * u + math.sin(t * 4.5) * 0.7 * u
    head = (shoulder[0] + lean * 0.4, shoulder[1] - 11 * u + head_nod)

    ink = "#111111"

    def limb(origin, a1, a2, l1, l2, side):
        r1, r2 = math.radians(a1), math.radians(a2)
        j = (origin[0] + side * math.sin(r1) * l1 * u, origin[1] + math.cos(r1) * l1 * u)
        e = (j[0] + side * math.sin(r2) * l2 * u, j[1] + math.cos(r2) * l2 * u)
        draw.line([origin, j, e], fill=ink, width=STROKE, joint="curve")
        return e

    limb(hip, p["rt"], p["rs"], 20, 20, +1)
    limb(hip, p["lt"], p["ls"], 20, 20, -1)
    draw.line([hip, shoulder], fill=ink, width=STROKE)
    r_hand = limb(shoulder, p["ru"], p["rf"], 16, 14, +1)
    limb(shoulder, p["lu"], p["lf"], 16, 14, -1)
    if pose == "point":
        draw.ellipse(
            (r_hand[0] - 0.8 * u, r_hand[1] - 0.8 * u, r_hand[0] + 0.8 * u, r_hand[1] + 0.8 * u),
            fill=accent,
        )

    draw.line([shoulder, (head[0], head[1] + 7 * u)], fill=ink, width=STROKE)
    r = 7.2 * u
    draw.ellipse(
        (head[0] - r, head[1] - r, head[0] + r, head[1] + r),
        fill="#FFFFFF",
        outline=ink,
        width=STROKE,
    )

    ey, er = head[1] - 1.5 * u, 1.0 * u
    for sx in (-1, 1):
        ex = head[0] + sx * 2.6 * u
        if blink:
            draw.line([(ex - er, ey), (ex + er, ey)], fill=ink, width=max(2, STROKE // 2))
        else:
            draw.ellipse((ex - er, ey - er, ex + er, ey + er), fill=ink)

    my = head[1] + 3.1 * u
    if voice_lvl > 0.08:
        hw, hh = 1.7 * u, (0.45 + min(voice_lvl, 1.0) * 2.2) * u
        draw.ellipse((head[0] - hw, my - hh, head[0] + hw, my + hh), fill="#DC2626")
    else:
        draw.arc(
            (head[0] - 2.1 * u, my - 1.5 * u, head[0] + 2.1 * u, my + 1.5 * u),
            start=15,
            end=165,
            fill=ink,
            width=max(2, STROKE // 2),
        )


def draw_caption_card(draw, caption, font, accent):
    lines = caption.split("\n")
    line_h = font.size + 12
    max_w = max((draw.textlength(line, font=font) for line in lines), default=200)
    box_w = min(W - 80, int(max_w + 64))
    box_h = len(lines) * line_h + 36
    cy = int(H * CAPTION_Y)
    x0, y0 = CX - box_w // 2, cy - box_h // 2
    x1, y1 = CX + box_w // 2, cy + box_h // 2

    draw.rounded_rectangle((x0 + 6, y0 + 8, x1 + 6, y1 + 8), radius=24, fill="#E2E8F0")
    draw.rounded_rectangle((x0, y0, x1, y1), radius=24, fill="#FFFFFF", outline=accent, width=4)
    draw.multiline_text((CX, cy), caption, fill="#0F172A", font=font, anchor="mm", align="center", spacing=10)


def draw_cta(draw, t, duration, font):
    y = int(H * BUTTON_Y)
    h = 82 if IS_SHORT else 72
    lw, sw = 240, 340
    lx, sx = CX - lw - 24, CX + 24
    like_on = t > duration * 0.35
    sub_on = t > duration * 0.65

    draw.rounded_rectangle((lx, y, lx + lw, y + h), radius=h // 2, fill="#1D4ED8" if like_on else "#E2E8F0")
    draw.text(
        (lx + lw // 2, y + h // 2),
        "LIKE",
        font=font,
        fill="#FFFFFF" if like_on else "#0F172A",
        anchor="mm",
    )

    draw.rounded_rectangle((sx, y, sx + sw, y + h), radius=h // 2, fill="#DC2626" if sub_on else "#EF4444")
    draw.text(
        (sx + sw // 2, y + h // 2),
        "SUBSCRIBED" if sub_on else "SUBSCRIBE",
        font=font,
        fill="#FFFFFF",
        anchor="mm",
    )


def make_scene_clip(scene, idx, total_scenes, audio_path, is_last):
    audio = AudioFileClip(audio_path)
    env = loudness_envelope(audio_path)
    duration = max(audio.duration + 0.35, 1.0)
    pose = scene.get("pose", "idle")
    theme = THEMES[idx % len(THEMES)]
    caption = textwrap.fill(scene["caption"].strip().upper(), width=15 if IS_SHORT else 26)
    f_cap = load_font(64 if IS_SHORT else 68)
    f_btn = load_font(38 if IS_SHORT else 42)

    def make_frame(t):
        img = Image.new("RGB", (W, H), theme["bg"])
        draw = ImageDraw.Draw(img)

        # Top progress indicator across the whole video
        overall_prog = min(1.0, max(0.0, (idx + t / duration) / max(total_scenes, 1)))
        draw.rectangle((0, 0, int(W * overall_prog), 10), fill=theme["accent"])

        # Ground line
        draw.line((W * 0.08, FEET, W * 0.92, FEET), fill=theme["ground"], width=7)

        draw_caption_card(draw, caption, f_cap, theme["accent"])
        voice_lvl = env_at(env, t)
        blink = (t % 3.4) > 3.24
        draw_stickman(draw, t, duration, pose, voice_lvl, blink, theme["accent"])

        if is_last:
            draw_cta(draw, t, duration, f_btn)

        return np.array(img)

    base_clip = VideoClip(make_frame, duration=duration)
    return with_audio(with_fps(base_clip, FPS), audio)


# ---------- Main ----------
def main():
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not groq_key:
        raise RuntimeError("Missing GROQ_API_KEY environment variable.")

    client = Groq(api_key=groq_key)
    youtube = get_youtube()
    trends = fetch_trending_titles(youtube)
    print(f"Trend titles found: {len(trends)}")

    data = generate_script(client, trends)
    title = data["title"].strip()
    if IS_SHORT and "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    data["title"] = title[:100]
    scenes = data["scenes"]

    audio_files = []
    clips = []
    final_clip = None
    output_file = f"stickman_{MODE}.mp4"

    try:
        async def render_scenes():
            rendered = []
            for i, scene in enumerate(scenes):
                path = f"voice_{i}.mp3"
                audio_files.append(path)
                await edge_tts.Communicate(scene["narration"].strip(), VOICE, rate="+6%").save(path)
                clip = make_scene_clip(scene, i, len(scenes), path, is_last=(i == len(scenes) - 1))
                rendered.append(clip)
            return rendered

        clips = asyncio.run(render_scenes())
        final_clip = concatenate_videoclips(clips, method="compose")
        final_clip.write_videofile(
            output_file,
            fps=FPS,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )
        print(f"Video ready: {output_file}")
        publish_and_notify(youtube, data, output_file)
    finally:
        if final_clip is not None:
            final_clip.close()
        for c in clips:
            c.close()
        for p in audio_files:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


if __name__ == "__main__":
    main()
