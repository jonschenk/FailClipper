# Fail Clipper Gen - Technical Specification

## Overview

A Discord-based automated shorts pipeline that scrapes Reddit for fail clips, processes them for vertical video, and uploads to YouTube Shorts with **human-in-the-loop captioning**.

**Key Design:** All components are decoupled and communicate only through the database.

---

## Architecture

```
┌─────────────┐     ┌─────────────────┐     ┌─────────────┐
│ Ingest Job  │ ──▶ │ Processing Job  │ ──▶ │ Discord Bot │
│  (daily)    │     │  (auto-trigger) │     │  (on-demand)│
└─────────────┘     └─────────────────┘     └──────┬──────┘
                                                   │
                                            ┌──────┴──────┐
                                            │ APPROVED    │
                                            └──────┬──────┘
                                                   │
                                           ┌───────▼───────┐
                                           │ Post-Process  │
                                           │ (per clip)    │
                                           └───────┬───────┘
                                                   │
                                           ┌───────▼───────┐
                                           │ Upload Worker │
                                           │ (2x daily)    │
                                           └───────────────┘
```

---

## State Machine

```
INGESTED ──────▶ READY_FOR_REVIEW ──┬──▶ APPROVED ──▶ READY_TO_UPLOAD ──▶ UPLOADED
                                    │
                                    └──▶ SCRAPPED (permanent rejection)
```

---

## Tech Stack

### Core
| Component | Technology | Purpose |
|-----------|------------|---------|
| Language | Python 3.11+ | All jobs and bot |
| Database | SQLite | State machine, queue, denylist |
| Container | Docker | Upload worker isolation |
| Scheduler | Cron | Ingest + upload triggers |

### Video Pipeline
| Component | Technology | Purpose |
|-----------|------------|---------|
| Scraping | Reddit public JSON | No API key (`/r/{sub}/top.json`) |
| Downloading | yt-dlp | Reddit video + audio merge |
| Processing | ffmpeg | Crop, scale, caption burn-in, music |
| Fonts | Noto Color Emoji + Bold Sans | Emoji-compatible captions |

### Integration
| Component | Technology | Purpose |
|-----------|------------|---------|
| Discord | discord.py | Human review interface |
| YouTube | google-api-python-client | YouTube Data API v3 |
| Auth | google-auth-oauthlib | OAuth2 for YouTube |

### NOT Using
| Technology | Reason |
|------------|--------|
| PRAW | Public JSON works without API keys |
| Whisper | Human-authored captions only |
| AI/Ollama | Human review replaces categorization |

---

## Database Schema

```sql
CREATE TABLE clips (
    id TEXT PRIMARY KEY,              -- Reddit post ID
    subreddit TEXT NOT NULL,
    title TEXT NOT NULL,
    video_url TEXT NOT NULL,
    upvotes INTEGER NOT NULL,
    comments INTEGER NOT NULL,
    post_age_hours INTEGER NOT NULL,

    -- Paths
    raw_video_path TEXT,              -- Original download
    preview_path TEXT,                -- Discord preview (<8MB)
    processed_path TEXT,              -- Aspect-corrected, no captions
    final_path TEXT,                  -- Caption + music applied

    -- Human input
    caption TEXT,                     -- User-provided (emoji-safe UTF-8)
    music_enabled BOOLEAN DEFAULT FALSE,

    -- Scoring
    popularity_score REAL,            -- upvotes + (comments * 2)
    queue_position INTEGER,           -- After scatter algorithm

    -- State
    status TEXT NOT NULL DEFAULT 'INGESTED',
    -- Values: INGESTED | READY_FOR_REVIEW | APPROVED | SCRAPPED | READY_TO_UPLOAD | UPLOADED | FAILED

    -- Timestamps
    ingested_at TEXT,
    processed_at TEXT,
    approved_at TEXT,
    uploaded_at TEXT,

    -- Upload tracking
    youtube_video_id TEXT,
    upload_error TEXT
);

CREATE TABLE denylist (
    reddit_post_id TEXT PRIMARY KEY,
    reason TEXT,
    added_at TEXT
);

CREATE INDEX idx_clips_status ON clips(status);
CREATE INDEX idx_clips_queue ON clips(queue_position) WHERE status = 'READY_TO_UPLOAD';
```

---

## Job Specifications

### 1. Ingest Job

**Trigger:** Daily cron (configurable time)

**Source:**
```
https://www.reddit.com/r/{subreddit}/top.json?t=week&limit=100
```

**Selection Criteria:**
| Filter | Value |
|--------|-------|
| Post age | > 48 hours |
| Upvotes | >= 150 |
| Type | Video only (`is_video=true` or `v.redd.it`) |
| Dedup | Not in denylist, not already ingested |

**Metadata Collected:**
- Reddit post ID, subreddit, title
- Upvote count, comment count, post age
- Video URL (Reddit permalink)

**Output:**
- Download video via yt-dlp
- Insert with `status = 'INGESTED'`
- Target: 10 clips per run (or all available)

---

### 2. Processing Job

**Trigger:** Runs after ingest completes

**Input:** All clips with `status = 'INGESTED'`

**Aspect Ratio Handling:**

| Source Ratio | Action |
|--------------|--------|
| 16:9 | Scale to fit width, letterbox top/bottom, bias upward |
| Other | Smart crop to 9:16, preserve action area |

**Rules:**
- No stretching or distortion
- Preserve original frame rate
- Preserve original audio

**Outputs:**
- `preview_path`: Low-res MP4 for Discord (<8MB)
- `processed_path`: Full-res 9:16 MP4 (no captions/music)

**State:** Set `status = 'READY_FOR_REVIEW'`

---

### 3. Discord Bot

**Trigger:** On-demand via user command

**Interaction Flow:**
1. Bot posts preview video for next `READY_FOR_REVIEW` clip
2. User responds with one of:
   - `{caption text}` - Approve with caption
   - `{caption text} /addmusic` - Approve with caption + background music
   - `SCRAP` - Permanently reject clip
   - `END` - End review session

**On Caption (Approve):**
- Store caption exactly as entered (preserve emojis)
- Set `music_enabled = true` if `/addmusic` present
- Set `status = 'APPROVED'`
- Trigger post-processing

**On SCRAP:**
- Set `status = 'SCRAPPED'`
- Add Reddit post ID to denylist (never re-ingest)

---

### 4. Post-Processing Job

**Trigger:** Runs per approved clip

**Caption Burn-In:**
- Font: Bold sans-serif with emoji support
- Position: Lower third, respecting safe areas
- Style: High contrast, bold, bubbly, short-form optimized
- Storage: UTF-8 with emoji preservation

**Background Music (if enabled):**
- Source: Local music directory
- Volume: 15-20% (don't overpower original audio)
- Fade in/out at edges

**Output:** Write to `final_path`

**State:** Set `status = 'READY_TO_UPLOAD'`

---

### 5. Queue Management

**Purpose:** Prevent high-performing clips from clustering

**Algorithm:**
1. Compute `popularity_score = upvotes + (comments * 2)`
2. Sort approved clips by score (descending)
3. Apply scatter/interleave to distribute strong clips evenly
4. Assign `queue_position` values (1, 2, 3...)

---

### 6. Upload Worker

**Runtime:** Docker container, stateless

**Trigger:** Twice daily via cron (times configurable)

**Behavior:**
1. Query ONE clip: `status = 'READY_TO_UPLOAD'`, lowest `queue_position`
2. Upload to YouTube Shorts via Data API v3
3. On success:
   - Store `youtube_video_id`
   - Set `status = 'UPLOADED'`
   - Send success message to Discord
4. On failure:
   - Store `upload_error`
   - Leave in queue (retry next run)
   - Send failure message to Discord

**Rules:**
- One clip per run (no batch uploads)
- Stateless (reads all config from env vars)

---

## Directory Structure

```
fail-clipper-gen/
├── src/
│   ├── __init__.py
│   ├── config.py           # Environment configuration
│   ├── database.py         # SQLite + state machine
│   ├── scraper.py          # Reddit JSON scraper
│   ├── downloader.py       # yt-dlp wrapper
│   ├── processor.py        # ffmpeg aspect ratio handling
│   ├── captioner.py        # Caption burn-in
│   ├── queue.py            # Scatter algorithm
│   ├── uploader.py         # YouTube API client
│   ├── bot.py              # Discord bot
│   └── main.py             # CLI entry point
├── data/
│   ├── clips.db            # SQLite database
│   ├── videos/
│   │   ├── raw/            # Original downloads
│   │   ├── preview/        # Discord previews
│   │   ├── processed/      # Aspect-corrected
│   │   └── final/          # Ready to upload
│   └── state.json          # Scraper rotation state
├── music/                  # Background music library
├── fonts/                  # Emoji-compatible fonts
├── docker/
│   └── upload-worker/
│       └── Dockerfile
├── scripts/
│   └── install-cron.sh
├── docker-compose.yml
├── requirements.txt
├── .env.example
├── run.sh
└── resources/
    └── pipeline.md         # Original requirements doc
```

---

## Environment Variables

```bash
# Reddit scraping
USER_AGENT=fail-clipper/1.0
SUBREDDITS=whatcouldgowrong,instant_regret,therewasanattempt
MIN_UPVOTES=150
MIN_POST_AGE_HOURS=48
MAX_CLIPS_PER_RUN=10
REQUEST_DELAY=2.0

# Discord
DISCORD_BOT_TOKEN=
DISCORD_CHANNEL_ID=

# YouTube
YOUTUBE_CLIENT_ID=
YOUTUBE_CLIENT_SECRET=
YOUTUBE_REFRESH_TOKEN=

# Paths
DATA_DIR=/data
MUSIC_DIR=/music
FONT_PATH=/fonts/NotoSans-Bold.ttf

# Processing
MUSIC_VOLUME=0.15
CAPTION_FONT_SIZE=48
```

---

## Dependencies

```
# requirements.txt
yt-dlp>=2024.1.0
python-dotenv>=1.0.0
requests>=2.31.0
discord.py>=2.3.0
google-api-python-client>=2.100.0
google-auth-oauthlib>=1.1.0
aiohttp>=3.9.0
```

---

## System Rules

1. **Database is the single source of truth** - Discord messages are UI only
2. **No direct component calls** - All communication via database state
3. **Upload worker and Discord bot are separate processes**
4. **One upload per run** - No batch uploads

---

## Non-Goals

- No AI-generated captions (human-authored only)
- No in-Discord video editing
- No analytics dashboard (status messages only)
- No multi-user support initially
- No TikTok/Reels upload (YouTube Shorts only for v1)

---

## Migration from Current Codebase

**Existing (keep):**
- Reddit JSON scraper
- yt-dlp downloader
- Basic ffmpeg processing
- SQLite database structure

**New (add):**
1. Discord bot with review flow
2. YouTube Data API v3 upload
3. Caption burn-in with emoji support
4. Queue scatter algorithm
5. Extended state machine (6 states)
6. Dockerized upload worker
7. Denylist table for permanent rejections
