import os, sys, json, re, asyncio, textwrap, edge_tts
import requests
from groq import Groq
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

MODE = sys.argv[1] if len(sys.argv) > 1 else "short"
IS_SHORT = MODE == "short"

client = Groq(api_key=os.environ["GROQ_API_KEY"])

length_guide = "35-second YouTube Short (around 85 words, fast-paced)" if IS_SHORT else "2-minute YouTube video (around 300 words, engaging)"
prompt = f"""
You are a viral YouTube strategist for 'Stickman Logic' (psychology, self-improvement, life hacks).
Pick a trending topic and write a {length_guide}.
Rules:
- Start with a strong 3-second hook.
- End the last scene by inviting viewers to like and subscribe to Stickman Logic.
- Break into 6 scenes.
- Return ONLY valid JSON, no extra text:
{{
  "title": "Catchy title under 65 chars {'#Shorts' if IS_SHORT else ''}",
  "description": "Short 2-line SEO description with hashtags",
  "tags": ["stickman logic", "psychology", "self improvement", "life hacks"],
  "scenes": [
    {{"caption": "2-4 word screen text", "narration": "Spoken lines for scene 1"}},
    {{"caption": "2-4 word screen text", "narration": "Spoken lines for scene 2"}}
  ]
}}
"""

# ---------- Groq model selection ----------
SKIP_WORDS = ("whisper", "tts", "guard", "embed", "orpheus", "safeguard")
PREFERRED = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
]

def get_candidate_models():
    try:
        available = [m.id for m in client.models.list().data]
    except Exception as e:
        print(f"Could not list models, using fallback list: {e}")
        return PREFERRED
    text_models = [m for m in available if not any(w in m.lower() for w in SKIP_WORDS)]
    preferred = [m for m in PREFERRED if m in text_models]
    others = [m for m in text_models if m not in preferred]
    return preferred + others

# ---------- JSON parsing ----------
def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in response")
    return json.loads(text[start:end + 1])

def is_valid(d):
    return (
        isinstance(d, dict)
        and "title" in d
        and isinstance(d.get("scenes"), list)
        and len(d["scenes"]) >= 3
        and all(isinstance(s, dict) and "caption" in s and "narration" in s for s in d["scenes"])
    )

data = None
for m in get_candidate_models()[:12]:
    try:
        chat = client.chat.completions.create(
            messages=[{"role": "user", "content": prompt}],
            model=m,
            max_tokens=1500,
            temperature=0.9,
        )
        candidate = parse_json(chat.choices[0].message.content)
        if not is_valid(candidate):
            raise ValueError("JSON is missing required fields")
        data = candidate
        print(f"Success with model: {m}")
        break
    except Exception as e:
        print(f"Skipping {m}: {e}")

if not data:
    raise RuntimeError("No Groq text model responded with valid JSON.")

data.setdefault("description", "Stickman Logic")
data.setdefault("tags", ["stickman logic", "psychology", "self improvement", "life hacks"])

# ---------- Video drawing ----------
W, H = (1080, 1920) if IS_SHORT else (1920, 1080)
clips = []
total_scenes = len(data["scenes"])

def draw_cta_buttons(draw, w, h, is_short, highlight):
    font_btn = ImageFont.load_default(size=34 if is_short else 38)
    y_top = int(h * 0.84) if is_short else int(h * 0.86)
    btn_h = 70

    like_w = 210
    like_x = (w // 2) - like_w - 20
    like_bg = "#1D4ED8" if highlight else "#E5E7EB"
    like_fg = "#FFFFFF" if highlight else "#111111"
    draw.rounded_rectangle((like_x, y_top, like_x + like_w, y_top + btn_h), radius=35, fill=like_bg)
    draw.text((like_x + like_w // 2, y_top + btn_h // 2), "LIKE", fill=like_fg, font=font_btn, anchor="mm")

    sub_w = 290
    sub_x = (w // 2) + 20
    sub_bg = "#CC0000" if highlight else "#FF0000"
    sub_text = "SUBSCRIBED" if highlight else "SUBSCRIBE"
    draw.rounded_rectangle((sub_x, y_top, sub_x + sub_w, y_top + btn_h), radius=35, fill=sub_bg)
    draw.text((sub_x + sub_w // 2, y_top + btn_h // 2), sub_text, fill="#FFFFFF", font=font_btn, anchor="mm")

async def build_scenes():
    for i, scene in enumerate(data["scenes"]):
        audio_path = f"voice_{i}.mp3"
        img_path = f"frame_{i}.png"

        communicate = edge_tts.Communicate(scene["narration"], "en-US-ChristopherNeural", rate="+5%")
        await communicate.save(audio_path)
        audio_clip = AudioFileClip(audio_path)

        img = Image.new("RGB", (W, H), "#F8F9FA")
        draw = ImageDraw.Draw(img)
        cx, cy = W // 2, int(H * 0.52)

        draw.ellipse((cx - 50, cy - 180, cx + 50, cy - 80), outline="#111111", width=8)
        draw.line((cx, cy - 80, cx, cy + 120), fill="#111111", width=8)
        arm_offset = -90 if i % 2 == 0 else 40
        draw.line((cx, cy - 20, cx - 100, cy + arm_offset), fill="#111111", width=8)
        draw.line((cx, cy - 20, cx + 100, cy + arm_offset), fill="#111111", width=8)
        draw.line((cx, cy + 120, cx - 70, cy + 250), fill="#111111", width=8)
        draw.line((cx, cy + 120, cx + 70, cy + 250), fill="#111111", width=8)

        font = ImageFont.load_default(size=65 if IS_SHORT else 75)
        wrapped = textwrap.fill(scene["caption"].upper(), width=18 if IS_SHORT else 28)
        draw.multiline_text((cx, int(H * 0.20)), wrapped, fill="#111111", font=font, anchor="mm", align="center")

        is_clicked = i >= total_scenes - 2
        draw_cta_buttons(draw, W, H, IS_SHORT, highlight=is_clicked)

        img.save(img_path)
        clip = ImageClip(img_path).set_duration(audio_clip.duration).set_audio(audio_clip)
        clips.append(clip)

asyncio.run(build_scenes())

final_video = concatenate_videoclips(clips, method="compose")
output_file = f"stickman_{MODE}.mp4"
final_video.write_videofile(output_file, fps=24, codec="libx264", audio_codec="aac")

# ---------- Telegram helper ----------
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

def send_telegram(text, file_path=None):
    if not TG_TOKEN or not TG_CHAT:
        print("Telegram secrets missing; cannot send.")
        return False
    base = f"https://api.telegram.org/bot{TG_TOKEN}"
    try:
        if file_path:
            size_mb = os.path.getsize(file_path) / (1024 * 1024)
            if size_mb > 49:
                r = requests.post(f"{base}/sendMessage", data={
                    "chat_id": TG_CHAT,
                    "text": text + f"\n\n⚠️ ቪዲዮው {size_mb:.1f}MB ስለሆነ Telegram አይልከውም።"
                }, timeout=60)
            else:
                with open(file_path, "rb") as f:
                    r = requests.post(f"{base}/sendVideo", data={
                        "chat_id": TG_CHAT,
                        "caption": text[:1000]
                    }, files={"video": f}, timeout=900)
        else:
            r = requests.post(f"{base}/sendMessage", data={"chat_id": TG_CHAT, "text": text}, timeout=60)
        print(f"Telegram response: {r.status_code} {r.text[:200]}")
        return r.ok
    except Exception as e:
        print(f"Telegram send failed: {e}")
        return False

# ---------- YouTube upload (with Telegram fallback) ----------
video_title = data["title"]

try:
    cid = os.environ["YT_CLIENT_ID"].strip()
    csec = os.environ["YT_CLIENT_SECRET"].strip()

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"].strip(),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=cid,
        client_secret=csec
    )
    youtube = build("youtube", "v3", credentials=creds)

    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {
                "title": video_title[:100],
                "description": data["description"],
                "tags": data["tags"],
                "categoryId": "27"
            },
            "status": {
                "privacyStatus": "private",
                "selfDeclaredMadeForKids": False
            }
        },
        media_body=MediaFileUpload(output_file, chunksize=-1, resumable=True, mimetype="video/mp4")
    )
    response = request.execute()
    print(f"Uploaded {MODE.upper()}! Video ID: {response['id']} | Title: {video_title}")
    send_telegram(f"✅ ቪዲዮ ወደ YouTube ተጭኗል (private)\n{video_title}\nID: {response['id']}")

except Exception as e:
    print(f"YouTube upload failed: {e}")
    send_telegram(
        f"⚠️ YouTube upload አልተሳካም።\nስህተት: {str(e)[:300]}\n\nቪዲዮው እዚህ ተልኳል:\n{video_title}",
        file_path=output_file
    )
