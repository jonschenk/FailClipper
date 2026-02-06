import logging
import sys
import time
from .config import config
from .database import Database
from .scraper import RedditScraper
from .downloader import VideoDownloader

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)


def ingest():
    """Ingest job: scrape Reddit and download new clips."""
    logger.info("Starting ingest job...")

    try:
        config.validate()
    except ValueError as e:
        logger.error(f"Configuration error: {e}")
        sys.exit(1)

    # Ensure all directories exist
    config.ensure_directories()

    db = Database(config.database_path)
    scraper = RedditScraper(config, db)
    downloader = VideoDownloader(config)

    ingested = 0
    failed = 0
    skipped = 0

    for post in scraper.get_video_posts():
        if ingested >= config.max_clips_per_run:
            logger.info(f"Reached max clips per run ({config.max_clips_per_run})")
            break

        # Double-check (scraper should already filter these)
        if db.should_skip(post.id):
            logger.debug(f"Skipping: {post.id}")
            skipped += 1
            continue

        result = downloader.download(post)

        if result.success:
            # Calculate post age in hours
            post_age_hours = int((time.time() - post.created_utc) / 3600)

            db.ingest_clip(
                post=post,
                raw_video_path=result.video_path,
                post_age_hours=post_age_hours
            )
            ingested += 1
            logger.info(f"Ingested: {post.id} ({post_age_hours}h old, {post.upvotes} upvotes)")
        else:
            db.mark_ingest_failed(post, result.error)
            failed += 1

    stats = db.get_stats()
    logger.info(f"Ingest complete: {ingested} ingested, {failed} failed, {skipped} skipped")
    logger.info(f"Database stats: {stats}")


def process():
    """Processing job: create preview and processed videos for all ingested clips."""
    logger.info("Starting processing job...")

    config.ensure_directories()
    db = Database(config.database_path)

    from .processor import VideoProcessor
    processor = VideoProcessor(config, db)

    stats = processor.process_all_ingested()

    logger.info(f"Processing complete: {stats['processed']}/{stats['total']} succeeded, {stats['failed']} failed")


def status():
    """Show database statistics."""
    db = Database(config.database_path)
    stats = db.get_stats()

    print("\n=== Clip Statistics ===")
    print(f"Total clips: {stats.get('total', 0)}")
    print(f"Denied posts: {stats.get('denied', 0)}")
    print()

    print("By status:")
    for status_name in ['INGESTED', 'READY_FOR_REVIEW', 'APPROVED', 'SCRAPPED',
                        'READY_TO_UPLOAD', 'UPLOADED', 'FAILED']:
        count = stats.get(status_name, 0)
        if count > 0:
            print(f"  {status_name}: {count}")

    print()
    if stats.get("by_subreddit"):
        print("By subreddit:")
        for sub, count in stats["by_subreddit"].items():
            print(f"  r/{sub}: {count}")

    # Show subreddit performance scores if available
    scores = db.get_subreddit_scores()
    if scores:
        print()
        print("Subreddit performance (from YouTube analytics):")
        for sub, score in sorted(scores.items(), key=lambda x: -x[1]):
            bar = "+" * int(score * 5)
            print(f"  r/{sub}: {score:.1f}x {bar}")


def postprocess():
    """Post-process approved clips: burn captions, add music."""
    logger.info("Starting post-processing job...")

    config.ensure_directories()
    db = Database(config.database_path)

    # If --redo flag, reset READY_TO_UPLOAD clips back to APPROVED
    if "--redo" in sys.argv:
        import sqlite3
        with sqlite3.connect(config.database_path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM clips WHERE status = 'READY_TO_UPLOAD'"
            ).fetchone()[0]
            if count > 0:
                conn.execute(
                    "UPDATE clips SET status = 'APPROVED' WHERE status = 'READY_TO_UPLOAD'"
                )
                conn.commit()
                logger.info(f"Reset {count} clips back to APPROVED for re-processing")

    from .postprocess import PostProcessor
    processor = PostProcessor(config, db)

    stats = processor.postprocess_all_approved()

    logger.info(f"Post-processing complete: {stats['processed']}/{stats['total']} succeeded, {stats['failed']} failed")


def analytics():
    """Collect YouTube analytics and update subreddit scores."""
    logger.info("Starting analytics collection...")

    from .analytics import run_analytics
    result = run_analytics(config)

    if result is None:
        logger.error("Analytics collection failed")
    else:
        logger.info(f"Analytics: {result['collected']} videos checked, {result['total_views']} total views")


def pipeline():
    """Run full ingest + process pipeline."""
    logger.info("=== Running pipeline: ingest + process ===")

    # Collect analytics first to update subreddit scores before scraping
    logger.info("--- Updating analytics ---")
    try:
        from .analytics import run_analytics
        run_analytics(config)
    except Exception as e:
        logger.warning(f"Analytics collection skipped: {e}")

    ingest()
    process()
    logger.info("=== Pipeline complete. Clips ready for review in Discord. ===")


def upload():
    """Upload one clip to YouTube."""
    logger.info("Starting YouTube upload...")

    from .uploader import run_upload_worker
    result = run_upload_worker(config)

    if result is None:
        logger.info("No clips to upload")
    elif result.success:
        logger.info(f"Upload successful: {result.video_url}")
    else:
        logger.error(f"Upload failed: {result.error}")


def bot():
    """Run the Discord bot for human review."""
    logger.info("Starting Discord bot...")

    from .bot import run_bot
    run_bot(config)


def main():
    """Entry point - defaults to ingest."""
    if len(sys.argv) > 1:
        command = sys.argv[1]
        if command == "status":
            status()
        elif command == "ingest":
            ingest()
        elif command == "process":
            process()
        elif command == "postprocess":
            postprocess()
        elif command == "pipeline":
            pipeline()
        elif command == "upload":
            upload()
        elif command == "analytics":
            analytics()
        elif command == "bot":
            bot()
        else:
            print(f"Unknown command: {command}")
            print("Available: ingest, process, postprocess, pipeline, upload, analytics, bot, status")
            sys.exit(1)
    else:
        ingest()


if __name__ == "__main__":
    main()
