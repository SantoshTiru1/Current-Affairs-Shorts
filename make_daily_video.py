import os
import json
import time
import textwrap
import subprocess
import traceback
from datetime import datetime, timezone, timedelta
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID", "")
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET", "")
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN", "")

WORK_DIR = "video_tmp"
OUT_VIDEO = "daily_briefing.mp4"

CATEGORY_ACCENTS = {
    "CURRENT_AFFAIRS": (56, 189, 248),   # Sky Blue
    "POLITY": (99, 102, 241),            # Indigo
    "HISTORY": (245, 158, 11),           # Amber
    "GEOGRAPHY": (16, 185, 129),         # Emerald
    "ECONOMICS": (34, 197, 94),          # Green
    "S&T": (168, 85, 247),               # Purple
    "APPSC": (244, 63, 94)               # Rose
}


def make_clean_slide_png(card: dict, idx: int, total: int) -> str:
    """Creates a clean, generic 1920x1080 broadcast study slide without irrelevant stock photos."""
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (9, 13, 22))
    draw = ImageDraw.Draw(img)

    # Subtle geometric broadcast grid background
    for gx in range(0, w, 80):
        draw.line([(gx, 0), (gx, h)], fill=(15, 23, 40), width=1)
    for gy in range(0, h, 80):
        draw.line([(0, gy), (w, gy)], fill=(15, 23, 40), width=1)

    cat = (card.get("category") or "CURRENT_AFFAIRS").upper()
    accent = CATEGORY_ACCENTS.get(cat, (56, 189, 248))

    font_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    f_channel = ImageFont.truetype(font_bold, 26)
    f_tag = ImageFont.truetype(font_bold, 28)
    f_head = ImageFont.truetype(font_bold, 48)
    f_body = ImageFont.truetype(font_reg, 35)
    f_foot = ImageFont.truetype(font_reg, 25)

    # Main centered study card panel
    draw.rounded_rectangle([100, 90, 1820, 990], radius=30, fill=(17, 24, 39), outline=(39, 51, 73), width=3)
    # Left category accent stripe
    draw.rounded_rectangle([100, 90, 118, 990], radius=8, fill=accent)

    # Top metadata bar
    draw.text((165, 140), f"{card.get('tag', cat).upper()}", font=f_tag, fill=accent)
    counter_txt = f"CARD {idx} OF {total}  •  @CurrentAffairsDailyPSC"
    draw.text((1260, 142), counter_txt, font=f_channel, fill=(148, 163, 184))
    draw.line([(165, 198), (1755, 198)], fill=(39, 51, 73), width=2)

    # Headline
    head_lines = textwrap.fill(card.get("headline", ""), width=56).splitlines()[:2]
    draw.multiline_text((165, 235), "\n".join(head_lines), font=f_head, fill=(255, 255, 255), spacing=14)

    # 80-word crisp summary
    body_y = 260 + len(head_lines) * 66
    body_lines = textwrap.fill(card.get("summary", ""), width=84).splitlines()[:8]
    draw.multiline_text((165, body_y), "\n".join(body_lines), font=f_body, fill=(226, 232, 240), spacing=16)

    # Footer bar
    draw.line([(165, 905), (1755, 905)], fill=(39, 51, 73), width=2)
    draw.text((165, 930), f"Date: {card.get('date', '')}   |   80-Word UPSC & APPSC Revision Capsule", font=f_foot, fill=(148, 163, 184))

    out_png = os.path.join(WORK_DIR, f"slide_{idx}.png")
    img.save(out_png)
    return out_png


def generate_tts(text: str, out_mp3: str):
    clean_text = " ".join(text.replace("–", "-").replace("—", "-").split())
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

    try:
        tts = gTTS(text=clean_text, lang="en", tld="co.in", slow=False)
        tts.save(out_mp3)
        if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
            return
    except Exception as e:
        print("gTTS fallback error:", e)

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

    slide_png = make_clean_slide_png(card, idx, total)
    seg_mp4 = os.path.join(WORK_DIR, f"seg_{idx}.mp4")

    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", slide_png, "-i", mp3_path,
        "-vf", "scale=2016:1134,zoompan=z='min(zoom+0.0004,1.04)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1920x1080:fps=25",
        "-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", seg_mp4
    ]
    subprocess.run(cmd, check=True)
    return seg_mp4


def render_quiz_segments(cards: list[dict]) -> list[str]:
    """Renders Gemini-generated UPSC/APPSC Prelims MCQs at the end of the video."""
    quiz_cards = [c for c in cards if c.get("quizQ")][:5]
    if not quiz_cards:
        return []

    font_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    f_badge = ImageFont.truetype(font_bold, 30)
    f_q = ImageFont.truetype(font_bold, 33)
    f_opt = ImageFont.truetype(font_reg, 28)
    f_ans = ImageFont.truetype(font_bold, 33)

    segs = []
    for q_idx, c in enumerate(quiz_cards, start=1):
        opts = [textwrap.shorten(o, width=92, placeholder="...") for o in (c.get("quizOptions") or [])[:4]]
        opts_text = "\n".join(opts)

        q_png = os.path.join(WORK_DIR, f"quiz_q_{q_idx}.png")
        img = Image.new("RGB", (1920, 1080), (9, 13, 22))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([80, 70, 1840, 1010], radius=28, fill=(19, 26, 41), outline=(250, 204, 21), width=4)
        d.text(
            (130, 110),
            f"PRELIMS PRACTICE QUIZ  ({q_idx}/{len(quiz_cards)})  •  {c.get('category', 'GS')}",
            font=f_badge,
            fill=(250, 204, 21)
        )
        q_wrapped = "\n".join(textwrap.fill(c["quizQ"], width=76).splitlines()[:7])
        d.multiline_text((130, 180), q_wrapped, font=f_q, fill=(255, 255, 255), spacing=10)
        if opts_text:
            d.multiline_text((130, 560), opts_text, font=f_opt, fill=(203, 213, 225), spacing=14)
        d.text((130, 925), "Pause & comment your answer before the reveal...", font=f_opt, fill=(56, 189, 248))
        img.save(q_png)

        q_mp3 = os.path.join(WORK_DIR, f"quiz_q_{q_idx}.mp3")
        spoken_q = f"Prelims Question {q_idx}. {c['quizQ']}. " + ". ".join(opts)
        generate_tts(spoken_q, q_mp3)
        q_dur = get_audio_duration(q_mp3) + 4.5

        q_mp4 = os.path.join(WORK_DIR, f"quiz_seg_q_{q_idx}.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-loop", "1", "-i", q_png, "-i", q_mp3,
            "-t", f"{q_dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", q_mp4
        ], check=True)
        segs.append(q_mp4)

        a_png = os.path.join(WORK_DIR, f"quiz_a_{q_idx}.png")
        img_a = Image.new("RGB", (1920, 1080), (9, 13, 22))
        da = ImageDraw.Draw(img_a)
        da.rounded_rectangle([80, 70, 1840, 1010], radius=28, fill=(15, 35, 28), outline=(74, 222, 128), width=4)
        da.text((130, 115), f"ANSWER & EXPLANATION  ({q_idx}/{len(quiz_cards)})", font=f_badge, fill=(74, 222, 128))
        da.multiline_text(
            (130, 200),
            "\n".join(textwrap.fill(c["quizQ"], width=78).splitlines()[:5]),
            font=f_opt,
            fill=(203, 213, 225),
            spacing=10
        )
        da.multiline_text(
            (130, 480),
            "\n".join(textwrap.fill(c.get("quizA", ""), width=66).splitlines()[:7]),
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

    topics = "\n".join([f"• {c.get('headline', '')}" for c in cards[:12]])
    quiz_lines = "\n\n".join(
        [f"Q{i}. {c['quizQ']}\n" + "\n".join(c.get("quizOptions", []))
         for i, c in enumerate(cards[:5], 1) if c.get("quizQ")]
    )
    body = {
        "snippet": {
            "title": f"UPSC & APPSC Daily Current Affairs + Prelims Quiz | {date_str}",
            "description": (
                f"80-word crisp UPSC CSE & APPSC Group-1 daily revision briefing for {date_str}:\n\n"
                f"{topics}\n\n"
                f"PRELIMS PRACTICE QUIZ (Comment your answers below!):\n\n{quiz_lines}\n\n"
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

    # Fail-fast guard: ensure daily_feed.json matches today's IST date
    today_ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d-%b-%Y")
    if cards[0].get("date") != today_ist:
        raise RuntimeError(
            f"Refusing to render stale video: daily_feed.json is dated {cards[0].get('date')}, expected {today_ist}."
        )

    cards = cards[:12]
    date_str = cards[0].get("date", today_ist)
    segments = []

    for idx, card in enumerate(cards, start=1):
        print(f"Rendering slide {idx}/{len(cards)}: {card.get('headline', '')[:50]}...")
        segments.append(render_segment(card, idx, len(cards)))

    print("Rendering Gemini Prelims Quiz Round...")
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
