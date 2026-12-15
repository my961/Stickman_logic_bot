import asyncio
import html
import json
import math
import os
import re
import subprocess
import sys
import textwrap
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import edge_tts
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from groq import Groq
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import requests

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
DEFAULT_TAGS = [
    "stickman logic",
    "psychology",
    "self improvement",
    "discipline",
    "mindset",
]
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

# Dark minimalist layout (inspired by dark visual metaphor / progression frames)
BG_COLOR = "#090A0F"
PANEL_COLOR = "#12151E"
INK_WHITE = "#F8FAFC"
MUTED_GRAY = "#94A3B8"
ACCENT_GOLD = "#F59E0B"
ACCENT_CYAN = "#38BDF8"
ACCENT_RED = "#EF4444"
ACCENT_GREEN = "#22C55E"

FIG_RATIO = 0.44 if IS_SHORT else 0.42
FEET = (0.77 if IS_SHORT else 0.80) * H
CAPTION_Y = 0.16 if IS_SHORT else 0.16
SUBLABEL_Y = 0.25 if IS_SHORT else 0.25
BUTTON_Y = 0.86 if IS_SHORT else 0.88
UNIT = FIG_RATIO * H / 88
STROKE = max(6, int(UNIT * 0.62))
CX = W // 2
ENV_HOP = 0.02

POSES = {
    "idle":      dict(ru=24,  rf=18,   lu=22,  lf=15,   rt=7,  rs=3,  lt=7,  ls=3),
    "wave":      dict(ru=145, rf=168,  lu=22,  lf=14,   rt=7,  rs=3,  lt=7,  ls=3),
    "point":     dict(ru=88,  rf=92,   lu=24,  lf=18,   rt=8,  rs=4,  lt=6,  ls=2),
    "think":     dict(ru=122, rf=-148, lu=22,  lf=16,   rt=7,  rs=3,  lt=7,  ls=3),
    "celebrate": dict(ru=132, rf=162,  lu=132, lf=162,  rt=18, rs=18, lt=18, ls=18),
    "shrug":     dict(ru=58,  rf=112,  lu=58,  lf=112,  rt=8,  rs=4,  lt=8,  ls=4),
    "walk":      dict(ru=24,  rf=14,   lu=24,  lf=14,   rt=8,  rs=4,  lt=8,  ls=4),
}

METAPHORS = ("arrows", "climb", "meter", "split", "shield", "horizon")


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


# ---------- Trends: Google Trends + YouTube ----------
def fetch_google_trends(geo="US"):
    url = f"https://trends.google.com/trending/rss?geo={geo}"
    titles = []
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for item in root.findall(".//item"):
            t = item.findtext("title")
            if t:
                titles.append(html.unescape(t).strip())
    except Exception as e:
        print(f"Google Trends RSS failed: {e}")
    return titles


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
    titles = fetch_google_trends("US")
    queries = [
        "psychology facts self discipline",
        "overthinking habits dopamine mindset",
        "life hacks psychology rules",
    ]
    if youtube is not None:
        try:
            res = youtube.videos().list(
                part="snippet", chart="mostPopular", regionCode="US", maxResults=20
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
                    maxResults=8,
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


# ---------- Groq: script + SEO metadata ----------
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
    min_scenes = 5 if IS_SHORT else 7
    max_scenes = 7 if IS_SHORT else 10
    if not isinstance(d, dict) or not isinstance(d.get("title"), str) or not d["title"].strip():
        return False
    scenes = d.get("scenes")
    return (
        isinstance(scenes, list)
        and min_scenes <= len(scenes) <= max_scenes
        and all(
            isinstance(s, dict)
            and isinstance(s.get("caption"), str)
            and isinstance(s.get("narration"), str)
            and s["narration"].strip()
            for s in scenes
        )
    )


def build_prompt(trend_titles, length_guide, scene_count_guide):
    trends = "\n".join(f"- {t}" for t in trend_titles[:50]) or (
        "(no live trend feed available: pick an evergreen high-retention psychology & self-discipline topic)"
    )
    return f"""
You write scripts for "{CHANNEL}", a dark-minimalist stickman channel focused on psychology, self-improvement, discipline, and mental traps.

Current trending topics & titles:
{trends}

Task:
1. Pick ONE topic from or inspired by current trends that fits "{CHANNEL}" (give any general trend a sharp psychology or self-improvement angle so it stays relevant and shareable).
2. Write a {length_guide}.
3. Scene & Visual Rules:
- {scene_count_guide}
- Scene 1 must hook in 3 seconds with a relatable tension or contrast (like "Maybe it hurts now..." or "Today vs 1 Year").
- Each scene needs:
  * "caption": short bold headline (2 to 5 words)
  * "stage": short visual stage tag (e.g., "TODAY", "IN 6 MONTHS", "THE TRAP", "THE SHIFT")
  * "narration": natural spoken voiceover line
  * "pose": one of idle, wave, point, think, celebrate, shrug, walk
  * "metaphor": one of arrows, climb, meter, split, shield, horizon
- The final scene must invite viewers to like and subscribe to {CHANNEL}.
- Return ONLY valid JSON in this exact structure:
{{
  "title": "Curiosity-driven title under 68 characters",
  "description": "Two strong SEO sentences with keywords + 4 relevant hashtags",
  "tags": ["stickman logic", "psychology", "self improvement", "niche tag 1", "niche tag 2"],
  "scenes": [
    {{
      "caption": "IT HURTS RIGHT NOW",
      "stage": "STEP 1 • THE PRESSURE",
      "narration": "Spoken words here.",
      "pose": "point",
      "metaphor": "arrows"
    }}
  ]
}}
"""


def generate_script(client, trend_titles):
    if IS_SHORT:
        length_guide = "40 to 50 second YouTube Short (about 105 to 125 words, punchy)"
        scene_count_guide = "Use 5 to 6 scenes."
    else:
        # Target ~2.5 to 4.5 minutes at ~145 spoken words/min -> ~380 to 620 words
        length_guide = "3 to 4.5 minute long-form YouTube video (about 450 to 600 words, deep, structured, and engaging without filler)"
        scene_count_guide = "Use 8 to 10 scenes that build a clear arc from hook to examples to long-term payoff."

    prompt = build_prompt(trend_titles, length_guide, scene_count_guide)
    for m in get_candidate_models(client)[:12]:
        try:
            chat = client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=m,
                max_tokens=3000,
                temperature=0.85,
            )
            cand = parse_json(chat.choices[0].message.content or "")
            if not is_valid(cand):
                raise ValueError("JSON failed schema or scene count validation")
            for idx, s in enumerate(cand["scenes"]):
                if s.get("pose") not in POSES:
                    s["pose"] = "idle"
                if s.get("metaphor") not in METAPHORS:
                    s["metaphor"] = METAPHORS[idx % len(METAPHORS)]
                st = s.get("stage")
                s["stage"] = st.strip().upper() if isinstance(st, str) and st.strip() else f"PART {idx + 1}"

            desc = cand.get("description")
            cand["description"] = desc.strip() if isinstance(desc, str) and desc.strip() else CHANNEL
            tags = cand.get("tags")
            if isinstance(tags, list) and tags:
                cand["tags"] = [str(t).strip() for t in tags if str(t).strip()][:15] or DEFAULT_TAGS
            else:
                cand["tags"] = DEFAULT_TAGS
            print(f"Script generated with model: {m} ({len(cand['scenes'])} scenes)")
            return cand
        except Exception as e:
            print(f"Skipping {m}: {e}")
    raise RuntimeError("No Groq text model returned a valid script.")


# ---------- Telegram & YouTube ----------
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
            extra = (
                f"\n\n⚠️ ቪዲዮው {size_mb:.1f}MB ስለሆነ በቀጥታ በቪዲዮ አልተላከም (ከታች ያለውን Title/Description/Tags ይጠቀሙ)።"
                if file_path
                else ""
            )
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
        msg = f"🎬 Ready ({MODE.upper()}) — YouTube keys not configured, sent to Telegram:\n\n{meta_block}"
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


# ---------- Visual Metaphors & Stickman ----------
def draw_metaphor(draw, metaphor, t, duration, cx, feet_y, u):
    prog = min(1.0, max(0.0, t / max(duration, 0.1)))
    if metaphor == "arrows":
        # Incoming pressure arrows on left, shield/arc on right (like 10943.jpg concept)
        for i in range(3):
            offset = math.sin(t * 4.0 + i) * 1.2 * u
            ax0 = cx - 26 * u + offset
            ax1 = cx - 10 * u + offset
            ay = feet_y - (18 + i * 7) * u
            draw.line([(ax0, ay), (ax1, ay)], fill=ACCENT_GOLD, width=max(4, STROKE // 2))
            draw.polygon(
                [(ax1, ay - 2.2 * u), (ax1 + 4.5 * u, ay), (ax1, ay + 2.2 * u)],
                fill=ACCENT_GOLD,
            )
    elif metaphor == "climb":
        # Stepped progression bar rising with scene progress (like Today -> In a Year in 10944.jpg)
        steps = 4
        active = max(1, int(math.ceil(prog * steps)))
        for i in range(steps):
            sw = 11 * u
            sh = (i + 1) * 6.5 * u
            sx = cx + 18 * u + (i - 1.5) * 12 * u
            sy = feet_y - sh
            col = ACCENT_GREEN if i < active else PANEL_COLOR
            draw.rectangle((sx, sy, sx + sw, feet_y), fill=col, outline=INK_WHITE, width=3)
    elif metaphor == "meter":
        # Horizontal focus/discipline bar filling up
        bar_w = min(W * 0.55, 46 * u)
        bar_h = max(14, int(2.6 * u))
        bx0 = cx - bar_w / 2
        by0 = feet_y + 22
        draw.rounded_rectangle((bx0, by0, bx0 + bar_w, by0 + bar_h), radius=bar_h // 2, fill=PANEL_COLOR, outline=MUTED_GRAY, width=2)
        draw.rounded_rectangle((bx0, by0, bx0 + bar_w * prog, by0 + bar_h), radius=bar_h // 2, fill=ACCENT_CYAN)
    elif metaphor == "split":
        # Left vs Right contrast markers
        draw.line([(cx, feet_y - 52 * u), (cx, feet_y + 10)], fill=MUTED_GRAY, width=3)
        draw.ellipse((cx - 24 * u, feet_y - 46 * u, cx - 18 * u, feet_y - 40 * u), fill=ACCENT_RED)
        draw.ellipse((cx + 18 * u, feet_y - 46 * u, cx + 24 * u, feet_y - 40 * u), fill=ACCENT_GREEN)
    elif metaphor == "shield":
        # Protective ring/arc around the figure
        rad = 34 * u + math.sin(t * 3.0) * 1.5 * u
        cy = feet_y - 38 * u
        draw.arc((cx - rad, cy - rad, cx + rad, cy + rad), start=200, end=340, fill=ACCENT_CYAN, width=max(4, STROKE // 2))
    else:
        # Horizon line with subtle moving beacon
        draw.line((W * 0.08, feet_y, W * 0.92, feet_y), fill="#334155", width=6)
        bx = W * 0.12 + prog * (W * 0.76)
        draw.ellipse((bx - 7, feet_y - 7, bx + 7, feet_y + 7), fill=ACCENT_GOLD)


def pose_angles(name, t, voice_lvl):
    p = dict(POSES.get(name, POSES["idle"]))
    gesture = 0.45 + 0.85 * voice_lvl
    if name == "wave":
        p["ru"] += math.sin(t * 7.5) * 15 * gesture
        p["rf"] += math.sin(t * 11.0) * 32 * gesture
    elif name == "point":
        p["ru"] += math.sin(t * 5.0) * 9 * gesture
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
        return CX + math.sin(prog * math.pi * 2) * (W * 0.13)
    if pose == "point":
        return CX - (W * 0.04) + math.sin(t * 2.0) * (W * 0.03)
    return CX + math.sin(t * 1.4) * (W * 0.02)


def draw_stickman(draw, t, duration, pose, metaphor, voice_lvl, blink):
    p = pose_angles(pose, t, voice_lvl)
    cx = figure_x(pose, t, duration)
    u = UNIT

    draw.line((W * 0.08, FEET, W * 0.92, FEET), fill="#334155", width=6)
    draw_metaphor(draw, metaphor, t, duration, cx, FEET, u)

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

    def limb(origin, a1, a2, l1, l2, side):
        r1, r2 = math.radians(a1), math.radians(a2)
        j = (origin[0] + side * math.sin(r1) * l1 * u, origin[1] + math.cos(r1) * l1 * u)
        e = (j[0] + side * math.sin(r2) * l2 * u, j[1] + math.cos(r2) * l2 * u)
        draw.line([origin, j, e], fill=INK_WHITE, width=STROKE, joint="curve")
        return e

    limb(hip, p["rt"], p["rs"], 20, 20, +1)
    limb(hip, p["lt"], p["ls"], 20, 20, -1)
    draw.line([hip, shoulder], fill=INK_WHITE, width=STROKE)
    r_hand = limb(shoulder, p["ru"], p["rf"], 16, 14, +1)
    limb(shoulder, p["lu"], p["lf"], 16, 14, -1)
    if pose == "point":
        draw.ellipse(
            (r_hand[0] - 0.9 * u, r_hand[1] - 0.9 * u, r_hand[0] + 0.9 * u, r_hand[1] + 0.9 * u),
            fill=ACCENT_GOLD,
        )

    draw.line([shoulder, (head[0], head[1] + 7 * u)], fill=INK_WHITE, width=STROKE)
    r = 7.2 * u
    draw.ellipse(
        (head[0] - r, head[1] - r, head[0] + r, head[1] + r),
        fill=INK_WHITE,
        outline=INK_WHITE,
        width=STROKE,
    )

    ey, er = head[1] - 1.5 * u, 1.05 * u
    for sx in (-1, 1):
        ex = head[0] + sx * 2.6 * u
        if blink:
            draw.line([(ex - er, ey), (ex + er, ey)], fill=BG_COLOR, width=max(2, STROKE // 2))
        else:
            draw.ellipse((ex - er, ey - er, ex + er, ey + er), fill=BG_COLOR)

    my = head[1] + 3.2 * u
    if voice_lvl > 0.08:
        hw, hh = 1.7 * u, (0.45 + min(voice_lvl, 1.0) * 2.1) * u
        draw.ellipse((head[0] - hw, my - hh, head[0] + hw, my + hh), fill=ACCENT_RED)
    else:
        draw.arc(
            (head[0] - 2.1 * u, my - 1.5 * u, head[0] + 2.1 * u, my + 1.5 * u),
            start=15,
            end=165,
            fill=BG_COLOR,
            width=max(2, STROKE // 2),
        )


def draw_header_and_caption(draw, stage, caption, f_stage, f_cap):
    draw.text((CX, int(H * SUBLABEL_Y)), stage, fill=ACCENT_GOLD, font=f_stage, anchor="mm")
    draw.multiline_text(
        (CX, int(H * CAPTION_Y) + 24),
        caption,
        fill=INK_WHITE,
        font=f_cap,
        anchor="mm",
        align="center",
        spacing=12,
    )


def draw_cta(draw, t, duration, font):
    y = int(H * BUTTON_Y)
    h = 84 if IS_SHORT else 74
    lw, sw = 240, 350
    lx, sx = CX - lw - 24, CX + 24
    like_on = t > duration * 0.35
    sub_on = t > duration * 0.65

    draw.rounded_rectangle((lx, y, lx + lw, y + h), radius=h // 2, fill="#2563EB" if like_on else "#1E293B")
    draw.text((lx + lw // 2, y + h // 2), "LIKE", font=font, fill=INK_WHITE, anchor="mm")

    draw.rounded_rectangle((sx, y, sx + sw, y + h), radius=h // 2, fill="#16A34A" if sub_on else ACCENT_RED)
    draw.text(
        (sx + sw // 2, y + h // 2),
        "SUBSCRIBED" if sub_on else "SUBSCRIBE",
        font=font,
        fill=INK_WHITE,
        anchor="mm",
    )


def make_scene_clip(scene, idx, total_scenes, audio_path, is_last):
    audio = AudioFileClip(audio_path)
    env = loudness_envelope(audio_path)
    duration = max(audio.duration + 0.4, 1.0)
    pose = scene.get("pose", "idle")
    metaphor = scene.get("metaphor", METAPHORS[idx % len(METAPHORS)])
    stage = scene.get("stage", f"PART {idx + 1}").strip().upper()
    caption = textwrap.fill(scene["caption"].strip().upper(), width=16 if IS_SHORT else 28)

    f_stage = load_font(30 if IS_SHORT else 34)
    f_cap = load_font(62 if IS_SHORT else 66)
    f_btn = load_font(38 if IS_SHORT else 42)

    def make_frame(t):
        img = Image.new("RGB", (W, H), BG_COLOR)
        draw = ImageDraw.Draw(img)

        overall_prog = min(1.0, max(0.0, (idx + t / duration) / max(total_scenes, 1)))
        draw.rectangle((0, 0, int(W * overall_prog), 8), fill=ACCENT_GOLD)

        draw_header_and_caption(draw, stage, caption, f_stage, f_cap)
        voice_lvl = env_at(env, t)
        blink = (t % 3.4) > 3.24
        draw_stickman(draw, t, duration, pose, metaphor, voice_lvl, blink)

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
                rate = "+6%" if IS_SHORT else "+2%"
                await edge_tts.Communicate(scene["narration"].strip(), VOICE, rate=rate).save(path)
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
