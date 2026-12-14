import os
import json
import textwrap
import subprocess
import traceback
import requests
from PIL import Image, ImageDraw, ImageFont
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "")
YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID", "")
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET", "")
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN", "")

WORK_DIR = "video_tmp"
OUT_VIDEO = "daily_briefing.mp4"


def fetch_visual(query: str, idx: int) -> tuple[str, bool]:
    """Downloads realistic HD video/photo via Pixabay, with zero-key Wikimedia Commons fallback."""
    headers = {"User-Agent": "UPSC-APPSC-Shorts/1.0 (https://github.com/SantoshTiru1/Current-Affairs-Shorts)"}

    if PIXABAY_API_KEY:
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_API_KEY, "q": query, "per_page": 3, "safesearch": "true"},
                timeout=15
            )
            if r.status_code == 200:
                for hit in r.json().get("hits", []):
                    vids = hit.get("videos", {})
                    chosen = vids.get("medium") or vids.get("small")
                    if chosen and chosen.get("url"):
                        out_mp4 = os.path.join(WORK_DIR, f"broll_{idx}.mp4")
                        with requests.get(chosen["url"], stream=True, timeout=30) as vr:
                            with open(out_mp4, "wb") as f:
                                for chunk in vr.iter_content(65536):
                                    f.write(chunk)
                        if os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 50000:
                            return out_mp4, True
        except Exception as e:
            print(f"Pixabay video skipped ({query}):", e)

    # Keyless Wikimedia Commons photo fallback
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
            for page in sorted(pages.values(), key=lambda x: x.get("index", 99)):
                info = page.get("imageinfo", [{}])[0]
                img_url = info.get("thumburl") or info.get("url", "")
                if img_url.lower().endswith((".jpg", ".jpeg", ".png")):
                    out_jpg = os.path.join(WORK_DIR, f"broll_{idx}.jpg")
                    data = requests.get(img_url, headers=headers, timeout=20).content
                    with open(out_jpg, "wb") as f:
                        f.write(data)
                    if os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 15000:
                        return out_jpg, False
    except Exception as e:
        print(f"Wikimedia skipped ({query}):", e)

    return "", False


def make_overlay_png(card: dict, idx: int, total: int) -> str:
    """Creates a transparent 1920x1080 lower-third newsroom card overlay."""
    w, h = 1920, 1080
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    reg_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    f_tag = ImageFont.truetype(font_path, 28)
    f_head = ImageFont.truetype(font_path, 42)
    f_body = ImageFont.truetype(reg_path, 30)

    # Top-left badge
    draw.rounded_rectangle([60, 50, 560, 112], radius=14, fill=(9, 13, 22, 225), outline=(56, 189, 248, 255), width=2)
    draw.text((84, 65), f"{card.get('tag', 'UPSC BRIEF')[:30]}  ({idx}/{total})", font=f_tag, fill=(56, 189, 248, 255))

    # Bottom lower-third panel
    draw.rounded_rectangle([60, 680, 1860, 1020], radius=24, fill=(9, 13, 22, 235), outline=(39, 51, 73, 255), width=2)
    headline = textwrap.shorten(card.get("headline", ""), width=78, placeholder="...")
    draw.text((95, 705), headline, font=f_head, fill=(255, 255, 255, 255))

    wrapped = textwrap.fill(card.get("summary", ""), width=98)
    lines = wrapped.splitlines()[:4]
    draw.multiline_text((95, 770), "\n".join(lines), font=f_body, fill=(203, 213, 225, 255), spacing=10)

    out_png = os.path.join(WORK_DIR, f"overlay_{idx}.png")
    img.save(out_png)
    return out_png


def generate_tts(text: str, out_mp3: str):
    subprocess.run(
        ["edge-tts", "--voice", "en-IN-PrabhatNeural", "--rate=+4%", "--text", text, "--write-media", out_mp3],
        check=True
    )


def get_audio_duration(mp3_path: str) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", mp3_path],
        capture_output=True, text=True, check=True
    )
    return max(4.0, float(res.stdout.strip()))


def render_segment(card: dict, idx: int, total: int) -> str:
    narration = f"{card.get('headline', '')}. {card.get('summary', '')}"
    mp3_path = os.path.join(WORK_DIR, f"voice_{idx}.mp3")
    generate_tts(narration, mp3_path)
    dur = get_audio_duration(mp3_path) + 0.6

    media_path, is_video = fetch_visual(card.get("visual_query", "Parliament of India"), idx)
    overlay_png = make_overlay_png(card, idx, total)
    seg_mp4 = os.path.join(WORK_DIR, f"seg_{idx}.mp4")

    if media_path and is_video:
        cmd = [
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", media_path,
            "-i", overlay_png, "-i", mp3_path,
            "-filter_complex", "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1[bg];[bg][1:v]overlay=0:0[v]",
            "-map", "[v]", "-map", "2:a", "-t", f"{dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", seg_mp4
        ]
    elif media_path:
        cmd = [
            "ffmpeg", "-y", "-loop", "1", "-i", media_path,
            "-i", overlay_png, "-i", mp3_path,
            "-filter_complex", "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1[bg];[bg][1:v]overlay=0:0[v]",
            "-map", "[v]", "-map", "2:a", "-t", f"{dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", seg_mp4
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x090d16:s=1920x1080:r=25",
            "-i", overlay_png, "-i", mp3_path,
            "-filter_complex", "[0:v][1:v]overlay=0:0[v]",
            "-map", "[v]", "-map", "2:a", "-t", f"{dur:.2f}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", seg_mp4
        ]

    subprocess.run(cmd, check=True)
    return seg_mp4


def upload_to_youtube(video_path: str, date_str: str, cards: list[dict]):
    if not (YT_CLIENT_ID and YT_CLIENT_SECRET and YT_REFRESH_TOKEN):
        print("YouTube OAuth secrets not configured; skipping YouTube upload.")
        return

    creds = Credentials(
        token=None,
        refresh_token=YT_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YT_CLIENT_ID,
        client_secret=YT_CLIENT_SECRET
    )
    youtube = build("youtube", "v3", credentials=creds)

    topics = "\n".join([f"• {c.get('headline', '')}" for c in cards[:10]])
    body = {
        "snippet": {
            "title": f"UPSC & APPSC Daily Current Affairs + Static Revision | {date_str}",
            "description": f"80-word crisp UPSC CSE & APPSC Group-1 daily revision briefing for {date_str}:\n\n{topics}\n\nSwipe Cards App: https://santoshtiru1.github.io/Current-Affairs-Shorts/",
            "tags": ["UPSC", "APPSC", "Current Affairs", "UPSC 2026", "APPSC Group 1", "Polity", "Economy"],
            "categoryId": "27"
        },
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = req.execute()
    print("Uploaded YouTube Video ID:", resp.get("id"))


def main():
    os.makedirs(WORK_DIR, exist_ok=True)
    if not os.path.exists("data/daily_feed.json") or os.path.getsize("data/daily_feed.json") < 10:
        print("No cards in data/daily_feed.json; skipping video render.")
        return

    with open("data/daily_feed.json", "r", encoding="utf-8") as f:
        cards = json.load(f)

    if not cards:
        print("Empty card list; skipping video render.")
        return

    cards = cards[:10]
    date_str = cards[0].get("date", "Daily Brief")
    segments = []

    for idx, card in enumerate(cards, start=1):
        print(f"Rendering segment {idx}/{len(cards)}: {card.get('headline', '')[:50]}...")
        segments.append(render_segment(card, idx, len(cards)))

    concat_txt = os.path.join(WORK_DIR, "concat.txt")
    with open(concat_txt, "w", encoding="utf-8") as f:
        for seg in segments:
            f.write(f"file '{os.path.abspath(seg)}'\n")

    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", OUT_VIDEO],
        check=True
    )
    print(f"Rendered {OUT_VIDEO} ({os.path.getsize(OUT_VIDEO) // 1024} KB).")

    try:
        upload_to_youtube(OUT_VIDEO, date_str, cards)
    except Exception:
        print("YouTube upload error (video file rendered successfully):")
        traceback.print_exc()


if __name__ == "__main__":
    main()
