import sqlite3
from datetime import datetime
from typing import Optional
from dataclasses import dataclass
from enum import Enum


class ClipStatus(str, Enum):
    """State machine for clip lifecycle."""
    INGESTED = "INGESTED"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    APPROVED = "APPROVED"
    SCRAPPED = "SCRAPPED"
    READY_TO_UPLOAD = "READY_TO_UPLOAD"
    UPLOADED = "UPLOADED"
    FAILED = "FAILED"


@dataclass
class PostRecord:
    """Record from Reddit scraper (input to ingest)."""
    id: str
    title: str
    url: str
    upvotes: int
    comments: int
    created_utc: int
    subreddit: str = ""


@dataclass
class ClipRecord:
    """Full clip record from database."""
    id: str
    subreddit: str
    title: str
    video_url: str
    upvotes: int
    comments: int
    post_age_hours: int
    status: ClipStatus

    # Paths
    raw_video_path: Optional[str] = None
    preview_path: Optional[str] = None
    processed_path: Optional[str] = None
    final_path: Optional[str] = None

    # Human input
    caption: Optional[str] = None
    music_enabled: bool = False

    # Scoring
    popularity_score: Optional[float] = None
    queue_position: Optional[int] = None

    # Timestamps
    ingested_at: Optional[str] = None
    processed_at: Optional[str] = None
    approved_at: Optional[str] = None
    uploaded_at: Optional[str] = None

    # Upload tracking
    youtube_video_id: Optional[str] = None
    upload_error: Optional[str] = None


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            # Main clips table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS clips (
                    id TEXT PRIMARY KEY,
                    subreddit TEXT NOT NULL,
                    title TEXT NOT NULL,
                    video_url TEXT NOT NULL,
                    upvotes INTEGER NOT NULL,
                    comments INTEGER NOT NULL,
                    post_age_hours INTEGER NOT NULL,

                    -- Paths
                    raw_video_path TEXT,
                    preview_path TEXT,
                    processed_path TEXT,
                    final_path TEXT,

                    -- Human input
                    caption TEXT,
                    music_enabled INTEGER DEFAULT 0,

                    -- Scoring
                    popularity_score REAL,
                    queue_position INTEGER,

                    -- State
                    status TEXT NOT NULL DEFAULT 'INGESTED',

                    -- Timestamps
                    ingested_at TEXT,
                    processed_at TEXT,
                    approved_at TEXT,
                    uploaded_at TEXT,

                    -- Upload tracking
                    youtube_video_id TEXT,
                    upload_error TEXT
                )
            """)

            # Denylist table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS denylist (
                    reddit_post_id TEXT PRIMARY KEY,
                    reason TEXT,
                    added_at TEXT
                )
            """)

            # Analytics table for YouTube performance tracking
            conn.execute("""
                CREATE TABLE IF NOT EXISTS analytics (
                    clip_id TEXT PRIMARY KEY,
                    youtube_video_id TEXT NOT NULL,
                    subreddit TEXT NOT NULL,
                    views INTEGER DEFAULT 0,
                    likes INTEGER DEFAULT 0,
                    comments INTEGER DEFAULT 0,
                    last_checked_at TEXT,
                    uploaded_at TEXT,
                    FOREIGN KEY (clip_id) REFERENCES clips(id)
                )
            """)

            # Subreddit performance scores (aggregated)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS subreddit_scores (
                    subreddit TEXT PRIMARY KEY,
                    total_views INTEGER DEFAULT 0,
                    total_uploads INTEGER DEFAULT 0,
                    avg_views REAL DEFAULT 0,
                    score REAL DEFAULT 1.0,
                    updated_at TEXT
                )
            """)

            # Indexes
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_clips_status
                ON clips(status)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_clips_queue
                ON clips(queue_position)
                WHERE status = 'READY_TO_UPLOAD'
            """)

            conn.commit()

            # Migrate old data if exists
            self._migrate_old_schema(conn)

    def _migrate_old_schema(self, conn: sqlite3.Connection) -> None:
        """Migrate data from old 'posts' table to new 'clips' table."""
        cursor = conn.execute("""
            SELECT name FROM sqlite_master
            WHERE type='table' AND name='posts'
        """)
        if cursor.fetchone() is None:
            return

        # Check if already migrated
        cursor = conn.execute("SELECT COUNT(*) FROM clips")
        if cursor.fetchone()[0] > 0:
            return

        # Migrate old posts to new clips table
        cursor = conn.execute("""
            SELECT id, subreddit, title, url, upvotes, comments,
                   created_utc, video_path, status, downloaded_at,
                   uploaded_at, youtube_id
            FROM posts
        """)

        now = datetime.utcnow().isoformat()
        for row in cursor.fetchall():
            old_id, subreddit, title, url, upvotes, comments, \
                created_utc, video_path, old_status, downloaded_at, \
                uploaded_at, youtube_id = row

            # Map old status to new
            if old_status == "uploaded":
                new_status = ClipStatus.UPLOADED.value
            elif old_status == "downloaded":
                new_status = ClipStatus.INGESTED.value
            elif old_status == "failed":
                new_status = ClipStatus.FAILED.value
            else:
                new_status = ClipStatus.INGESTED.value

            # Calculate post age (approximate)
            post_age_hours = 48  # Default for old data

            conn.execute("""
                INSERT OR IGNORE INTO clips
                (id, subreddit, title, video_url, upvotes, comments,
                 post_age_hours, raw_video_path, status, ingested_at,
                 uploaded_at, youtube_video_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                old_id, subreddit or "", title, url, upvotes, comments,
                post_age_hours, video_path, new_status, downloaded_at,
                uploaded_at, youtube_id
            ))

        conn.commit()

    # -------------------------------------------------------------------------
    # Denylist operations
    # -------------------------------------------------------------------------

    def is_denied(self, post_id: str) -> bool:
        """Check if a post ID is in the denylist."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                "SELECT 1 FROM denylist WHERE reddit_post_id = ?",
                (post_id,)
            )
            return cursor.fetchone() is not None

    def add_to_denylist(self, post_id: str, reason: str = "SCRAPPED") -> None:
        """Add a post ID to the denylist."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO denylist (reddit_post_id, reason, added_at)
                VALUES (?, ?, ?)
            """, (post_id, reason, datetime.utcnow().isoformat()))
            conn.commit()

    # -------------------------------------------------------------------------
    # Clip existence checks
    # -------------------------------------------------------------------------

    def is_processed(self, post_id: str) -> bool:
        """Check if a post has already been ingested."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                "SELECT 1 FROM clips WHERE id = ?", (post_id,)
            )
            return cursor.fetchone() is not None

    def should_skip(self, post_id: str) -> bool:
        """Check if a post should be skipped (already ingested or denied)."""
        return self.is_processed(post_id) or self.is_denied(post_id)

    # -------------------------------------------------------------------------
    # Ingest operations
    # -------------------------------------------------------------------------

    def ingest_clip(
        self,
        post: PostRecord,
        raw_video_path: str,
        post_age_hours: int
    ) -> None:
        """Insert a newly downloaded clip with INGESTED status."""
        now = datetime.utcnow().isoformat()
        popularity = post.upvotes + (post.comments * 2)

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO clips
                (id, subreddit, title, video_url, upvotes, comments,
                 post_age_hours, raw_video_path, popularity_score,
                 status, ingested_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                post.id,
                post.subreddit,
                post.title,
                post.url,
                post.upvotes,
                post.comments,
                post_age_hours,
                raw_video_path,
                popularity,
                ClipStatus.INGESTED.value,
                now
            ))
            conn.commit()

    def mark_ingest_failed(self, post: PostRecord, error: str) -> None:
        """Record a failed ingest attempt."""
        now = datetime.utcnow().isoformat()

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO clips
                (id, subreddit, title, video_url, upvotes, comments,
                 post_age_hours, status, ingested_at, upload_error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                post.id,
                post.subreddit,
                post.title,
                post.url,
                post.upvotes,
                post.comments,
                0,
                ClipStatus.FAILED.value,
                now,
                error
            ))
            conn.commit()

    # -------------------------------------------------------------------------
    # State transitions
    # -------------------------------------------------------------------------

    def mark_ready_for_review(
        self,
        clip_id: str,
        preview_path: str,
        processed_path: str
    ) -> None:
        """Mark clip as processed and ready for Discord review."""
        now = datetime.utcnow().isoformat()

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE clips
                SET status = ?, preview_path = ?, processed_path = ?,
                    processed_at = ?
                WHERE id = ?
            """, (
                ClipStatus.READY_FOR_REVIEW.value,
                preview_path,
                processed_path,
                now,
                clip_id
            ))
            conn.commit()

    def mark_approved(
        self,
        clip_id: str,
        caption: str,
        music_enabled: bool = False
    ) -> None:
        """Mark clip as approved with user-provided caption."""
        now = datetime.utcnow().isoformat()

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE clips
                SET status = ?, caption = ?, music_enabled = ?, approved_at = ?
                WHERE id = ?
            """, (
                ClipStatus.APPROVED.value,
                caption,
                1 if music_enabled else 0,
                now,
                clip_id
            ))
            conn.commit()

    def mark_scrapped(self, clip_id: str) -> None:
        """Mark clip as scrapped and add to denylist."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE clips SET status = ? WHERE id = ?
            """, (ClipStatus.SCRAPPED.value, clip_id))
            conn.commit()

        self.add_to_denylist(clip_id, "SCRAPPED")

    def mark_ready_to_upload(self, clip_id: str, final_path: str) -> None:
        """Mark clip as ready for upload after post-processing."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE clips
                SET status = ?, final_path = ?
                WHERE id = ?
            """, (ClipStatus.READY_TO_UPLOAD.value, final_path, clip_id))
            conn.commit()

    def mark_uploaded(self, clip_id: str, youtube_video_id: str) -> None:
        """Mark clip as successfully uploaded."""
        now = datetime.utcnow().isoformat()

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE clips
                SET status = ?, youtube_video_id = ?, uploaded_at = ?,
                    upload_error = NULL
                WHERE id = ?
            """, (ClipStatus.UPLOADED.value, youtube_video_id, now, clip_id))
            conn.commit()

    def mark_upload_failed(self, clip_id: str, error: str) -> None:
        """Record upload failure (clip stays in queue for retry)."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE clips SET upload_error = ? WHERE id = ?
            """, (error, clip_id))
            conn.commit()

    # -------------------------------------------------------------------------
    # Queue operations
    # -------------------------------------------------------------------------

    def set_queue_position(self, clip_id: str, position: int) -> None:
        """Set the upload queue position for a clip."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                UPDATE clips SET queue_position = ? WHERE id = ?
            """, (position, clip_id))
            conn.commit()

    def get_next_upload(self) -> Optional[ClipRecord]:
        """Get the next clip ready for upload (lowest queue position)."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute("""
                SELECT * FROM clips
                WHERE status = ?
                ORDER BY queue_position ASC NULLS LAST, popularity_score DESC
                LIMIT 1
            """, (ClipStatus.READY_TO_UPLOAD.value,))
            row = cursor.fetchone()
            return self._row_to_clip(row) if row else None

    def get_next_for_upload(self) -> Optional[ClipRecord]:
        """Alias for get_next_upload."""
        return self.get_next_upload()

    # -------------------------------------------------------------------------
    # Query operations
    # -------------------------------------------------------------------------

    def get_clips_by_status(self, status: ClipStatus) -> list[ClipRecord]:
        """Get all clips with a specific status."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute("""
                SELECT * FROM clips WHERE status = ?
                ORDER BY popularity_score DESC
            """, (status.value,))
            return [self._row_to_clip(row) for row in cursor.fetchall()]

    def get_clip(self, clip_id: str) -> Optional[ClipRecord]:
        """Get a single clip by ID."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(
                "SELECT * FROM clips WHERE id = ?", (clip_id,)
            )
            row = cursor.fetchone()
            return self._row_to_clip(row) if row else None

    def get_next_for_review(self) -> Optional[ClipRecord]:
        """Get the next clip ready for Discord review."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute("""
                SELECT * FROM clips
                WHERE status = ?
                ORDER BY popularity_score DESC
                LIMIT 1
            """, (ClipStatus.READY_FOR_REVIEW.value,))
            row = cursor.fetchone()
            return self._row_to_clip(row) if row else None

    def _row_to_clip(self, row: sqlite3.Row) -> ClipRecord:
        """Convert a database row to a ClipRecord."""
        return ClipRecord(
            id=row["id"],
            subreddit=row["subreddit"],
            title=row["title"],
            video_url=row["video_url"],
            upvotes=row["upvotes"],
            comments=row["comments"],
            post_age_hours=row["post_age_hours"],
            status=ClipStatus(row["status"]),
            raw_video_path=row["raw_video_path"],
            preview_path=row["preview_path"],
            processed_path=row["processed_path"],
            final_path=row["final_path"],
            caption=row["caption"],
            music_enabled=bool(row["music_enabled"]),
            popularity_score=row["popularity_score"],
            queue_position=row["queue_position"],
            ingested_at=row["ingested_at"],
            processed_at=row["processed_at"],
            approved_at=row["approved_at"],
            uploaded_at=row["uploaded_at"],
            youtube_video_id=row["youtube_video_id"],
            upload_error=row["upload_error"]
        )

    # -------------------------------------------------------------------------
    # Stats
    # -------------------------------------------------------------------------

    # -------------------------------------------------------------------------
    # Analytics operations
    # -------------------------------------------------------------------------

    def get_uploaded_clips_for_analytics(self, min_age_hours: int = 48) -> list[ClipRecord]:
        """Get uploaded clips that are old enough for meaningful analytics."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute("""
                SELECT * FROM clips
                WHERE status = ? AND youtube_video_id IS NOT NULL
                AND uploaded_at IS NOT NULL
                AND datetime(uploaded_at) <= datetime('now', ?)
            """, (
                ClipStatus.UPLOADED.value,
                f'-{min_age_hours} hours'
            ))
            return [self._row_to_clip(row) for row in cursor.fetchall()]

    def upsert_analytics(self, clip_id: str, youtube_video_id: str,
                         subreddit: str, views: int, likes: int,
                         comments: int, uploaded_at: str) -> None:
        """Insert or update analytics for a clip."""
        now = datetime.utcnow().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                INSERT INTO analytics (clip_id, youtube_video_id, subreddit,
                                       views, likes, comments, last_checked_at, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(clip_id) DO UPDATE SET
                    views = excluded.views,
                    likes = excluded.likes,
                    comments = excluded.comments,
                    last_checked_at = excluded.last_checked_at
            """, (clip_id, youtube_video_id, subreddit, views, likes,
                  comments, now, uploaded_at))
            conn.commit()

    def update_subreddit_scores(self) -> None:
        """Recalculate subreddit performance scores from analytics data."""
        now = datetime.utcnow().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            # Get aggregated stats per subreddit
            rows = conn.execute("""
                SELECT subreddit,
                       SUM(views) as total_views,
                       COUNT(*) as total_uploads,
                       AVG(views) as avg_views
                FROM analytics
                GROUP BY subreddit
            """).fetchall()

            if not rows:
                return

            # Find the overall average for normalization
            overall_avg = conn.execute(
                "SELECT AVG(views) FROM analytics"
            ).fetchone()[0] or 1

            for sub, total_views, total_uploads, avg_views in rows:
                # Score = subreddit avg / overall avg
                # >1.0 means above average, <1.0 means below
                # Minimum 0.3 so low-performing subs still get some clips
                score = max(0.3, (avg_views or 0) / overall_avg)

                conn.execute("""
                    INSERT INTO subreddit_scores
                        (subreddit, total_views, total_uploads, avg_views, score, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(subreddit) DO UPDATE SET
                        total_views = excluded.total_views,
                        total_uploads = excluded.total_uploads,
                        avg_views = excluded.avg_views,
                        score = excluded.score,
                        updated_at = excluded.updated_at
                """, (sub, total_views, total_uploads, avg_views, score, now))

            conn.commit()

    def get_subreddit_scores(self) -> dict[str, float]:
        """Get subreddit performance scores. Returns {subreddit: score}."""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT subreddit, score FROM subreddit_scores"
            ).fetchall()
            return dict(rows)

    def get_stats(self) -> dict:
        """Get statistics about clips in the database."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute("""
                SELECT status, COUNT(*) FROM clips GROUP BY status
            """)
            stats = dict(cursor.fetchall())

            cursor = conn.execute("SELECT COUNT(*) FROM clips")
            stats["total"] = cursor.fetchone()[0]

            cursor = conn.execute("SELECT COUNT(*) FROM denylist")
            stats["denied"] = cursor.fetchone()[0]

            # Subreddit breakdown
            cursor = conn.execute("""
                SELECT subreddit, COUNT(*) FROM clips
                WHERE status NOT IN ('FAILED', 'SCRAPPED')
                GROUP BY subreddit ORDER BY COUNT(*) DESC
            """)
            stats["by_subreddit"] = dict(cursor.fetchall())

            return stats
