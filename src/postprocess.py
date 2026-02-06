import os
import re
import random
import logging
import subprocess
import tempfile
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
from PIL import Image, ImageDraw, ImageFont
from pilmoji import Pilmoji
from pilmoji.source import AppleEmojiSource
from .config import Config
from .database import Database, ClipStatus, ClipRecord

logger = logging.getLogger(__name__)

TEXT_FONT_PATHS = [
    "/usr/share/fonts/truetype/tiktok/TikTokSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


@dataclass
class PostProcessResult:
    success: bool
    final_path: Optional[str] = None
    error: Optional[str] = None


class PostProcessor:
    """
    Post-processing job: finalize approved clips for upload.

    - Burns captions into video (rendered as PNG overlay for color emoji support)
    - Adds background music (if enabled)
    - Outputs to final/ directory
    """

    CANVAS_WIDTH = 1080
    CANVAS_HEIGHT = 1920
    FONT_SIZE = 64
    PADDING_X = 40
    PADDING_Y = 24
    TEXT_PADDING_X = 80
    BOX_MARGIN_TOP = 60

    def __init__(self, config: Config, database: Database):
        self.config = config
        self.database = database
        config.ensure_directories()

        # Music directory
        if Path("/app/music").exists():
            self.music_dir = Path("/app/music")
        else:
            self.music_dir = Path(config.music_dir)

        # Load text font
        self.text_font = self._load_font(TEXT_FONT_PATHS, self.FONT_SIZE)

    def _load_font(self, paths: list[str], size: int) -> Optional[ImageFont.FreeTypeFont]:
        """Try loading a font from multiple paths."""
        for path in paths:
            if Path(path).exists():
                try:
                    font = ImageFont.truetype(path, size)
                    logger.info(f"Loaded font: {path}")
                    return font
                except Exception as e:
                    logger.warning(f"Failed to load {path}: {e}")
        return None

    def get_video_info(self, video_path: str) -> Optional[dict]:
        """Get video width and height using ffprobe."""
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "default=noprint_wrappers=1",
            video_path
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if result.returncode == 0:
                info = {}
                for line in result.stdout.strip().split("\n"):
                    k, v = line.split("=")
                    info[k] = int(v)
                return info
        except Exception:
            pass
        return None

    def is_16_9_source(self, clip: ClipRecord) -> bool:
        """Check if the original source video was 16:9."""
        if not clip.raw_video_path or not Path(clip.raw_video_path).exists():
            return False
        info = self.get_video_info(clip.raw_video_path)
        if not info:
            return False
        ratio = info["width"] / info["height"]
        return abs(ratio - 16 / 9) < 0.05

    def render_caption_image(self, caption: str, is_letterboxed: bool = False) -> str:
        """
        Render caption text as a PNG image with transparent background
        and iOS-style emojis via pilmoji. No background box.

        For letterboxed (16:9 source) clips, captions sit just above
        the halfway point. Otherwise, captions sit near the top.

        Returns path to the generated PNG.
        """
        font = self.text_font or ImageFont.load_default()

        # Create transparent canvas
        img = Image.new("RGBA", (self.CANVAS_WIDTH, self.CANVAS_HEIGHT), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Word wrap the caption
        lines = self._word_wrap(draw, caption, font, self.CANVAS_WIDTH - (self.TEXT_PADDING_X * 2))

        # Calculate text block height
        line_height = self.FONT_SIZE + 16
        text_height = len(lines) * line_height

        # Position: just above midpoint for 16:9, near top otherwise
        if is_letterboxed:
            # Video starts at y=960, place caption just above
            caption_bottom = (self.CANVAS_HEIGHT // 2) - 30
            caption_top = caption_bottom - text_height
        else:
            caption_top = 200

        # Draw text with black background boxes tight to each line
        with Pilmoji(img, source=AppleEmojiSource) as pilmoji:
            y = caption_top
            pad_x = 20
            pad_y = 8
            radius = 12
            for line in lines:
                w = pilmoji.getsize(line, font=font)[0]
                x = (self.CANVAS_WIDTH - w) // 2

                # Only draw background if line has non-emoji text
                has_text = self._strip_emojis(line).strip()
                if has_text:
                    box_left = x - pad_x
                    box_top = y - pad_y
                    box_right = x + w + pad_x
                    box_bottom = y + self.FONT_SIZE + pad_y + 10
                    draw.rounded_rectangle(
                        [box_left, box_top, box_right, box_bottom],
                        radius=radius,
                        fill=(0, 0, 0, 255)
                    )

                # Draw white text + emojis on top
                pilmoji.text((x, y), line, font=font, fill=(255, 255, 255, 255))
                y += line_height

        # Save to temp file
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        img.save(tmp.name, "PNG")
        return tmp.name

    _EMOJI_RE = re.compile(
        "[\U0001F600-\U0001F64F"  # emoticons
        "\U0001F300-\U0001F5FF"   # symbols & pictographs
        "\U0001F680-\U0001F6FF"   # transport & map
        "\U0001F1E0-\U0001F1FF"   # flags
        "\U00002702-\U000027B0"   # dingbats
        "\U000024C2-\U0001F251"   # misc
        "\U0001F900-\U0001F9FF"   # supplemental symbols
        "\U0001FA00-\U0001FA6F"   # chess symbols
        "\U0001FA70-\U0001FAFF"   # symbols extended-A
        "\U00002600-\U000026FF"   # misc symbols
        "\U0000FE00-\U0000FE0F"   # variation selectors
        "\U0000200D"              # zero-width joiner
        "\U00000020\U0000FE0F"    # space + variation selector
        "]+", flags=re.UNICODE
    )

    def _strip_emojis(self, text: str) -> str:
        """Remove emoji characters from text, keeping only regular text."""
        return self._EMOJI_RE.sub("", text)

    def _word_wrap(self, draw: ImageDraw.Draw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
        """Wrap text to fit within max_width."""
        words = text.split()
        lines = []
        current_line = []

        for word in words:
            test_line = " ".join(current_line + [word])
            bbox = draw.textbbox((0, 0), test_line, font=font)
            width = bbox[2] - bbox[0]

            if width > max_width and current_line:
                lines.append(" ".join(current_line))
                current_line = [word]
            else:
                current_line.append(word)

        if current_line:
            lines.append(" ".join(current_line))

        return lines

    def get_music_tracks(self) -> list[Path]:
        """Get available background music tracks."""
        if not self.music_dir.exists():
            return []
        return list(self.music_dir.glob("*.mp3"))

    def get_video_duration(self, video_path: str) -> Optional[float]:
        """Get video duration using ffprobe."""
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            video_path
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if result.returncode == 0:
                return float(result.stdout.strip())
        except Exception:
            pass
        return None

    def postprocess_clip(self, clip: ClipRecord) -> PostProcessResult:
        """
        Post-process a single approved clip.

        1. Render caption as PNG overlay
        2. Composite onto video
        3. Add background music (if enabled)
        4. Output to final/
        """
        if not clip.processed_path or not Path(clip.processed_path).exists():
            return PostProcessResult(success=False, error="Processed video not found")

        if not clip.caption:
            return PostProcessResult(success=False, error="No caption provided")

        logger.info(f"Post-processing: {clip.id}")
        logger.info(f"  Caption: {clip.caption[:50]}...")
        logger.info(f"  Music: {'Yes' if clip.music_enabled else 'No'}")

        duration = self.get_video_duration(clip.processed_path)
        if not duration:
            return PostProcessResult(success=False, error="Could not read video duration")

        # Render caption as PNG
        is_letterboxed = self.is_16_9_source(clip)
        if is_letterboxed:
            logger.info("  Source is 16:9 — placing caption above midpoint")
        caption_png = self.render_caption_image(clip.caption, is_letterboxed=is_letterboxed)

        final_path = Path(self.config.final_videos_dir) / f"{clip.id}.mp4"

        try:
            if clip.music_enabled:
                success = self._encode_with_music(
                    clip.processed_path,
                    str(final_path),
                    caption_png,
                    duration
                )
            else:
                success = self._encode_caption_only(
                    clip.processed_path,
                    str(final_path),
                    caption_png
                )

            if success:
                logger.info(f"  Output: {final_path}")
                return PostProcessResult(success=True, final_path=str(final_path))
            else:
                return PostProcessResult(success=False, error="FFmpeg encoding failed")

        finally:
            os.unlink(caption_png)

    def _encode_caption_only(
        self,
        input_path: str,
        output_path: str,
        caption_png: str
    ) -> bool:
        """Encode video with caption PNG overlay."""
        cmd = [
            "ffmpeg", "-y",
            "-i", input_path,
            "-i", caption_png,
            "-filter_complex", "[0:v][1:v]overlay=0:0",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "23",
            "-c:a", "copy",
            output_path
        ]
        return self._run_ffmpeg(cmd)

    def _encode_with_music(
        self,
        input_path: str,
        output_path: str,
        caption_png: str,
        duration: float
    ) -> bool:
        """Encode video with caption overlay and background music."""
        tracks = self.get_music_tracks()
        if not tracks:
            logger.warning("No music tracks available, encoding without music")
            return self._encode_caption_only(input_path, output_path, caption_png)

        music_path = str(random.choice(tracks))
        music_volume = self.config.music_volume

        audio_filter = (
            f"[2:a]volume={music_volume},"
            f"afade=t=in:st=0:d=1,"
            f"afade=t=out:st={max(0, duration-1)}:d=1[music];"
            f"[0:a][music]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )

        cmd = [
            "ffmpeg", "-y",
            "-i", input_path,
            "-i", caption_png,
            "-i", music_path,
            "-filter_complex", f"[0:v][1:v]overlay=0:0[vout];{audio_filter}",
            "-map", "[vout]",
            "-map", "[aout]",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            output_path
        ]
        return self._run_ffmpeg(cmd)

    def _run_ffmpeg(self, cmd: list[str]) -> bool:
        """Run ffmpeg command."""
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

    def postprocess_all_approved(self) -> dict:
        """
        Post-process all approved clips.

        For each clip:
        1. Render caption as image overlay
        2. Add music if enabled
        3. Update status to READY_TO_UPLOAD
        """
        clips = self.database.get_clips_by_status(ClipStatus.APPROVED)

        if not clips:
            logger.info("No approved clips to post-process")
            return {"processed": 0, "failed": 0, "total": 0}

        logger.info(f"Post-processing {len(clips)} approved clips...")

        stats = {"processed": 0, "failed": 0, "total": len(clips)}

        for clip in clips:
            result = self.postprocess_clip(clip)

            if result.success:
                self.database.mark_ready_to_upload(clip.id, result.final_path)
                stats["processed"] += 1
                logger.info(f"  ✓ {clip.id} -> READY_TO_UPLOAD")
            else:
                stats["failed"] += 1
                logger.error(f"  ✗ {clip.id}: {result.error}")

        return stats
