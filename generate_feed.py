import os
import re
import csv
import glob
import json
import time
import hashlib
import requests
import feedparser
from bs4 import BeautifulSoup
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
TODAY_STR = datetime.now(IST).strftime("%d %b %Y")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36"
}


def make_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:10]

def fetch_card_image(query: str) -> str:
    """Fetches a real photograph URL from Wikimedia Commons (zero API key needed) for the card header."""
    headers = {
        "User-Agent": "UPSC-APPSC-Shorts/1.0 (https://github.com/SantoshTiru1/Current-Affairs-Shorts)"
    }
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


def fetch_drishti_ias(limit=5):
    items = []
    try:
        feed = feedparser.parse("https://www.drishtiias.com/rss.rss")
        for entry in feed.entries[:limit]:
            items.append({
                "source": "Drishti IAS",
                "title": entry.get("title", "").strip(),
                "raw": BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True)[:1200],
                "url": entry.get("link", "https://www.drishtiias.com"),
                "hint": "UPSC"
            })
    except Exception as e:
        print("Drishti error:", e)
    return items


def fetch_insights_ias(limit=5):
    items = []
    try:
        res = requests.get("https://www.insightsonindia.com/current-affairs-upsc/", headers=HEADERS, timeout=15)
        soup = BeautifulSoup(res.text, "html.parser")
        for a in soup.select("a[href*='current-affairs']"):
            title = a.get_text(strip=True)
            href = a.get("href", "")
            if len(title) > 25 and href.startswith("http") and href not in [x["url"] for x in items]:
                items.append({
                    "source": "InsightsIAS",
                    "title": title,
                    "raw": title,
                    "url": href,
                    "hint": "UPSC"
                })
            if len(items) >= limit:
                break
    except Exception as e:
        print("Insights error:", e)
    return items


def fetch_vision_ias(limit=5):
    items = []
    try:
        res = requests.get("https://t.me/s/VisionIAS_UPSC", headers=HEADERS, timeout=15)
        soup = BeautifulSoup(res.text, "html.parser")
        msgs = soup.select(".tgme_widget_message_text")
        for m in reversed(msgs):
            txt = m.get_text(" ", strip=True)
            if "News Today" in txt or "Current Affairs" in txt:
                link_tag = m.find("a", href=re.compile(r"visionias\.in"))
                url = link_tag["href"] if link_tag else "https://visionias.in/current-affairs/"
                items.append({
                    "source": "Vision IAS",
                    "title": txt[:110],
                    "raw": txt[:1200],
                    "url": url,
                    "hint": "UPSC"
                })
            if len(items) >= limit:
                break
    except Exception as e:
        print("Vision IAS error:", e)
    return items


def fetch_pib_and_appsc(limit=6):
    feeds = [
        ("PIB India", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3", "UPSC"),
        ("APPSC / Andhra News", "https://www.thehindu.com/news/national/andhra-pradesh/feeder/default.rss", "APPSC")
    ]
    items = []
    for src_name, feed_url, hint in feeds:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries[: limit // 2]:
                items.append({
                    "source": src_name,
                    "title": entry.get("title", "").strip(),
                    "raw": BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True)[:1000],
                    "url": entry.get("link", ""),
                    "hint": hint
                })
        except Exception as e:
            print(f"{src_name} error:", e)
    return items


def call_groq_json(prompt: str):
    if not GROQ_API_KEY:
        print("ERROR: GROQ_API_KEY is empty! Check Repo Settings -> Secrets -> Actions.")
        return None
    # Active Groq production models in 2026 (llama-3.3-70b-versatile was retired on free tier)
    for model in ["llama-3.1-8b-instant", "openai/gpt-oss-120b"]:
        try:
            resp = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {GROQ_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": model,
                    "temperature": 0.2,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": "You are an expert UPSC CSE & APPSC Group-1 educator. Always output valid JSON."},
                        {"role": "user", "content": prompt}
                    ]
                },
                timeout=35
            )
            if resp.status_code == 200:
                return json.loads(resp.json()["choices"][0]["message"]["content"])
            else:
                print(f"Groq {model} HTTP {resp.status_code}: {resp.text[:300]}")
        except Exception as e:
            print(f"Groq {model} exception:", e)
            time.sleep(1)
    return None




def summarize_current_affairs(raw_items):
    cards = []
    if not raw_items:
        return cards

    batch_text = "\n\n".join(
        [f"[{i+1}] Source: {x['source']} | Hint: {x['hint']} | Title: {x['title']} | Details: {x['raw']} | URL: {x['url']}"
         for i, x in enumerate(raw_items[:16])]
    )

    prompt = f"""
Convert the following UPSC/APPSC news items into Inshorts-style exam cards.
Skip purely political/non-exam gossip. Keep up to 14 high-yield items.
Each summary MUST be strictly 55 to 65 words, factual, highlighting Articles, Acts, Schemes, Bodies, or AP-specific facts.
Also include a 2-3 word concrete visual search query ("visual_query") for realistic B-roll stock footage (e.g., "Indian parliament building", "river dam infrastructure", "reserve bank finance", "solar power plant").

Return JSON:
{{
  "cards": [
    {{
      "type": "CA",
      "category": "UPSC" or "APPSC" or "ECONOMY",
      "tag": "e.g. UPSC GS-II • Polity or APPSC • Economy",
      "headline": "Crisp 8-12 word headline",
      "summary": "55-65 word exam-focused summary",
      "visual_query": "2-3 word realistic stock video search query",
      "source": "exact source name",
      "url": "exact URL",
      "quizQ": "Prelims Check: 1 sharp conceptual/factual question",
      "quizA": "Answer: concise explanation"
    }}
  ]
}}

News items:
{batch_text}
"""
    result = call_groq_json(prompt)
    if result and "cards" in result:
        for c in result["cards"]:
            c["id"] = "ca-" + make_id(c.get("headline", ""))
            c["date"] = TODAY_STR
            cards.append(c)
    return cards


def generate_daily_static_cards(count=8):
    tracker_path = "syllabus_tracker.json"
    if not os.path.exists(tracker_path):
        default_topics = [
            {"topic": "Eastern Chalukyas of Vengi (624–1076 CE): Kubja Vishnuvardhana to Kulottunga Chola", "cat": "APPSC", "tag": "APPSC History • Vengi Chalukyas", "vq": "ancient indian stone temple"},
            {"topic": "AP Reorganisation Act, 2014: Schedules, Section 90 Polavaram, and Special Category Provisions", "cat": "APPSC", "tag": "APPSC Polity • Bifurcation Act", "vq": "large river dam water"},
            {"topic": "Fundamental Rights (Articles 12–35): Writs under Article 32 vs Article 226", "cat": "STATIC", "tag": "Static GS-II • Indian Polity", "vq": "supreme court law books"},
            {"topic": "Indus Valley Civilization: Town Planning, Great Bath, Lothal Dockyard, and Seals", "cat": "STATIC", "tag": "Static GS-I • Ancient History", "vq": "ancient archaeological ruins"},
            {"topic": "Monetary Policy Committee (MPC) & RBI Quantitative Tools (CRR, SLR, Repo, SDF)", "cat": "ECONOMY", "tag": "Static GS-III • Indian Economy", "vq": "banking finance currency"},
            {"topic": "Parliamentary Committees: Public Accounts Committee (PAC) vs Estimates Committee", "cat": "STATIC", "tag": "Static GS-II • Parliament", "vq": "parliament government building"},
            {"topic": "Satavahana Dynasty in Andhra: Gautamiputra Satakarni, Amaravati School of Art & Prakrit", "cat": "APPSC", "tag": "APPSC History • Satavahanas", "vq": "ancient buddhist stupa sculpture"},
            {"topic": "Biodiversity Hotspots in India & UNESCO Man and Biosphere (MAB) Reserves", "cat": "STATIC", "tag": "Static GS-III • Environment", "vq": "tropical forest wildlife india"},
            {"topic": "Governor's Discretionary Powers & Constitutional Provisions (Articles 153–163)", "cat": "STATIC", "tag": "Static GS-II • State Executive", "vq": "indian flag government office"},
            {"topic": "Kakatiya Dynasty: Rudrama Devi, Nayankara System, and Ramappa Temple Architecture", "cat": "APPSC", "tag": "APPSC History • Kakatiyas", "vq": "historic indian temple architecture"}
        ]
        with open(tracker_path, "w", encoding="utf-8") as f:
            json.dump({"index": 0, "topics": default_topics}, f, indent=2)

    with open(tracker_path, "r", encoding="utf-8") as f:
        tracker = json.load(f)

    topics = tracker["topics"]
    start = tracker.get("index", 0)
    selected = [topics[(start + i) % len(topics)] for i in range(min(count, len(topics)))]
    tracker["index"] = (start + len(selected)) % len(topics)

    with open(tracker_path, "w", encoding="utf-8") as f:
        json.dump(tracker, f, indent=2)

    topic_lines = "\n".join([f"- Topic: {t['topic']} | Category: {t['cat']} | Tag: {t['tag']} | Visual: {t.get('vq', 'india government')}" for t in selected])

    prompt = f"""
Create high-yield UPSC & APPSC static revision swipe cards for these exact topics.
Each summary MUST be 55 to 65 words, dense with exam facts (years, Articles, rulers, sites, committees).

Return JSON:
{{
  "cards": [
    {{
      "type": "STATIC",
      "category": "STATIC" or "APPSC" or "ECONOMY",
      "tag": "exact tag provided",
      "headline": "Crisp topic title",
      "summary": "55-65 word static revision note",
      "visual_query": "exact visual query provided",
      "source": "Static Syllabus Vault",
      "url": "https://www.insightsonindia.com",
      "quizQ": "Prelims Check: 1 tricky UPSC/APPSC question on this topic",
      "quizA": "Answer: exact answer + key fact"
    }}
  ]
}}

Topics:
{topic_lines}
"""
    cards = []
    result = call_groq_json(prompt)
    if result and "cards" in result:
        for c in result["cards"]:
            c["id"] = "st-" + make_id(c.get("headline", ""))
            c["date"] = "Static Revision • " + TODAY_STR
            cards.append(c)
    return cards


def load_notebook_csv_cards():
    cards = []
    for path in glob.glob("notebook_exports/*.csv"):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                for row in reader:
                    if len(row) >= 2 and row[0].strip().lower() not in ("front", "question", "term"):
                        front = row[0].strip()
                        back = row[1].strip()
                        cards.append({
                            "id": "nb-" + make_id(front),
                            "type": "STATIC",
                            "category": "STATIC",
                            "tag": "Google Notebook • Static Card",
                            "date": "Notebook Vault",
                            "headline": front[:95],
                            "summary": back[:420],
                            "visual_query": "study library books india",
                            "source": os.path.basename(path),
                            "url": "https://notebooklm.google.com",
                            "quizQ": f"Quick Recall: {front}",
                            "quizA": f"Answer: {back[:220]}"
                        })
        except Exception as e:
            print("Notebook CSV error:", e)
    return cards




def main():
    os.makedirs("data", exist_ok=True)
    os.makedirs("notebook_exports", exist_ok=True)

    raw_ca = (
        fetch_drishti_ias(5)
        + fetch_insights_ias(5)
        + fetch_vision_ias(5)
        + fetch_pib_and_appsc(6)
    )
    print(f"Fetched {len(raw_ca)} raw CA items.")

    ca_cards = summarize_current_affairs(raw_ca)
    static_cards = generate_daily_static_cards(8)
    notebook_cards = load_notebook_csv_cards()

    combined = []
    ca_idx, st_idx = 0, 0
    all_static = notebook_cards + static_cards

    while ca_idx < len(ca_cards) or st_idx < len(all_static):
        for _ in range(2):
            if ca_idx < len(ca_cards):
                combined.append(ca_cards[ca_idx])
                ca_idx += 1
        if st_idx < len(all_static):
            combined.append(all_static[st_idx])
            st_idx += 1

    # Fallback to raw scraped items if Groq returns 0 cards so daily_feed.json is never empty
    if not combined and raw_ca:
        print("AI returned 0 cards; falling back to raw scraped items.")
        for item in raw_ca[:10]:
            combined.append({
                "id": "raw-" + make_id(item["title"]),
                "type": "CA",
                "category": item.get("hint", "UPSC"),
                "tag": f"{item['source']} • Daily Brief",
                "date": TODAY_STR,
                "headline": item["title"][:100],
                "summary": (item["raw"] or item["title"])[:380],
                "visual_query": "india government building",
                "source": item["source"],
                "url": item["url"],
                "quizQ": "Prelims Check: Note the constitutional, statutory, or scheme context of this update.",
                "quizA": "Tap 'Read Full' to review the complete source article."
            })

    out_file = "data/daily_feed.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(combined, f, indent=2, ensure_ascii=False)
    print(f"Saved {len(combined)} cards ({len(ca_cards)} AI CA + {len(all_static)} Static) to {out_file}.")

    if combined:
        # Update rolling 60-day archive for RAG chatbot
        archive_file = "data/archive_feed.json"
        existing_archive = []
        if os.path.exists(archive_file) and os.path.getsize(archive_file) > 5:
            try:
                with open(archive_file, "r", encoding="utf-8") as f:
                    existing_archive = json.load(f)
            except Exception:
                existing_archive = []

        seen_ids = {item["id"] for item in combined}
        merged_archive = combined + [item for item in existing_archive if item.get("id") not in seen_ids]
        merged_archive = merged_archive[:1200]
        with open(archive_file, "w", encoding="utf-8") as f:
            json.dump(merged_archive, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
