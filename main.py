import os, sys, json, re, asyncio, textwrap, math, html, subprocess
from datetime import datetime, timedelta, timezone

import numpy as np
import requests
import edge_tts
from groq import Groq
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import VideoClip, AudioFileClip, concatenate_videoclips
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# ---------- Settings ----------
MODE = sys.argv[1] if len(sys.argv) > 1 else "short"
IS_SHORT = MODE == "short"
W, H = (1080, 1920) if IS_SHORT else (1920, 1080)
FPS = 20
CHANNEL = "Stickman Logic"
DEFAULT_TAGS = ["stickman logic", "psychology", "self improvement", "life hacks"]
PRIVACY = os.environ.get("YT_PRIVACY", "private")  # change to "public" when you trust it
VOICE = "en-US-ChristopherNeural"
PREFERRED_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
]
SKIP_WORDS = ("whisper", "tts", "guard", "embed", "orpheus")

# Layout (fractions of the frame)
FIG_RATIO = 0.55 if IS_SHORT else 0.45
FEET = (0.78 if IS_SHORT else 0.80) * H
CAPTION_Y = 0.13 if IS_SHORT else 0.16
BUTTON_Y = 0.85 if IS_SHORT else 0.90
UNIT = FIG_RATIO * H / 88          # whole figure is 88 units tall
STROKE = max(4, int(UNIT * 0.55))
CX = W // 2
ENV_HOP = 0.02                      # seconds per lip-sync sample

# Poses: angles in degrees from straight-down, outward-positive, for each limb.
POSES = {
    "idle":      dict(ru=18,  rf=8,    lu=18,  lf=8,   rt=6,  rs=2,  lt=6,  ls=2),
    "wave":      dict(ru=140, rf=170,  lu=18,  lf=8,   rt=6,  rs=2,  lt=6,  ls=2),
    "point":     dict(ru=90,  rf=90,   lu=18,  lf=8,   rt=6,  rs=2,  lt=6,  ls=2),
    "think":     dict(ru=120, rf=-150, lu=18,  lf=8,   rt=6,  rs=2,  lt=6,  ls=2),
    "celebrate": dict(ru=125, rf=160,  lu=125, lf=160, rt=20, rs=20, lt=20, ls=20),
    "shrug":     dict(ru=55,  rf=110,  lu=55,  lf=110, rt=6,  rs=2,  lt=6,  ls=2),
    "walk":      dict(ru=18,  rf=8,    lu=18,  lf=8,   rt=6,  rs=2,  lt=6,  ls=2),
}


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
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in response")
    return json.loads(text[start:end + 1])


def is_valid(d):
    if not isinstance(d, dict) or not isinstance(d.get("title"), str):
        return False
    scenes = d.get("scenes")
    return (
        isinstance(scenes, list)
        and 3 <= len(scenes) <= 8
        and all(isinstance(s, dict) and isinstance(s.get("caption"), str)
                and isinstance(s.get("narration"), str) for s in scenes)
    )


def build_prompt(trend_titles, length_guide):
    trends = "\n".join(f"- {t}" for t in trend_titles[:40]) or \
        "(no trend data available: choose a topic that is popular right now)"
    return f"""
You write scripts for a YouTube channel called "{CHANNEL}" (psychology, self-improvement, life hacks).

Trending YouTube video titles right now:
{trends}

Task:
1. Pick ONE topic from these trends that fits the channel. If none fit, pick a currently popular topic and give it a psychology angle.
2. Write a {length_guide}.
3. Rules:
- Start with a strong 3-second hook in the first scene.
- Use 5 to 7 scenes. The narration is spoken aloud, so write it naturally.
- The last scene must invite viewers to like and subscribe to {CHANNEL}.
- For each scene choose one "pose" from: idle, wave, point, think, celebrate, shrug, walk
- Return ONLY valid JSON, no other text, in exactly this shape:
{{
  "title": "Catchy title under 65 characters",
  "description": "Two short SEO sentences with hashtags",
  "tags": ["stickman logic", "psychology"],
  "scenes": [
    {{"caption": "2-4 WORD SCREEN TEXT", "narration": "What the stickman says", "pose": "wave"}}
  ]
}}
"""


def generate_script(client, trend_titles):
    length_guide = ("35-second YouTube Short (about 85 words, fast-paced)" if IS_SHORT
                    else "2-minute YouTube video (about 300 words, engaging)")
    prompt = build_prompt(trend_titles, length_guide)
    for m in get_candidate_models(client)[:12]:
        try:
            chat = client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=m,
                max_tokens=1500,
                temperature=0.9,
            )
            cand = parse_json(chat.choices[0].message.content or "")
            if not is_valid(cand):
                raise ValueError("JSON is missing required fields")
            for s in cand["scenes"]:
                if s.get("pose") not in POSES:
                    s["pose"] = "idle"
            cand.setdefault("description", CHANNEL)
            cand.setdefault("tags", DEFAULT_TAGS)
            print(f"Script generated with model: {m}")
            return cand
        except Exception as e:
            print(f"Skipping {m}: {e}")
    raise RuntimeError("No Groq text model returned a valid script.")


# ---------- YouTube: trends + upload ----------
def get_youtube():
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
    try:
        res = youtube.videos().list(part="snippet", chart="mostPopular",
                                    regionCode="US", maxResults=30).execute()
        titles += [i["snippet"]["title"] for i in res.get("items", [])]
    except Exception as e:
        print(f"mostPopular lookup failed: {e}")
    try:
        since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        res = youtube.search().list(part="snippet", q="psychology self improvement life hacks",
                                    type="video", order="viewCount", publishedAfter=since,
                                    maxResults=15, relevanceLanguage="en").execute()
        titles += [i["snippet"]["title"] for i in res.get("items", [])]
    except Exception as e:
        print(f"Trending search failed: {e}")
    seen, out = set(), []
    for t in titles:
        t = html.unescape(t)
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def send_telegram(text, file_path=None):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Telegram secrets missing; skipped.")
        return
    base = f"https://api.telegram.org/bot{token}"
    try:
        size_mb = os.path.getsize(file_path) / (1024 * 1024) if file_path else 0
        if file_path and size_mb <= 49:
            with open(file_path, "rb") as f:
                r = requests.post(f"{base}/sendVideo", data={"chat_id": chat, "caption": text[:1000]},
                                  files={"video": f}, timeout=900)
        else:
            extra = f"\n\n⚠️ ቪዲዮው {size_mb:.1f}MB ስለሆነ ቴሌግራም አይልከውም።" if file_path else ""
            r = requests.post(f"{base}/sendMessage", data={"chat_id": chat, "text": text + extra},
                              timeout=60)
        print(f"Telegram response: {r.status_code} {r.text[:200]}")
    except Exception as e:
        print(f"Telegram send failed: {e}")


def upload_and_notify(youtube, data, output_file):
    title = data["title"]
    try:
        if youtube is None:
            raise RuntimeError("YouTube client could not be created (check YT_ secrets)")
        body = {
            "snippet": {
                "title": title[:100],
                "description": data.get("description", CHANNEL),
                "tags": data.get("tags", DEFAULT_TAGS)[:15],
                "categoryId": "27",
            },
            "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False},
        }
        media = MediaFileUpload(output_file, chunksize=-1, resumable=True, mimetype="video/mp4")
        resp = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()
        vid = resp["id"]
        print(f"Uploaded! https://youtu.be/{vid}")
        send_telegram(f"✅ ቪዲዮ ወደ YouTube ተጭኗል ({PRIVACY})\n{title}\nhttps://youtu.be/{vid}",
                      output_file)
    except Exception as e:
        print(f"YouTube upload failed: {e}")
        send_telegram(f"⚠️ YouTube upload አልተሳካም\nስህተት: {str(e)[:300]}\n\n{title}", output_file)


# ---------- Lip sync: loudness envelope from the voice file ----------
def loudness_envelope(audio_path):
    """Mouth-movement curve from the voice file. Never stops the render."""
    sr = 22050
    try:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", audio_path, "-f", "s16le", "-ac", "1", "-ar", str(sr), "-"],
            capture_output=True, check=True).stdout
        arr = np.frombuffer(raw, dtype=np.int16).astype(float) / 32768.0
        win = int(sr * ENV_HOP)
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
    i = int(t / ENV_HOP)
    if i < 0 or i >= len(env):
        return 0.0
    return float(env[i])


# ---------- Drawing ----------
def pose_angles(name, t):
    p = dict(POSES.get(name, POSES["idle"]))
    if name == "wave":
        p["rf"] += math.sin(t * 10) * 25
    elif name == "think":
        p["rf"] += math.sin(t * 3) * 5
    elif name == "celebrate":
        p["ru"] += math.sin(t * 8) * 10
        p["lu"] -= math.sin(t * 8) * 10
    elif name == "walk":
        a = math.sin(t * 2 * math.pi * 1.5) * 26
        p.update(rt=6 + a, lt=6 - a, ru=18 - a * 0.5, lu=18 + a * 0.5)
    return p


def draw_stickman(draw, t, pose, mouth, blink):
    p = pose_angles(pose, t)
    u = UNIT
    if pose == "celebrate":
        bob = -abs(math.sin(t * 6)) * 3 * u
    elif pose == "walk":
        bob = -abs(math.sin(t * 2 * math.pi * 1.5)) * 1.2 * u
    else:
        bob = math.sin(t * 2.2) * 0.4 * u

    hip = (CX, FEET - 40 * u + bob)
    shoulder = (CX, hip[1] - 30 * u)
    head = (CX, shoulder[1] - 11 * u)
    ink = "#111111"

    def limb(origin, a1, a2, l1, l2, side):
        r1, r2 = math.radians(a1), math.radians(a2)
        j = (origin[0] + side * math.sin(r1) * l1 * u, origin[1] + math.cos(r1) * l1 * u)
        e = (j[0] + side * math.sin(r2) * l2 * u, j[1] + math.cos(r2) * l2 * u)
        draw.line([origin, j, e], fill=ink, width=STROKE, joint="curve")

    limb(hip, p["rt"], p["rs"], 20, 20, +1)
    limb(hip, p["lt"], p["ls"], 20, 20, -1)
    draw.line([hip, shoulder], fill=ink, width=STROKE)                       # body
    limb(shoulder, p["ru"], p["rf"], 16, 14, +1)
    limb(shoulder, p["lu"], p["lf"], 16, 14, -1)
    draw.line([shoulder, (CX, head[1] + 7 * u)], fill=ink, width=STROKE)     # neck
    r = 7 * u
    draw.ellipse((CX - r, head[1] - r, CX + r, head[1] + r), outline=ink, width=STROKE)

    # Face: eyes (blink sometimes) and mouth (opens with the voice)
    ey, er = head[1] - 1.5 * u, 0.9 * u
    for sx in (-1, 1):
        ex = CX + sx * 2.6 * u
        if blink:
            draw.line([(ex - er, ey), (ex + er, ey)], fill=ink, width=max(2, STROKE // 2))
        else:
            draw.ellipse((ex - er, ey - er, ex + er, ey + er), fill=ink)
    my = head[1] + 3 * u
    if mouth > 0.08:
        hw, hh = 1.6 * u, (0.4 + min(mouth, 1.0) * 2.0) * u
        draw.ellipse((CX - hw, my - hh, CX + hw, my + hh), fill=ink)
    else:
        draw.arc((CX - 2 * u, my - 1.5 * u, CX + 2 * u, my + 1.5 * u),
                 start=20, end=160, fill=ink, width=max(2, STROKE // 2))


def draw_cta(draw, t, duration, font):
    y = int(H * BUTTON_Y)
    h = 80 if IS_SHORT else 70
    lw, sw = 240, 330
    lx, sx = CX - lw - 20, CX + 20
    like_on = t > duration * 0.4
    sub_on = t > duration * 0.7
    draw.rounded_rectangle((lx, y, lx + lw, y + h), radius=h // 2,
                           fill="#1D4ED8" if like_on else "#E5E7EB")
    draw.text((lx + lw // 2, y + h // 2), "LIKE", font=font,
              fill="#FFFFFF" if like_on else "#111111", anchor="mm")
    draw.rounded_rectangle((sx, y, sx + sw, y + h), radius=h // 2,
                           fill="#CC0000" if sub_on else "#FF0000")
    draw.text((sx + sw // 2, y + h // 2), "SUBSCRIBED" if sub_on else "SUBSCRIBE",
              font=font, fill="#FFFFFF", anchor="mm")


def make_scene_clip(scene, audio_path, is_last):
    audio = AudioFileClip(audio_path)
    env = loudness_envelope(audio_path)
    duration = audio.duration + 0.35
    pose = scene.get("pose", "idle")
    caption = textwrap.fill(scene["caption"].upper(), width=16 if IS_SHORT else 26)
    f_cap = ImageFont.load_default(size=72 if IS_SHORT else 80)
    f_btn = ImageFont.load_default(size=40 if IS_SHORT else 44)

    def make_frame(t):
        img = Image.new("RGB", (W, H), "#F8F9FA")
        draw = ImageDraw.Draw(img)
        draw.line((W * 0.1, FEET, W * 0.9, FEET), fill="#D1D5DB", width=6)   # ground
        draw.multiline_text((CX, H * CAPTION_Y), caption, fill="#111111", font=f_cap,
                            anchor="mm", align="center")
        draw_stickman(draw, t, pose, env_at(env, t), (t % 3.2) > 3.08)
        if is_last:
            draw_cta(draw, t, duration, f_btn)
        return np.array(img)

    return VideoClip(make_frame, duration=duration).set_fps(FPS).set_audio(audio)


# ---------- Main ----------
def main():
    client = Groq(api_key=os.environ["GROQ_API_KEY"])
    youtube = get_youtube()
    trends = fetch_trending_titles(youtube) if youtube else []
    print(f"Trend titles found: {len(trends)}")

    data = generate_script(client, trends)
    title = data["title"].strip()
    if IS_SHORT and "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    data["title"] = title[:100]
    scenes = data["scenes"]

    async def render_voices():
        clips = []
        for i, scene in enumerate(scenes):
            path = f"voice_{i}.mp3"
            await edge_tts.Communicate(scene["narration"], VOICE, rate="+5%").save(path)
            clips.append(make_scene_clip(scene, path, is_last=(i == len(scenes) - 1)))
        return clips

    clips = asyncio.run(render_voices())
    output_file = f"stickman_{MODE}.mp4"
    concatenate_videoclips(clips, method="compose").write_videofile(
        output_file, fps=FPS, codec="libx264", audio_codec="aac")
    print(f"Video ready: {output_file}")

    upload_and_notify(youtube, data, output_file)


if __name__ == "__main__":
    main()
