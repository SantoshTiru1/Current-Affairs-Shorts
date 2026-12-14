import os
import re
import glob
import json
import time
import hashlib
import requests
from datetime import datetime

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
ARTICLES_DIR = "articles"
CACHE_FILE = "data/processed_cache.json"
TARGET_MIN_WORDS = 70
TARGET_MAX_WORDS = 85  # Crisp ~80-word Inshorts editorial length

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


def fetch_card_image(query: str) -> str:
    headers = {"User-Agent": "UPSC-APPSC-Shorts/1.0 (https://github.com/SantoshTiru1/Current-Affairs-Shorts)"}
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
                "iiurlwidth": 900,
                "format": "json"
            },
            timeout=10
        )
        if r.status_code == 200:
            pages = r.json().get("query", {}).get("pages", {})
            for page in sorted(pages.values(), key=lambda x: x.get("index", 99)):
                info = page.get("imageinfo", [{}])[0]
                url = info.get("thumburl") or info.get("url", "")
                if url.lower().endswith((".jpg", ".jpeg", ".png")):
                    return url
    except Exception:
        pass
    return ""




def call_groq_json(prompt: str):
    if not GROQ_API_KEY:
        print("GROQ_API_KEY not set; using deterministic 80-word trimmer.")
        return None
    for model in ["llama-3.1-8b-instant", "openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
        try:
            resp = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "temperature": 0.15,
                    "max_tokens": 3500,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are a senior UPSC CSE & APPSC Group-1 editor writing Inshorts-style cards. "
                                "Output ONLY raw valid JSON starting with { and ending with }. No markdown fences, no commentary. "
                                "Every 'summary_80_words' MUST be 75 to 82 words long—dense, factual, self-contained, "
                                "and packed with exact Acts, Articles, numbers, schemes, and historical/geographical facts."
                            )
                        },
                        {"role": "user", "content": prompt}
                    ]
                },
                timeout=45
            )
            if resp.status_code == 200:
                raw_content = resp.json()["choices"][0]["message"]["content"]
                # Strip markdown fences or reasoning tags if present and extract JSON object
                cleaned = re.sub(r"<think>.*?</think>", "", raw_content, flags=re.S).strip()
                match = re.search(r"\{.*\}", cleaned, flags=re.S)
                if match:
                    return json.loads(match.group(0))
                print(f"Groq {model} returned non-JSON text: {cleaned[:200]}")
            else:
                print(f"Groq {model} HTTP {resp.status_code}: {resp.text[:250]}")
        except Exception as e:
            print(f"Groq {model} error:", e)
            time.sleep(1)
    return None



def enforce_80_words(text: str) -> str:
    words = re.sub(r"\s+", " ", text).strip().split()
    if len(words) <= TARGET_MAX_WORDS:
        return " ".join(words)
    return " ".join(words[:80]).rstrip(",;:") + "."


def parse_date_from_filename(filepath: str) -> tuple[str, datetime]:
    base = os.path.splitext(os.path.basename(filepath))[0]  # e.g., 14-Dec-2026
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

    # Mode A: Explicit --- separators with optional [CATEGORY] tag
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
            has_explicit_cat = bool(cat_match)
            category = normalize_category(cat_match.group(1)) if cat_match else "CURRENT_AFFAIRS"
            card_type = "CA" if category == "CURRENT_AFFAIRS" else "STATIC"

            clean_title = re.sub(r"\[[^\]]+\]", "", first_line).strip()
            body = " ".join(lines[1:]).strip() if len(lines) > 1 else clean_title
            parsed.append({
                "type": card_type,
                "category": category,
                "has_explicit_cat": has_explicit_cat,
                "raw_title": clean_title,
                "raw_body": body,
                "content_hash": make_id(f"{category}::{clean_title}::{body}")
            })
        return parsed

    # Mode B: Numbered sections (e.g., "1. POLITY") + numbered articles (e.g., "1. Article 21 – Right to Fair Trial")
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
                "has_explicit_cat": True,
                "raw_title": current_title,
                "raw_body": body_txt,
                "content_hash": make_id(f"{current_cat}::{current_title}::{body_txt}")
            })

    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"\d{1,2}-[A-Za-z]{3}-\d{4}", s):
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


def process_dated_file(filepath: str, cache: dict) -> list[dict]:
    date_label, _ = parse_date_from_filename(filepath)
    blocks = parse_article_blocks(filepath)
    if not blocks:
        return []

    uncached = [(idx, b) for idx, b in enumerate(blocks, start=1) if f"{date_label}:{b['content_hash']}" not in cache]

    if uncached:
        numbered = "\n\n".join(
            [f"[{idx}] Type: {b['type']} | Category: {b['category']} | Title: {b['raw_title']} | Content: {b['raw_body'][:2200]}"
             for idx, b in uncached]
        )


        prompt = f"""
Convert these {len(uncached)} articles dated {date_label} into Inshorts-style UPSC CSE & APPSC Group-1 swipe cards.

CRITICAL RULES:
1. "summary_80_words": Strictly 75 to 82 words (4 dense, complete factual sentences packed with exact Articles, Acts, numbers, schemes, and historical/geographical facts).
2. "quizQ" & "quizOptions": Write 1 sharp, self-contained UPSC/APPSC Prelims MCQ strictly testing a SPECIFIC fact, Article, Act, year, or provision explicitly mentioned in THAT article (never write generic filler questions). Include 4 concise options (A, B, C, D).
3. "quizA": State the exact correct option letter + 1-sentence factual explanation grounded in the article.
4. Keep the assigned Category unless unlabelled, in which case choose one of: CURRENT_AFFAIRS, APPSC, POLITY, HISTORY, GEOGRAPHY, ECONOMICS, S&T.

Return ONLY valid JSON:
{{
  "cards": [
    {{
      "index": 1,
      "category": "POLITY",
      "tag": "Static • Polity",
      "headline": "Sharp 8-12 word factual headline",
      "summary_80_words": "75-82 word Inshorts-style factual summary",
      "visual_query": "2-3 word concrete Wikimedia photo search query",
      "quizQ": "Specific Prelims question based strictly on this article's facts",
      "quizOptions": ["A) ...", "B) ...", "C) ...", "D) ..."],
      "quizA": "Correct: B) ... — brief factual explanation."
    }}
  ]
}}

Articles:
{numbered}
"""
        ai_res = call_groq_json(prompt)
        ai_map = {item.get("index"): item for item in ai_res.get("cards", [])} if ai_res else {}

        for idx, b in uncached:
            ai = ai_map.get(idx, {})
            headline = ai.get("headline") or b["raw_title"][:95]
            summary_80 = enforce_80_words(ai.get("summary_80_words") or b["raw_body"])
            cat = b["category"] if b["has_explicit_cat"] else normalize_category(ai.get("category") or b["category"])
            card_type = "CA" if cat == "CURRENT_AFFAIRS" else "STATIC"
            vq = ai.get("visual_query") or "Parliament of India"

            # Build context-grounded fallback question from the first factual sentence if AI ever rate-limits
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", b["raw_body"]) if len(s.strip()) > 30]
            fact_cue = sentences[0] if sentences else b["raw_title"]

            cache_key = f"{date_label}:{b['content_hash']}"
            cache[cache_key] = {
                "id": f"{date_label.lower()}-{b['content_hash']}",
                "type": card_type,
                "category": cat,
                "tag": ai.get("tag") or f"{cat} • {date_label}",
                "date": date_label,
                "headline": headline,
                "summary": summary_80,
                "word_count": len(summary_80.split()),
                "visual_query": vq,
                "image_url": fetch_card_image(vq),
                "source": f"Daily Brief ({date_label})",
                "url": f"https://github.com/SantoshTiru1/Current-Affairs-Shorts/blob/main/articles/{os.path.basename(filepath)}",
                "quizQ": ai.get("quizQ") or f"With reference to {b['raw_title']}, verify the key constitutional/statutory provision.",
                "quizOptions": ai.get("quizOptions") or [],
                "quizA": ai.get("quizA") or f"Key Fact: {fact_cue[:240]}"
            }

    return [cache[f"{date_label}:{b['content_hash']}"] for b in blocks]


def main():
    os.makedirs("data", exist_ok=True)
    os.makedirs(ARTICLES_DIR, exist_ok=True)

    files = glob.glob(os.path.join(ARTICLES_DIR, "*.txt")) + glob.glob(os.path.join(ARTICLES_DIR, "*.md"))
    if not files:
        with open("data/daily_feed.json", "w", encoding="utf-8") as f:
            json.dump([], f)
        with open("data/archive_feed.json", "w", encoding="utf-8") as f:
            json.dump([], f)
        print("No files found in articles/ yet. Reset daily_feed.json and archive_feed.json to [].")
        return

    # Sort newest date first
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

    print(f"Latest ({os.path.basename(files[0])}): {len(latest_cards)} cards | Full History: {len(all_history_cards)} cards across {len(files)} dates.")


if __name__ == "__main__":
    main()
