#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════╗
║   Multi-Platform Video & Image Downloader Bot                ║
║   Supports: YouTube · Facebook · TikTok · Instagram · Patreon║
║                                                              ║
║   SETUP:                                                     ║
║     1. pip install python-telegram-bot yt-dlp python-dotenv  ║
║     2. Set BOT_TOKEN below (or in a .env file)               ║
║     3. (Optional) Place cookies.txt next to this file        ║
║     4. python bot.py                                         ║
╚══════════════════════════════════════════════════════════════╝
"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  ① YOUR BOT TOKEN — paste it here OR set env var BOT_TOKEN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
BOT_TOKEN = ""          # ← e.g. "123456:ABCdef…"   (leave "" to read from .env)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  ② OPTIONAL SETTINGS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MAX_FILE_SIZE_MB   = 49          # Telegram bot upload limit is 50 MB
COOKIES_FILE       = "cookies.txt"
TEMP_DIR           = "/tmp/videobot"
DEFAULT_QUALITY    = "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080]/best"

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  IMPORTS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
import os, re, uuid, shutil, asyncio, logging, subprocess
from pathlib import Path
from typing import Optional, Tuple, Dict, Any

# Load .env if present (python-dotenv is optional but recommended)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import yt_dlp
from telegram import Update, Message
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters
from telegram.constants import ParseMode, ChatAction
from telegram.error import TelegramError

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  LOGGING
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
logging.basicConfig(
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S",
    level=logging.INFO,
)
log = logging.getLogger(__name__)

MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  PLATFORM DETECTION
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PLATFORM_MAP = {
    r"youtu\.?be|youtube\.com":   "YouTube",
    r"facebook\.com|fb\.watch":   "Facebook",
    r"tiktok\.com":               "TikTok",
    r"instagram\.com":            "Instagram",
    r"patreon\.com":              "Patreon",
}

URL_RE = re.compile(
    r"https?://(?:www\.)?"
    r"(?:youtube\.com|youtu\.be|facebook\.com|fb\.watch|"
    r"tiktok\.com|instagram\.com|patreon\.com)"
    r"[^\s]+",
    re.IGNORECASE,
)

def detect_platform(url: str) -> str:
    for pat, name in PLATFORM_MAP.items():
        if re.search(pat, url, re.IGNORECASE):
            return name
    return "Unknown"

def fmt_size(b: int) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if b < 1024: return f"{b:.1f} {u}"
        b //= 1024
    return f"{b:.1f} TB"

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  DOWNLOADER  (video + image)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class DownloadError(Exception):
    pass

# Media types yt-dlp can identify as image-only posts
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

class Downloader:
    def __init__(self):
        self.tmp: Optional[Path] = None

    def download(self, url: str) -> Tuple[list[str], Dict[str, Any], str]:
        """
        Returns (file_paths, info_dict, media_type)
        media_type is 'video' | 'image' | 'images'
        """
        self.tmp = Path(TEMP_DIR) / uuid.uuid4().hex
        self.tmp.mkdir(parents=True, exist_ok=True)

        # ── Try video download first ──────────────────────────────────────────
        try:
            paths, info = self._download_video(url)
            return paths, info, "video"
        except yt_dlp.utils.DownloadError as e:
            err = str(e).lower()
            # If it failed because the post is images-only, fall through
            if "no video" in err or "image" in err or "photo" in err or "unsupported url" in err:
                pass
            else:
                raise DownloadError(str(e)) from e

        # ── Fallback: image download ──────────────────────────────────────────
        try:
            paths, info = self._download_images(url)
            return paths, info, "images"
        except Exception as exc:
            raise DownloadError(str(exc)) from exc

    # ── Video ─────────────────────────────────────────────────────────────────
    def _download_video(self, url: str) -> Tuple[list[str], Dict[str, Any]]:
        outtmpl = str(self.tmp / "%(title)s.%(ext)s")
        opts = {
            "format": DEFAULT_QUALITY,
            "outtmpl": outtmpl,
            "merge_output_format": "mp4",
            "noplaylist": True,
            "quiet": True,
            "retries": 5,
            "fragment_retries": 5,
            "socket_timeout": 30,
            "postprocessors": [{"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}],
            "http_headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
            },
        }
        if Path(COOKIES_FILE).exists():
            opts["cookiefile"] = COOKIES_FILE

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)

        if info is None:
            raise yt_dlp.utils.DownloadError("No info returned")

        path = self._resolve_video(info)
        if not path:
            raise yt_dlp.utils.DownloadError("No video file on disk")

        return [path], info

    # ── Images ────────────────────────────────────────────────────────────────
    def _download_images(self, url: str) -> Tuple[list[str], Dict[str, Any]]:
        """
        Use yt-dlp with write-all-thumbnails + image format to grab photos.
        Also handles Instagram photo carousels.
        """
        outtmpl = str(self.tmp / "%(title)s_%(autonumber)s.%(ext)s")
        opts = {
            "outtmpl": outtmpl,
            "noplaylist": False,   # allow carousels
            "quiet": True,
            "retries": 5,
            "socket_timeout": 30,
            # Force image format — yt-dlp 2023+ supports this for IG photos
            "format": "bestvideo/best/ba",
            "write_all_thumbnails": True,
            "writethumbnail": True,
            "skip_download": False,
            "http_headers": {
                "User-Agent": (
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                    "Version/17.0 Mobile/15E148 Safari/604.1"
                ),
            },
        }
        if Path(COOKIES_FILE).exists():
            opts["cookiefile"] = COOKIES_FILE

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)

        if info is None:
            raise DownloadError("Could not extract any media from this URL.")

        # Collect all image files downloaded
        images = sorted(
            [str(p) for p in self.tmp.rglob("*") if p.suffix.lower() in IMAGE_EXTS],
            key=lambda p: os.path.getmtime(p)
        )

        if not images:
            raise DownloadError("No images found after download.")

        return images, info

    # ── Helpers ───────────────────────────────────────────────────────────────
    @staticmethod
    def _resolve_video(info: dict) -> Optional[str]:
        rd = info.get("requested_downloads")
        if rd:
            fp = rd[0].get("filepath")
            if fp and os.path.exists(fp): return fp
        fp = info.get("filepath")
        if fp and os.path.exists(fp): return fp
        # Walk for any mp4
        candidates = [p for p in Path(TEMP_DIR).rglob("*.mp4")]
        if candidates:
            return str(max(candidates, key=lambda p: p.stat().st_mtime))
        return None

    def cleanup(self):
        if self.tmp and self.tmp.exists():
            shutil.rmtree(self.tmp, ignore_errors=True)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  TELEGRAM HELPERS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def safe_edit(msg: Message, text: str) -> Message:
    try:
        return await msg.edit_text(text, parse_mode=ParseMode.HTML)
    except TelegramError:
        return msg

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  COMMAND HANDLERS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 <b>Video &amp; Image Downloader Bot</b>\n\n"
        "Paste any link from:\n\n"
        "▶️ YouTube  •  📘 Facebook  •  🎵 TikTok\n"
        "📸 Instagram  •  🎨 Patreon\n\n"
        "The bot automatically detects whether it's a <b>video</b> or <b>image/photo</b> "
        "and sends it back to you.\n\n"
        "Commands: /start  /help  /status",
        parse_mode=ParseMode.HTML,
    )

async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cookie_hint = (
        "✅ <code>cookies.txt</code> detected — Patreon ready!"
        if Path(COOKIES_FILE).exists()
        else "⚠️ No <code>cookies.txt</code> found — Patreon downloads may fail.\n"
             "Export cookies from your browser and place the file next to this script."
    )
    await update.message.reply_text(
        "📖 <b>Help</b>\n\n"
        "Just send a URL. The bot will:\n"
        "• Download the best quality video (up to 1080p)\n"
        "• Or download photos / image carousels\n"
        "• Split videos larger than 49 MB automatically\n\n"
        f"{cookie_hint}\n\n"
        "<b>Patreon cookie export:</b>\n"
        "1. Install <i>Get cookies.txt LOCALLY</i> Chrome extension\n"
        "2. Log in to patreon.com\n"
        "3. Export → Current Site → save as <code>cookies.txt</code>\n"
        "4. Place it next to <code>bot.py</code>",
        parse_mode=ParseMode.HTML,
    )

async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ck = "✅ Found" if Path(COOKIES_FILE).exists() else "❌ Not found"
    await update.message.reply_text(
        f"🤖 <b>Status</b>\n\n"
        f"• yt-dlp : ✅ Ready\n"
        f"• cookies.txt : {ck}\n"
        f"• Max file size : {MAX_FILE_SIZE_MB} MB\n"
        f"• Temp dir : <code>{TEMP_DIR}</code>",
        parse_mode=ParseMode.HTML,
    )

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  MAIN URL HANDLER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def handle_url(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    message = update.message
    urls = URL_RE.findall(message.text.strip())
    if not urls:
        await message.reply_text("⚠️ No supported URL found. Send a YouTube, Facebook, TikTok, Instagram, or Patreon link.")
        return

    url = urls[0]
    platform = detect_platform(url)

    status = await message.reply_text(
        f"⏳ <b>Processing…</b>\n🔗 Platform: <b>{platform}</b>",
        parse_mode=ParseMode.HTML,
    )

    dl = Downloader()
    try:
        await message.chat.send_action(ChatAction.UPLOAD_VIDEO)
        await safe_edit(status, f"⬇️ <b>Downloading…</b>\n🔗 Platform: <b>{platform}</b>")

        loop = asyncio.get_event_loop()
        file_paths, info, media_type = await loop.run_in_executor(None, dl.download, url)

        title = (info.get("title") or "media")[:60]

        # ── Video upload ──────────────────────────────────────────────────────
        if media_type == "video":
            file_path = file_paths[0]
            size = os.path.getsize(file_path)
            await safe_edit(
                status,
                f"📤 <b>Uploading video…</b>\n🎬 <i>{title}</i>\n📦 {fmt_size(size)}",
            )
            if size > MAX_FILE_SIZE_BYTES:
                await _upload_split(message, status, file_path, title, info.get("duration"))
            else:
                await _upload_video(message, file_path, title, info.get("duration"))

        # ── Image(s) upload ───────────────────────────────────────────────────
        elif media_type == "images":
            await safe_edit(
                status,
                f"📤 <b>Uploading {len(file_paths)} image(s)…</b>\n🖼 <i>{title}</i>",
            )
            await _upload_images(message, file_paths, title)

        await status.delete()

    except DownloadError as e:
        log.warning("Download failed %s: %s", url, e)
        await safe_edit(
            status,
            f"❌ <b>Download failed</b>\n\n<code>{str(e)[:300]}</code>\n\n"
            "Possible causes:\n"
            "• Private / members-only content → add cookies.txt\n"
            "• Unsupported or expired URL\n"
            "• Platform temporarily blocking requests",
        )
    except TelegramError as e:
        log.error("Telegram error: %s", e)
        await safe_edit(status, f"❌ <b>Upload failed</b>\n\n<code>{e}</code>")
    except Exception as e:
        log.exception("Unexpected error for %s", url)
        await safe_edit(status, f"❌ <b>Unexpected error</b>\n\n<code>{str(e)[:300]}</code>")
    finally:
        dl.cleanup()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  UPLOAD HELPERS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def _upload_video(msg: Message, path: str, title: str, duration):
    with open(path, "rb") as f:
        await msg.reply_video(
            video=f,
            caption=f"🎬 {title}",
            duration=duration,
            supports_streaming=True,
            read_timeout=180,
            write_timeout=180,
        )

async def _upload_split(msg: Message, status: Message, path: str, title: str, duration):
    """Split with ffmpeg and upload each part."""
    split_dir = Path(path).parent / "parts"
    split_dir.mkdir(exist_ok=True)
    prefix = str(split_dir / "part")

    res = subprocess.run(
        ["ffmpeg", "-i", path, "-c", "copy", "-map", "0",
         "-segment_size", str(MAX_FILE_SIZE_BYTES),
         "-f", "segment", "-reset_timestamps", "1",
         f"{prefix}_%03d.mp4"],
        capture_output=True,
    )
    if res.returncode != 0:
        raise DownloadError(f"ffmpeg split error: {res.stderr.decode()[:200]}")

    parts = sorted(split_dir.glob("part_*.mp4"))
    for i, part in enumerate(parts, 1):
        await safe_edit(status, f"📤 <b>Uploading part {i}/{len(parts)}…</b>\n🎬 <i>{title}</i>")
        with open(part, "rb") as f:
            await msg.reply_video(
                video=f,
                caption=f"🎬 {title} ({i}/{len(parts)})",
                supports_streaming=True,
                read_timeout=180,
                write_timeout=180,
            )

async def _upload_images(msg: Message, paths: list[str], title: str):
    """Upload images — single photo or album (media group)."""
    from telegram import InputMediaPhoto

    # Deduplicate by size (thumbnails are often duplicated)
    seen, unique = set(), []
    for p in paths:
        s = os.path.getsize(p)
        if s not in seen and s > 5000:   # skip tiny thumbnails < 5 KB
            seen.add(s)
            unique.append(p)

    if not unique:
        unique = paths[:1]   # fallback: send whatever we have

    if len(unique) == 1:
        with open(unique[0], "rb") as f:
            await msg.reply_photo(photo=f, caption=f"🖼 {title}", read_timeout=60, write_timeout=60)
    else:
        # Telegram media groups: max 10 per message
        for chunk_start in range(0, len(unique), 10):
            chunk = unique[chunk_start:chunk_start + 10]
            media = []
            handles = []
            for idx, p in enumerate(chunk):
                fh = open(p, "rb")
                handles.append(fh)
                cap = f"🖼 {title}" if (chunk_start + idx) == 0 else None
                media.append(InputMediaPhoto(media=fh, caption=cap))
            try:
                await msg.reply_media_group(media=media, read_timeout=120, write_timeout=120)
            finally:
                for fh in handles:
                    fh.close()

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  FALLBACK TEXT HANDLER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "💬 Send me a video or photo link from YouTube, Facebook, TikTok, Instagram, or Patreon."
    )

async def error_handler(update: object, ctx: ContextTypes.DEFAULT_TYPE):
    log.error("Unhandled exception", exc_info=ctx.error)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  ENTRY POINT
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def main():
    token = BOT_TOKEN or os.getenv("BOT_TOKEN", "8543399702:AAFKlUNWlLk_jq4kWqciP8_uEGc13t7TQLM")
    if not token:
        print("\n❌  BOT_TOKEN is not set!\n"
              "    Edit bot.py and paste your token at the top,\n"
              "    or create a .env file with: BOT_TOKEN=your_token\n")
        raise SystemExit(1)

    Path(TEMP_DIR).mkdir(parents=True, exist_ok=True)
    log.info("Starting bot…")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start",  cmd_start))
    app.add_handler(CommandHandler("help",   cmd_help))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(MessageHandler(filters.TEXT & filters.Regex(URL_RE), handle_url))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_error_handler(error_handler)

    log.info("Bot is running. Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
