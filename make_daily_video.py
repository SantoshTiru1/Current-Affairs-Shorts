import os
import json
import asyncio
import textwrap
import subprocess
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont
from datetime import datetime, timezone, timedelta

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

IST = timezone(timedelta(hours=5, minutes=30))
TODAY_STR = datetime.now(IST).strftime("%d %b %Y")

PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "")
YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID", "")
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET", "")
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN", "")

W, H = 1920, 1080
WORK_DIR = "video_build"
OUTPUT_VIDEO = "video_build/daily_upsc_appsc.mp4"


def get_font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def fetch_realistic_broll(query: str, idx: int) -> tuple[str, bool]:
    """Downloads realistic HD stock video/photo via Pixabay API, with keyless Wikimedia Commons fallback."""
    headers = {"User-Agent": "UPSC-APPSC-Shorts/1.0 (https://github.com/SantoshTiru1/Current-Affairs-Shorts)"}

    if PIXABAY_API_KEY:
        # 1. Try realistic HD stock video from Pixabay
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_API_KEY, "q": query, "per_page": 3, "safesearch": "true"},
                timeout=15
            )
            if r.status_code == 200:
                hits = r.json().get("hits", [])
                for hit in hits:
                    vids = hit.get("videos", {})
                    chosen = vids.get("medium") or vids.get("small") or vids.get("large")
                    if chosen and chosen.get("url"):
                        out_mp4 = os.path.join(WORK_DIR, f"broll_{idx}.mp4")
                        with requests.get(chosen["url"], stream=True, timeout=30) as vr:
                            with open(out_mp4, "wb") as f:
                                for chunk in vr.iter_content(chunk_size=65536):
                                    f.write(chunk)
                        if os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 50000:
                            return out_mp4, True
        except Exception as e:
            print(f"Pixabay video error ({query}):", e)

        # 2. Try realistic HD photograph from Pixabay
        try:
            r = requests.get(
                "https://pixabay.com/api/",
                params={"key": PIXABAY_API_KEY, "q": query, "image_type": "photo", "orientation": "horizontal", "per_page": 3},
                timeout=15
            )
            if r.status_code == 200:
                hits = r.json().get("hits", [])
                if hits and hits[0].get("largeImageURL"):
                    out_jpg = os.path.join(WORK_DIR, f"broll_{idx}.jpg")
                    img_data = requests.get(hits[0]["largeImageURL"], timeout=20).content
                    with open(out_jpg, "wb") as f:
                        f.write(img_data)
                    if os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 15000:
                        return out_jpg, False
        except Exception as e:
            print(f"Pixabay photo error ({query}):", e)

    # 3. Zero-key fallback: Wikimedia Commons real-world photography (great for Indian Parliament, temples, dams, courts)
    try:
        r = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            headers=headers,
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": f"filetype:bitmap {query}",
                "gsrnamespace": 6,
                "gsrlimit": 3,
                "prop": "imageinfo",
                "iiprop": "url",
                "iiurlwidth": 1600,
                "format": "json"
            },
            timeout=15
        )
        if r.status_code == 200:
            pages = r.json().get("query", {}).get("pages", {})
            for page in pages.values():
                info = page.get("imageinfo", [{}])[0]
                img_url = info.get("thumburl") or info.get("url")
                if img_url and img_url.lower().endswith((".jpg", ".jpeg", ".png")):
                    out_jpg = os.path.join(WORK_DIR, f"broll_{idx}.jpg")
                    img_data = requests.get(img_url, headers=headers, timeout=20).content
                    with open(out_jpg, "wb") as f:
                        f.write(img_data)
                    if os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 15000:
                        return out_jpg, False
    except Exception as e:
        print(f"Wikimedia fallback error ({query}):", e)

    return "", False


def create_newsroom_overlay(card: dict, idx: int, total: int) -> str:
    """Creates a transparent 1920x1080 PNG broadcast lower-third & topic badge overlay."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    is_static = card.get("type") == "STATIC"
    accent = (16, 185, 129, 255) if is_static else (14, 165, 233, 255)

    # Top-left broadcast live pill
    draw.rounded_rectangle([60, 50, 560, 112], radius=12, fill=(15, 23, 42, 220))
    draw.rectangle([60, 50, 74, 112], fill=accent)
    mode_label = "STATIC SYLLABUS CAPSULE" if is_static else "UPSC & APPSC DAILY BRIEF"
    draw.text((92, 67), f"{mode_label}  •  {idx}/{total}", font=get_font(22, bold=True), fill=(248, 250, 252, 255))

    # Top-right date pill
    draw.rounded_rectangle([W - 310, 50, W - 60, 112], radius=12, fill=(15, 23, 42, 220))
    draw.text((W - 280, 67), TODAY_STR, font=get_font(23, bold=True), fill=(226, 232, 240, 255))

    # Bottom newsroom lower-third gradient panel
    panel_top = 650
    for y in range(panel_top, H):
        alpha = int(170 + (80 * (y - panel_top) / (H - panel_top)))
        draw.line([(0, y), (W, y)], fill=(10, 15, 28, min(248, alpha)))

    # Accent bar & syllabus tag
    draw.rectangle([60, 675, W - 60, 681], fill=accent)
    draw.text((60, 696), f"{card.get('tag', '').upper()}   |   SOURCE: {card.get('source', '').upper()}", font=get_font(22, bold=True), fill=accent)

    # Headline
    headline_lines = textwrap.wrap(card.get("headline", ""), width=54)[:2]
    y_cursor = 738
    for line in headline_lines:
        draw.text((60, y_cursor), line, font=get_font(44, bold=True), fill=(255, 255, 255, 255))
        y_cursor += 54

    # Summary key lines
    summary_lines = textwrap.wrap(card.get("summary", ""), width=92)[:3]
    y_cursor += 10
    for line in summary_lines:
        draw.text((60, y_cursor), line, font=get_font(27, bold=False), fill=(203, 213, 225, 255))
        y_cursor += 36

    # Bottom Prelims ticker strip
    draw.rectangle([0, H - 56, W, H], fill=(15, 23, 42, 250))
    quiz_preview = f"{card.get('quizQ', '')}   —   {card.get('quizA', '')}"[:125]
    draw.text((60, H - 42), quiz_preview, font=get_font(22, bold=True), fill=(250, 204, 21, 255))

    png_path = os.path.join(WORK_DIR, f"overlay_{idx}.png")
    overlay.save(png_path, "PNG")
    return png_path


async def synthesize_voice(text: str, out_mp3: str):
    communicate = edge_tts.Communicate(text, voice="en-IN-PrabhatNeural", rate="+4%")
    await communicate.save(out_mp3)


def get_audio_duration(mp3_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", mp3_path
    ]
    out = subprocess.check_output(cmd).decode().strip()
    return max(4.0, float(out))


def build_segment_video(card: dict, idx: int, total: int) -> str:
    mp3_path = os.path.join(WORK_DIR, f"voice_{idx}.mp3")
    prefix = "Static syllabus revision." if card.get("type") == "STATIC" else "Current affairs update."
    narration = f"{prefix} {card.get('headline', '')}. {card.get('summary', '')} {card.get('quizQ', '')} {card.get('quizA', '')}"
    asyncio.run(synthesize_voice(narration, mp3_path))
    dur = get_audio_duration(mp3_path) + 0.6

    overlay_png = create_newsroom_overlay(card, idx, total)
    broll_path, is_video = fetch_realistic_broll(card.get("visual_query", "india government building"), idx)
    seg_mp4 = os.path.join(WORK_DIR, f"seg_{idx}.mp4")

    if broll_path and is_video:
        # Loop realistic HD stock video to match audio duration and composite newsroom lower-third
        cmd = [
            "ffmpeg", "-y",
            "-stream_loop", "-1", "-i", broll_path,
            "-i", overlay_png,
            "-i", mp3_path,
            "-filter_complex",
            "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,eq=brightness=-0.06:contrast=1.05[bg];"
            "[bg][1:v]overlay=0:0[v]",
            "-map", "[v]", "-map", "2:a",
            "-t", f"{dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            seg_mp4
        ]
    elif broll_path and not is_video:
        # Realistic photo with smooth slow Ken Burns zoom + newsroom overlay
        frames = int(dur * 25)
        cmd = [
            "ffmpeg", "-y",
            "-loop", "1", "-i", broll_path,
            "-i", overlay_png,
            "-i", mp3_path,
            "-filter_complex",
            f"[0:v]scale=2200:1238,zoompan=z='min(zoom+0.0008,1.12)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1920x1080,eq=brightness=-0.06[bg];"
            "[bg][1:v]overlay=0:0[v]",
            "-map", "[v]", "-map", "2:a",
            "-t", f"{dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            seg_mp4
        ]
    else:
        # Clean dark slate fallback if no Pexels key provided
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"color=c=#0f172a:s=1920x1080:d={dur:.2f}",
            "-i", overlay_png,
            "-i", mp3_path,
            "-filter_complex", "[0:v][1:v]overlay=0:0[v]",
            "-map", "[v]", "-map", "2:a",
            "-t", f"{dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            seg_mp4
        ]

    subprocess.run(cmd, check=True)
    return seg_mp4


def upload_to_youtube(video_path: str, cards: list):
    if not (YT_CLIENT_ID and YT_CLIENT_SECRET and YT_REFRESH_TOKEN):
        print("YouTube credentials not set; skipping upload. Video saved locally at:", video_path)
        return

    creds = Credentials(
        token=None,
        refresh_token=YT_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YT_CLIENT_ID,
        client_secret=YT_CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/youtube.upload"]
    )
    youtube = build("youtube", "v3", credentials=creds)

    bullet_topics = "\n".join([f"• [{c.get('tag', '')}] {c.get('headline', '')}" for c in cards])
    title = f"Daily UPSC & APPSC Current Affairs + Static Revision | {TODAY_STR}"[:98]
    description = (
        f"Daily Current Affairs & Static GS Revision Briefing ({TODAY_STR}) curated from InsightsIAS, Vision IAS, Drishti IAS, PIB & APPSC feeds.\n\n"
        f"Topics Covered:\n{bullet_topics}\n\n"
        f"#UPSC #APPSC #CurrentAffairs #UPSC2026 #APPSCGroup1 #VisionIAS #DrishtiIAS #InsightsIAS"
    )

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": ["UPSC", "APPSC", "Current Affairs", "Daily Current Affairs", "APPSC Group 1", "UPSC Prelims"],
            "categoryId": "27"  # Education
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False
        }
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = request.execute()
    print("Uploaded YouTube Video ID:", response.get("id"))


def main():
    os.makedirs(WORK_DIR, exist_ok=True)
    if not os.path.exists("data/daily_feed.json"):
        print("data/daily_feed.json missing; run generate_feed.py first.")
        return

    with open("data/daily_feed.json", "r", encoding="utf-8") as f:
        all_cards = json.load(f)

    # Select top 5 Current Affairs + 2 Static cards (~3.5-4 min daily video)
    ca_sel = [c for c in all_cards if c.get("type") == "CA"][:5]
    st_sel = [c for c in all_cards if c.get("type") == "STATIC"][:2]
    selected = ca_sel + st_sel
    if not selected:
        selected = all_cards[:6]

    segments = []
    for idx, card in enumerate(selected, start=1):
        print(f"Building segment {idx}/{len(selected)}: {card.get('headline', '')}")
        seg = build_segment_video(card, idx, len(selected))
        segments.append(seg)

    concat_list = os.path.join(WORK_DIR, "concat.txt")
    with open(concat_list, "w", encoding="utf-8") as f:
        for seg in segments:
            f.write(f"file '{os.path.abspath(seg)}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", concat_list, "-c", "copy", OUTPUT_VIDEO
    ], check=True)
    print("Rendered daily video:", OUTPUT_VIDEO)

    upload_to_youtube(OUTPUT_VIDEO, selected)


if __name__ == "__main__":
    main()
