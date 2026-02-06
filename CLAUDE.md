# Fail Clipper Gen

Discord-based automated shorts pipeline for Reddit fail clips.

## Architecture

```
Ingest Job → Processing Job → Discord Bot → Post-Process → Upload Worker
```

All components communicate only through the database. See `SPEC.md` for full details.

---

## TODO

### Phase 1: Database & Core Refactor
- [x] Update database schema (new state machine, denylist table)
- [x] Add status field with 6 states: `INGESTED`, `READY_FOR_REVIEW`, `APPROVED`, `SCRAPPED`, `READY_TO_UPLOAD`, `UPLOADED`
- [x] Create denylist table for permanent rejections
- [x] Update scraper filters (48hr+ age, 150+ upvotes, check denylist)
- [x] Reorganize video directories: `raw/`, `preview/`, `processed/`, `final/`

### Phase 2: Processing Job
- [x] Create preview generator (low-res, <8MB for Discord)
- [x] Implement 16:9 → 9:16 letterboxing (bias upward)
- [x] Implement non-16:9 smart crop
- [x] Set status to `READY_FOR_REVIEW` after processing

### Phase 3: Discord Bot
- [x] Set up discord.py bot skeleton
- [x] Implement review command (sends next preview)
- [x] Handle caption input (store with emoji preservation)
- [x] Handle `/addmusic` modifier
- [x] Handle `SCRAP` command (add to denylist)
- [x] Handle `END` command
- [x] Send upload success/failure notifications

### Phase 4: Post-Processing
- [x] Caption burn-in with emoji-compatible font
- [x] Lower-third positioning with safe areas
- [x] Background music mixing (when enabled)
- [x] Set status to `READY_TO_UPLOAD`

### Phase 5: Queue Management
- [ ] Compute popularity score (`upvotes + comments * 2`)
- [ ] Implement scatter/interleave algorithm
- [ ] Assign queue positions

### Phase 6: Upload Worker
- [ ] YouTube Data API v3 authentication (OAuth2)
- [ ] Upload single clip per run
- [ ] Store `youtube_video_id` on success
- [ ] Error handling and retry logic
- [ ] Discord notification on upload
- [ ] Dockerize upload worker

### Phase 7: Integration & Polish
- [ ] Update `run.sh` with new commands
- [ ] Update `.env.example` with Discord/YouTube vars
- [ ] Update `docker-compose.yml`
- [ ] Cron setup for ingest (daily) + upload (2x daily)
- [ ] End-to-end testing

---

## Current State

**Working:**
- Reddit JSON scraper (public endpoints, no API key)
- yt-dlp video downloader
- Basic SQLite deduplication
- Docker container setup

**Needs Migration:**
- Database schema (add states, denylist)
- Processing pipeline (new aspect ratio logic)
- Everything else is new

---

## Quick Reference

```bash
# Current commands (will change)
./run.sh start     # Scrape & download
./run.sh status    # Database stats
./run.sh videos    # List videos
./run.sh clean     # Reset everything
```

## Environment Variables

See `.env.example` for full list. Key additions for new pipeline:

```bash
# Discord
DISCORD_BOT_TOKEN=
DISCORD_CHANNEL_ID=

# YouTube
YOUTUBE_CLIENT_ID=
YOUTUBE_CLIENT_SECRET=
YOUTUBE_REFRESH_TOKEN=
```
