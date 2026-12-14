import os
import json
import time
import textwrap
import subprocess
import traceback
import requests
from gtts import gTTS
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

    draw.rounded_rectangle([60, 50, 620, 112], radius=14, fill=(9, 13, 22, 225), outline=(56, 189, 248, 255), width=2)
    draw.text((84, 65), f"{card.get('tag', 'UPSC BRIEF')[:32]}  ({idx}/{total})", font=f_tag, fill=(56, 189, 248, 255))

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
    """Generates narration with edge-tts first, falling back to Indian-English gTTS or offline espeak-ng."""
    clean_text = " ".join(text.replace("–", "-").replace("—", "-").split())

    # 1. Try edge-tts across two Indian English voices
    for voice in ("en-IN-PrabhatNeural", "en-IN-NeerjaNeural"):
        try:
            subprocess.run(
                ["edge-tts", "--voice", voice, "--rate=+4%", "--text", clean_text, "--write-media", out_mp3],
                check=True,
                capture_output=True,
                timeout=25
            )
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
                return
        except Exception:
            time.sleep(0.5)

    # 2. Reliable fallback: gTTS (Indian English TLD 'co.in')
    try:
        tts = gTTS(text=clean_text, lang="en", tld="co.in", slow=False)
        tts.save(out_mp3)
        if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
            return
    except Exception as e:
        print("gTTS fallback error:", e)

    # 3. Last-resort offline fallback: espeak-ng + ffmpeg
    wav_tmp = out_mp3 + ".wav"
    subprocess.run(["espeak-ng", "-s", "155", "-w", wav_tmp, clean_text], check=True)
    subprocess.run(["ffmpeg", "-y", "-i", wav_tmp, "-c:a", "libmp3lame", out_mp3], check=True)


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


def render_quiz_segments(cards: list[dict]) -> list[str]:
    """Generates an interactive Prelims Quiz Round (Question + Options + 4.5s Think Pause -> Answer Reveal) for YouTube."""
    quiz_cards = [c for c in cards if c.get("quizQ")][:5]
    if not quiz_cards:
        return []

    font_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    f_badge = ImageFont.truetype(font_bold, 32)
    f_q = ImageFont.truetype(font_bold, 36)
    f_opt = ImageFont.truetype(font_reg, 29)
    f_ans = ImageFont.truetype(font_bold, 34)

    segs = []
    for q_idx, c in enumerate(quiz_cards, start=1):
        opts = [textwrap.shorten(o, width=88, placeholder="...") for o in (c.get("quizOptions") or [])[:4]]
        opts_text = "\n".join(opts)

        # Slide A: Question + Options + Think Pause
        q_png = os.path.join(WORK_DIR, f"quiz_q_{q_idx}.png")
        img = Image.new("RGB", (1920, 1080), (9, 13, 22))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([80, 70, 1840, 1010], radius=28, fill=(19, 26, 41), outline=(250, 204, 21), width=4)
        d.text(
            (130, 115),
            f"PRELIMS RAPID QUIZ  ({q_idx}/{len(quiz_cards)})  •  {c.get('category', 'GS')}",
            font=f_badge,
            fill=(250, 204, 21)
        )
        q_wrapped = "\n".join(textwrap.fill(c["quizQ"], width=70).splitlines()[:5])
        d.multiline_text((130, 195), q_wrapped, font=f_q, fill=(255, 255, 255), spacing=12)
        if opts_text:
            d.multiline_text((130, 490), opts_text, font=f_opt, fill=(203, 213, 225), spacing=16)
        d.text((130, 915), "Pause & comment your answer before the reveal...", font=f_opt, fill=(56, 189, 248))
        img.save(q_png)

        q_mp3 = os.path.join(WORK_DIR, f"quiz_q_{q_idx}.mp3")
        spoken_q = f"Prelims Quiz Question {q_idx}. {c['quizQ']}. " + ". ".join(opts)
        generate_tts(spoken_q, q_mp3)
        q_dur = get_audio_duration(q_mp3) + 4.5

        q_mp4 = os.path.join(WORK_DIR, f"quiz_seg_q_{q_idx}.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-loop", "1", "-i", q_png, "-i", q_mp3,
            "-t", f"{q_dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", q_mp4
        ], check=True)
        segs.append(q_mp4)

        # Slide B: Answer Reveal + Explanation
        a_png = os.path.join(WORK_DIR, f"quiz_a_{q_idx}.png")
        img_a = Image.new("RGB", (1920, 1080), (9, 13, 22))
        da = ImageDraw.Draw(img_a)
        da.rounded_rectangle([80, 70, 1840, 1010], radius=28, fill=(15, 35, 28), outline=(74, 222, 128), width=4)
        da.text((130, 115), f"ANSWER REVEAL  ({q_idx}/{len(quiz_cards)})", font=f_badge, fill=(74, 222, 128))
        da.multiline_text(
            (130, 205),
            "\n".join(textwrap.fill(c["quizQ"], width=74).splitlines()[:4]),
            font=f_opt,
            fill=(203, 213, 225),
            spacing=10
        )
        da.multiline_text(
            (130, 440),
            "\n".join(textwrap.fill(c.get("quizA", ""), width=64).splitlines()[:7]),
            font=f_ans,
            fill=(74, 222, 128),
            spacing=14
        )
        img_a.save(a_png)

        a_mp3 = os.path.join(WORK_DIR, f"quiz_a_{q_idx}.mp3")
        generate_tts(c.get("quizA", ""), a_mp3)
        a_dur = get_audio_duration(a_mp3) + 0.8

        a_mp4 = os.path.join(WORK_DIR, f"quiz_seg_a_{q_idx}.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-loop", "1", "-i", a_png, "-i", a_mp3,
            "-t", f"{a_dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", a_mp4
        ], check=True)
        segs.append(a_mp4)

    return segs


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
    quiz_lines = "\n".join(
        [f"Q{i}. {c['quizQ']}\n   {' | '.join(c.get('quizOptions', []))}"
         for i, c in enumerate(cards[:5], 1) if c.get("quizQ")]
    )
    body = {
        "snippet": {
            "title": f"UPSC & APPSC Daily Current Affairs + Prelims Quiz | {date_str}",
            "description": (
                f"80-word crisp UPSC CSE & APPSC Group-1 daily revision briefing for {date_str}:\n\n"
                f"{topics}\n\n"
                f"PRELIMS RAPID QUIZ (Comment your answers below!):\n{quiz_lines}\n\n"
                f"Swipe Cards App: https://santoshtiru1.github.io/Current-Affairs-Shorts/"
            ),
            "tags": ["UPSC", "APPSC", "Current Affairs", "UPSC 2026", "APPSC Group 1", "Prelims Quiz", "Polity", "Economy"],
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

    print("Rendering Interactive Prelims Quiz Round...")
    segments.extend(render_quiz_segments(cards))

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
