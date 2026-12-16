# Current Affairs Daily PSC — Automated UPSC & APPSC Revision Engine

An automated, zero-cost daily current affairs and static GS pipeline built for **UPSC Civil Services (Prelims & Mains)** and **APPSC Group-1** aspirants. Every evening at **5:00 PM IST**, the pipeline fetches verified releases from official government portals, summarizes them into strict **80-word Inshorts-style capsules**, generates **UPSC Prelims statement-based MCQs**, updates an installable **Progressive Web App (PWA)**, and publishes a full-HD daily video briefing to YouTube.

- **Live Swipe-Up Web App (PWA):** https://santoshtiru1.github.io/Current-Affairs-Shorts/
- **YouTube Channel:** [@CurrentAffairsDailyPSC](https://www.youtube.com/@CurrentAffairsDailyPSC)

---

## Key Features

- **Official Government & National Data Ingestion:** Automatically pulls daily updates from **PIB India**, **RBI Press Releases & Notifications**, **ISRO**, **PRS Legislative Research**, *The Hindu*, and *Indian Express*.
- **Subject-Wise Classification:** Organizes daily cards across **Polity**, **Economics**, **Geography**, **History**, **Science & Technology**, and **Current Affairs / APPSC**.
- **Strict 80-Word Exam Capsules:** Condenses complex policy releases and rulings into 75–82 word high-density revision cards preserving constitutional Articles, Acts, figures, and statutory context.
- **UPSC-Standard Prelims MCQs:** Generates multi-statement practice questions with instant answer reveals and explanations for every topic.
- **Automated Broadcast Video & YouTube Publishing:** Renders a 1920×1080 motion-graphic briefing with `edge-tts` / `gTTS` narration and an interactive Prelims Quiz Round, uploading directly via the YouTube Data API v3.
- **YouTube Community Quiz Export:** Saves character-limit-formatted MCQs to `data/youtube_community_quizzes.txt` for quick posting to the channel's Community Tab.
- **Full Date-Wise Archive:** Preserves every day's feed in `data/archive_feed.json` with subject filters, bookmarks, and date selection in the web app.

---

## Architecture & Pipeline Flow

```text
Official RSS & Govt Portals (PIB, RBI, ISRO, PRS, The Hindu, Indian Express)
                                    │
                                    ▼
       generate_feed.py (Gemini Flash / Groq GPT-OSS Fallback)
   ├── Sorts by Subject (Polity, Economy, Geography, History, S&T, CA)
   ├── Summarizes into strict 75–82 word UPSC capsules
   └── Generates statement-based UPSC Prelims MCQs
                                    │
          ┌─────────────────────────┼─────────────────────────┐
          ▼                         ▼                         ▼
 data/daily_feed.json     data/archive_feed.json    data/youtube_community_quizzes.txt
          │                         │
          ▼                         ▼
  make_daily_video.py       GitHub Pages Web App
  (FFmpeg + TTS + Quiz)      (Swipe Cards + Archive)
          │
          ▼
 YouTube Data API v3 (@CurrentAffairsDailyPSC)
