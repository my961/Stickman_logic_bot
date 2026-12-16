import asyncio
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import VideoClip


def get_font(font_path, size):
    try:
        if font_path:
            return ImageFont.truetype(font_path, int(size))
    except Exception:
        pass
    return ImageFont.load_default()


def resolve_canvas_dimensions(draw, width=None, height=None):
    img = getattr(draw, "_image", None)
    w = width if width is not None else (getattr(img, "width", None) if img is not None else None)
    h = height if height is not None else (getattr(img, "height", None) if img is not None else None)

    w = int(w) if w is not None else 1080
    h = int(h) if h is not None else 1920
    cx = w // 2
    cy = h // 2
    return w, h, cx, cy


def draw_text_overlay(
    draw,
    visual_style,
    idx,
    stage,
    caption,
    f_stage,
    f_cap,
    pal,
    width=None,
    height=None,
    cx=None,
    cy=None,
):
    w, h, default_cx, default_cy = resolve_canvas_dimensions(draw, width=width, height=height)
    resolved_cx = int(cx) if cx is not None else default_cx
    resolved_cy = int(cy) if cy is not None else default_cy

    stage_y = pal.get("stage_y", int(h * 0.14))
    accent = pal.get("accent", "#FFFFFF")

    if stage:
        draw.text(
            (resolved_cx, stage_y),
            str(stage),
            fill=accent,
            font=f_stage,
            anchor="mm",
        )

    if caption:
        cap_y = pal.get("cap_y", int(h * 0.80))
        cap_fill = pal.get("caption_fill", pal.get("text", "#FFFFFF"))
        draw.text(
            (resolved_cx, cap_y),
            str(caption),
            fill=cap_fill,
            font=f_cap,
            anchor="mm",
        )


def make_frame(
    t,
    scene,
    visual_style,
    idx,
    pal,
    font_path=None,
    width=1080,
    height=1920,
):
    w = int(width)
    h = int(height)
    cx = w // 2
    cy = h // 2

    bg_color = pal.get("bg", "#111111")
    img = Image.new("RGB", (w, h), bg_color)
    draw = ImageDraw.Draw(img, "RGBA")
    draw._image = img

    f_stage = get_font(font_path, pal.get("stage_size", 46))
    f_cap = get_font(font_path, pal.get("cap_size", 38))

    # የተለያዩ visual_style ሞዶች (split_duel, side_guide, center_motion, card_story)
    if visual_style == "split_duel":
        draw.line([(cx, int(h * 0.22)), (cx, int(h * 0.72))], fill=pal.get("accent", "#FFD166"), width=3)
        offset = int(np.sin(t * 2.5) * 25)
        draw.ellipse(
            [cx - 180 + offset, cy - 90, cx - 60 + offset, cy + 30],
            outline=pal.get("accent", "#FFD166"),
            width=4,
        )
        draw.ellipse(
            [cx + 60 - offset, cy - 90, cx + 180 - offset, cy + 30],
            outline=pal.get("text", "#FFFFFF"),
            width=4,
        )
    elif visual_style == "side_guide":
        bar_x = int(w * 0.12)
        draw.rectangle([bar_x, int(h * 0.28), bar_x + 10, int(h * 0.68)], fill=pal.get("accent", "#06D6A0"))
    elif visual_style == "card_story":
        pad_x = int(w * 0.08)
        draw.rounded_rectangle(
            [pad_x, int(h * 0.25), w - pad_x, int(h * 0.72)],
            radius=28,
            outline=pal.get("accent", "#EF476F"),
            width=3,
        )
    else:  # center_motion ወይም fallback
        pulse = int(abs(np.sin(t * 2.0)) * 30)
        draw.ellipse(
            [cx - 90 - pulse, cy - 90 - pulse, cx + 90 + pulse, cy + 90 + pulse],
            outline=pal.get("accent", "#118AB2"),
            width=4,
        )

    stage = scene.get("stage", "") if isinstance(scene, dict) else ""
    caption = scene.get("text", scene.get("caption", "")) if isinstance(scene, dict) else str(scene)

    draw_text_overlay(
        draw=draw,
        visual_style=visual_style,
        idx=idx,
        stage=stage,
        caption=caption,
        f_stage=f_stage,
        f_cap=f_cap,
        pal=pal,
        width=w,
        height=h,
        cx=cx,
        cy=cy,
    )

    return np.array(img)


def make_scene_clip(scene, visual_style, idx, pal, duration=4.0, font_path=None, width=1080, height=1920):
    def _frame_at(t):
        return make_frame(
            t=t,
            scene=scene,
            visual_style=visual_style,
            idx=idx,
            pal=pal,
            font_path=font_path,
            width=width,
            height=height,
        )

    return VideoClip(_frame_at, duration=duration)


async def render_scenes(scenes, visual_style="center_motion", pal=None, font_path=None):
    if pal is None:
        pal = {
            "bg": "#0F172A",
            "text": "#F8FAFC",
            "accent": "#38BDF8",
        }
    clips = []
    for idx, scene in enumerate(scenes):
        dur = float(scene.get("duration", 4.0)) if isinstance(scene, dict) else 4.0
        clip = make_scene_clip(
            scene=scene,
            visual_style=visual_style,
            idx=idx,
            pal=pal,
            duration=dur,
            font_path=font_path,
            width=1080,
            height=1920,
        )
        clips.append(clip)
    return clips   
import os
import requests


def send_telegram_message(text: str, bot_token: str | None = None, chat_id: str | None = None) -> bool:
    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    target_chat = (chat_id or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not target_chat:
        print("Telegram skipped: missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={
                "chat_id": target_chat,
                "text": text[:4000],
            },
            timeout=20,
        )
        if resp.ok:
            print("Telegram message sent successfully.")
            return True
        print(f"Telegram sendMessage failed ({resp.status_code}): {resp.text}")
        return False
    except Exception as e:
        print(f"Telegram sendMessage error: {e}")
        return False


def send_telegram_video(video_path: str, caption: str = "", bot_token: str | None = None, chat_id: str | None = None) -> bool:
    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    target_chat = (chat_id or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not target_chat or not video_path or not os.path.exists(video_path):
        print("Telegram video skipped: missing token, chat_id, or file")
        return False

    url = f"https://api.telegram.org/bot{token}/sendVideo"
    try:
        with open(video_path, "rb") as f:
            resp = requests.post(
                url,
                data={
                    "chat_id": target_chat,
                    "caption": caption[:1000],
                },
                files={"video": f},
                timeout=120,
            )
        if resp.ok:
            print("Telegram video sent successfully.")
            return True
        print(f"Telegram sendVideo failed ({resp.status_code}): {resp.text}")
        return False
    except Exception as e:
        print(f"Telegram sendVideo error: {e}")
        return False
