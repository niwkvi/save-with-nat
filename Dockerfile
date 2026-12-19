FROM python:3.12-slim

# system ffmpeg merges Instagram's separate video and sound
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 bot

# Deno solves YouTube's script challenge; Debian's Node is older than yt-dlp accepts
COPY --from=denoland/deno:bin-2.9.9 /deno /usr/local/bin/deno

ENV PYTHONUNBUFFERED=1 \
    IMAGEIO_FFMPEG_EXE=/usr/bin/ffmpeg

WORKDIR /app
# pinned versions from the lockfile, then the package itself
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps .

USER bot
CMD ["save-bot"]
