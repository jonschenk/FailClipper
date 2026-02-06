import os
import logging
import subprocess
import json
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
from .config import Config
from .database import Database, ClipStatus
from .audio_detect import get_trim_duration

logger = logging.getLogger(__name__)

# Path to TikTok outro reference audio
TIKTOK_OUTRO_REFERENCE = "/data/audio_samples/tiktok_outro.wav"


@dataclass
class ProcessResult:
    success: bool
    preview_path: Optional[str] = None
    processed_path: Optional[str] = None
    error: Optional[str] = None


class VideoProcessor:
    """
    Processing job: normalize clips for 9:16 vertical format.

    Creates two outputs per clip:
    - preview: Low-res for Discord (<8MB)
    - processed: Full-res 9:16 (no captions/music yet)
    """

    # Output dimensions
    FULL_WIDTH = 1080
    FULL_HEIGHT = 1920
    PREVIEW_WIDTH = 360
    PREVIEW_HEIGHT = 640

    def __init__(self, config: Config, database: Database):
        self.config = config
        self.database = database

        # Ensure directories exist
        config.ensure_directories()

    def get_video_info(self, video_path: str) -> Optional[dict]:
        """Get video duration, width, height using ffprobe."""
        cmd = [
            "ffprobe",
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height,duration",
            "-show_entries", "format=duration",
            "-of", "json",
            video_path
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if result.returncode == 0:
                data = json.loads(result.stdout)
                stream = data.get("streams", [{}])[0]
                fmt = data.get("format", {})
                return {
                    "width": stream.get("width", 1920),
                    "height": stream.get("height", 1080),
                    "duration": float(stream.get("duration") or fmt.get("duration", 0))
                }
        except Exception as e:
            logger.error(f"Failed to get video info: {e}")
        return None

    def is_16_9(self, width: int, height: int, tolerance: float = 0.05) -> bool:
        """Check if video is approximately 16:9 aspect ratio."""
        ratio = width / height
        target = 16 / 9  # ~1.778
        return abs(ratio - target) < tolerance

    def build_letterbox_filter(
        self,
        src_width: int,
        src_height: int,
        out_width: int,
        out_height: int
    ) -> str:
        """
        Build ffmpeg filter for 16:9 → 9:16 letterboxing.

        - Scale video to fit width
        - Position video so its TOP edge is at the vertical midpoint
        - This places the video content in the bottom half of the frame
        """
        # Scale to fit width while maintaining aspect ratio
        scale_factor = out_width / src_width
        scaled_height = int(src_height * scale_factor)

        # Position: top of video at midpoint (y = out_height / 2)
        pad_top = out_height // 2

        # Filter: scale, then pad
        return (
            f"scale={out_width}:{scaled_height},"
            f"pad={out_width}:{out_height}:0:{pad_top}:black"
        )

    def build_crop_filter(
        self,
        src_width: int,
        src_height: int,
        out_width: int,
        out_height: int
    ) -> str:
        """
        Build ffmpeg filter for non-16:9 → 9:16 cropping.

        - Center crop to 9:16 ratio
        - Scale to output dimensions
        """
        target_ratio = 9 / 16
        src_ratio = src_width / src_height

        if src_ratio > target_ratio:
            # Source is wider - crop sides
            crop_height = src_height
            crop_width = int(src_height * target_ratio)
        else:
            # Source is taller - crop top/bottom
            crop_width = src_width
            crop_height = int(src_width / target_ratio)

        crop_x = (src_width - crop_width) // 2
        crop_y = (src_height - crop_height) // 2

        return (
            f"crop={crop_width}:{crop_height}:{crop_x}:{crop_y},"
            f"scale={out_width}:{out_height}"
        )

    def process_clip(self, clip_id: str) -> ProcessResult:
        """
        Process a single clip: create preview and processed versions.

        Returns ProcessResult with paths to both files.
        """
        clip = self.database.get_clip(clip_id)
        if not clip:
            return ProcessResult(success=False, error=f"Clip not found: {clip_id}")

        if not clip.raw_video_path or not Path(clip.raw_video_path).exists():
            return ProcessResult(success=False, error="Raw video file not found")

        info = self.get_video_info(clip.raw_video_path)
        if not info:
            return ProcessResult(success=False, error="Could not read video info")

        src_width = info["width"]
        src_height = info["height"]
        duration = info["duration"]

        logger.info(f"Processing: {clip_id}")
        logger.info(f"  Source: {src_width}x{src_height}, {duration:.1f}s")

        # Detect TikTok outro and get trim duration
        trim_duration = None
        if Path(TIKTOK_OUTRO_REFERENCE).exists():
            trim_duration = get_trim_duration(clip.raw_video_path, TIKTOK_OUTRO_REFERENCE)
            if trim_duration:
                logger.info(f"  TikTok outro detected, trimming to {trim_duration:.1f}s")
        else:
            logger.debug("  No TikTok outro reference file found, skipping detection")

        # Determine filter strategy
        if self.is_16_9(src_width, src_height):
            logger.info("  Strategy: Letterbox (16:9 source)")
            full_filter = self.build_letterbox_filter(
                src_width, src_height,
                self.FULL_WIDTH, self.FULL_HEIGHT
            )
            preview_filter = self.build_letterbox_filter(
                src_width, src_height,
                self.PREVIEW_WIDTH, self.PREVIEW_HEIGHT
            )
        else:
            logger.info(f"  Strategy: Crop (non-16:9 source, ratio={src_width/src_height:.2f})")
            full_filter = self.build_crop_filter(
                src_width, src_height,
                self.FULL_WIDTH, self.FULL_HEIGHT
            )
            preview_filter = self.build_crop_filter(
                src_width, src_height,
                self.PREVIEW_WIDTH, self.PREVIEW_HEIGHT
            )

        # Output paths
        processed_path = Path(self.config.processed_videos_dir) / f"{clip_id}.mp4"
        preview_path = Path(self.config.preview_videos_dir) / f"{clip_id}.mp4"

        # Generate processed (full-res)
        logger.info("  Creating processed video...")
        if not self._run_ffmpeg(
            clip.raw_video_path,
            str(processed_path),
            full_filter,
            crf=23,
            duration=trim_duration
        ):
            return ProcessResult(success=False, error="Failed to create processed video")

        # Generate preview (low-res, higher compression for Discord <8MB)
        logger.info("  Creating preview video...")
        if not self._run_ffmpeg(
            clip.raw_video_path,
            str(preview_path),
            preview_filter,
            crf=28,  # Higher compression
            audio_bitrate="96k",  # Lower audio quality
            duration=trim_duration
        ):
            return ProcessResult(success=False, error="Failed to create preview video")

        # Check preview file size (Discord limit is 8MB for free)
        preview_size = preview_path.stat().st_size / (1024 * 1024)
        logger.info(f"  Preview size: {preview_size:.1f}MB")

        if preview_size > 8:
            logger.warning(f"  Preview exceeds 8MB, recompressing...")
            # Try higher CRF
            self._run_ffmpeg(
                clip.raw_video_path,
                str(preview_path),
                preview_filter,
                crf=32,
                audio_bitrate="64k"
            )

        logger.info(f"  Done: {clip_id}")
        return ProcessResult(
            success=True,
            preview_path=str(preview_path),
            processed_path=str(processed_path)
        )

    def _run_ffmpeg(
        self,
        input_path: str,
        output_path: str,
        video_filter: str,
        crf: int = 23,
        audio_bitrate: str = "192k",
        duration: Optional[float] = None
    ) -> bool:
        """Run ffmpeg with the given filter."""
        cmd = [
            "ffmpeg", "-y",
            "-i", input_path,
        ]

        # Add duration limit if specified (trims the output)
        if duration:
            cmd.extend(["-t", str(duration)])

        cmd.extend([
            "-vf", video_filter,
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", str(crf),
            "-c:a", "aac",
            "-b:a", audio_bitrate,
            output_path
        ])

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300
            )
            if result.returncode != 0:
                logger.error(f"FFmpeg error: {result.stderr[-500:]}")
                return False
            return True
        except subprocess.TimeoutExpired:
            logger.error("FFmpeg timed out")
            return False
        except Exception as e:
            logger.error(f"FFmpeg exception: {e}")
            return False

    def process_all_ingested(self) -> dict:
        """
        Process all clips with INGESTED status.

        For each clip:
        1. Create preview (low-res for Discord)
        2. Create processed (full-res 9:16)
        3. Update status to READY_FOR_REVIEW
        """
        clips = self.database.get_clips_by_status(ClipStatus.INGESTED)

        if not clips:
            logger.info("No clips to process")
            return {"processed": 0, "failed": 0, "total": 0}

        logger.info(f"Processing {len(clips)} ingested clips...")

        stats = {"processed": 0, "failed": 0, "total": len(clips)}

        for clip in clips:
            result = self.process_clip(clip.id)

            if result.success:
                # Update database with paths and new status
                self.database.mark_ready_for_review(
                    clip.id,
                    preview_path=result.preview_path,
                    processed_path=result.processed_path
                )
                stats["processed"] += 1
                logger.info(f"  ✓ {clip.id} -> READY_FOR_REVIEW")
            else:
                stats["failed"] += 1
                logger.error(f"  ✗ {clip.id}: {result.error}")

        return stats
