#!/bin/bash

# Install cron job to run the scraper every 6 hours

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

CRON_CMD="0 */6 * * * cd $PROJECT_DIR && docker compose up --abort-on-container-exit >> $PROJECT_DIR/data/cron.log 2>&1"

# Check if cron job already exists
if crontab -l 2>/dev/null | grep -q "fail-clipper-gen"; then
    echo "Cron job already exists. Updating..."
    crontab -l | grep -v "fail-clipper-gen" | crontab -
fi

# Add the cron job
(crontab -l 2>/dev/null; echo "$CRON_CMD # fail-clipper-gen") | crontab -

echo "Cron job installed. The scraper will run every 6 hours."
echo "To view: crontab -l"
echo "To remove: crontab -l | grep -v 'fail-clipper-gen' | crontab -"
