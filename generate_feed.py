import os
import re
import glob
import json
import time
import hashlib
import requests
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
NOW_IST = datetime.now(IST)
TODAY_LABEL = NOW_IST.strftime("%d-%b-%Y")       # e.g., 15-Dec-2026
TODAY_LONG = NOW_IST.strftime("%B %d, %Y")      # e.g., December 15, 2026

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
ARCHIVE_FILE = "data/archive_feed.json"
DAILY_FILE = "data/daily_feed.json"
YT_QUIZ_EXPORT = "data/youtube_community_quizzes.txt"

SUBJECTS = [
    ("POLITY", "Polity & Governance (Constitutional bodies, Supreme Court rulings, Parliament, Bills, Federalism, Welfare Schemes)"),
    ("ECONOMICS", "Indian Economy (RBI Monetary Policy, Fiscal Policy, Inflation, Trade Agreements, Infrastructure, Agriculture)"),
    ("GEOGRAPHY", "Geography & Environment (Climate, Biodiversity, National Parks, Rivers, Disasters, Critical Minerals, Mapping)"),
    ("HISTORY", "History, Art & Culture (Archaeological discoveries, Heritage sites, GI tags, Historical anniversaries, Personalities in news)"),
    ("S&T", "Science & Technology (ISRO space missions, Defence tech, Biotechnology, AI/Quantum computing, Health & Diseases)"),
    ("CURRENT_AFFAIRS", "International Relations & APPSC/National Updates (Bilateral summits, Multilateral groupings, Defence exercises, Andhra Pradesh governance)")
]


def make_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:12]


def enforce_80_words(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    words = clean.split()
    if 70 <= len(words) <= 85:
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
    res = " ".join(out)
    if len(res.split()) > 85:
        res = " ".join(res.split()[:80]).rstrip(",;:") + "."
    return res


def call_gemini_grounded_json(prompt: str) -> dict:
    """Calls Gemini Flash with live Google Search Grounding enabled to fetch real-time UPSC news."""
    if not GEMINI_API_KEY:
        print("ERROR: GEMINI_API_KEY is missing in GitHub Secrets!")
        return {}

    # gemini-3.5-flash-lite is the active 2026 replacement for gemini-2.5-flash; gemini-3.8-flash is fallback
    for model in ["gemini-3.5-flash-lite", "gemini-3.8-flash"]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {
                    "temperature": 0.15
                }
            }
            r = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=60)
            if r.status_code == 200:
                candidates = r.json().get("candidates", [])
                if not candidates:
                    continue
                parts = candidates[0].get("content", {}).get("parts", [])
                full_text = "".join(p.get("text", "") for p in parts).strip()
                # Extract JSON object cleanly (Google Search Grounding responses do not use responseMimeType=application/json)
                match = re.search(r"\{.*\}", full_text, flags=re.S)
                if match:
                    return json.loads(match.group(0))
                print(f"{model} returned non-JSON response: {full_text[:250]}")
            else:
                print(f"{model} HTTP {r.status_code}: {r.text[:250]}")
        except Exception as e:
            print(f"{model} exception:", e)
            time.sleep(1.5)
    return {}


def fetch_daily_upsc_cards() -> list[dict]:
    """Fetches 2 verified UPSC-standard current affairs cards per subject (12 cards total) using Google Search Grounding."""
    subject_spec = "\n".join([f"- {code}: {desc}" for code, desc in SUBJECTS])

    prompt = f"""
Today's date is {TODAY_LONG} ({TODAY_LABEL}).
Use Google Search to find the most important, verified Indian and global current affairs from the last 24 to 48 hours relevant to UPSC Civil Services Prelims/Mains and APPSC Group-1.
Strictly avoid coaching-site promos, exam calendars, or unverified rumors. Rely on PIB, The Hindu, Indian Express, RBI, Supreme Court, ISRO, and official releases.

Generate **12 cards total** — **exactly 2 distinct topics for each of the 6 categories** below:
{subject_spec}

STRICT EDITORIAL RULES FOR EVERY CARD:
1. "headline": Sharp 8–12 word factual news headline.
2. "summary_80_words": **STRICTLY 75 to 82 words** (4 complete, dense factual sentences in Inshorts style):
   - Sentence 1: Core event/policy/ruling + exact Ministry, Court, or institution.
   - Sentence 2: Specific numbers, percentages, constitutional Articles, Acts, or treaty clauses.
   - Sentence 3: Operational mechanism, geographical/economic significance, or static link.
   - Sentence 4: Key background milestone or broader impact.
3. "quizQ": A genuine, exam-standard UPSC Prelims MCQ testing a specific fact, Article, or provision from that news item. Prefer multi-statement format ("Consider the following statements:\\n1. ...\\n2. ...\\nWhich of the statements given above is/are correct?").
4. "quizOptions": Exactly 4 options: ["A) 1 only", "B) 2 only", "C) Both 1 and 2", "D) Neither 1 nor 2"] (or 4 concise factual options).
5. "quizA": Exact correct option + 1-sentence authoritative explanation.

Output ONLY raw valid JSON (no markdown fences):
{{
  "cards": [
    {{
      "category": "POLITY",
      "tag": "Current Affairs • Polity",
      "headline": "...",
      "summary_80_words": "...",
      "source_name": "e.g. PIB / The Hindu",
      "source_url": "https://...",
      "quizQ": "...",
      "quizOptions": ["A) ...", "B) ...", "C) ...", "D) ..."],
      "quizA": "Correct: B) ... — explanation."
    }}
  ]
}}
"""
    data = call_gemini_grounded_json(prompt)
    raw_cards = data.get("cards", [])
    final_cards = []

    for c in raw_cards:
        cat = (c.get("category") or "CURRENT_AFFAIRS").strip().upper()
        if cat not in {"POLITY", "ECONOMICS", "GEOGRAPHY", "HISTORY", "S&T", "CURRENT_AFFAIRS", "APPSC"}:
            cat = "CURRENT_AFFAIRS"

        headline = (c.get("headline") or "").strip()
        summary = enforce_80_words(c.get("summary_80_words") or "")
        if not headline or not summary:
            continue

        card_id = f"{TODAY_LABEL.lower()}-{make_id(cat + headline)}"
        final_cards.append({
            "id": card_id,
            "type": "CA" if cat == "CURRENT_AFFAIRS" else "STATIC",
            "category": cat,
            "tag": c.get("tag") or f"{cat.replace('_', ' ')} • {TODAY_LABEL}",
            "date": TODAY_LABEL,
            "headline": headline,
            "summary": summary,
            "word_count": len(summary.split()),
            "image_url": "",
            "source": c.get("source_name") or f"Daily UPSC Brief ({TODAY_LABEL})",
            "url": c.get("source_url") or "https://pib.gov.in",
            "quizQ": (c.get("quizQ") or "").strip(),
            "quizOptions": (c.get("quizOptions") or [])[:4],
            "quizA": (c.get("quizA") or "").strip()
        })

    return final_cards


def export_youtube_community_quizzes(cards: list[dict]):
    """Saves ready-to-paste YouTube Community Tab Quiz blocks formatted to YouTube's character limits."""
    lines = [
        f"YOUTUBE COMMUNITY TAB QUIZZES — @CurrentAffairsDailyPSC ({TODAY_LABEL})",
        "Copy-paste any quiz below into YouTube Studio / Channel -> Posts -> Quiz:\n",
        "=" * 72
    ]
    for i, c in enumerate(cards, start=1):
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


def main():
    os.makedirs("data", exist_ok=True)

    today_cards = fetch_daily_upsc_cards()
    if not today_cards:
        print("No cards generated today; keeping existing archive intact.")
        return

    # Save today's cards for daily YouTube briefing video
    with open(DAILY_FILE, "w", encoding="utf-8") as f:
        json.dump(today_cards, f, indent=2, ensure_ascii=False)

    # Load full historical archive and prepend today's cards (preserving all previous dates)
    existing_archive = []
    if os.path.exists(ARCHIVE_FILE) and os.path.getsize(ARCHIVE_FILE) > 5:
        try:
            with open(ARCHIVE_FILE, "r", encoding="utf-8") as f:
                existing_archive = json.load(f)
        except Exception:
            existing_archive = []

    # Replace only today's date entries if re-run on the same day, keeping all past dates untouched
    past_cards = [item for item in existing_archive if item.get("date") != TODAY_LABEL]
    merged_archive = today_cards + past_cards

    with open(ARCHIVE_FILE, "w", encoding="utf-8") as f:
        json.dump(merged_archive[:2500], f, indent=2, ensure_ascii=False)

    export_youtube_community_quizzes(today_cards)
    print(f"Generated {len(today_cards)} grounded UPSC cards for {TODAY_LABEL} (Total Archive: {len(merged_archive)}).")


if __name__ == "__main__":
    main()
