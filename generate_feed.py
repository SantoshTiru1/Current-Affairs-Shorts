import os
import re
import glob
import json
import time
import hashlib
import requests
from datetime import datetime

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1:8b")

ARTICLES_DIR = "articles"
CACHE_FILE = "data/processed_cache.json"
YT_QUIZ_EXPORT = "data/youtube_community_quizzes.txt"

SECTION_MAP = {
    "POLITY": "POLITY",
    "HISTORY": "HISTORY",
    "GEOGRAPHY": "GEOGRAPHY",
    "ECONOMY": "ECONOMICS",
    "ECONOMICS": "ECONOMICS",
    "SCIENCE & TECHNOLOGY": "S&T",
    "SCIENCE AND TECHNOLOGY": "S&T",
    "S&T": "S&T",
    "INTERNATIONAL RELATIONS": "CURRENT_AFFAIRS",
    "CURRENT AFFAIRS": "CURRENT_AFFAIRS",
    "APPSC": "APPSC"
}


def make_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:12]


def sentence_trim_80_words(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    words = clean.split()
    if 68 <= len(words) <= 86:
        return clean
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean) if s.strip()]
    out, total = [], 0
    for s in sentences:
        w = len(s.split())
        if total + w <= 83 or not out:
            out.append(s)
            total += w
        else:
            break
    result = " ".join(out)
    if len(result.split()) > 85:
        result = " ".join(result.split()[:80]).rstrip(",;:") + "."
    return result


def generate_card_with_gemini(category: str, title: str, body: str) -> dict:
    """Uses Gemini 2.5 Flash (free tier) to produce an 80-word summary AND a serious UPSC/APPSC Prelims MCQ."""
    prompt = f"""
You are a senior UPSC CSE & APPSC Group-1 faculty member. Given the study article below, produce:
1. "summary_80_words": Strictly 76 to 82 words (4 complete, fact-dense sentences keeping every constitutional Article, Act, year, percentage, and institution). If the input is already 72-84 words and well-written, keep its core facts intact at ~80 words.
2. "quizQ": A genuine, exam-standard UPSC/APPSC Prelims multiple-choice question testing a specific constitutional, statutory, historical, geographical, economic, or scientific fact from the article. Prefer statement-based ("Consider the following statements: 1... 2...") or direct conceptual Prelims framing—never trivial or generic filler.
3. "quizOptions": Exactly 4 concise options formatted as ["A) ...", "B) ...", "C) ...", "D) ..."].
4. "quizA": Exact correct option + 1-sentence authoritative explanation (e.g., "Correct: B) 2 only — Article 21 fair trial rights apply to both victims and accused.").

Return ONLY valid JSON:
{{
  "summary_80_words": "...",
  "quizQ": "...",
  "quizOptions": ["A) ...", "B) ...", "C) ...", "D) ..."],
  "quizA": "..."
}}

Subject: {category}
Title: {title}
Article: {body[:2600]}
"""
    # 1. Try Google AI Studio (Gemini 2.5 Flash)
    if GEMINI_API_KEY:
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}",
                headers={"Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.15,
                        "responseMimeType": "application/json"
                    }
                },
                timeout=35
            )
            if r.status_code == 200:
                raw_txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                data = json.loads(raw_txt)
                if data.get("summary_80_words") and data.get("quizQ"):
                    return data
            else:
                print(f"Gemini HTTP {r.status_code}: {r.text[:220]}")
        except Exception as e:
            print("Gemini API exception:", e)

    # 2. Try local Ollama (llama3.1:8b) if running locally on Windows
    try:
        r = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "options": {"temperature": 0.15}
            },
            timeout=30
        )
        if r.status_code == 200:
            data = json.loads(r.json().get("response", "{}"))
            if data.get("summary_80_words") and data.get("quizQ"):
                return data
    except Exception:
        pass

    return {}


def parse_date_from_filename(filepath: str) -> tuple[str, datetime]:
    base = os.path.splitext(os.path.basename(filepath))[0]
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(base, fmt)
            return dt.strftime("%d-%b-%Y"), dt
        except ValueError:
            continue
    return base, datetime.min


def normalize_category(raw_cat: str) -> str:
    c = raw_cat.strip().upper()
    if c in ("CA", "CURRENT_AFFAIRS", "UPSC", "INTERNATIONAL RELATIONS"):
        return "CURRENT_AFFAIRS"
    if c in ("ECONOMY", "ECONOMICS"):
        return "ECONOMICS"
    return c


def parse_article_blocks(filepath: str) -> list[dict]:
    with open(filepath, "r", encoding="utf-8") as f:
        raw = f.read().strip()
    if not raw:
        return []

    if re.search(r"\n\s*---+\s*\n", raw):
        blocks = [b.strip() for b in re.split(r"\n\s*---+\s*\n", raw) if b.strip()]
        parsed = []
        for block in blocks:
            lines = [l.strip() for l in block.splitlines() if l.strip()]
            first_line = lines[0]
            cat_match = re.search(
                r"\[(CURRENT_AFFAIRS|CA|POLITY|HISTORY|GEOGRAPHY|ECONOMICS|ECONOMY|S&T|APPSC|UPSC)\]",
                first_line,
                re.I
            )
            category = normalize_category(cat_match.group(1)) if cat_match else "CURRENT_AFFAIRS"
            card_type = "CA" if category == "CURRENT_AFFAIRS" else "STATIC"
            clean_title = re.sub(r"\[[^\]]+\]", "", first_line).strip()
            body = " ".join(lines[1:]).strip() if len(lines) > 1 else clean_title
            parsed.append({
                "type": card_type,
                "category": category,
                "raw_title": clean_title,
                "raw_body": body,
                "content_hash": make_id(f"{category}::{clean_title}::{body}")
            })
        return parsed

    parsed = []
    current_cat = "CURRENT_AFFAIRS"
    current_title = ""
    current_body = []

    def flush():
        if current_title and current_body:
            body_txt = " ".join(current_body).strip()
            card_type = "CA" if current_cat == "CURRENT_AFFAIRS" else "STATIC"
            parsed.append({
                "type": card_type,
                "category": current_cat,
                "raw_title": current_title,
                "raw_body": body_txt,
                "content_hash": make_id(f"{current_cat}::{current_title}::{body_txt}")
            })

    for line in raw.splitlines():
        s = line.strip()
        if not s or re.fullmatch(r"\d{1,2}-[A-Za-z]{3}-\d{4}", s):
            continue
        sec_m = re.match(r"^\d+\.\s*([A-Z &]+)$", s)
        if sec_m and sec_m.group(1).strip() in SECTION_MAP:
            flush()
            current_title, current_body = "", []
            current_cat = SECTION_MAP[sec_m.group(1).strip()]
            continue
        art_m = re.match(r"^\d+\.\s+(.+)$", s)
        if art_m and len(s) < 120:
            flush()
            current_title = art_m.group(1).strip()
            current_body = []
            continue
        current_body.append(s)

    flush()
    return parsed


def load_cache() -> dict:
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_cache(cache: dict):
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2, ensure_ascii=False)


def export_youtube_community_quizzes(latest_cards: list[dict]):
    """Saves ready-to-paste YouTube Community Tab Quiz blocks formatted to YouTube's character limits."""
    lines = [
        f"YOUTUBE COMMUNITY TAB QUIZZES — @CurrentAffairsDailyPSC ({latest_cards[0].get('date', '') if latest_cards else ''})",
        "Note: YouTube Data API v3 does not allow automated Community Quiz posting; copy-paste any quiz below into Posts -> Quiz.\n",
        "=" * 72
    ]
    for i, c in enumerate(latest_cards, start=1):
        if not c.get("quizQ"):
            continue
        q_short = c["quizQ"].replace("\n", " ")[:245]
        opts = [re.sub(r"^[A-Da-d][\)\.]\s*", "", o)[:78] for o in (c.get("quizOptions") or [])[:4]]
        lines.append(f"\nQUIZ #{i} [{c.get('category', '')} — {c.get('headline', '')}]")
        lines.append(f"Question (max 250 chars): {q_short}")
        for idx, opt in enumerate(opts, start=1):
            lines.append(f"  Option {idx}: {opt}")
        lines.append(f"Explanation (shown after voting): {c.get('quizA', '')[:300]}")
        lines.append("-" * 72)

    with open(YT_QUIZ_EXPORT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def process_dated_file(filepath: str, cache: dict) -> list[dict]:
    date_label, _ = parse_date_from_filename(filepath)
    blocks = parse_article_blocks(filepath)
    if not blocks:
        return []

    cards = []
    for b in blocks:
        cache_key = f"{date_label}:{b['content_hash']}"
        if cache_key not in cache:
            ai = generate_card_with_gemini(b["category"], b["raw_title"], b["raw_body"])
            summary_80 = sentence_trim_80_words(ai.get("summary_80_words") or b["raw_body"])
            cache[cache_key] = {
                "id": f"{date_label.lower()}-{b['content_hash']}",
                "type": b["type"],
                "category": b["category"],
                "tag": f"{b['category'].replace('_', ' ')} • {date_label}",
                "date": date_label,
                "headline": b["raw_title"],
                "summary": summary_80,
                "word_count": len(summary_80.split()),
                "image_url": "",
                "source": f"Daily Brief ({date_label})",
                "url": f"https://github.com/SantoshTiru1/Current-Affairs-Shorts/blob/main/articles/{os.path.basename(filepath)}",
                "quizQ": ai.get("quizQ", ""),
                "quizOptions": ai.get("quizOptions", []),
                "quizA": ai.get("quizA", "")
            }
            if GEMINI_API_KEY:
                time.sleep(1.5)  # Respect free-tier RPM smoothly

        cards.append(cache[cache_key])

    return cards


def main():
    os.makedirs("data", exist_ok=True)
    os.makedirs(ARTICLES_DIR, exist_ok=True)

    files = glob.glob(os.path.join(ARTICLES_DIR, "*.txt")) + glob.glob(os.path.join(ARTICLES_DIR, "*.md"))
    if not files:
        with open("data/daily_feed.json", "w", encoding="utf-8") as f:
            json.dump([], f)
        with open("data/archive_feed.json", "w", encoding="utf-8") as f:
            json.dump([], f)
        print("No files in articles/ yet. Reset feeds to [].")
        return

    files.sort(key=lambda p: parse_date_from_filename(p)[1], reverse=True)
    cache = load_cache()

    latest_cards = process_dated_file(files[0], cache)
    all_history_cards = []
    for fp in files:
        all_history_cards.extend(process_dated_file(fp, cache))

    save_cache(cache)

    with open("data/daily_feed.json", "w", encoding="utf-8") as f:
        json.dump(latest_cards, f, indent=2, ensure_ascii=False)

    with open("data/archive_feed.json", "w", encoding="utf-8") as f:
        json.dump(all_history_cards, f, indent=2, ensure_ascii=False)

    export_youtube_community_quizzes(latest_cards)
    print(f"Latest ({os.path.basename(files[0])}): {len(latest_cards)} cards | Archive: {len(all_history_cards)} cards.")


if __name__ == "__main__":
    main()
