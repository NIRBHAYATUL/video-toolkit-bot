# Video Toolkit Bot

A Telegram bot for handling large video files from a phone: download, cut, merge and upload to YouTube, with a 2 GB per-file limit. It runs on GitHub Actions, so it needs no server.

## Commands

| Command | What it does |
| --- | --- |
| send any video or file | saves it as the current "last" file |
| `/dl <url> [height]` | download a video with yt-dlp (default 720p) |
| `/ytv <url>` | download at max quality, never below 720p |
| `/ytt <url> [lang]` | download the transcript or subtitles (default `en`) |
| `/cut <start> <end>` | cut the last file, e.g. `/cut 00:01:30 00:05:00` |
| `/add`, `/list`, `/clear` | manage the merge list |
| `/merge` | join everything in the list, in order |
| `/yt [title]` | upload the last file to YouTube as unlisted |

Files larger than 2 GB are split into parts automatically before upload.

## How it runs

- Python 3 with Telethon, yt-dlp, and ffmpeg/ffprobe.
- `.github/workflows/bot.yml` starts the bot in a GitHub Actions job and restarts it on a schedule.

## Setup

Set these as environment variables (repository secrets for the Actions workflow):

| Variable | What it is |
| --- | --- |
| `API_ID`, `API_HASH` | Telegram API credentials from my.telegram.org |
| `BOT_TOKEN` | bot token from BotFather |
| `OWNER_IDS` | comma-separated Telegram user ids allowed to use it; empty means anyone |
| `WORK_DIR` | scratch directory for downloads (default `/tmp/work`) |
| `SESSION` | Telethon session file path (default `/tmp/botsession`) |

## License

MIT - see [LICENSE](LICENSE).
