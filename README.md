# Fail Clipper Gen

Automated YouTube Shorts pipeline that scrapes Reddit fail clips, lets you caption them via Discord DMs, and uploads to YouTube on a schedule.

## How It Works

```
Cron runs pipeline    You review in       Captions burn in     Cron uploads
(scrape + process) -> Discord DMs      -> automatically    -> to YouTube
                      (add captions)
```

1. **Pipeline** scrapes Reddit for fail clips, downloads them, converts to 9:16 vertical format
2. **Discord bot** DMs you when new clips are ready. You reply with captions or `SCRAP`
3. **Post-processing** automatically burns captions onto the video when you finish reviewing
4. **Upload worker** uploads one clip to YouTube per run on a cron schedule

TikTok splash screens are automatically detected and trimmed via audio silence detection.

## Requirements

- Docker & Docker Compose
- A Discord bot token
- YouTube API credentials (Google Cloud project)
- Python 3.10+ (only needed for one-time YouTube auth script)

## Setup

### 1. Clone and configure

```bash
git clone <repo-url>
cd fail-clipper-gen
cp .env.example .env
```

### 2. Discord Bot

1. Go to [Discord Developer Portal](https://discord.com/developers/applications)
2. Create a new application -> Bot -> copy the token
3. Enable **Message Content Intent** under Bot settings
4. Invite the bot to a server (it communicates via DMs, but needs to share a server with you)
5. Get your Discord user ID (enable Developer Mode in Discord settings, right-click yourself, Copy User ID)

Add to `.env`:
```bash
DISCORD_BOT_TOKEN=your_bot_token
DISCORD_OWNER_ID=your_user_id
```

### 3. YouTube API

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project
3. Enable **YouTube Data API v3**
4. Go to **APIs & Services** -> **Credentials** -> **Create Credentials** -> **OAuth client ID**
   - If prompted, configure the consent screen (External, add your email as test user)
   - Application type: **Desktop app**
5. Copy the Client ID and Client Secret

Add to `.env`:
```bash
YOUTUBE_CLIENT_ID=your_client_id
YOUTUBE_CLIENT_SECRET=your_client_secret
```

Get the refresh token:
```bash
python3 -m venv venv
source venv/bin/activate
pip install google-auth-oauthlib python-dotenv
python scripts/get_youtube_token.py
```

This opens a browser for one-time authentication. Copy the refresh token it outputs into `.env`:
```bash
YOUTUBE_REFRESH_TOKEN=your_refresh_token
```

### 4. Build and start

```bash
./run.sh build        # Build Docker image
./run.sh bot          # Start Discord bot (background)
./run.sh pipeline     # Run first scrape + process
./run.sh cron         # Set up automated scheduling
```

## Commands

| Command | Description |
|---------|-------------|
| `./run.sh pipeline` | Scrape Reddit + process videos into 9:16 format |
| `./run.sh ingest` | Scrape Reddit + download only |
| `./run.sh process` | Process downloaded videos only |
| `./run.sh bot` | Start Discord bot in background |
| `./run.sh postprocess` | Burn captions onto approved clips |
| `./run.sh postprocess --redo` | Re-run post-processing on already processed clips |
| `./run.sh upload` | Upload one clip to YouTube |
| `./run.sh cron` | Install cron jobs (default: pipeline every 8h, upload every 8h) |
| `./run.sh status` | Show database stats |
| `./run.sh videos` | List videos by stage |
| `./run.sh clean` | Delete all data and reset |
| `./run.sh build` | Build Docker image |
| `./run.sh shell` | Open shell in container |

## Discord Bot Usage

The bot DMs you when new clips are ready for review.

| Command | Action |
|---------|--------|
| `!review` | Start a review session |
| `any text` | Approve clip with that text as caption |
| `/addmusic any text` | Approve with caption + background music |
| `SCRAP` | Reject clip and add to denylist |
| `END` | End the review session |

Post-processing runs automatically when you end a session.

## Cron Scheduling

```bash
# Default: pipeline + upload every 8 hours
./run.sh cron

# Custom: pipeline every 6h, upload every 12h
./run.sh cron "0 */6 * * *" "0 */12 * * *"

# Check active cron jobs
crontab -l

# Remove cron jobs
crontab -e  # delete the fail-clipper lines
```

## After a Reboot

```bash
cd ~/projects/youtube-short-automation/fail-clipper-gen
./run.sh bot
```

Cron jobs survive reboots automatically. The bot needs to be restarted.

## Monitoring

```bash
# Bot logs
docker compose logs -f bot

# Pipeline logs
tail -f data/pipeline.log

# Upload logs
tail -f data/upload.log

# Check bot is running
docker compose ps

# Stop the bot
docker compose stop bot
```

## Configuration

All settings are in `.env`:

| Variable | Default | Description |
|----------|---------|-------------|
| `SUBREDDITS` | 14 default subs | Comma-separated subreddit list |
| `MIN_UPVOTES` | 150 | Minimum upvotes to scrape |
| `MIN_COMMENTS` | 10 | Minimum comments to scrape |
| `MIN_POST_AGE_HOURS` | 48 | Only scrape posts older than this |
| `MIN_DURATION` | 5.0 | Minimum video duration (seconds) |
| `MAX_DURATION` | 60.0 | Maximum video duration (seconds) |
| `MAX_CLIPS_PER_RUN` | 10 | Clips to download per pipeline run |
| `MUSIC_VOLUME` | 0.15 | Background music volume (0-1) |
| `DISCORD_BOT_TOKEN` | | Required |
| `DISCORD_OWNER_ID` | | Your Discord user ID |
| `YOUTUBE_CLIENT_ID` | | From Google Cloud Console |
| `YOUTUBE_CLIENT_SECRET` | | From Google Cloud Console |
| `YOUTUBE_REFRESH_TOKEN` | | From auth script |

## Clip Lifecycle

```
INGESTED -> READY_FOR_REVIEW -> APPROVED -> READY_TO_UPLOAD -> UPLOADED
                              -> SCRAPPED (added to denylist)
```

## Project Structure

```
src/
  main.py          # CLI entry point
  config.py        # Configuration from .env
  database.py      # SQLite state machine
  scraper.py       # Reddit JSON scraper
  downloader.py    # yt-dlp video downloader
  processor.py     # 9:16 aspect ratio conversion
  bot.py           # Discord bot for review
  postprocess.py   # Caption burn-in with emoji support
  uploader.py      # YouTube upload worker
  audio_detect.py  # TikTok outro detection
scripts/
  get_youtube_token.py  # One-time YouTube auth
fonts/
  TikTokSans-Bold.ttf  # Caption font
data/               # Created at runtime
  clips.db          # SQLite database
  videos/
    raw/            # Original downloads
    preview/        # Low-res for Discord
    processed/      # 9:16 converted
    final/          # With captions, ready to upload
```
