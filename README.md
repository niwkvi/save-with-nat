# Save with Nat

A Telegram bot that shows posts from Instagram, TikTok, Threads and YouTube Shorts right in the chat, without an account or a VPN.

In Telegram: [@save_with_nat_bot](https://t.me/save_with_nat_bot)

Built with aiogram, yt-dlp, gallery-dl and ffmpeg.

## Features

- Instagram reels, posts and carousels
- TikTok videos and photo posts
- Threads posts with their text, photos and videos
- YouTube Shorts
- Share links, short links and links inside Google redirects
- Videos in H.264, so they play on every device, and photos in full size
- The caption behind a Text button, the original behind Open

## Run locally

```sh
cp .env.example .env    # put the token from @BotFather in BOT_TOKEN
uv run save-bot
```

## Deploy

```sh
docker build -t save-bot .
docker run -d --restart=always --env-file .env save-bot
```

The bot keeps nothing on disk. With a public address in `WEBHOOK_URL` and a `PORT`, it takes updates by webhook and shows a status page on `/`. On Render both are set automatically. Otherwise it polls, and it won't start while the token has a webhook, so use a separate test bot for local runs. Cookies of a spare account in `COOKIES_FILE` (Instagram), `THREADS_COOKIES_FILE` (Threads) and `YOUTUBE_COOKIES_FILE` (YouTube, which asks servers like Render to sign in) open the posts shown only to signed-in visitors; the bot always tries without them first. Set `ADMIN_CHAT_ID` to your Telegram user id to get unexpected errors in a chat. A systemd unit is in `deploy/`.

Instagram and TikTok change often, and a new yt-dlp release is usually the fix.

## Lint and tests

```sh
uvx pre-commit run --all-files    # ruff and file checks
uv run pytest -q
```

GitHub Actions runs both on every push.

## Author

- Natalya Inichkina
