import os
import re
import sys
import json
import time
import hashlib
import requests
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
NOW_IST = datetime.now(IST)
TODAY_LABEL = NOW_IST.strftime("%d-%b-%Y")       # e.g., 16-Dec-2026
TODAY_LONG = NOW_IST.strftime("%B %d, %Y")      # e.g., December 16, 2026

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()

ARCHIVE_FILE = "data/archive_feed.json"
DAILY_FILE = "data/daily_feed.json"
YT_QUIZ_EXPORT = "data/youtube_community_quizzes.txt"

RSS_FEEDS = [
    ("PIB India (Official)", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3"),
    ("PIB Releases Mirror", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=1"),
    ("RBI Press Releases", "https://rbi.org.in/pressreleases_rss.xml"),
    ("RBI Notifications", "https://rbi.org.in/notifications_rss.xml"),
    ("ISRO MOSDAC", "https://mosdac.gov.in/isrocast.xml"),
    ("The Hindu National", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("The Hindu Economy", "https://www.thehindu.com/business/Economy/feeder/default.rss"),
    ("The Hindu Sci-Tech", "https://www.thehindu.com/sci-tech/feeder/default.rss"),
    ("Indian Express Explained", "https://indianexpress.com/section/explained/feed/"),
]


def make_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:12]


def clean_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", text).strip()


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


def fetch_govt_web_updates(headers: dict) -> list[dict]:
    extra = []
    try:
        r = requests.get("https://www.isro.gov.in/recent_updates.html", headers=headers, timeout=15)
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.select("a[href]")[:25]:
                txt = clean_html(a.get_text())
                href = a.get("href", "").strip()
                if len(txt) > 28 and not href.startswith("#"):
                    full_url = href if href.startswith("http") else f"https://www.isro.gov.in/{href.lstrip('/')}"
                    extra.append({"source": "ISRO Official", "title": txt, "summary": txt, "url": full_url})
                    if len(extra) >= 4:
                        break
    except Exception as e:
        print("ISRO fetch note:", e)

    try:
        r = requests.get("https://prsindia.org/", headers=headers, timeout=15)
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "html.parser")
            prs_count = 0
            for a in soup.select("h2 a, h3 a, .views-field-title a")[:20]:
                txt = clean_html(a.get_text())
                href = a.get("href", "").strip()
                if len(txt) > 22:
                    full_url = href if href.startswith("http") else f"https://prsindia.org{href}"
                    extra.append({"source": "PRS Legislative Research", "title": txt, "summary": txt, "url": full_url})
                    prs_count += 1
                    if prs_count >= 5:
                        break
    except Exception as e:
        print("PRS fetch note:", e)

    return extra


def fetch_latest_official_items() -> list[dict]:
    headers = {"User-Agent": "Mozilla/5.0 (UPSC-APPSC-Shorts/1.0)"}
    cutoff = NOW_IST - timedelta(hours=36)
    items = []
    seen_titles = set()

    for source_name, feed_url in RSS_FEEDS:
        try:
            r = requests.get(feed_url, headers=headers, timeout=15)
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.content)
            for elem in root.findall(".//item")[:12]:
                title = clean_html(elem.findtext("title"))
                link = (elem.findtext("link") or "").strip()
                desc = clean_html(elem.findtext("description"))
                pub_raw = elem.findtext("pubDate") or ""

                if not title or title.lower() in seen_titles:
                    continue

                is_recent = True
                if pub_raw:
                    try:
                        pub_dt = parsedate_to_datetime(pub_raw)
                        if pub_dt.tzinfo is None:
                            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                        if pub_dt < cutoff:
                            is_recent = False
                    except Exception:
                        pass

                if not is_recent:
                    continue

                seen_titles.add(title.lower())
                items.append({
                    "source": source_name,
                    "title": title,
                    "summary": desc[:350],
                    "url": link
                })
        except Exception as e:
            print(f"RSS fetch note ({source_name}):", e)

    for g in fetch_govt_web_updates(headers):
        if g["title"].lower() not in seen_titles:
            seen_titles.add(g["title"].lower())
            items.append(g)

    print(f"Fetched {len(items)} verified items (PIB/RBI/ISRO/PRS + Dailies) for {TODAY_LABEL}.")
    return items


def call_free_llm_json(prompt: str) -> dict:
    """Calls Gemini Flash (with 503 retry backoff) and falls back to Groq GPT-OSS with reasoning_effort='low'."""
    last_err = ""

    # 1. Gemini Flash with exponential backoff for transient 503 demand spikes
    if GEMINI_API_KEY:
        for model in ["gemini-3.5-flash-lite", "gemini-3.8-flash"]:
            for attempt, delay in enumerate([2, 6], start=1):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
                payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.15,
                        "responseMimeType": "application/json"
                    }
                }
                try:
                    r = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=60)
                    if r.status_code == 200:
                        parts = r.json()["candidates"][0]["content"]["parts"]
                        text = "".join(p.get("text", "") for p in parts).strip()
                        match = re.search(r"\{.*\}", text, flags=re.S)
                        if match:
                            print(f"LLM succeeded via Gemini ({model}, attempt {attempt}).")
                            return json.loads(match.group(0))
                    last_err = f"Gemini {model} HTTP {r.status_code}: {r.text[:200]}"
                    print(last_err)
                except Exception as e:
                    last_err = f"Gemini {model} exception: {e}"
                    print(last_err)
                time.sleep(delay)

    # 2. Groq GPT-OSS fallback with reasoning_effort="low" & high completion budget so content is never empty
    if GROQ_API_KEY:
        for model in ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
            try:
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "temperature": 0.15,
                        "reasoning_effort": "low",
                        "max_completion_tokens": 8192,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {
                                "role": "system",
                                "content": "You are a JSON generator. Output ONLY a valid JSON object matching the requested schema."
                            },
                            {"role": "user", "content": prompt}
                        ]
                    },
                    timeout=75
                )
                if r.status_code == 200:
                    msg = r.json()["choices"][0]["message"]
                    raw_text = (msg.get("content") or "").strip()
                    match = re.search(r"\{.*\}", raw_text, flags=re.S)
                    if match:
                        print(f"LLM succeeded via Groq ({model}).")
                        return json.loads(match.group(0))
                    last_err = f"Groq {model} returned empty content (finish_reason={r.json()['choices'][0].get('finish_reason')})"
                else:
                    last_err = f"Groq {model} HTTP {r.status_code}: {r.text[:220]}"
                print(last_err)
            except Exception as e:
                last_err = f"Groq {model} exception: {e}"
                print(last_err)
            time.sleep(2.0)

    raise RuntimeError(f"All free LLM endpoints failed. Last error: {last_err}")


def build_daily_upsc_cards(feed_items: list[dict]) -> list[dict]:
    digest = "\n".join(
        [f"[{i}] ({it['source']}) {it['title']} — {it['summary']} | URL: {it['url']}"
         for i, it in enumerate(feed_items[:36], start=1)]
    )

    prompt = f"""
You are a senior UPSC CSE & APPSC Group-1 faculty editor.
Today's date is {TODAY_LONG} ({TODAY_LABEL}).
Prioritize official government releases (PIB India, RBI, ISRO, PRS Legislative Research) first, followed by high-yield national news.
Select the 12 most exam-relevant topics and classify them across these 6 subjects (aim for 2 cards per subject):
- POLITY
- ECONOMICS
- GEOGRAPHY
- HISTORY
- S&T
- CURRENT_AFFAIRS

STRICT EDITORIAL RULES:
1. "category": Must be one of: "POLITY", "ECONOMICS", "GEOGRAPHY", "HISTORY", "S&T", "CURRENT_AFFAIRS".
2. "tag": e.g. "Polity • {TODAY_LABEL}", "Economics • {TODAY_LABEL}", "Geography • {TODAY_LABEL}", "History • {TODAY_LABEL}", "S&T • {TODAY_LABEL}", or "Current Affairs • {TODAY_LABEL}".
3. "headline": Sharp 8–12 word factual news headline.
4. "summary_80_words": **STRICTLY 75 to 82 words** (4 complete, information-dense factual sentences in Inshorts style):
   - Sentence 1: Core event/policy/ruling + exact Ministry, RBI, ISRO, Court, or institution.
   - Sentence 2: Specific numbers, percentages, constitutional Articles, Acts, or dates.
   - Sentence 3: Operational mechanism, geographical/economic impact, or static linkage.
   - Sentence 4: Broader strategic, historical, or exam significance.
5. "quizQ": A genuine UPSC Prelims standard MCQ testing a specific fact, Article, or provision from that news item. Prefer multi-statement format ("Consider the following statements:\\n1. ...\\n2. ...\\nWhich of the statements given above is/are correct?").
6. "quizOptions": Exactly 4 options: ["A) 1 only", "B) 2 only", "C) Both 1 and 2", "D) Neither 1 nor 2"] (or 4 concise factual options).
7. "quizA": Exact correct option + 1-sentence authoritative explanation.

Return ONLY valid JSON:
{{
  "cards": [
    {{
      "category": "POLITY",
      "tag": "Polity • {TODAY_LABEL}",
      "headline": "...",
      "summary_80_words": "...",
      "source_name": "PIB India (Official)",
      "source_url": "https://...",
      "quizQ": "...",
      "quizOptions": ["A) ...", "B) ...", "C) ...", "D) ..."],
      "quizA": "Correct: B) ... — explanation."
    }}
  ]
}}

Verified Feed Items for {TODAY_LABEL}:
{digest}
"""
    parsed = call_free_llm_json(prompt)
    raw_cards = parsed.get("cards", [])
    final_cards = []

    for c in raw_cards:
        cat = (c.get("category") or "CURRENT_AFFAIRS").strip().upper()
        if cat not in {"POLITY", "ECONOMICS", "GEOGRAPHY", "HISTORY", "S&T", "CURRENT_AFFAIRS", "APPSC"}:
            cat = "CURRENT_AFFAIRS"

        headline = (c.get("headline") or "").strip()
        summary = enforce_80_words(c.get("summary_80_words") or "")
        if not headline or not summary:
            continue

        final_cards.append({
            "id": f"{TODAY_LABEL.lower()}-{make_id(cat + headline)}",
            "type": "CA" if cat == "CURRENT_AFFAIRS" else "STATIC",
            "category": cat,
            "tag": c.get("tag") or f"{cat.replace('_', ' ')} • {TODAY_LABEL}",
            "date": TODAY_LABEL,
            "headline": headline,
            "summary": summary,
            "word_count": len(summary.split()),
            "image_url": "",
            "source": c.get("source_name") or f"PIB / Official Brief ({TODAY_LABEL})",
            "url": c.get("source_url") or "https://pib.gov.in",
            "quizQ": (c.get("quizQ") or "").strip(),
            "quizOptions": (c.get("quizOptions") or [])[:4],
            "quizA": (c.get("quizA") or "").strip()
        })

    return final_cards


def export_youtube_community_quizzes(cards: list[dict]):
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
    print(f"Starting Autonomous UPSC Official Govt Pipeline for {TODAY_LABEL}...")

    feed_items = fetch_latest_official_items()
    if not feed_items:
        raise RuntimeError(f"No fresh official/news items fetched for {TODAY_LABEL}.")

    today_cards = build_daily_upsc_cards(feed_items)
    if not today_cards:
        raise RuntimeError(f"0 cards generated for {TODAY_LABEL}; aborting so stale data is not published.")

    with open(DAILY_FILE, "w", encoding="utf-8") as f:
        json.dump(today_cards, f, indent=2, ensure_ascii=False)

    existing_archive = []
    if os.path.exists(ARCHIVE_FILE) and os.path.getsize(ARCHIVE_FILE) > 5:
        try:
            with open(ARCHIVE_FILE, "r", encoding="utf-8") as f:
                existing_archive = json.load(f)
        except Exception:
            existing_archive = []

    past_cards = [item for item in existing_archive if item.get("date") != TODAY_LABEL]
    merged_archive = today_cards + past_cards

    with open(ARCHIVE_FILE, "w", encoding="utf-8") as f:
        json.dump(merged_archive[:2500], f, indent=2, ensure_ascii=False)

    export_youtube_community_quizzes(today_cards)
    print(f"SUCCESS: Published {len(today_cards)} cards for {TODAY_LABEL} (Total Archive: {len(merged_archive)}).")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"PIPELINE ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
