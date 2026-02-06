import os
import random
import logging
import subprocess
import json
import sqlite3
import time
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
from .config import Config
from .categorizer import ClipCategorizer
from .categories import COMPILATION_THEMES

logger = logging.getLogger(__name__)


@dataclass
class CompileResult:
    success: bool
    output_path: Optional[str] = None
    theme: Optional[str] = None
    title: Optional[str] = None
    clips_used: int = 0
    error: Optional[str] = None


class CompilationMaker:
    """Creates themed fail compilations using AI categorization."""

    def __init__(self, config: Config):
        self.config = config
        if Path("/app/music").exists():
            self.music_dir = Path("/app/music")
        else:
            self.music_dir = Path(config.data_dir).parent / "music"
        self.compilations_dir = Path(config.data_dir) / "compilations"
        self.compilations_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir = Path(config.data_dir) / "temp"
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        self.categorizer = ClipCategorizer()

    def get_music_tracks(self) -> list[Path]:
        if not self.music_dir.exists():
            return []
        return list(self.music_dir.glob("*.mp3"))

    def get_video_duration(self, video_path: str) -> Optional[float]:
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

    def get_video_info(self, video_path: str) -> Optional[dict]:
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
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
                    "duration": float(fmt.get("duration", 0))
                }
        except Exception:
            pass
        return None

    def get_all_clips(self) -> list[dict]:
        """Get all downloaded clips from database."""
        clips = []
        try:
            with sqlite3.connect(self.config.database_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.execute("""
                    SELECT id, title, subreddit, video_path, upvotes
                    FROM posts
                    WHERE status = 'downloaded' AND video_path IS NOT NULL
                    ORDER BY upvotes DESC
                """)

                for row in cursor:
                    video_path = Path(self.config.videos_dir) / Path(row["video_path"]).name
                    if video_path.exists():
                        clips.append({
                            "id": row["id"],
                            "title": row["title"],
                            "path": str(video_path),
                            "upvotes": row["upvotes"],
                            "subreddit": row["subreddit"]
                        })
        except Exception as e:
            logger.error(f"Failed to get clips: {e}")

        return clips

    def prepare_clip(
        self,
        input_path: str,
        output_path: str,
        out_width: int = 1080,
        out_height: int = 1920,
        trim_tiktok_ending: bool = True
    ) -> bool:
        """Prepare clip: crop to 9:16, optionally trim TikTok ending."""
        info = self.get_video_info(input_path)
        if not info:
            return False

        duration = info["duration"]
        src_width = info["width"]
        src_height = info["height"]

        # Trim last 2 seconds if likely TikTok ending (videos often have that outro)
        end_trim = 0
        if trim_tiktok_ending and duration > 5:
            # Check for TikTok audio signature in last 3 seconds
            if self._has_tiktok_ending(input_path, duration):
                end_trim = 3
                logger.info(f"  Detected TikTok ending, trimming last {end_trim}s")

        actual_duration = duration - end_trim

        # Calculate 9:16 crop
        target_ratio = 9 / 16
        src_ratio = src_width / src_height

        if src_ratio > target_ratio:
            crop_height = src_height
            crop_width = int(src_height * target_ratio)
        else:
            crop_width = src_width
            crop_height = int(src_width / target_ratio)

        crop_x = (src_width - crop_width) // 2
        crop_y = (src_height - crop_height) // 2

        video_filter = f"crop={crop_width}:{crop_height}:{crop_x}:{crop_y},scale={out_width}:{out_height}"

        cmd = [
            "ffmpeg", "-y",
            "-i", input_path,
            "-t", str(actual_duration),
            "-vf", video_filter,
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "192k",
            output_path
        ]

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            return result.returncode == 0
        except Exception as e:
            logger.error(f"Prepare clip failed: {e}")
            return False

    def _has_tiktok_ending(self, video_path: str, duration: float) -> bool:
        """Detect TikTok outro sound in last few seconds."""
        # Extract audio from last 3 seconds and check for characteristic sound
        # TikTok ending has a distinctive volume spike / jingle
        try:
            # Get audio levels from last 3 seconds
            start = max(0, duration - 3)
            cmd = [
                "ffmpeg", "-y",
                "-ss", str(start),
                "-i", video_path,
                "-t", "3",
                "-af", "volumedetect",
                "-f", "null", "-"
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)

            # Check for sudden volume spike (TikTok outro is usually louder)
            stderr = result.stderr
            if "max_volume:" in stderr:
                # Parse max volume
                for line in stderr.split('\n'):
                    if "max_volume:" in line:
                        try:
                            vol = float(line.split("max_volume:")[1].split("dB")[0].strip())
                            # TikTok outros are typically loud (-5dB or higher)
                            if vol > -10:
                                return True
                        except:
                            pass
        except Exception:
            pass
        return False

    def concatenate_clips(
        self,
        clip_paths: list[str],
        output_path: str,
        music_path: Optional[str] = None,
        music_volume: float = 0.2
    ) -> bool:
        """Concatenate multiple clips with background music."""
        concat_file = self.temp_dir / "concat.txt"
        with open(concat_file, "w") as f:
            for path in clip_paths:
                f.write(f"file '{path}'\n")

        total_duration = sum(self.get_video_duration(p) or 0 for p in clip_paths)

        if music_path and Path(music_path).exists():
            audio_filter = (
                f"[1:a]volume={music_volume},"
                f"afade=t=in:st=0:d=1,"
                f"afade=t=out:st={max(0, total_duration-1)}:d=1[music];"
                f"[0:a][music]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            )
            cmd = [
                "ffmpeg", "-y",
                "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-i", music_path,
                "-filter_complex", audio_filter,
                "-map", "0:v",
                "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "192k",
                "-shortest",
                output_path
            ]
        else:
            cmd = [
                "ffmpeg", "-y",
                "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "192k",
                output_path
            ]

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            return result.returncode == 0
        except Exception as e:
            logger.error(f"Concat failed: {e}")
            return False
        finally:
            concat_file.unlink(missing_ok=True)

    def create_themed_compilation(
        self,
        theme_id: str,
        clips: list[dict],
        num_clips: int = 5,
        clip_duration: float = 8.0,
        music_volume: float = 0.2
    ) -> CompileResult:
        """Create a compilation for a specific theme."""
        theme_title = self.categorizer.get_theme_title(theme_id)
        logger.info(f"Creating compilation: {theme_title}")

        if len(clips) < num_clips:
            return CompileResult(
                success=False,
                error=f"Not enough clips for {theme_id}: have {len(clips)}, need {num_clips}"
            )

        # Select top clips by upvotes (sorted best first)
        sorted_clips = sorted(clips, key=lambda x: x.get("upvotes", 0), reverse=True)
        # Take from top performers with slight randomization
        top_pool = sorted_clips[:max(num_clips * 3, len(sorted_clips))]
        random.shuffle(top_pool)
        selected = top_pool[:num_clips]

        logger.info(f"Selected {len(selected)} clips:")
        for clip in selected:
            logger.info(f"  - [{clip['upvotes']} pts] {clip['title'][:50]}...")

        # Trim each clip
        trimmed_paths = []
        for i, clip in enumerate(selected):
            trimmed_path = str(self.temp_dir / f"trimmed_{i}.mp4")
            logger.info(f"Trimming clip {i+1}/{num_clips}...")

            if self.trim_clip(clip["path"], trimmed_path, clip_duration):
                trimmed_paths.append(trimmed_path)
            else:
                logger.warning(f"Failed to trim {clip['path']}")

        if len(trimmed_paths) < 3:
            return CompileResult(
                success=False,
                error=f"Only {len(trimmed_paths)} clips trimmed successfully"
            )

        # Pick music
        tracks = self.get_music_tracks()
        music_path = str(random.choice(tracks)) if tracks else None

        # Output filename
        timestamp = int(time.time())
        safe_theme = theme_id.replace(" ", "_")[:30]
        output_path = str(self.compilations_dir / f"{safe_theme}_{timestamp}.mp4")

        # Concatenate
        logger.info(f"Concatenating {len(trimmed_paths)} clips...")
        if self.concatenate_clips(trimmed_paths, output_path, music_path, music_volume):
            # Cleanup
            for path in trimmed_paths:
                Path(path).unlink(missing_ok=True)

            logger.info(f"Created: {output_path}")
            return CompileResult(
                success=True,
                output_path=output_path,
                theme=theme_id,
                title=theme_title,
                clips_used=len(trimmed_paths)
            )
        else:
            return CompileResult(success=False, error="Concatenation failed")

    def create_compilations(
        self,
        num_compilations: int = 5,
        clips_per_compilation: int = 5,
        clip_duration: float = 8.0,
        use_ollama: bool = True
    ) -> list[CompileResult]:
        """
        Create multiple themed compilations.

        Args:
            num_compilations: How many compilations to create
            clips_per_compilation: Clips per compilation
            clip_duration: Duration per clip in seconds
            use_ollama: Whether to use AI categorization
        """
        logger.info(f"Creating {num_compilations} compilations...")

        # Get all clips
        all_clips = self.get_all_clips()
        logger.info(f"Found {len(all_clips)} total clips")

        if len(all_clips) < clips_per_compilation:
            logger.error("Not enough clips to create any compilations")
            return []

        # Categorize clips by theme
        logger.info("Categorizing clips by theme...")
        categorized = self.categorizer.categorize_clips(all_clips, use_ollama=use_ollama)

        logger.info(f"Categorized into {len(categorized)} themes:")
        for theme, clips in sorted(categorized.items(), key=lambda x: -len(x[1])):
            logger.info(f"  {theme}: {len(clips)} clips")

        # Create compilations for themes with enough clips
        results = []
        themes_with_clips = [
            (theme, clips) for theme, clips in categorized.items()
            if len(clips) >= clips_per_compilation
        ]

        # Sort by number of clips (most first)
        themes_with_clips.sort(key=lambda x: -len(x[1]))

        used_clip_ids = set()

        for theme_id, clips in themes_with_clips[:num_compilations]:
            # Filter out already used clips
            available = [c for c in clips if c["id"] not in used_clip_ids]
            if len(available) < clips_per_compilation:
                continue

            result = self.create_themed_compilation(
                theme_id=theme_id,
                clips=available,
                num_clips=clips_per_compilation,
                clip_duration=clip_duration
            )
            results.append(result)

            if result.success:
                used_clip_ids.update(c["id"] for c in available[:clips_per_compilation])

        # Fallback: if no themed compilations, create general "fails" compilations
        if len(results) < num_compilations:
            remaining_clips = [c for c in all_clips if c["id"] not in used_clip_ids]
            remaining_needed = num_compilations - len(results)

            logger.info(f"Creating {remaining_needed} general compilations from {len(remaining_clips)} remaining clips...")

            for i in range(remaining_needed):
                if len(remaining_clips) < clips_per_compilation:
                    break

                random.shuffle(remaining_clips)
                batch = remaining_clips[:clips_per_compilation]

                result = self.create_themed_compilation(
                    theme_id="epic_fails",
                    clips=batch,
                    num_clips=clips_per_compilation,
                    clip_duration=clip_duration
                )
                results.append(result)

                if result.success:
                    used_clip_ids.update(c["id"] for c in batch)
                    remaining_clips = [c for c in remaining_clips if c["id"] not in used_clip_ids]

        return results

    def create_random_compilation(
        self,
        clips_per_compilation: int = 5,
        clip_duration: float = 8.0
    ) -> CompileResult:
        """Create a compilation from random clips (fallback when no themes match)."""
        all_clips = self.get_all_clips()

        if len(all_clips) < clips_per_compilation:
            return CompileResult(success=False, error="Not enough clips")

        random.shuffle(all_clips)
        selected = all_clips[:clips_per_compilation]

        return self.create_themed_compilation(
            theme_id="fails_compilation",
            clips=selected,
            num_clips=clips_per_compilation,
            clip_duration=clip_duration
        )
