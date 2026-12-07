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
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/129.0 Safari/537.36"
}

NOISE_WORDS = (
    "quiz", "test series", "mentorship", "calendar", "admit card", "intimation slip",
    "uppcs", "uppsc", "bpsc", "mpsc", "mppsc", "ras prelims", "rpsc", "strategy",
    "topper", "foundation programme", "answer writing", "magazine pdf", "pt 365"
)


def make_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:10]


def is_noise(title: str) -> bool:
    t = title.lower().strip()
    return len(t) < 18 or any(w in t for w in NOISE_WORDS)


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


def fetch_insights_daily_topics(limit=6):
    """Opens the latest InsightsIAS Daily Current Affairs compilation and extracts individual news topics."""
    items = []
    try:
        res = requests.get("https://www.insightsonindia.com/category/current-affairs-2026/", headers=HEADERS, timeout=15)
        soup = BeautifulSoup(res.text, "html.parser")
        post_url = ""
        for a in soup.select("a[href*='upsc-current-affairs-']"):
            href = a.get("href", "")
            if href.startswith("http"):
                post_url = href
                break

        if post_url:
            page = requests.get(post_url, headers=HEADERS, timeout=15)
            psoup = BeautifulSoup(page.text, "html.parser")
            content = psoup.select_one(".entry-content") or psoup
            for heading in content.find_all(["h2", "h3"]):
                title = heading.get_text(" ", strip=True)
                if is_noise(title) or "table of contents" in title.lower():
                    continue
                # Collect the next 2-3 paragraphs under this topic heading
                paras = []
                for sib in heading.find_next_siblings():
                    if sib.name in ["h2", "h3"]:
                        break
                    if sib.name in ["p", "ul"]:
                        txt = sib.get_text(" ", strip=True)
                        if len(txt) > 40:
                            paras.append(txt)
                    if len(" ".join(paras)) > 900:
                        break
                body = " ".join(paras)
                if len(body) > 120:
                    items.append({
                        "source": "InsightsIAS",
                        "title": title,
                        "raw": body[:1200],
                        "url": post_url,
                        "hint": "UPSC"
                    })
                if len(items) >= limit:
                    break
    except Exception as e:
        print("InsightsIAS extraction error:", e)
    return items


def fetch_vision_ias(limit=5):
    """Extracts actual News Today topic summaries from Vision IAS public channel."""
    items = []
    try:
        res = requests.get("https://t.me/s/VisionIAS_UPSC", headers=HEADERS, timeout=15)
        soup = BeautifulSoup(res.text, "html.parser")
        for m in reversed(soup.select(".tgme_widget_message_text")):
            txt = m.get_text("\n", strip=True)
            lines = [l.strip() for l in txt.split("\n") if len(l.strip()) > 25]
            if not lines or is_noise(lines[0]):
                continue
            if len(txt) > 180 and any(k in txt.lower() for k in ("ministry", "act", "india", "policy", "supreme court", "rbi", "scheme", "commission")):
                link_tag = m.find("a", href=re.compile(r"visionias\.in"))
                url = link_tag["href"] if link_tag else "https://visionias.in/current-affairs/"
                items.append({
                    "source": "Vision IAS",
                    "title": lines[0][:110],
                    "raw": txt[:1200],
                    "url": url,
                    "hint": "UPSC"
                })
            if len(items) >= limit:
                break
    except Exception as e:
        print("Vision IAS error:", e)
    return items


def fetch_verified_rss_news(limit=10):
    """Fetches real full-summary news from Drishti IAS, PIB, The Hindu National/Economy, and Andhra Pradesh."""
    feeds = [
        ("Drishti IAS", "https://www.drishtiias.com/rss.rss", "UPSC"),
        ("PIB India", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3", "UPSC"),
        ("The Hindu National", "https://www.thehindu.com/news/national/feeder/default.rss", "UPSC"),
        ("The Hindu Economy", "https://www.thehindu.com/business/Economy/feeder/default.rss", "ECONOMY"),
        ("APPSC / Andhra News", "https://www.thehindu.com/news/national/andhra-pradesh/feeder/default.rss", "APPSC")
    ]
    items = []
    for src_name, feed_url, hint in feeds:
        try:
            feed = feedparser.parse(feed_url)
            added = 0
            for entry in feed.entries:
                title = entry.get("title", "").strip()
                if is_noise(title):
                    continue
                summary = BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True)
                if len(summary) < 80:
                    continue
                items.append({
                    "source": src_name,
                    "title": title,
                    "raw": summary[:1200],
                    "url": entry.get("link", ""),
                    "hint": hint
                })
                added += 1
                if added >= max(2, limit // len(feeds)):
                    break
        except Exception as e:
            print(f"{src_name} RSS error:", e)
    return items


def call_groq_json(prompt: str):
    if not GROQ_API_KEY:
        print("ERROR: GROQ_API_KEY is empty!")
        return None
    for model in ["llama-3.1-8b-instant", "openai/gpt-oss-120b"]:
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
                                "You are a senior editor writing Inshorts-style 60-word factual cards for UPSC & APPSC aspirants. "
                                "Never write meta-commentary like 'Aspirants should study this' or 'Drishti IAS examined'. "
                                "Write direct, concrete journalism packed with Acts, Articles, numbers, schemes, and institutions."
                            )
                        },
                        {"role": "user", "content": prompt}
                    ]
                },
                timeout=35
            )
            if resp.status_code == 200:
                return json.loads(resp.json()["choices"][0]["message"]["content"])
            else:
                print(f"Groq {model} HTTP {resp.status_code}: {resp.text[:250]}")
        except Exception as e:
            print(f"Groq {model} exception:", e)
            time.sleep(1)
    return None


def summarize_current_affairs(raw_items):
    if not raw_items:
        return []

    batch_text = "\n\n".join(
        [f"[{i+1}] Source: {x['source']} | Hint: {x['hint']} | Title: {x['title']} | Facts: {x['raw']} | URL: {x['url']}"
         for i, x in enumerate(raw_items[:14])]
    )

    prompt = f"""
Transform the news items below into 10-12 crisp Inshorts-style UPSC/APPSC news cards.
STRICT RULES:
1. Headline: Direct news headline (8-12 words), e.g., "Govt proposes rules to allow 85-100% ethanol-blended fuels in vehicles".
2. Summary (55-65 words): Follow this exact 3-sentence factual structure:
   - Sentence 1: Core government/court/institutional action + exact Act, Rule, or Ministry.
   - Sentence 2: Specific provisions, percentages, amounts, or constitutional Articles.
   - Sentence 3: Key background milestone, previous target, or statutory context.
3. FORBIDDEN: Do NOT include coaching promos, exam calendars, UPPCS/BPSC/MPSC/RAS news, or phrases like "Aspirants should note".

Return valid JSON:
{{
  "cards": [
    {{
      "type": "CA",
      "category": "UPSC" or "APPSC" or "ECONOMY",
      "tag": "e.g. GS-II • Polity & Governance or APPSC • Infrastructure",
      "headline": "Factual news headline",
      "summary": "55-65 word Inshorts-style factual summary",
      "visual_query": "2-3 word concrete photo search query",
      "source": "exact source name",
      "url": "exact URL",
      "quizQ": "Sharp Prelims question testing a specific fact/Article/provision from this news",
      "quizA": "Answer: exact answer + brief statutory/factual explanation"
    }}
  ]
}}

News items:
{batch_text}
"""
    cards = []
    result = call_groq_json(prompt)
    if result and "cards" in result:
        for c in result["cards"]:
            if is_noise(c.get("headline", "")):
                continue
            c["id"] = "ca-" + make_id(c.get("headline", ""))
            c["date"] = TODAY_STR
            c["image_url"] = fetch_card_image(c.get("visual_query", "india government"))
            cards.append(c)
    return cards


def generate_daily_static_cards(count=6):
    tracker_path = "syllabus_tracker.json"
    if not os.path.exists(tracker_path):
        default_topics = [
            {"topic": "Eastern Chalukyas of Vengi (624–1076 CE): Kubja Vishnuvardhana, Gunaga Vijayaditya III & Chola Alliance", "cat": "APPSC", "tag": "APPSC History • Vengi Chalukyas", "vq": "Draksharamam temple"},
            {"topic": "AP Reorganisation Act, 2014: Schedules 1–13, Section 90 Polavaram National Project & Special Assistance", "cat": "APPSC", "tag": "APPSC Polity • Bifurcation Act", "vq": "Polavaram Dam"},
            {"topic": "Writs under Article 32 vs Article 226: Habeas Corpus, Mandamus, Prohibition, Certiorari & Quo Warranto", "cat": "STATIC", "tag": "Static GS-II • Fundamental Rights", "vq": "Supreme Court of India"},
            {"topic": "Indus Valley Civilization: Lothal Dockyard, Kalibangan Fire Altars, Dholavira Water Reservoirs & Steatite Seals", "cat": "STATIC", "tag": "Static GS-I • Harappan Culture", "vq": "Dholavira"},
            {"topic": "Monetary Policy Committee (Section 45ZB of RBI Act, 1934): Composition, 4% CPI Target & Repo/SDF Tools", "cat": "ECONOMY", "tag": "Static GS-III • Monetary Policy", "vq": "Reserve Bank of India"},
            {"topic": "Parliamentary Financial Committees: Public Accounts Committee (PAC), Estimates Committee & COPU", "cat": "STATIC", "tag": "Static GS-II • Parliament", "vq": "Sansad Bhavan"},
            {"topic": "Satavahana Dynasty: Gautamiputra Satakarni, Nasik Inscription, Amaravati Stupa & Prakrit Literature", "cat": "APPSC", "tag": "APPSC History • Satavahanas", "vq": "Amaravati Stupa"},
            {"topic": "Kakatiya Dynasty: Rudrama Devi, Prataparudra II, Nayankara System & UNESCO Ramappa Temple", "cat": "APPSC", "tag": "APPSC History • Kakatiyas", "vq": "Ramappa Temple"}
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

    topic_lines = "\n".join([f"- {t['topic']} | Category: {t['cat']} | Tag: {t['tag']} | Visual: {t.get('vq', 'India monument')}" for t in selected])

    prompt = f"""
Write crisp 60-word Inshorts-style static revision cards for these exact UPSC/APPSC topics.
Pack every sentence with concrete facts: rulers, years, Articles, sections, committees, and sites. Zero fluff.

Return valid JSON:
{{
  "cards": [
    {{
      "type": "STATIC",
      "category": "STATIC" or "APPSC" or "ECONOMY",
      "tag": "exact tag provided",
      "headline": "Specific topic title (8-12 words)",
      "summary": "55-65 word fact-dense static capsule",
      "visual_query": "exact visual query provided",
      "source": "Static Syllabus Vault",
      "url": "https://www.insightsonindia.com",
      "quizQ": "High-yield Prelims question on a specific detail from this topic",
      "quizA": "Answer: exact answer + key explanation"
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
            c["image_url"] = fetch_card_image(c.get("visual_query", "India heritage"))
            cards.append(c)
    return cards


def load_notebook_csv_cards():
    cards = []
    for path in glob.glob("notebook_exports/*.csv"):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                for row in csv.reader(f):
                    if len(row) >= 2 and row[0].strip().lower() not in ("front", "question", "term"):
                        front, back = row[0].strip(), row[1].strip()
                        cards.append({
                            "id": "nb-" + make_id(front),
                            "type": "STATIC",
                            "category": "STATIC",
                            "tag": "Google Notebook • Static Note",
                            "date": "Notebook Vault",
                            "headline": front[:95],
                            "summary": back[:420],
                            "visual_query": "National Library of India",
                            "image_url": "",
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
        fetch_insights_daily_topics(6)
        + fetch_vision_ias(4)
        + fetch_verified_rss_news(10)
    )
    print(f"Fetched {len(raw_ca)} clean full-text news items.")

    ca_cards = summarize_current_affairs(raw_ca)
    static_cards = generate_daily_static_cards(6)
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

    if not combined and raw_ca:
        for item in raw_ca[:10]:
            combined.append({
                "id": "raw-" + make_id(item["title"]),
                "type": "CA",
                "category": item.get("hint", "UPSC"),
                "tag": f"{item['source']} • Daily Brief",
                "date": TODAY_STR,
                "headline": item["title"][:100],
                "summary": item["raw"][:380],
                "visual_query": "Parliament of India",
                "image_url": fetch_card_image("Parliament of India"),
                "source": item["source"],
                "url": item["url"],
                "quizQ": "Review Check: Identify the key statutory body, scheme, or constitutional provision involved.",
                "quizA": "Tap 'Full Article' below to verify the complete brief."
            })

    out_file = "data/daily_feed.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(combined, f, indent=2, ensure_ascii=False)
    print(f"Saved {len(combined)} cards ({len(ca_cards)} AI CA + {len(all_static)} Static).")

    if combined:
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
        with open(archive_file, "w", encoding="utf-8") as f:
            json.dump(merged_archive[:1200], f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
