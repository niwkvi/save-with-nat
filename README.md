# Save with Nat

A Telegram bot: send a link from Instagram, TikTok, Threads or YouTube Shorts and see the post right in the chat. No account, no VPN, no ads.

Built with aiogram, yt-dlp, gallery-dl and ffmpeg.

## Features

- Instagram reels, video posts, photos and carousels
- TikTok videos and photo posts, the photos themselves rather than a slideshow video
- Threads posts: the text, with every photo and video
- YouTube Shorts
- Short and share links too: `vm.tiktok.com`, `tiktok.com/t/…`, `instagram.com/share/…`, `threads.com/share/…`, links with tracking or text around them
- Videos in the best quality Telegram plays on every device: H.264 and AAC in an MP4, never re-encoded. Photos in full size
- The post's text: right away for Threads, behind a Text button for the rest. And a button back to the original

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

Instagram shows some posts only to a signed-in visitor and limits anonymous requests from server IPs. Without cookies the bot still saves public reels and videos, and from a photo post it gets only the first photo, as Instagram shows it on other sites. With cookies of a spare account (exported from a browser in the Netscape `cookies.txt` format) set in `COOKIES_FILE`, it gets whole carousels in full size and the posts Instagram hides from visitors. It always tries without them first. Threads works the same way: most posts come through without signing in, and cookies from threads.com in `THREADS_COOKIES_FILE` open the ones it shows only to signed-in visitors. Keep these files out of the repository.

With `WEBHOOK_URL` and `PORT` set, the bot takes updates by webhook and shows a status page on `/`; otherwise it polls, and won't start while the token has a webhook. Use a separate test bot for local runs. A systemd unit is in `deploy/`.

Keep yt-dlp current: Instagram and TikTok change often, and a new release is usually the fix.

## Lint and tests

```sh
uvx pre-commit run --all-files    # ruff and file checks
uv run pytest -q
```

GitHub Actions runs both on every push.

## Author

- Natalya Inichkina
