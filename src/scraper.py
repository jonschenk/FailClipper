import time
import json
import random
import logging
from pathlib import Path
from typing import Iterator
import requests
from .config import Config, TIME_PERIODS
from .database import PostRecord, Database

logger = logging.getLogger(__name__)


class RedditScraper:
    """Scrapes Reddit using public JSON endpoints (no API key required)."""

    def __init__(self, config: Config, database: Database):
        self.config = config
        self.database = database
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": config.user_agent
        })
        self.state = self._load_state()
        self.subreddit_scores = database.get_subreddit_scores()

    def _load_state(self) -> dict:
        """Load rotation state (which subreddit/period we're on)."""
        state_path = Path(self.config.state_path)
        if state_path.exists():
            try:
                return json.loads(state_path.read_text())
            except Exception:
                pass
        # Randomize starting position on fresh start
        return {
            "subreddit_idx": random.randint(0, len(self.config.subreddits) - 1),
            "period_idx": random.randint(0, len(TIME_PERIODS) - 1)
        }

    def _save_state(self) -> None:
        """Save rotation state for next run."""
        state_path = Path(self.config.state_path)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(self.state))

    def _rotate(self) -> None:
        """Move to next subreddit/period combination."""
        self.state["subreddit_idx"] += 1
        if self.state["subreddit_idx"] >= len(self.config.subreddits):
            self.state["subreddit_idx"] = 0
            self.state["period_idx"] += 1
            if self.state["period_idx"] >= len(TIME_PERIODS):
                self.state["period_idx"] = 0
        self._save_state()

    def _get_weighted_subreddit_order(self) -> list[str]:
        """Order subreddits by performance score (higher = tried first).

        Subreddits with no data yet get a neutral score of 1.0.
        Adds slight randomization so low-scoring subs still get sampled.
        """
        subs = list(self.config.subreddits)

        if not self.subreddit_scores:
            random.shuffle(subs)
            return subs

        # Weight by score with some randomness
        scored = [(s, self.subreddit_scores.get(s, 1.0)) for s in subs]
        # Add jitter so it's not purely deterministic
        scored = [(s, score * random.uniform(0.7, 1.3)) for s, score in scored]
        scored.sort(key=lambda x: -x[1])

        if self.subreddit_scores:
            top3 = [(s, f"{self.subreddit_scores.get(s, 1.0):.1f}x") for s, _ in scored[:3]]
            logger.info(f"Top subreddits by performance: {top3}")

        return [s for s, _ in scored]

    def get_video_posts(self) -> Iterator[PostRecord]:
        """Fetch videos from multiple subreddits, biased by performance."""
        total_found = 0
        attempts = 0
        max_attempts = len(self.config.subreddits) * len(TIME_PERIODS)

        # Use performance-weighted ordering when we have data
        weighted_subs = self._get_weighted_subreddit_order()
        sub_idx = 0

        while total_found < self.config.max_clips_per_run and attempts < max_attempts:
            subreddit = weighted_subs[sub_idx % len(weighted_subs)]
            period = TIME_PERIODS[self.state["period_idx"]]

            logger.info(f"Scraping r/{subreddit} top/{period}...")

            for post in self._fetch_subreddit(subreddit, period):
                yield post
                total_found += 1
                if total_found >= self.config.max_clips_per_run:
                    break

            sub_idx += 1
            if sub_idx % len(weighted_subs) == 0:
                self.state["period_idx"] = (self.state["period_idx"] + 1) % len(TIME_PERIODS)
            self._save_state()
            attempts += 1

            if total_found < self.config.max_clips_per_run:
                time.sleep(self.config.request_delay)

    def _fetch_subreddit(self, subreddit: str, period: str) -> Iterator[PostRecord]:
        """Fetch videos from a single subreddit/period."""
        url = f"https://www.reddit.com/r/{subreddit}/top.json"
        params = {"limit": 100, "t": period}

        try:
            response = self.session.get(url, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as e:
            logger.error(f"Failed to fetch r/{subreddit}: {e}")
            return

        posts = data.get("data", {}).get("children", [])
        logger.info(f"Fetched {len(posts)} posts from r/{subreddit}")

        now = time.time()
        min_age_seconds = self.config.min_post_age_hours * 3600

        # Collect valid posts first, then shuffle for variety
        valid_posts = []

        for item in posts:
            post = item.get("data", {})
            post_id = post.get("id", "")

            # Skip if already processed or in denylist
            if self.database.should_skip(post_id):
                continue

            # Check post age (must be OLD enough, not too new)
            created_utc = post.get("created_utc", 0)
            age_seconds = now - created_utc
            if age_seconds < min_age_seconds:
                continue  # Post is too new

            # Check upvotes
            score = post.get("score", 0)
            if score < self.config.min_upvotes:
                continue

            # Check comments
            num_comments = post.get("num_comments", 0)
            if num_comments < self.config.min_comments:
                continue

            # Must be a video post
            if not self._is_video_post(post):
                continue

            video_url = self._get_video_url(post)
            if not video_url:
                continue

            valid_posts.append((post, score, created_utc, num_comments, video_url))

        # Shuffle to add variety (weighted towards higher scores)
        random.shuffle(valid_posts)

        for post, score, created_utc, num_comments, video_url in valid_posts:
            title = post.get("title", "")
            post_age_hours = int((now - created_utc) / 3600)

            logger.debug(f"Found: [{score} pts, {post_age_hours}h old] {title[:50]}...")

            yield PostRecord(
                id=post.get("id", ""),
                title=title,
                url=video_url,
                upvotes=score,
                comments=num_comments,
                created_utc=int(created_utc),
                subreddit=subreddit,
            )

    def _is_video_post(self, post: dict) -> bool:
        if post.get("is_video"):
            return True
        if post.get("post_hint") == "hosted:video":
            return True
        url = post.get("url", "")
        if "v.redd.it" in url:
            return True
        return False

    def _get_video_url(self, post: dict) -> str | None:
        permalink = post.get("permalink", "")
        if permalink:
            return f"https://www.reddit.com{permalink}"
        return None
