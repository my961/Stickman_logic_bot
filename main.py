import os, sys, json, asyncio, textwrap, edge_tts
from groq import Groq
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import ImageClip, AudioFileClip, concatenate_videoclips
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

MODE = sys.argv[1] if len(sys.argv) > 1 else "short"
IS_SHORT = MODE == "short"

client = Groq(api_key=os.environ["GROQ_API_KEY"])

available_models = [m.id for m in client.models.list().data if "whisper" not in m.id and "guard" not in m.id and "tts" not in m.id]
chosen_model = next((m for m in available_models if "llama" in m or "qwen" in m or "gemma" in m), available_models[0])

length_guide = "40-second YouTube Short (around 100 words, fast-paced)" if IS_SHORT else "3-minute YouTube video (around 450 words, deep storytelling)"
prompt = f"""
You are a viral YouTube strategist for a channel named 'Stickman Logic' covering psychology, self-improvement, and life hacks.
Pick a high-retention trending topic. Write a {length_guide}.
Rules:
- Start with a strong 3-second hook so viewers do not scroll away.
- End the last scene by naturally inviting viewers to like and subscribe to Stickman Logic.
- Break the script into 6 scenes.
- Return ONLY valid JSON with these exact keys:
{{
  "title": "Catchy clickable title under 65 chars {'#Shorts' if IS_SHORT else ''}",
  "description": "Engaging 3-line SEO description for Stickman Logic with hashtags",
  "tags": ["stickman logic", "psychology", "self improvement", "life hacks", "animation"],
  "scenes": [
    {{"caption": "2-4 word bold screen text", "narration": "Spoken sentences for scene 1"}},
    {{"caption": "2-4 word bold screen text", "narration": "Spoken sentences for scene 2"}}
  ]
}}
"""

chat = client.chat.completions.create(
    messages=[{"role": "user", "content": prompt}],
    model=chosen_model,
    response_format={"type": "json_object"}
)
data = json.loads(chat.choices[0].message.content)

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

TOKEN_ENDPOINT = "https://" + "oauth2." + "googleapis.com" + "/token"

creds = Credentials(
    token=None,
    refresh_token=os.environ["YT_REFRESH_TOKEN"].strip(),
    token_uri=TOKEN_ENDPOINT,
    client_id=os.environ["YT_CLIENT_ID"].strip(),
    client_secret=os.environ["YT_CLIENT_SECRET"].strip()
)
youtube = build("youtube", "v3", credentials=creds)

request = youtube.videos().insert(
    part="snippet,status",
    body={
        "snippet": {
            "title": data["title"][:100],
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
print(f"Uploaded {MODE.upper()}! Video ID: {response['id']} | Title: {data['title']}")
