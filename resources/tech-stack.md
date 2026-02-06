SINGLE FAIL CLIPS – AUTOMATED CHANNEL TECH STACK


Language
--------
Python
- Main orchestration language
- Coordinates scraping, downloading, trimming, captioning, and exporting clips
- Designed for fully unattended, repeatable runs


Content Source
--------------
Reddit (r/WhatCouldGoWrong and similar)
- Public video posts only
- Sorted by "hot" to approximate trending content
- Filtered by freshness (last 24 hours)
- Filtered by engagement (upvotes, comments)
- Provides titles and comments used for hooks and captions


Reddit Access
-------------
PRAW (Reddit API Wrapper)
- Fetches subreddit posts and metadata
- Filters video posts and retrieves post URLs
- Supplies post IDs, timestamps, and engagement metrics
- Used in read-only mode (free)


Video Downloading
-----------------
yt-dlp
- Downloads Reddit-hosted videos (v.redd.it)
- Automatically merges video and audio streams
- Outputs standardized MP4 files
- Gracefully handles different video hosts


Video Processing
----------------
ffmpeg
- Normalizes video and audio formats
- Auto-trims setup and dead air
- Crops and scales video into 9:16 vertical format
- Applies slight zoom or punch-in for emphasis
- Overlays hook text and styling
- Exports short-form ready MP4s


Clip Trimming Logic
-------------------
Custom Python Heuristics
- Uses audio spikes and silence detection
- Centers clips around the fail moment
- Targets ~7–15 second runtime
- Ensures fast pacing and high completion rate


Captions
--------
Whisper / Faster-Whisper (Optional)
- Generates timestamps for spoken audio
- Used when clips contain dialogue or reactions

ASS / SRT Subtitles
- High-contrast, short-form optimized captions
- Burned into video using ffmpeg
- Supports emphasis on key words


Hook Generation
---------------
Reddit Title + Light LLM Assistance (Optional)
- Uses post title or top comment as hook text
- Optional LLM to rewrite hooks for short-form style
- Can be fully rule-based to remain free


Metadata & Deduplication
------------------------
JSON / SQLite
- Stores processed Reddit post IDs
- Prevents duplicate clip reuse
- Tracks clip performance metadata (optional)
- Enables safe daily automation


Automation
----------
Cron / Task Scheduler
- Runs scraping and clip generation on a fixed schedule
- Supports high-frequency posting (multiple clips per day)
- Fully unattended operation


Output
------
MP4 (H.264)
- Vertical 9:16 format
- ~7–15 seconds per clip
- Captioned and platform-ready
- Optimized for TikTok, Shorts, and Reels


Optional Enhancements
---------------------
Sound Effects Library
- Impact sounds or subtle stingers on fail moments

Text-to-Speech (Optional)
- Automated narration for clips without dialogue

Multi-Subreddit Expansion
- Easy extension to additional fail-based subreddits
- Increases clip supply without changing pipeline
