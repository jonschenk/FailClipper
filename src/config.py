import os
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()


DEFAULT_SUBREDDITS = [
    # Classic fails
    "whatcouldgowrong",
    "instant_regret",
    "therewasanattempt",
    "Wellthatsucks",
    "yesyesyesno",
    "nononono",
    "maybemaybemaybe",
    "ChildrenFallingOver",
    "WinStupidPrizes",
    "holdmybeer",
    "holdmycosmo",
    "IdiotsInCars",
    "IdiotsNearlyDying",
    "hadtohurt",
    # Animal fails
    "AnimalsBeingDerps",
    "WhatsWrongWithYourDog",
    "WhatsWrongWithYourCat",
    "StartledCats",
    "AnimalsBeingJerks",
    "StoppedWorking",
    "AnimalsBeingGeniuses",
    "awwwtf",
    # Funny/viral
    "AbruptChaos",
    "Unexpected",
    "OneSecondBeforeDisast",
    "PerfectlyCutScreens",
    "BetterEveryLoop",
]

TIME_PERIODS = ["week", "month", "year"]  # Removed "day" since we want 48hr+ posts


@dataclass
class Config:
    user_agent: str = os.getenv("USER_AGENT", "fail-clipper/1.0 (educational project)")

    subreddits: list[str] = field(default_factory=lambda: (
        os.getenv("SUBREDDITS", "").split(",") if os.getenv("SUBREDDITS")
        else DEFAULT_SUBREDDITS
    ))

    # Filtering
    min_upvotes: int = int(os.getenv("MIN_UPVOTES", "150"))
    min_comments: int = int(os.getenv("MIN_COMMENTS", "10"))
    min_post_age_hours: int = int(os.getenv("MIN_POST_AGE_HOURS", "48"))
    min_duration: float = float(os.getenv("MIN_DURATION", "5.0"))
    max_duration: float = float(os.getenv("MAX_DURATION", "60.0"))
    max_clips_per_run: int = int(os.getenv("MAX_CLIPS_PER_RUN", "15"))

    # Paths
    data_dir: str = os.getenv("DATA_DIR", "./data")
    music_dir: str = os.getenv("MUSIC_DIR", "./music")
    font_path: str = os.getenv("FONT_PATH", "./fonts/NotoSans-Bold.ttf")

    # Rate limiting
    request_delay: float = float(os.getenv("REQUEST_DELAY", "2.0"))

    # Processing
    music_volume: float = float(os.getenv("MUSIC_VOLUME", "0.15"))
    caption_font_size: int = int(os.getenv("CAPTION_FONT_SIZE", "48"))

    # Discord (Phase 3)
    discord_bot_token: str = os.getenv("DISCORD_BOT_TOKEN", "")
    discord_channel_id: str = os.getenv("DISCORD_CHANNEL_ID", "")
    discord_owner_id: int = int(os.getenv("DISCORD_OWNER_ID", "0"))

    # YouTube (Phase 6)
    youtube_client_id: str = os.getenv("YOUTUBE_CLIENT_ID", "")
    youtube_client_secret: str = os.getenv("YOUTUBE_CLIENT_SECRET", "")
    youtube_refresh_token: str = os.getenv("YOUTUBE_REFRESH_TOKEN", "")

    # Video directories
    @property
    def videos_dir(self) -> str:
        """Base videos directory (legacy compatibility)."""
        return os.path.join(self.data_dir, "videos")

    @property
    def raw_videos_dir(self) -> str:
        """Original downloaded videos."""
        return os.path.join(self.data_dir, "videos", "raw")

    @property
    def preview_videos_dir(self) -> str:
        """Low-res previews for Discord."""
        return os.path.join(self.data_dir, "videos", "preview")

    @property
    def processed_videos_dir(self) -> str:
        """Aspect-corrected videos (no captions)."""
        return os.path.join(self.data_dir, "videos", "processed")

    @property
    def final_videos_dir(self) -> str:
        """Final videos ready for upload."""
        return os.path.join(self.data_dir, "videos", "final")

    @property
    def database_path(self) -> str:
        return os.path.join(self.data_dir, "clips.db")

    @property
    def state_path(self) -> str:
        return os.path.join(self.data_dir, "state.json")

    def ensure_directories(self) -> None:
        """Create all required directories."""
        dirs = [
            self.data_dir,
            self.raw_videos_dir,
            self.preview_videos_dir,
            self.processed_videos_dir,
            self.final_videos_dir,
        ]
        for d in dirs:
            os.makedirs(d, exist_ok=True)

    def validate(self) -> None:
        if not self.subreddits:
            raise ValueError("At least one subreddit is required")


config = Config()
