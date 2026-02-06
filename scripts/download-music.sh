#!/bin/bash

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MUSIC_DIR="$SCRIPT_DIR/../music"

mkdir -p "$MUSIC_DIR"
cd "$MUSIC_DIR"

echo "=== Downloading royalty-free music ==="
echo ""

# Kevin MacLeod tracks (CC-BY, credit required)
# Direct links from incompetech.com
echo "[Kevin MacLeod - CC-BY License]"

download_km() {
    local name="$1"
    local file="$2"
    if [ ! -f "$file" ]; then
        echo "  Downloading: $file"
        curl -sL "https://incompetech.com/music/royalty-free/mp3-royaltyfree/$name.mp3" -o "$file"
        # Verify it's actually an MP3
        if ! file "$file" | grep -q "Audio"; then
            echo "    Failed (not valid MP3), removing..."
            rm -f "$file"
        fi
    else
        echo "  Already exists: $file"
    fi
}

download_km "Sneaky%20Snitch" "sneaky_snitch.mp3"
download_km "Monkeys%20Spinning%20Monkeys" "monkeys_spinning_monkeys.mp3"
download_km "Fluffing%20a%20Duck" "fluffing_a_duck.mp3"
download_km "Who%20Likes%20to%20Party" "who_likes_to_party.mp3"
download_km "Carefree" "carefree.mp3"
download_km "Happy%20Boy%20End%20Theme" "happy_boy_end_theme.mp3"

echo ""

# Classical from Internet Archive (Public Domain)
echo "[Classical - Public Domain]"

download_archive() {
    local url="$1"
    local file="$2"
    if [ ! -f "$file" ]; then
        echo "  Downloading: $file"
        curl -sL "$url" -o "$file"
        # Verify it's actually an MP3
        if ! file "$file" | grep -q "Audio"; then
            echo "    Failed (not valid MP3), removing..."
            rm -f "$file"
        fi
    else
        echo "  Already exists: $file"
    fi
}

# Chopin Nocturne Op.9 No.2 from Musopen collection
download_archive \
    "https://archive.org/download/musopen-chopin/Nocturne%20Op.%209%20no.%202%20in%20E%20flat%20major.mp3" \
    "chopin_nocturne_op9_no2.mp3"

# Beethoven Fur Elise
download_archive \
    "https://archive.org/download/fur-elise_202107/Fur%20Elise.mp3" \
    "beethoven_fur_elise.mp3"

# Satie Gymnopedie No.1
download_archive \
    "https://archive.org/download/gymnopedie/Gymnopedie%20No%201.mp3" \
    "satie_gymnopedie_no1.mp3"

# Bach Cello Suite No.1 Prelude
download_archive \
    "https://archive.org/download/musopen-cello-702/Johann%20Sebastian%20Bach%20-%20Cello%20Suite%20No.%201%20in%20G%20major%20BWV%201007%20-%20I.%20Prelude.mp3" \
    "bach_cello_suite_prelude.mp3"

# Debussy Clair de Lune
download_archive \
    "https://archive.org/download/musopen-piano-860/Claude%20Debussy%20-%20Suite%20bergamasque%20-%20III.%20Clair%20de%20Lune.mp3" \
    "debussy_clair_de_lune.mp3"

echo ""
echo "=== Download complete ==="
echo ""
echo "Valid MP3 files in $MUSIC_DIR:"
ls -lhS "$MUSIC_DIR"/*.mp3 2>/dev/null | grep -v LICENSE || echo "No files downloaded"

echo ""
echo "=== LICENSE INFO ==="
echo ""
echo "Kevin MacLeod tracks (CC-BY 4.0):"
echo "  Credit: Music by Kevin MacLeod (incompetech.com)"
echo "  License: CC-BY 4.0 - https://creativecommons.org/licenses/by/4.0/"
echo ""
echo "Classical tracks: Public Domain (no attribution required)"
echo "  Source: Musopen via Internet Archive"
