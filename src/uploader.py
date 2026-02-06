"""
YouTube Shorts upload worker.

Uploads one clip per run from the READY_TO_UPLOAD queue.
Designed to run via cron (e.g., every 12 hours for 2 uploads/day).
"""

import os
import logging
import random
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

from .config import Config
from .database import Database, ClipStatus

logger = logging.getLogger(__name__)

# YouTube API scopes
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

# Default tags for fail compilation shorts
DEFAULT_TAGS = [
    "fails", "funny", "fail compilation", "funny fails",
    "epic fails", "try not to laugh", "shorts", "viral"
]

# Hashtags to add to every description
DEFAULT_HASHTAGS = "#viral #shorts #funny #fails #funnymoments #viralshorts #comedy #funnymoments"


@dataclass
class UploadResult:
    success: bool
    video_id: Optional[str] = None
    video_url: Optional[str] = None
    error: Optional[str] = None


class YouTubeUploader:
    """Handles YouTube Shorts uploads."""

    def __init__(self, config: Config, database: Database):
        self.config = config
        self.database = database
        self.youtube = None

    def authenticate(self) -> bool:
        """Authenticate with YouTube API using refresh token."""
        if not all([
            self.config.youtube_client_id,
            self.config.youtube_client_secret,
            self.config.youtube_refresh_token
        ]):
            logger.error("YouTube credentials not configured in .env")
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

            # Refresh the token
            credentials.refresh(Request())

            # Build the YouTube API client
            self.youtube = build("youtube", "v3", credentials=credentials)
            logger.info("YouTube API authenticated successfully")
            return True

        except Exception as e:
            logger.error(f"YouTube authentication failed: {e}")
            return False

    def upload_video(
        self,
        video_path: str,
        title: str,
        description: str = "",
        tags: list[str] = None,
        category_id: str = "22"  # People & Blogs
    ) -> UploadResult:
        """
        Upload a video to YouTube as a Short.

        Args:
            video_path: Path to the video file
            title: Video title (max 100 chars)
            description: Video description
            tags: List of tags
            category_id: YouTube category ID (22 = People & Blogs)

        Returns:
            UploadResult with video_id on success
        """
        if not self.youtube:
            return UploadResult(success=False, error="Not authenticated")

        if not Path(video_path).exists():
            return UploadResult(success=False, error=f"Video file not found: {video_path}")

        # Truncate title to YouTube's limit
        title = title[:100]

        # Add #Shorts to description to help YouTube identify it as a Short
        if "#Shorts" not in description:
            description = f"{description}\n\n#Shorts".strip()

        # Use default tags if none provided
        if tags is None:
            tags = DEFAULT_TAGS

        body = {
            "snippet": {
                "title": title,
                "description": description,
                "tags": tags,
                "categoryId": category_id
            },
            "status": {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False
            }
        }

        try:
            # Create media upload object
            media = MediaFileUpload(
                video_path,
                mimetype="video/mp4",
                resumable=True,
                chunksize=1024 * 1024  # 1MB chunks
            )

            # Execute upload
            request = self.youtube.videos().insert(
                part=",".join(body.keys()),
                body=body,
                media_body=media
            )

            logger.info(f"Uploading: {title}")
            response = None
            while response is None:
                status, response = request.next_chunk()
                if status:
                    progress = int(status.progress() * 100)
                    logger.info(f"  Upload progress: {progress}%")

            video_id = response["id"]
            video_url = f"https://youtube.com/shorts/{video_id}"

            logger.info(f"Upload complete: {video_url}")
            return UploadResult(
                success=True,
                video_id=video_id,
                video_url=video_url
            )

        except HttpError as e:
            error_msg = f"YouTube API error: {e.resp.status} - {e.content.decode()}"
            logger.error(error_msg)
            return UploadResult(success=False, error=error_msg)

        except Exception as e:
            error_msg = f"Upload failed: {str(e)}"
            logger.error(error_msg)
            return UploadResult(success=False, error=error_msg)

    def _clean_title(self, title: str) -> str:
        """Clean Reddit title for YouTube."""
        import re

        # Remove common Reddit prefixes
        prefixes = [
            r"^(WCGW|WDGW|TIFU|TIL|ELI5|AITA|YSK|LPT|TIL)\s+",
            r"^\[[\w\s]+\]\s*",  # [OC], [Video], etc.
            r"^(x-?post|cross-?post)\s*(from\s*)?r/\w+\s*:?\s*",
        ]
        for p in prefixes:
            title = re.sub(p, "", title, flags=re.IGNORECASE)

        # Remove subreddit references
        title = re.sub(r"\br/\w+\b", "", title)

        # Truncate to 100 chars (YouTube limit)
        if len(title) > 100:
            title = title[:97] + "..."

        return title.strip()

    def upload_next_clip(self) -> Optional[UploadResult]:
        """
        Upload the next clip in the queue.

        Picks the clip with lowest queue_position (or oldest if no positions set).
        Returns None if no clips to upload.
        """
        # Get next clip to upload
        clip = self.database.get_next_for_upload()

        if not clip:
            logger.info("No clips ready for upload")
            return None

        if not clip.final_path or not Path(clip.final_path).exists():
            error = f"Final video not found: {clip.final_path}"
            logger.error(error)
            self.database.mark_upload_failed(clip.id, error)
            return UploadResult(success=False, error=error)

        # Use Reddit title for YouTube title (proven engagement)
        # Fall back to caption if no Reddit title
        title = self._clean_title(clip.title) if clip.title else clip.caption
        if not title:
            title = "Wait for it... #Shorts"

        # Build description with hashtags
        description = f"{clip.caption or ''}\n\n{DEFAULT_HASHTAGS}"

        # Upload
        result = self.upload_video(
            video_path=clip.final_path,
            title=title,
            description=description
        )

        if result.success:
            self.database.mark_uploaded(clip.id, result.video_id)
            logger.info(f"Clip {clip.id} uploaded: {result.video_url}")
        else:
            self.database.mark_upload_failed(clip.id, result.error)
            logger.error(f"Clip {clip.id} upload failed: {result.error}")

        return result


def send_discord_notification(config: Config, message: str):
    """Send a notification via Discord webhook or bot DM."""
    import requests

    # If webhook URL is set, use that
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL")
    if webhook_url:
        try:
            requests.post(webhook_url, json={"content": message}, timeout=10)
        except Exception as e:
            logger.error(f"Failed to send Discord notification: {e}")


def run_upload_worker(config: Config):
    """
    Run the upload worker - uploads one clip.

    Returns the result for notification purposes.
    """
    # Random delay (0-15 min) so uploads don't hit exactly on the hour
    import time
    delay = random.randint(0, 900)
    logger.info(f"Waiting {delay}s before upload (randomized timing)")
    time.sleep(delay)

    database = Database(config.database_path)
    uploader = YouTubeUploader(config, database)

    if not uploader.authenticate():
        logger.error("Failed to authenticate with YouTube")
        return None

    result = uploader.upload_next_clip()

    # Send Discord notification
    if result:
        if result.success:
            send_discord_notification(
                config,
                f"✅ **Uploaded to YouTube!**\n{result.video_url}"
            )
        else:
            send_discord_notification(
                config,
                f"❌ **Upload failed:**\n```{result.error[:500]}```"
            )

    return result
