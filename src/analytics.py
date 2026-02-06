"""
YouTube Analytics collector.

Pulls view/like/comment counts for uploaded videos and updates
subreddit performance scores to bias future scraping.
"""

import os
import logging
from typing import Optional

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

from .config import Config
from .database import Database

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/youtube.readonly"]


class AnalyticsCollector:
    """Collects YouTube performance data and updates subreddit scores."""

    def __init__(self, config: Config, database: Database):
        self.config = config
        self.database = database
        self.youtube = None

    def authenticate(self) -> bool:
        """Authenticate with YouTube API."""
        if not all([
            self.config.youtube_client_id,
            self.config.youtube_client_secret,
            self.config.youtube_refresh_token
        ]):
            logger.error("YouTube credentials not configured")
            return False

        try:
            credentials = Credentials(
                token=None,
                refresh_token=self.config.youtube_refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=self.config.youtube_client_id,
                client_secret=self.config.youtube_client_secret,
                scopes=SCOPES
            )
            credentials.refresh(Request())
            self.youtube = build("youtube", "v3", credentials=credentials)
            logger.info("YouTube API authenticated for analytics")
            return True
        except Exception as e:
            logger.error(f"YouTube auth failed: {e}")
            return False

    def fetch_video_stats(self, video_ids: list[str]) -> dict:
        """
        Fetch stats for a batch of video IDs.

        Returns {video_id: {views, likes, comments}}
        """
        if not self.youtube or not video_ids:
            return {}

        stats = {}

        # YouTube API allows up to 50 IDs per request
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i:i + 50]
            try:
                response = self.youtube.videos().list(
                    part="statistics",
                    id=",".join(batch)
                ).execute()

                for item in response.get("items", []):
                    vid = item["id"]
                    s = item.get("statistics", {})
                    stats[vid] = {
                        "views": int(s.get("viewCount", 0)),
                        "likes": int(s.get("likeCount", 0)),
                        "comments": int(s.get("commentCount", 0)),
                    }
            except Exception as e:
                logger.error(f"Failed to fetch stats for batch: {e}")

        return stats

    def collect(self) -> dict:
        """
        Collect analytics for all uploaded clips (48h+ old).

        Returns summary stats.
        """
        # Get clips that have been uploaded for at least 48 hours
        clips = self.database.get_uploaded_clips_for_analytics(min_age_hours=48)

        if not clips:
            logger.info("No uploaded clips old enough for analytics")
            return {"collected": 0, "total_views": 0}

        # Build video ID to clip mapping
        vid_to_clip = {}
        for clip in clips:
            if clip.youtube_video_id:
                vid_to_clip[clip.youtube_video_id] = clip

        if not vid_to_clip:
            return {"collected": 0, "total_views": 0}

        logger.info(f"Fetching analytics for {len(vid_to_clip)} videos...")

        # Fetch stats from YouTube
        stats = self.fetch_video_stats(list(vid_to_clip.keys()))

        total_views = 0
        collected = 0

        for vid, clip in vid_to_clip.items():
            if vid in stats:
                s = stats[vid]
                self.database.upsert_analytics(
                    clip_id=clip.id,
                    youtube_video_id=vid,
                    subreddit=clip.subreddit,
                    views=s["views"],
                    likes=s["likes"],
                    comments=s["comments"],
                    uploaded_at=clip.uploaded_at or ""
                )
                total_views += s["views"]
                collected += 1
                logger.info(
                    f"  {clip.id} (r/{clip.subreddit}): "
                    f"{s['views']} views, {s['likes']} likes"
                )

        # Recalculate subreddit scores
        self.database.update_subreddit_scores()
        scores = self.database.get_subreddit_scores()

        if scores:
            logger.info("Subreddit scores updated:")
            for sub, score in sorted(scores.items(), key=lambda x: -x[1]):
                label = "above avg" if score > 1.0 else "below avg"
                logger.info(f"  r/{sub}: {score:.2f}x ({label})")

        return {"collected": collected, "total_views": total_views}


def run_analytics(config: Config):
    """Run the analytics collection job."""
    database = Database(config.database_path)
    collector = AnalyticsCollector(config, database)

    if not collector.authenticate():
        return None

    return collector.collect()
