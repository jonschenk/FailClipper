# Discord-Based Automated Shorts Pipeline Specification

## Overview

This system automates the creation and posting of short-form videos using a human-in-the-loop Discord workflow.

The pipeline is composed of four decoupled jobs:

1. Ingest (scrape + filter)
2. Processing (video normalization + previews)
3. Discord Bot (captioning + approval)
4. Upload Worker (scheduled, Dockerized)

Each component is independent and communicates only through the database.

---

## System Architecture

Ingest Job -> Processing Job -> Discord Bot
                               |
                               v
                           Upload Queue
                               |
                               v
                     Upload Worker (Docker)

---

## 1. INGEST JOB

Purpose:
Scrape Reddit and collect high-quality video clips for later human review.

Trigger:
Runs once daily (time TBD).

Sources:
- Multiple predefined subreddits (example: r/WhatCouldGoWrong).

Selection Criteria:
- Post age greater than 48 hours.
- Minimum upvotes: 150.
- Video-only posts.
- Must not have been previously ingested or scrapped.

Metadata Collected:
- Reddit post ID.
- Subreddit.
- Upvote count.
- Comment count.
- Post age.
- Video URL.
- Post title.
- Optional AI metadata (style, intensity, category).

Output Requirements:
- Collect at least 10 viable clips per run.
- If fewer than 10 qualify, ingest as many as available.

Output State:
- Clips inserted into database with status = INGESTED.

---

## 2. PROCESSING JOB

Purpose:
Normalize clips for short-form video and generate preview assets for Discord.

Trigger:
Runs automatically after ingest completes.

Target Aspect Ratio:
- Final output must be 9:16.

Source Handling Rules:

If source is 16:9:
- Do not crop.
- Scale to fit width.
- Add borders to top and bottom.
- Bias vertical positioning upward so the top of the video sits slightly above center.

If source is non-16:9:
- Crop intelligently to 9:16.
- Preserve the primary action area.

Global Rules:
- No stretching or distortion.
- Preserve original frame rate.
- Preserve original audio.

Outputs Per Clip:
- Preview video (lower resolution, Discord-friendly).
- Base final video (correct aspect ratio, no captions, no music).

Output State:
- Clip status set to READY_FOR_REVIEW.

---

## 3. DISCORD BOT (HUMAN-IN-THE-LOOP)

Purpose:
Serve clips one at a time for captioning or permanent rejection.

Interaction Flow:
1. Bot sends a preview clip.
2. User responds with:
   - Caption text, OR
   - SCRAP, OR
   - END.
3. Optional modifier:
   - Append /addmusic to caption text.

Command Rules:
- Caption text approves the clip.
- SCRAP permanently discards the clip.
- END ends the session immediately.
- /addmusic enables background music for the clip.

Caption Handling:
- Captions are stored exactly as entered.
- Emojis must be preserved (emoji-compatible storage).

SCRAP Behavior:
- Clip marked as SCRAPPED.
- Reddit post ID stored in a denylist.
- Scrapped content must never be re-ingested.

Approval Behavior:
- Clip marked as APPROVED.
- Inserted into upload queue.
- Music flag stored if enabled.

---

## 4. POST-PROCESSING JOB

Purpose:
Finalize approved clips for upload.

Trigger:
Runs per approved clip.

Captions:
- Burn captions directly into the video.
- Must use an emoji-compatible font.
- High readability and high contrast.
- Style should be bold, bubbly, and short-form optimized.
- Placement: lower third, respecting safe areas.

Music:
- Applied only if music_enabled is true.
- Music sourced from a local directory.
- Music volume must not overpower original audio.

Output State:
- Clip marked as READY_TO_UPLOAD.

---

## 5. QUEUE MANAGEMENT

Purpose:
Prevent high-performing clips from clustering together.

Inputs:
- Upvote count.
- Comment count.
- Optional AI intensity score.

Strategy:
- Compute a popularity score.
- Sort clips by popularity.
- Apply a scatter/interleave algorithm to distribute strong clips evenly throughout the queue.

---

## 6. UPLOAD WORKER

Purpose:
Upload finalized clips reliably on a schedule.

Runtime:
- Docker container.
- Stateless.
- Reads configuration via environment variables.

Trigger:
- Runs twice daily (times TBD).
- Triggered by external scheduler (cron or equivalent).

Behavior:
- Pull exactly one clip from the upload queue.
- Upload to the target platform (YouTube Shorts initially).
- On success:
  - Mark clip as UPLOADED.
  - Send success message to Discord.
- On failure:
  - Log error.
  - Leave clip in queue.
  - Send failure message to Discord.

Rules:
- One clip per run.
- No batch uploads.

---

## System Rules

- Database is the single source of truth.
- Discord messages are UI only.
- Upload worker and Discord bot must be separate processes.
- No component may directly call another component.

---

## Non-Goals

- No AI-generated captions (human authored only).
- No in-Discord video editing.
- No analytics dashboard (status messages only).
- No multi-user support initially.

---

## Notes

This specification is intentionally explicit to enable reliable implementation using code-generation tools such as Claude Code.
