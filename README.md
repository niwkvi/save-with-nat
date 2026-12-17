# Save with Nat

A Telegram bot that turns Instagram and TikTok links into the videos themselves. No ads, nothing in between.

Built with aiogram, yt-dlp and ffmpeg.

## Features

- Instagram reels and video posts, TikTok videos, sent back as playable videos
- Short and share links too: `vm.tiktok.com`, `tiktok.com/t/…`, links with tracking or text around them
- The best quality Telegram plays on every device: H.264 and AAC in an MP4, never re-encoded
- A button back to the original post

Photos, carousels, TikTok photo posts and Threads are next.

## Run locally

Needs [uv](https://docs.astral.sh/uv/). ffmpeg comes with the `imageio-ffmpeg` wheel, or the system one is used if it is on PATH.

```sh
cp .env.example .env    # put the token from @BotFather in BOT_TOKEN
uv run save-bot
```

## Deploy

```sh
docker build -t save-bot .
docker run -d --restart=always --env-file .env save-bot
```

The bot keeps nothing: each video lives in a temporary folder until it is sent. Telegram's cloud Bot API takes uploads up to 50 MB; point `BOT_API_URL` at a [local Bot API server](https://github.com/tdlib/telegram-bot-api) to send files up to 2000 MB. Set `ALLOWED_USERS` to keep the bot to yourself, and `ADMIN_CHAT_ID` to get unexpected errors in a chat.

Instagram shows some posts only to a signed-in visitor and limits anonymous requests from server IPs. If reels stop coming through, export cookies from a browser signed in to a spare account (in the Netscape `cookies.txt` format) and set `COOKIES_FILE`. Keep that file out of the repository.

Webhook and polling work as in [Stick with Nat](https://github.com/niwkvi/stick-with-nat): with `WEBHOOK_URL` and `PORT` the bot takes updates by webhook and shows a status page on `/`; otherwise it polls, and won't start while the token has a webhook. Use a separate test bot for local runs. A systemd unit is in `deploy/`.

Keep yt-dlp current: Instagram and TikTok change often, and a new release is usually the fix.

## Lint and tests

```sh
uvx pre-commit run --all-files    # ruff and file checks
uv run pytest -q
```

GitHub Actions runs both on every push.

## Author

- Natalya Inichkina
