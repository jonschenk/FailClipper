"""
Audio-based TikTok outro detection.

Uses ffmpeg's silencedetect to find silence patterns near the end of videos
that typically indicate TikTok/social media splash screens.
"""

import os
import re
import subprocess
import logging
from pathlib import Path
from dataclasses import dataclass
from typing import Optional, List, Tuple

logger = logging.getLogger(__name__)

# Detection parameters
SILENCE_THRESHOLD_DB = -30  # dB below which is considered silence
MIN_SILENCE_DURATION = 0.3  # Minimum silence duration in seconds
OUTRO_SEARCH_PERCENT = 0.25  # Only look in last 25% of video


@dataclass
class DetectionResult:
    detected: bool
    trim_time: Optional[float] = None  # Where to trim (start of outro)
    confidence: str = ""  # Description of why we detected


def get_video_duration(video_path: str) -> Optional[float]:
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


def detect_silence_regions(video_path: str) -> List[Tuple[float, float, float]]:
    """
    Detect silence regions in a video using ffmpeg.

    Returns list of (start_time, end_time, duration) tuples.
    """
    cmd = [
        "ffmpeg", "-i", video_path,
        "-af", f"silencedetect=n={SILENCE_THRESHOLD_DB}dB:d={MIN_SILENCE_DURATION}",
        "-f", "null", "-"
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        output = result.stderr

        # Parse silence_start and silence_end pairs
        starts = re.findall(r"silence_start: ([\d.]+)", output)
        ends = re.findall(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", output)

        regions = []
        for i, start in enumerate(starts):
            start_time = float(start)
            if i < len(ends):
                end_time = float(ends[i][0])
                duration = float(ends[i][1])
            else:
                # Silence extends to end of video
                end_time = None
                duration = None
            regions.append((start_time, end_time, duration))

        return regions

    except Exception as e:
        logger.error(f"Silence detection failed: {e}")
        return []


def detect_outro(video_path: str) -> DetectionResult:
    """
    Detect TikTok/social media outro in a video.

    TikTok outro pattern: silence → short jingle (1-3s) → silence to end

    Returns DetectionResult with trim_time if detected.
    """
    duration = get_video_duration(video_path)
    if not duration or duration < 5:
        return DetectionResult(detected=False)

    # Get all silence regions
    regions = detect_silence_regions(video_path)
    if not regions:
        return DetectionResult(detected=False)

    # Find silence that extends to end of video
    final_silence = None
    for start, end, dur in regions:
        if end is None or (end >= duration - 0.5 and dur and dur >= 1.0):
            final_silence = (start, end, dur)
            break

    if not final_silence:
        return DetectionResult(detected=False)

    final_start = final_silence[0]

    # Look for the pattern: previous silence → short audio gap → final silence
    # The short audio gap is the TikTok jingle
    for i in range(len(regions) - 1, -1, -1):
        start, end, dur = regions[i]

        if end and dur:
            # Calculate gap between this silence ending and final silence starting
            gap_to_final = final_start - end

            # TikTok jingle is typically 1-4 seconds
            if 0.5 < gap_to_final < 5:
                # This silence ends right before a short jingle that leads to final silence
                # The outro starts where this silence ends (or slightly before)
                trim_point = end - 0.5 if end > 0.5 else 0

                logger.info(
                    f"Outro detected: silence at {start:.1f}s, "
                    f"jingle {gap_to_final:.1f}s, final silence at {final_start:.1f}s"
                )
                return DetectionResult(
                    detected=True,
                    trim_time=trim_point,
                    confidence="jingle_pattern"
                )

    # Fallback: just use the final silence start as trim point
    if final_silence[0] >= duration * 0.7:  # Only if in last 30%
        logger.info(f"Outro detected: final silence at {final_start:.1f}s")
        return DetectionResult(
            detected=True,
            trim_time=final_start,
            confidence="final_silence"
        )

    return DetectionResult(detected=False)


def get_trim_duration(video_path: str, reference_path: str = None) -> Optional[float]:
    """
    Get the duration to trim the video to (excluding outro).

    The reference_path parameter is kept for API compatibility but not used
    in the silence-based detection.

    Returns None if no outro detected, otherwise returns the new duration.
    """
    result = detect_outro(video_path)

    if result.detected and result.trim_time:
        # Trim slightly before the detected point
        trim_at = max(1.0, result.trim_time - 0.3)
        logger.info(f"Trimming video to {trim_at:.1f}s (outro at {result.trim_time:.1f}s)")
        return trim_at

    return None
