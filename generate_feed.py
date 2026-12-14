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
    for model in ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
        try:
            resp = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "temperature": 0.15,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are a senior UPSC CSE & APPSC Group-1 editor writing Inshorts-style cards. "
                                "Every 'summary_80_words' MUST be 75 to 82 words long—dense, factual, self-contained, "
                                "and packed with exact Acts, Articles, numbers, schemes, and historical/geographical facts."
                            )
                        },
                        {"role": "user", "content": prompt}
                    ]
                },
                timeout=40
            )
            if resp.status_code == 200:
                return json.loads(resp.json()["choices"][0]["message"]["content"])
            print(f"Groq {model} HTTP {resp.status_code}: {resp.text[:200]}")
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
    base = os.path.splitext(os.path.basename(filepath))[0]  # e.g., 12-Dec-2026
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(base, fmt)
            return dt.strftime("%d-%b-%Y"), dt
        except ValueError:
            continue
    return base, datetime.min


def parse_article_blocks(filepath: str) -> list[dict]:
    with open(filepath, "r", encoding="utf-8") as f:
        raw = f.read().strip()
    if not raw:
        return []

    blocks = [b.strip() for b in re.split(r"\n\s*---+\s*\n", raw) if b.strip()]
    parsed = []
    for block in blocks:
        lines = [l.strip() for l in block.splitlines() if l.strip()]
        first_line = lines[0]
        card_type = "STATIC" if "[STATIC]" in first_line.upper() else "CA"
        cat_match = re.search(r"\[(CURRENT_AFFAIRS|CA|POLITY|HISTORY|GEOGRAPHY|ECONOMICS|S&T|APPSC|UPSC)\]", first_line, re.I)
        raw_cat = cat_match.group(1).upper() if cat_match else "CURRENT_AFFAIRS"
        category = "CURRENT_AFFAIRS" if raw_cat in ("CA", "CURRENT_AFFAIRS") else raw_cat
        card_type = "CA" if category == "CURRENT_AFFAIRS" else "STATIC"
        
        clean_title = re.sub(r"\[[^\]]+\]", "", first_line).strip()
        body = " ".join(lines[1:]).strip() if len(lines) > 1 else clean_title
        parsed.append({
            "type": card_type,
            "category": category,
            "raw_title": clean_title,
            "raw_body": body,
            "content_hash": make_id(f"{clean_title}::{body}")
        })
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
Convert these {len(uncached)} articles dated {date_label} into Inshorts-style UPSC/APPSC swipe cards.
CRITICAL WORD-COUNT & QUALITY RULES:
- "summary_80_words" MUST be strictly 75 to 82 words (4 dense, complete factual sentences).
- Sentence 1: Core policy, ruling, event, or static concept + exact body/Ministry/ruler.
- Sentence 2: Specific numbers, percentages, constitutional Articles, Acts, or dates.
- Sentence 3: Operational mechanism, geographical/economic impact, or key provisions.
- Sentence 4: Historical milestone or exam-relevant static connection.
- Auto-classify "category" into one of: CA, APPSC, POLITY, HISTORY, GEOGRAPHY, ECONOMICS, S&T.

Return valid JSON:
{{
  "cards": [
    {{
      "index": 1,
      "category": "CA" or "APPSC" or "POLITY" or "HISTORY" or "GEOGRAPHY" or "ECONOMICS" or "S&T",
      "tag": "e.g. GS-II • Polity or Static • History",
      "headline": "Sharp 8-12 word factual headline",
      "summary_80_words": "75-82 word Inshorts-style factual summary",
      "visual_query": "2-3 word concrete Wikimedia photo search query",
      "quizQ": "1 sharp Prelims question testing a fact, Article, or provision from this article",
      "quizA": "Answer: exact answer + brief explanation"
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
            cat = (ai.get("category") or b["category"]).upper()
            vq = ai.get("visual_query") or "Parliament of India"

            cache_key = f"{date_label}:{b['content_hash']}"
            cache[cache_key] = {
                "id": f"{date_label.lower()}-{b['content_hash']}",
                "type": b["type"],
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
                "quizQ": ai.get("quizQ") or f"Prelims Check ({date_label}): Identify the core Article, Act, or institution.",
                "quizA": ai.get("quizA") or f"Full Context: {b['raw_body'][:300]}"
            }

    return [cache[f"{date_label}:{b['content_hash']}"] for b in blocks]


def main():
    os.makedirs("data", exist_ok=True)
    os.makedirs(ARTICLES_DIR, exist_ok=True)

    files = glob.glob(os.path.join(ARTICLES_DIR, "*.txt")) + glob.glob(os.path.join(ARTICLES_DIR, "*.md"))
    if not files:
        print("No files found in articles/ yet. Add a file like articles/12-Dec-2026.txt.")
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
