#!/bin/bash

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

usage() {
    echo "Usage: ./run.sh <command>"
    echo ""
    echo "Commands:"
    echo "  ingest       Scrape Reddit and download new clips"
    echo "  process      Create preview + processed videos (9:16)"
    echo "  pipeline     Run ingest + process (for cron scheduling)"
    echo "  bot          Run Discord bot for clip review"
    echo "  postprocess  Burn captions + add music to approved clips"
    echo "  upload       Upload one clip to YouTube"
    echo "  analytics    Collect YouTube performance data"
    echo "  cron         Install/update cron job for scheduled pipeline runs"
    echo "  status       Show database stats"
    echo "  videos       List all videos by stage"
    echo "  clean        Remove all data and reset"
    echo "  shell        Open shell in container"
    echo "  build        Build the Docker image only"
    echo ""
}

cmd_ingest() {
    echo -e "${GREEN}Building and starting ingest job...${NC}"
    docker compose build --quiet
    docker compose run --rm scraper python -m src.main ingest
}

cmd_build() {
    echo -e "${GREEN}Building image...${NC}"
    docker compose build
}

cmd_status() {
    echo -e "${YELLOW}=== Database Stats ===${NC}"
    if [ -f "./data/clips.db" ]; then
        docker compose run --rm scraper python -m src.main status
        echo ""
        echo -e "${CYAN}Rotation State:${NC}"
        if [ -f "./data/state.json" ]; then
            cat ./data/state.json
            echo ""
        else
            echo "No state yet"
        fi
    else
        echo "No database yet. Run './run.sh ingest' first."
    fi
}

cmd_videos() {
    echo -e "${YELLOW}=== Raw Videos ===${NC}"
    if [ -d "./data/videos/raw" ]; then
        count=$(find ./data/videos/raw -name '*.mp4' 2>/dev/null | wc -l)
        if [ "$count" -gt 0 ]; then
            ls -lhS ./data/videos/raw/*.mp4 2>/dev/null | head -10
            echo -e "${CYAN}Total: $count videos${NC}"
        else
            echo "No raw videos yet."
        fi
    else
        echo "No raw videos directory."
    fi

    echo ""
    echo -e "${YELLOW}=== Preview Videos (for Discord) ===${NC}"
    if [ -d "./data/videos/preview" ]; then
        count=$(find ./data/videos/preview -name '*.mp4' 2>/dev/null | wc -l)
        if [ "$count" -gt 0 ]; then
            ls -lhS ./data/videos/preview/*.mp4 2>/dev/null | head -10
            echo -e "${CYAN}Total: $count videos${NC}"
        else
            echo "No preview videos yet."
        fi
    else
        echo "No preview videos directory."
    fi

    echo ""
    echo -e "${YELLOW}=== Processed Videos (9:16) ===${NC}"
    if [ -d "./data/videos/processed" ]; then
        count=$(find ./data/videos/processed -name '*.mp4' 2>/dev/null | wc -l)
        if [ "$count" -gt 0 ]; then
            ls -lhS ./data/videos/processed/*.mp4 2>/dev/null | head -10
            echo -e "${CYAN}Total: $count videos${NC}"
        else
            echo "No processed videos yet."
        fi
    else
        echo "No processed videos directory."
    fi

    echo ""
    echo -e "${YELLOW}=== Final Videos (ready to upload) ===${NC}"
    if [ -d "./data/videos/final" ]; then
        count=$(find ./data/videos/final -name '*.mp4' 2>/dev/null | wc -l)
        if [ "$count" -gt 0 ]; then
            ls -lhS ./data/videos/final/*.mp4 2>/dev/null | head -10
            echo -e "${CYAN}Total: $count videos${NC}"
        else
            echo "No final videos yet."
        fi
    else
        echo "No final videos directory."
    fi
}

cmd_clean() {
    echo -e "${RED}This will delete all videos and reset the database.${NC}"
    read -p "Are you sure? (y/N) " confirm
    if [ "$confirm" = "y" ] || [ "$confirm" = "Y" ]; then
        docker run --rm -v "$(pwd)/data:/data" alpine sh -c \
            "rm -rf /data/videos /data/clips.db /data/state.json" 2>/dev/null || \
        sudo rm -rf ./data/videos ./data/clips.db ./data/state.json
        echo -e "${GREEN}Cleaned.${NC}"
    else
        echo "Cancelled."
    fi
}

cmd_shell() {
    docker compose run --rm scraper /bin/bash
}

cmd_process() {
    echo -e "${GREEN}Starting processing job...${NC}"
    docker compose build --quiet
    docker compose run --rm scraper python -m src.main process
}

cmd_bot() {
    echo -e "${GREEN}Starting Discord bot (persistent service)...${NC}"
    docker compose build --quiet
    docker compose up -d bot
    echo -e "${GREEN}Bot is running in the background.${NC}"
    echo "  Logs:  docker compose logs -f bot"
    echo "  Stop:  docker compose stop bot"
}

cmd_pipeline() {
    echo -e "${GREEN}Starting pipeline (ingest + process)...${NC}"
    docker compose build --quiet
    docker compose run --rm scraper python -m src.main pipeline
}

cmd_postprocess() {
    echo -e "${GREEN}Starting post-processing job...${NC}"
    docker compose build --quiet
    docker compose run --rm scraper python -m src.main postprocess "$@"
}

cmd_upload() {
    echo -e "${GREEN}Uploading one clip to YouTube...${NC}"
    docker compose build --quiet
    docker compose run --rm scraper python -m src.main upload
}

cmd_analytics() {
    echo -e "${GREEN}Collecting YouTube analytics...${NC}"
    docker compose build --quiet
    docker compose run --rm scraper python -m src.main analytics
}

cmd_cron() {
    PIPELINE_SCHEDULE="${2:-0 */6 * * *}"
    UPLOAD_SCHEDULE="${3:-0 14,17,21 * * *}"

    PIPELINE_CMD="cd $SCRIPT_DIR && ./run.sh pipeline >> ./data/pipeline.log 2>&1"
    UPLOAD_CMD="cd $SCRIPT_DIR && ./run.sh upload >> ./data/upload.log 2>&1"

    PIPELINE_MARKER="# fail-clipper-pipeline"
    UPLOAD_MARKER="# fail-clipper-upload"

    # Remove existing entries if present
    crontab -l 2>/dev/null | grep -v "$PIPELINE_MARKER" | grep -v "$UPLOAD_MARKER" | crontab -

    # Add new entries
    (crontab -l 2>/dev/null; echo "$PIPELINE_SCHEDULE $PIPELINE_CMD $PIPELINE_MARKER"; echo "$UPLOAD_SCHEDULE $UPLOAD_CMD $UPLOAD_MARKER") | crontab -

    echo -e "${GREEN}Cron jobs installed:${NC}"
    echo ""
    echo -e "${YELLOW}Pipeline (ingest + process):${NC}"
    echo "  Schedule: $PIPELINE_SCHEDULE"
    echo ""
    echo -e "${YELLOW}Upload (to YouTube):${NC}"
    echo "  Schedule: $UPLOAD_SCHEDULE (default: 2pm, 5pm, 9pm)"
    echo ""
    echo "  To customize: ./run.sh cron \"0 */6 * * *\" \"0 10,22 * * *\""
    echo "  To remove: crontab -e and delete the fail-clipper lines"
    echo ""
    echo -e "${CYAN}Current crontab:${NC}"
    crontab -l 2>/dev/null | grep "fail-clipper"
}

case "${1:-}" in
    ingest)      cmd_ingest ;;
    start)       cmd_ingest ;;  # Alias for backwards compatibility
    process)     cmd_process ;;
    pipeline)    cmd_pipeline ;;
    bot)         cmd_bot ;;
    postprocess) cmd_postprocess "$2" ;;
    upload)      cmd_upload ;;
    analytics)   cmd_analytics ;;
    cron)        cmd_cron "$@" ;;
    build)       cmd_build ;;
    status)      cmd_status ;;
    videos)      cmd_videos ;;
    clean)       cmd_clean ;;
    shell)       cmd_shell ;;
    *)           usage ;;
esac
