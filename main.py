import asyncio
import html
import json
import math
import os
import random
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
FPS = int(os.environ.get("VIDEO_FPS", "20"))
CHANNEL = "Stickman Logic"
DEFAULT_TAGS = [
    "stickman logic",
    "psychology",
    "self improvement",
    "human behavior",
    "mindset",
]
PRIVACY = os.environ.get("YT_PRIVACY", "private").strip()
VOICE = os.environ.get("TTS_VOICE", "en-US-ChristopherNeural").strip()
HISTORY_FILE = os.environ.get("TOPIC_HISTORY_FILE", "recent_topics.json").strip()

PREFERRED_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
]
SKIP_WORDS = ("whisper", "tts", "guard", "embed", "orpheus")

# Rotating visual palettes per video run
PALETTES = [
    {
        "name": "obsidian_gold",
        "bg": "#090A0F",
        "panel": "#131722",
        "ink": "#F8FAFC",
        "muted": "#94A3B8",
        "accent": "#F59E0B",
        "alt": "#38BDF8",
        "good": "#22C55E",
        "bad": "#EF4444",
    },
    {
        "name": "midnight_emerald",
        "bg": "#07100E",
        "panel": "#0F201C",
        "ink": "#F0FDF4",
        "muted": "#86EFAC",
        "accent": "#10B981",
        "alt": "#FBBF24",
        "good": "#34D399",
        "bad": "#F87171",
    },
    {
        "name": "deep_violet",
        "bg": "#0C0914",
        "panel": "#191329",
        "ink": "#FAF5FF",
        "muted": "#C4B5FD",
        "accent": "#A855F7",
        "alt": "#22D3EE",
        "good": "#4ADE80",
        "bad": "#FB7185",
    },
    {
        "name": "slate_crimson",
        "bg": "#0E0B0C",
        "panel": "#1E1518",
        "ink": "#FFF1F2",
        "muted": "#FDA4AF",
        "accent": "#F43F5E",
        "alt": "#FACC15",
        "good": "#2DD4BF",
        "bad": "#EF4444",
    },
]

VISUAL_STYLES = ("split_duel", "side_guide", "center_motion", "card_story")
MOTIONS = ("wave", "point", "think", "celebrate", "shrug", "pace", "push", "fall_rise", "idle")
WIDGETS = ("arrows", "steps", "meter", "contrast", "pulse", "timeline")

PSYCH_ANGLES = [
    "Cognitive Biases & Mental Traps (sunk cost, confirmation bias, spotlight effect, illusion of control)",
    "Social & Relationship Psychology (chasing vs detachment, boundaries, unspoken expectations, status games)",
    "Dopamine, Habits & Discipline (instant gratification, friction design, why willpower fails under stress)",
    "Overthinking & Emotional Regulation (rumination loops, fear of judgment, decision fatigue, emotional triggers)",
    "Hidden Behavioral Signals & Power Dynamics (consistency principle, scarcity, social proof, defensive rationalizing)",
]

ENV_HOP = 0.02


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


# ---------- Topic history (avoids repeating same ideas across runs) ----------
def load_recent_topics():
    if not HISTORY_FILE or not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [str(x) for x in data[-25:]]
    except Exception as e:
        print(f"Could not read history file: {e}")
    return []


def save_recent_topic(title):
    if not HISTORY_FILE or not title:
        return
    try:
        items = load_recent_topics()
        items.append(title.strip())
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(items[-25:], f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Could not save history file: {e}")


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
        "psychology facts human behavior",
        "overthinking habits dopamine discipline",
        "mindset psychology self improvement",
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


# ---------- Groq: varied psychological script + SEO metadata ----------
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
    min_scenes = 5 if IS_SHORT else 8
    max_scenes = 6 if IS_SHORT else 10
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


def build_prompt(trend_titles, length_guide, scene_count_guide, psych_angle, visual_style, recent_topics):
    trends = "\n".join(f"- {t}" for t in trend_titles[:50]) or (
        "(no live trend feed available: choose a fresh everyday human behavior or psychology topic)"
    )
    avoid_block = (
        "\nDo NOT repeat or closely copy these recently used titles/topics:\n"
        + "\n".join(f"- {rt}" for rt in recent_topics[-12:])
        if recent_topics
        else ""
    )

    return f"""
You are a creative scriptwriter for "{CHANNEL}", a channel that turns everyday situations and trending topics into sharp, insightful psychology and self-improvement videos.

Assigned Psychological Lens for this video:
- {psych_angle}

Assigned Visual Style for this video:
- {visual_style}

Current trending topics & titles:
{trends}
{avoid_block}

Task:
1. Pick ONE fresh topic inspired by current trends or everyday life, and filter it through the Assigned Psychological Lens above. Keep it grounded in real human behavior—not repetitive clichés.
2. Write a {length_guide}.
3. Scene & Motion Rules:
- {scene_count_guide}
- Scene 1 must hook in 3 seconds with a sharp observation, contrast, or question.
- Vary the "motion" across consecutive scenes so no two back-to-back scenes look identical. Allowed motions:
  idle, wave, point, think, celebrate, shrug, pace, push, fall_rise
- Vary "widget" across scenes from: arrows, steps, meter, contrast, pulse, timeline
- For each scene include:
  * "caption": short bold headline (2 to 5 words)
  * "stage": short label (e.g., "TRIGGER", "THE LOOP", "SHIFT", "PAYOFF")
  * "narration": natural spoken voiceover line
  * "motion": one allowed motion
  * "widget": one allowed widget
- The final scene must invite viewers to like and subscribe to {CHANNEL}.
- Return ONLY valid JSON in this exact shape:
{{
  "title": "Fresh curiosity-driven title under 68 characters",
  "description": "Two concise SEO sentences explaining the psychological insight plus 4 relevant hashtags",
  "tags": ["stickman logic", "psychology", "self improvement", "specific topic tag", "behavior tag"],
  "scenes": [
    {{
      "caption": "WHY YOU OVERTHINK",
      "stage": "THE TRIGGER",
      "narration": "Spoken words here.",
      "motion": "think",
      "widget": "pulse"
    }}
  ]
}}
"""


def generate_script(client, trend_titles, psych_angle, visual_style, recent_topics):
    if IS_SHORT:
        length_guide = "40 to 50 second YouTube Short (about 105 to 125 words, brisk and punchy)"
        scene_count_guide = "Use 5 to 6 scenes."
    else:
        length_guide = (
            "3 to 4.5 minute long-form YouTube video (about 450 to 620 words, rich examples, clear progression, zero fluff)"
        )
        scene_count_guide = "Use 8 to 10 scenes that develop the idea with distinct examples and payoff."

    prompt = build_prompt(
        trend_titles, length_guide, scene_count_guide, psych_angle, visual_style, recent_topics
    )
    for m in get_candidate_models(client)[:12]:
        try:
            chat = client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=m,
                max_tokens=3200,
                temperature=0.95,
            )
            cand = parse_json(chat.choices[0].message.content or "")
            if not is_valid(cand):
                raise ValueError("JSON failed schema or scene count validation")

            prev_motion = None
            for idx, s in enumerate(cand["scenes"]):
                motion = s.get("motion")
                if motion not in MOTIONS or motion == prev_motion:
                    choices = [mt for mt in MOTIONS if mt != prev_motion]
                    motion = random.choice(choices)
                s["motion"] = motion
                prev_motion = motion

                if s.get("widget") not in WIDGETS:
                    s["widget"] = WIDGETS[idx % len(WIDGETS)]

                st = s.get("stage")
                s["stage"] = st.strip().upper() if isinstance(st, str) and st.strip() else f"PART {idx + 1}"

            desc = cand.get("description")
            cand["description"] = desc.strip() if isinstance(desc, str) and desc.strip() else CHANNEL
            tags = cand.get("tags")
            if isinstance(tags, list) and tags:
                cand["tags"] = [str(t).strip() for t in tags if str(t).strip()][:15] or DEFAULT_TAGS
            else:
                cand["tags"] = DEFAULT_TAGS
            print(f"Script generated with model: {m} | style: {visual_style} | scenes: {len(cand['scenes'])}")
            return cand
        except Exception as e:
            print(f"Skipping {m}: {e}")
    raise RuntimeError("No Groq text model returned a valid script.")


# ---------- Telegram & YouTube ----------
def format_metadata_text(data, visual_style):
    tags_line = ", ".join(data.get("tags", DEFAULT_TAGS))
    return (
        f"🎨 Style: {visual_style}\n"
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


def publish_and_notify(youtube, data, output_file, visual_style):
    meta_block = format_metadata_text(data, visual_style)
    if youtube is None:
        msg = f"🎬 Ready ({MODE.upper()}) — Sent to Telegram:\n\n{meta_block}"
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


# ---------- Lip sync ----------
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


# ---------- Varied Stickman & Widget Rendering ----------
def compute_limb_angles(motion, t, voice_lvl):
    g = 0.45 + 0.85 * voice_lvl
    # Base natural stance
    ang = dict(ru=24, rf=18, lu=22, lf=15, rt=7, rs=3, lt=7, ls=3, bob=0.0, lean=0.0)

    if motion == "wave":
        ang["ru"] = 142 + math.sin(t * 7.5) * 14 * g
        ang["rf"] = 165 + math.sin(t * 11.5) * 32 * g
        ang["bob"] = -voice_lvl * 1.4
        ang["lean"] = math.sin(t * 2.5) * 2.0
    elif motion == "point":
        ang["ru"] = 88 + math.sin(t * 5.0) * 8 * g
        ang["rf"] = 90 + math.cos(t * 5.0) * 10 * g
        ang["lean"] = 3.2 + math.sin(t * 2.2) * 1.2
    elif motion == "think":
        ang["ru"] = 122
        ang["rf"] = -148 + math.sin(t * 3.5) * 8 * g
        ang["lu"] = 28 + math.sin(t * 2.4) * 5
        ang["lean"] = -1.5 + math.sin(t * 1.8) * 1.5
    elif motion == "celebrate":
        ang["ru"] = 132 + math.sin(t * 9.0) * 16
        ang["lu"] = 132 - math.sin(t * 9.0) * 16
        ang["rf"] = 162 + math.cos(t * 9.0) * 12
        ang["lf"] = 162 - math.cos(t * 9.0) * 12
        ang["bob"] = -abs(math.sin(t * 6.5)) * 4.5
    elif motion == "shrug":
        lift = abs(math.sin(t * 4.0)) * 14
        ang["ru"] = 58 + lift
        ang["lu"] = 58 + lift
        ang["rf"] = 112
        ang["lf"] = 112
        ang["bob"] = -lift * 0.15
    elif motion == "pace":
        stride = math.sin(t * 2 * math.pi * 1.7) * 30
        ang.update(
            rt=8 + stride,
            rs=4 + stride * 0.65,
            lt=8 - stride,
            ls=4 - stride * 0.65,
            ru=24 - stride * 0.6,
            lu=24 + stride * 0.6,
            bob=-abs(math.sin(t * 2 * math.pi * 1.7)) * 2.2,
            lean=math.cos(t * 2 * math.pi * 1.7) * 2.2,
        )
    elif motion == "push":
        surge = 0.5 + 0.5 * math.sin(t * 3.6)
        ang.update(
            ru=85 + surge * 10,
            rf=85 + surge * 10,
            lu=82 + surge * 10,
            lf=82 + surge * 10,
            rt=24 + surge * 8,
            rs=12,
            lt=-14,
            ls=-6,
            lean=5.5 + surge * 2.0,
            bob=-surge * 1.5,
        )
    elif motion == "fall_rise":
        # Dips low then rises upright smoothly
        dip = 0.5 - 0.5 * math.cos(min(1.0, t * 0.7) * math.pi)
        ang.update(
            rt=12 + dip * 22,
            rs=8 + dip * 18,
            lt=10 - dip * 12,
            ls=5,
            ru=26 + dip * 28,
            lu=24 + dip * 20,
            lean=(1.0 - dip) * 6.0,
            bob=dip * 4.5 - voice_lvl * 1.2,
        )
    else:
        ang["ru"] = 24 + math.sin(t * 3.0) * 9 * g
        ang["lu"] = 22 - math.sin(t * 3.0) * 7 * g
        ang["bob"] = -voice_lvl * 1.5 + math.sin(t * 2.4) * 0.7
        ang["lean"] = math.sin(t * 2.0) * 1.8

    return ang


def figure_anchor_x(visual_style, motion, idx, t, duration):
    prog = t / max(duration, 0.1)
    if visual_style == "split_duel":
        # Alternate left/right side between scenes
        side = -1 if (idx % 2 == 0) else 1
        return CX + side * (W * 0.20) + math.sin(t * 1.8) * (W * 0.015)
    if visual_style == "side_guide":
        # Keep figure on left side while widget animates on right
        return CX - (W * 0.16) + math.sin(t * 1.6) * (W * 0.015)
    if motion == "pace":
        return CX + math.sin(prog * math.pi * 2) * (W * 0.16)
    return CX + math.sin(t * 1.5) * (W * 0.025)


def draw_widget(draw, widget, visual_style, idx, t, duration, anchor_x, feet_y, u, pal):
    prog = min(1.0, max(0.0, t / max(duration, 0.1)))
    wx = (CX + W * 0.18) if visual_style == "side_guide" else anchor_x

    if widget == "arrows":
        for i in range(3):
            shift = math.sin(t * 4.2 + i) * 1.3 * u
            ax0 = anchor_x - 28 * u + shift
            ax1 = anchor_x - 11 * u + shift
            ay = feet_y - (16 + i * 7.5) * u
            draw.line([(ax0, ay), (ax1, ay)], fill=pal["accent"], width=max(4, int(u * 0.35)))
            draw.polygon(
                [(ax1, ay - 2.2 * u), (ax1 + 4.5 * u, ay), (ax1, ay + 2.2 * u)],
                fill=pal["accent"],
            )
    elif widget == "steps":
        levels = 4
        active = max(1, int(math.ceil(prog * levels)))
        base_x = wx - 22 * u if visual_style == "side_guide" else anchor_x + 14 * u
        for i in range(levels):
            bw = 9.5 * u
            bh = (i + 1) * 7.0 * u
            bx = base_x + i * 11 * u
            by = feet_y - bh
            col = pal["good"] if i < active else pal["panel"]
            draw.rectangle((bx, by, bx + bw, feet_y), fill=col, outline=pal["ink"], width=3)
    elif widget == "meter":
        mw = min(W * 0.42, 38 * u) if visual_style == "side_guide" else min(W * 0.56, 46 * u)
        mh = max(14, int(2.5 * u))
        mx0 = wx - mw / 2
        my0 = feet_y - 34 * u if visual_style == "side_guide" else feet_y + 22
        draw.rounded_rectangle((mx0, my0, mx0 + mw, my0 + mh), radius=mh // 2, fill=pal["panel"], outline=pal["muted"], width=2)
        draw.rounded_rectangle((mx0, my0, mx0 + mw * prog, my0 + mh), radius=mh // 2, fill=pal["alt"])
    elif widget == "contrast":
        left_x = anchor_x - 22 * u
        right_x = anchor_x + 22 * u
        cy = feet_y - 44 * u
        draw.ellipse((left_x - 3 * u, cy - 3 * u, left_x + 3 * u, cy + 3 * u), fill=pal["bad"])
        draw.ellipse((right_x - 3 * u, cy - 3 * u, right_x + 3 * u, cy + 3 * u), fill=pal["good"])
    elif widget == "pulse":
        rad = (28 + math.sin(t * 4.5) * 4.0) * u
        cy = feet_y - 36 * u
        draw.arc((anchor_x - rad, cy - rad, anchor_x + rad, cy + rad), start=210, end=330, fill=pal["alt"], width=max(4, int(u * 0.35)))
    else:
        bx = W * 0.12 + prog * (W * 0.76)
        draw.ellipse((bx - 8, feet_y - 8, bx + 8, feet_y + 8), fill=pal["accent"])


def draw_stickman(draw, t, duration, idx, visual_style, motion, widget, voice_lvl, blink, pal):
    u = (0.42 if IS_SHORT else 0.40) * H / 88
    stroke = max(6, int(u * 0.62))
    feet_y = (0.77 if IS_SHORT else 0.80) * H

    draw.line((W * 0.08, feet_y, W * 0.92, feet_y), fill=pal["panel"], width=7)
    cx = figure_anchor_x(visual_style, motion, idx, t, duration)
    draw_widget(draw, widget, visual_style, idx, t, duration, cx, feet_y, u, pal)

    ang = compute_limb_angles(motion, t, voice_lvl)
    bob_y = ang["bob"] * u
    lean_x = ang["lean"] * u

    hip = (cx, feet_y - 40 * u + bob_y)
    shoulder = (cx + lean_x, hip[1] - 30 * u)
    head_nod = voice_lvl * 1.3 * u + math.sin(t * 4.2) * 0.6 * u
    head = (shoulder[0] + lean_x * 0.35, shoulder[1] - 11 * u + head_nod)

    def limb(origin, a1, a2, l1, l2, side):
        r1, r2 = math.radians(a1), math.radians(a2)
        j = (origin[0] + side * math.sin(r1) * l1 * u, origin[1] + math.cos(r1) * l1 * u)
        e = (j[0] + side * math.sin(r2) * l2 * u, j[1] + math.cos(r2) * l2 * u)
        draw.line([origin, j, e], fill=pal["ink"], width=stroke, joint="curve")
        return e

    limb(hip, ang["rt"], ang["rs"], 20, 20, +1)
    limb(hip, ang["lt"], ang["ls"], 20, 20, -1)
    draw.line([hip, shoulder], fill=pal["ink"], width=stroke)
    r_hand = limb(shoulder, ang["ru"], ang["rf"], 16, 14, +1)
    limb(shoulder, ang["lu"], ang["lf"], 16, 14, -1)

    if motion == "point":
        draw.ellipse(
            (r_hand[0] - 0.9 * u, r_hand[1] - 0.9 * u, r_hand[0] + 0.9 * u, r_hand[1] + 0.9 * u),
            fill=pal["accent"],
        )

    draw.line([shoulder, (head[0], head[1] + 7 * u)], fill=pal["ink"], width=stroke)
    r = 7.2 * u
    draw.ellipse(
        (head[0] - r, head[1] - r, head[0] + r, head[1] + r),
        fill=pal["ink"],
        outline=pal["ink"],
        width=stroke,
    )

    ey, er = head[1] - 1.5 * u, 1.05 * u
    for sx in (-1, 1):
        ex = head[0] + sx * 2.6 * u
        if blink:
            draw.line([(ex - er, ey), (ex + er, ey)], fill=pal["bg"], width=max(2, stroke // 2))
        else:
            draw.ellipse((ex - er, ey - er, ex + er, ey + er), fill=pal["bg"])

    my = head[1] + 3.2 * u
    if voice_lvl > 0.09:
        hw, hh = 1.65 * u, (0.4 + min(voice_lvl, 1.0) * 1.9) * u
        draw.ellipse((head[0] - hw, my - hh, head[0] + hw, my + hh), fill=pal["bad"])
    else:
        draw.arc(
            (head[0] - 2.0 * u, my - 1.4 * u, head[0] + 2.0 * u, my + 1.4 * u),
            start=15,
            end=165,
            fill=pal["bg"],
            width=max(2, stroke // 2),
        )


def draw_text_overlay(draw, visual_style, idx, stage, caption, f_stage, f_cap, pal):
    # Rotate caption vertical placement across styles/scenes
    if visual_style == "card_story" and idx % 2 == 1:
        cap_y = int(H * (0.20 if IS_SHORT else 0.22))
    else:
        cap_y = int(H * (0.16 if IS_SHORT else 0.17))

    stage_y = cap_y - (56 if IS_SHORT else 58)
    draw.text((CX, stage_y), stage, fill=pal["accent"], font=f_stage, anchor="mm")
    draw.multiline_text(
        (CX, cap_y + 18),
        caption,
        fill=pal["ink"],
        font=f_cap,
        anchor="mm",
        align="center",
        spacing=12,
    )


def draw_cta(draw, t, duration, font, pal):
    y = int(H * (0.86 if IS_SHORT else 0.88))
    h = 82 if IS_SHORT else 72
    lw, sw = 240, 350
    lx, sx = CX - lw - 24, CX + 24
    like_on = t > duration * 0.35
    sub_on = t > duration * 0.65

    draw.rounded_rectangle((lx, y, lx + lw, y + h), radius=h // 2, fill=pal["alt"] if like_on else pal["panel"])
    draw.text(
        (lx + lw // 2, y + h // 2),
        "LIKE",
        font=font,
        fill=pal["bg"] if like_on else pal["ink"],
        anchor="mm",
    )

    draw.rounded_rectangle((sx, y, sx + sw, y + h), radius=h // 2, fill=pal["good"] if sub_on else pal["bad"])
    draw.text(
        (sx + sw // 2, y + h // 2),
        "SUBSCRIBED" if sub_on else "SUBSCRIBE",
        font=font,
        fill=pal["ink"],
        anchor="mm",
    )


def make_scene_clip(scene, idx, total_scenes, audio_path, is_last, pal, visual_style):
    audio = AudioFileClip(audio_path)
    env = loudness_envelope(audio_path)
    duration = max(audio.duration + 0.4, 1.0)
    motion = scene.get("motion", "idle")
    widget = scene.get("widget", WIDGETS[idx % len(WIDGETS)])
    stage = scene.get("stage", f"PART {idx + 1}").strip().upper()
    wrap_w = 15 if (IS_SHORT and visual_style == "split_duel") else (17 if IS_SHORT else 28)
    caption = textwrap.fill(scene["caption"].strip().upper(), width=wrap_w)

    f_stage = load_font(30 if IS_SHORT else 34)
    f_cap = load_font(60 if IS_SHORT else 66)
    f_btn = load_font(38 if IS_SHORT else 42)

    def make_frame(t):
        img = Image.new("RGB", (W, H), pal["bg"])
        draw = ImageDraw.Draw(img)

        overall_prog = min(1.0, max(0.0, (idx + t / duration) / max(total_scenes, 1)))
        draw.rectangle((0, 0, int(W * overall_prog), 8), fill=pal["accent"])

        draw_text_overlay(draw, visual_style, idx, stage, caption, f_stage, f_cap, pal)
        voice_lvl = env_at(env, t)
        blink = (t % 3.4) > 3.24
        draw_stickman(draw, t, duration, idx, visual_style, motion, widget, voice_lvl, blink, pal)

        if is_last:
            draw_cta(draw, t, duration, f_btn, pal)

        return np.array(img)

    base_clip = VideoClip(make_frame, duration=duration)
    return with_audio(with_fps(base_clip, FPS), audio)


# ---------- Main ----------
def main():
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not groq_key:
        raise RuntimeError("Missing GROQ_API_KEY environment variable.")

    pal = random.choice(PALETTES)
    visual_style = random.choice(VISUAL_STYLES)
    psych_angle = random.choice(PSYCH_ANGLES)
    recent_topics = load_recent_topics()

    client = Groq(api_key=groq_key)
    youtube = get_youtube()
    trends = fetch_trending_titles(youtube)
    print(f"Trend titles found: {len(trends)} | Palette: {pal['name']} | Style: {visual_style}")

    data = generate_script(client, trends, psych_angle, visual_style, recent_topics)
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
                clip = make_scene_clip(
                    scene, i, len(scenes), path, is_last=(i == len(scenes) - 1),
                    pal=pal, visual_style=visual_style
                )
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
        save_recent_topic(data["title"])
        publish_and_notify(youtube, data, output_file, visual_style)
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
