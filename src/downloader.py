import os
import logging
import subprocess
import json
from dataclasses import dataclass
from typing import Optional
from .config import Config
from .database import PostRecord

logger = logging.getLogger(__name__)


@dataclass
class DownloadResult:
    success: bool
    video_path: Optional[str] = None
    error: Optional[str] = None


class VideoDownloader:
    def __init__(self, config: Config):
        self.config = config
        # Use the new raw_videos_dir
        os.makedirs(config.raw_videos_dir, exist_ok=True)

    def get_video_duration(self, video_path: str) -> Optional[float]:
        """Get video duration using ffprobe."""
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "json",
            video_path
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if result.returncode == 0:
                data = json.loads(result.stdout)
                return float(data.get("format", {}).get("duration", 0))
        except Exception:
            pass
        return None

    def download(self, post: PostRecord) -> DownloadResult:
        output_template = os.path.join(
            self.config.raw_videos_dir,
            f"{post.id}_%(epoch)s.%(ext)s"
        )

        cmd = [
            "yt-dlp",
            "--format", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "--merge-output-format", "mp4",
            "--output", output_template,
            "--no-playlist",
            "--quiet",
            "--no-warnings",
            post.url
        ]

        logger.info(f"Downloading [{post.upvotes} pts, {post.comments} comments]: {post.title[:50]}...")

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300
            )

            if result.returncode != 0:
                error_msg = result.stderr or "Unknown error"
                logger.error(f"Download failed for {post.id}: {error_msg}")
                return DownloadResult(success=False, error=error_msg)

            video_path = self._find_downloaded_file(post.id)
            if not video_path:
                return DownloadResult(success=False, error="File not found after download")

            # Check duration
            duration = self.get_video_duration(video_path)
            if duration:
                if duration < self.config.min_duration:
                    logger.warning(f"Skipping {post.id}: too short ({duration:.1f}s < {self.config.min_duration}s)")
                    os.remove(video_path)
                    return DownloadResult(success=False, error=f"Too short: {duration:.1f}s")
                if duration > self.config.max_duration:
                    logger.warning(f"Skipping {post.id}: too long ({duration:.1f}s > {self.config.max_duration}s)")
                    os.remove(video_path)
                    return DownloadResult(success=False, error=f"Too long: {duration:.1f}s")

                logger.info(f"Downloaded: {video_path} ({duration:.1f}s)")
            else:
                logger.info(f"Downloaded: {video_path}")

            return DownloadResult(success=True, video_path=video_path)

        except subprocess.TimeoutExpired:
            logger.error(f"Download timed out for {post.id}")
            return DownloadResult(success=False, error="Download timed out")
        except Exception as e:
            logger.error(f"Download error for {post.id}: {e}")
            return DownloadResult(success=False, error=str(e))

    def _find_downloaded_file(self, post_id: str) -> Optional[str]:
        for filename in os.listdir(self.config.raw_videos_dir):
            if filename.startswith(post_id) and filename.endswith(".mp4"):
                return os.path.join(self.config.raw_videos_dir, filename)
        return None
