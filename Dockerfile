FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    fonts-noto-color-emoji \
    fonts-noto-core \
    libass9 \
    fontconfig \
    && rm -rf /var/lib/apt/lists/*

# Copy TikTok Sans Bold (SIL Open Font License)
COPY fonts/TikTokSans-Bold.ttf /usr/share/fonts/truetype/tiktok/TikTokSans-Bold.ttf
RUN fc-cache -f

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

RUN mkdir -p /data/videos/raw /data/videos/preview /data/videos/processed /data/videos/final

ENV DATA_DIR=/data

CMD ["python", "-m", "src.main"]
