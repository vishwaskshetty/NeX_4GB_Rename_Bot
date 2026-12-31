import os
import sys
import time
import math
import html
import shutil
import asyncio
import traceback
import inspect
import gc
import random
import re
import logging
from typing import Optional
from datetime import datetime
from pytz import timezone
from config import Config, Txt, parse_channel_id 
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)
log = logger
try:
    from pyrogram.types import ReplyParameters
except ImportError:
    ReplyParameters = None

try:
    from PIL import Image, ImageOps, ImageEnhance
except ImportError:
    Image = None
    ImageOps = None
    ImageEnhance = None
from pyrogram.errors import FloodWait, MessageNotModified
try:
    from pyrogram import StopTransmission
except ImportError:
    from pyrogram.errors import StopTransmission

SIZE_UNITS = ["B", "KB", "MB", "GB", "TB", "PB"]

SMALL_CAPS_MAP = {
    'a': 'ᴀ', 'b': 'ʙ', 'c': 'ᴄ', 'd': 'ᴅ', 'e': 'ᴇ', 'f': 'ꜰ',
    'g': 'ɢ', 'h': 'ʜ', 'i': 'ɪ', 'j': 'ᴊ', 'k': 'ᴋ', 'l': 'ʟ',
    'm': 'ᴍ', 'n': 'ɴ', 'o': 'ᴏ', 'p': 'ᴘ', 'q': 'ǫ', 'r': 'ʀ',
    's': 'ꜱ', 't': 'ᴛ', 'u': 'ᴜ', 'v': 'ᴠ', 'w': 'ᴡ', 'x': 'x',
    'y': 'ʏ', 'z': 'ᴢ'
}

def to_small_caps(text: str) -> str:
    """
    Converts plain text to bold small-caps Unicode styling (e.g. 'Hello World' -> 'Hᴇʟʟᴏ Wᴏʀʟᴅ').
    Preserves HTML tags, code blocks, URLs, @usernames, /commands, and {placeholders} intact.
    """
    if not text:
        return ""
    token_pattern = re.compile(r'(<[^>]+>|https?://\S+|@\w+|/\w+|\{\w+\})')
    parts = token_pattern.split(str(text))
    result = []
    for part in parts:
        if token_pattern.fullmatch(part):
            result.append(part)
        else:
            result.append("".join(SMALL_CAPS_MAP.get(ch, ch) for ch in part))
    return "".join(result)

def safe_reply_params(message_id: int):
    """
    Returns kwargs dictionary with reply_parameters=ReplyParameters(message_id=message_id)
    if supported, otherwise falls back to reply_to_message_id=message_id.
    """
    if not message_id:
        return {}
    if ReplyParameters is not None:
        try:
            return {"reply_parameters": ReplyParameters(message_id=int(message_id))}
        except Exception:
            pass
    return {"reply_to_message_id": int(message_id)}


def sanitize_secrets(text: str) -> str:
    """
    Sanitizes sensitive information (Bot tokens, MongoDB URIs, API hashes,
    Pyrogram session strings) from text and error tracebacks.
    """
    if not text:
        return ""
    clean = str(text)
    for secret in [
        getattr(Config, "BOT_TOKEN", None),
        getattr(Config, "DB_URL", None),
        getattr(Config, "STRING_SESSION", None),
        getattr(Config, "API_HASH", None)
    ]:
        if secret and len(str(secret)) > 4:
            clean = clean.replace(str(secret), "***REDACTED***")
    # Redact MongoDB URIs
    clean = re.sub(r'mongodb(?:\+srv)?://[^\s\'\"<>]+', 'mongodb+srv://***REDACTED***', clean)
    # Redact Bot Tokens
    clean = re.sub(r'\b\d{8,12}:[A-Za-z0-9_-]{30,45}\b', '***REDACTED_TOKEN***', clean)
    # Redact Long Pyrogram Session strings
    clean = re.sub(r'\b[A-Za-z0-9+/=]{100,}\b', '***REDACTED_SESSION***', clean)
    return clean


def calc_plan_prices(months: int, base_inr: int = 139):
    """
    Calculates dynamic plan pricing with volume discounts:
    - 1 Month: 0% discount
    - 2-3 Months: 5% discount
    - 4-6 Months: 10% discount
    - 7-12 Months: 15% discount
    - >12 Months: 20% discount
    Stars: 100 ⭐ = ₹199
    USD: 1 USD = ₹84
    """
    months = max(1, min(24, int(months)))
    if months == 1:
        discount = 0.0
    elif months <= 3:
        discount = 0.05
    elif months <= 6:
        discount = 0.10
    elif months <= 12:
        discount = 0.15
    else:
        discount = 0.20
    
    inr = max(1, round(base_inr * months * (1.0 - discount)))
    stars = max(1, round((inr * 100) / 199))
    if inr == 199 and months == 1:
        usd = 2.39
    elif inr == 99 and months == 1:
        usd = 1.18
    elif inr == 139 and months == 1:
        usd = 1.65
    else:
        usd = round(inr / 84.0, 2)
    return inr, stars, usd

class ExpiringStateDict(dict):
    """
    Dictionary with automatic 5-minute (300.0s) TTL auto-expiry for interactive
    user input states (watermark, caption, prefix, suffix, etc.).
    Guarantees forgotten prompts never lock users out.
    """
    DEFAULT_TTL: float = 300.0  # 5 minutes auto-expiry

    def __setitem__(self, key, value):
        now = time.time()
        if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], (int, float)):
            state, set_time = value
        else:
            state, set_time = value, now
        super().__setitem__(key, (state, set_time))

    def __getitem__(self, key):
        val = super().__getitem__(key)
        state, set_time = val
        if time.time() - set_time > self.DEFAULT_TTL:
            super().pop(key, None)
            raise KeyError(key)
        return state

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key):
        try:
            _ = self[key]
            return True
        except KeyError:
            return False

    def pop(self, key, default=None):
        try:
            val = super().pop(key)
            state, set_time = val
            if time.time() - set_time > self.DEFAULT_TTL:
                return default
            return state
        except KeyError:
            return default

    def clear(self):
        super().clear()


# Global set to track active operations marked for cancellation
CANCEL_REQUESTS = set()
# Global dictionary to track interactive user input states (e.g. watermark prompts) with 5-minute auto-expiry
USER_STATE = ExpiringStateDict()
# Global dicts to track progress edit timestamps and percentages for strictly 5.0s (min 2%) throttling
PROGRESS_TIMESTAMPS = {}
PROGRESS_PERCENTAGES = {}
PROGRESS_SPEED_SAMPLES = {}

# In-Memory Per-Message / Callback Deduplication Cache
from collections import OrderedDict
_PROCESSED_UPDATES = OrderedDict()
_UPDATE_LOCK = asyncio.Lock()

async def is_duplicate_update(update_key, ttl: float = 30.0) -> bool:
    """
    Returns True if update_key was already processed within ttl seconds.
    Combines local in-memory LRU dedup with atomic MongoDB distributed lock (`db.claim_update`)
    so that even if multiple servers or containers are running simultaneously,
    exactly ONE server processes each update.
    """
    if not update_key:
        return False
    async with _UPDATE_LOCK:
        now = time.time()
        while _PROCESSED_UPDATES and len(_PROCESSED_UPDATES) > 4000:
            _PROCESSED_UPDATES.popitem(last=False)
        
        last_seen = _PROCESSED_UPDATES.get(update_key)
        if last_seen is not None and (now - last_seen) < ttl:
            return True
        _PROCESSED_UPDATES[update_key] = now

    # Atomic distributed lock across servers in MongoDB
    try:
        from helper.database import db
        claimed = await db.claim_update(update_key)
        if not claimed:
            return True
    except Exception:
        pass

    return False


def get_readable_file_size(size_in_bytes) -> str:
    if size_in_bytes is None:
        return "0B"
    index = 0
    size_in_bytes = float(size_in_bytes)
    while size_in_bytes >= 1024 and index < len(SIZE_UNITS) - 1:
        size_in_bytes /= 1024
        index += 1
    return f"{round(size_in_bytes, 2)}{SIZE_UNITS[index]}"


def get_readable_time(seconds: int) -> str:
    result = ""
    (days, remainder) = divmod(int(seconds), 86400)
    if days != 0:
        result += f"{days}d "
    (hours, remainder) = divmod(remainder, 3600)
    if hours != 0:
        result += f"{hours}h "
    (minutes, seconds) = divmod(remainder, 60)
    if minutes != 0:
        result += f"{minutes}m "
    result += f"{seconds}s"
    return result.strip()


def sanitize_filename(name: str, default_ext: str = "") -> str:
    """
    Sanitizes a filename for OS & Telegram without mangling spaces, emojis, or parentheses.
    Removes only unsafe control/path characters, collapses repeated whitespace, and prevents duplicate extensions.
    """
    raw = str(name or "").strip()
    # Strip OS/Telegram-unsafe control & path characters
    cleaned = re.sub(r'[\\/:*?"<>|\n\r\t\x00]+', " ", raw)
    # Remove stray multi-underscores surrounded by spaces without touching @handles like @KNR_MOVIEES
    cleaned = re.sub(r"\s+_{2,}\s+", " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if not cleaned:
        cleaned = "NeX_Renamed_File"
    if default_ext:
        ext = default_ext if default_ext.startswith(".") else f".{default_ext}"
        if not cleaned.lower().endswith(ext.lower()):
            cleaned = f"{cleaned}{ext}"
    return cleaned


def fit_telegram_card_filename(filename: str, max_total_len: int = 59) -> str:
    """
    Fits a sanitized filename within Telegram's 59-char server-preserved card limit
    by trimming at whitespace word boundaries and balancing trailing brackets.
    """
    clean_name = sanitize_filename(filename)
    if len(clean_name) <= max_total_len:
        return clean_name

    stem, ext = os.path.splitext(clean_name)
    max_stem = max(1, max_total_len - len(ext))
    if len(stem) <= max_stem:
        return f"{stem}{ext}"

    cut = stem.rfind(" ", 0, max_stem + 1)
    trimmed = stem[:cut] if cut > 0 else stem[:max_stem]

    for _ in range(4):
        trimmed = trimmed.rstrip(" -_.([")
        if trimmed.count("(") > trimmed.count(")"):
            idx = trimmed.rfind("(")
            if idx > 0:
                trimmed = trimmed[:idx].rstrip(" -_.([")
                continue
        if trimmed.count("[") > trimmed.count("]"):
            idx = trimmed.rfind("[")
            if idx > 0:
                trimmed = trimmed[:idx].rstrip(" -_.([")
                continue
        break

    if not trimmed:
        trimmed = stem[:max_stem].rstrip(" -_.([") or "file"
    return f"{trimmed}{ext}"


def prepare_crisp_thumbnail(raw_image_path: str, out_path: str = None) -> Optional[str]:
    """
    Produces a razor-sharp, crystal-clear 4:4:4 chroma thumbnail (max edge 320px)
    suitable for Telegram document/video thumbnails (< 200KB limit).
    Uses LANCZOS resampling, subtle contrast/sharpness enhancement, and subsampling=0.
    """
    if not raw_image_path or not os.path.exists(raw_image_path):
        return None
    if not Image:
        return raw_image_path
    try:
        if out_path:
            base_out, _ = os.path.splitext(out_path)
            out_path = f"{base_out}.jpg"
        else:
            base_in, _ = os.path.splitext(raw_image_path)
            out_path = f"{base_in}_320.jpg"

        with Image.open(raw_image_path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (0, 0, 0))
                bg.paste(rgba, mask=rgba.split()[3])
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")

            orig_w, orig_h = img.size

            # Fit cleanly into 320x320 preserving aspect ratio (no cropping/zooming, no upscaling tiny sources)
            max_edge = 320
            longest = max(orig_w, orig_h)
            if longest > max_edge:
                try:
                    resample_method = Image.Resampling.LANCZOS
                except AttributeError:
                    resample_method = getattr(Image, "LANCZOS", 1)
                img = ImageOps.contain(img, (max_edge, max_edge), method=resample_method)
            elif longest < max_edge:
                print(f"⚠️ Low-res thumbnail source detected ({orig_w}x{orig_h} < 320px); skipping upscale.", flush=True)

            # Subtle clarity & contrast enhancement for razor-sharp movie posters & text
            try:
                img = ImageEnhance.Sharpness(img).enhance(1.18)
                img = ImageEnhance.Contrast(img).enhance(1.04)
            except Exception:
                pass

            # Baseline JPEG (4:4:4 subsampling=0) stepping quality down by 5 (floor 60) until <= 195KB
            for q in [95, 90, 85, 80, 75, 70, 65, 60]:
                img.save(out_path, format="JPEG", quality=q, progressive=False, optimize=True, subsampling=0)
                if os.path.exists(out_path) and os.path.getsize(out_path) <= 195 * 1024:
                    break

            return out_path if (os.path.exists(out_path) and os.path.getsize(out_path) > 0) else raw_image_path
    except Exception as e:
        print(f"prepare_crisp_thumbnail error: {e}")
        return raw_image_path


TIER_SPEED_LIMITS = {
    0: 0,   # Full High-Speed (40-80+ MB/s)
    1: 0,
    2: 0,
    3: 0
}


async def progress_for_pyrogram(current, total, ud_type, message, start, client=None, tier=0):
    # Check if this task has been requested to cancel
    msg_id = getattr(message, 'id', None)
    chat_id = getattr(message.chat, 'id', None) if getattr(message, 'chat', None) else None
    key = f"{chat_id}_{msg_id}" if (chat_id and msg_id) else (msg_id or id(message))

    if msg_id in CANCEL_REQUESTS or (chat_id and (f"{chat_id}_{msg_id}" in CANCEL_REQUESTS or chat_id in CANCEL_REQUESTS)):
        PROGRESS_TIMESTAMPS.pop(key, None)
        PROGRESS_PERCENTAGES.pop(key, None)
        PROGRESS_SPEED_SAMPLES.pop(key, None)
        raise StopTransmission("Operation Cancelled by User")

    now = time.time()
    last_update = PROGRESS_TIMESTAMPS.get(key, 0)
    last_pct = PROGRESS_PERCENTAGES.get(key, -1.0)
    percentage = (current * 100 / total) if (total and total > 0) else 0
    pct_diff = abs(percentage - last_pct)

    # Strictly throttle UI progress edits to once every 4.0 seconds or upon completion
    if ((now - last_update >= 4.0) or (current == total)):
        PROGRESS_TIMESTAMPS[key] = now
        PROGRESS_PERCENTAGES[key] = percentage

        # Smooth 5-second rolling average speed
        samples = PROGRESS_SPEED_SAMPLES.setdefault(key, [])
        samples.append((now, current))
        while len(samples) > 1 and now - samples[0][0] > 6.0:
            samples.pop(0)
        if len(samples) >= 2:
            time_delta = samples[-1][0] - samples[0][0]
            bytes_delta = samples[-1][1] - samples[0][1]
            speed = (bytes_delta / time_delta) if time_delta > 0 else 0
        else:
            diff = max(now - start, 0.001)
            speed = (current / diff) if diff > 0 else 0

        diff = max(now - start, 0.001)
        elapsed_time = round(diff) * 1000
        time_to_completion = (round((total - current) / speed) * 1000) if speed > 0 else 0

        elapsed_str = TimeFormatter(milliseconds=elapsed_time)
        eta_str = TimeFormatter(milliseconds=time_to_completion) if speed > 0 else "0s"

        completed_blocks = math.floor(percentage / 5)
        progress = '▣' * completed_blocks + '▢' * (20 - completed_blocks)
        speed_txt = f"{humanbytes(speed)}/s"

        clean_ud = to_small_caps(ud_type) if not ud_type.startswith("<b>") else ud_type

        status_text = (
            f"<b>{clean_ud}</b>\n\n"
            f"{progress} <b>{round(percentage, 2)}%</b>\n\n"
            f"▸ <b>Sɪᴢᴇ :</b> <code>{humanbytes(current)}</code> / <code>{humanbytes(total)}</code>\n"
            f"▸ <b>Sᴘᴇᴇᴅ :</b> <code>{speed_txt}</code>\n"
            f"▸ <b>ETA :</b> <code>{eta_str}</code>\n\n"
            f"⚡ <b>NᴇX 4GB Rᴇɴᴀᴍᴇ Bᴏᴛ</b> | @Nex_bots"
        )
        cancel_data = f"cancel_{msg_id}" if msg_id else "cancel_action"
        reply_markup = InlineKeyboardMarkup([[InlineKeyboardButton("✖️ Cᴀɴᴄᴇʟ", callback_data=cancel_data)]])

        if current == total:
            try:
                await message.edit(text=status_text, reply_markup=reply_markup)
            except Exception:
                pass
            PROGRESS_TIMESTAMPS.pop(key, None)
            PROGRESS_PERCENTAGES.pop(key, None)
            PROGRESS_SPEED_SAMPLES.pop(key, None)
        else:
            async def _bg_edit():
                try:
                    await message.edit(text=status_text, reply_markup=reply_markup)
                except (FloodWait, MessageNotModified):
                    pass
                except Exception:
                    pass

            try:
                loop = asyncio.get_running_loop()
                loop.create_task(_bg_edit())
            except Exception:
                pass


def humanbytes(size):    
    if not size:
        return "0 B"
    power = 2**10
    n = 0
    dic_power_n = {0: ' ', 1: 'K', 2: 'M', 3: 'G', 4: 'T'}
    while size > power and n < 4:
        size /= power
        n += 1
    return str(round(size, 2)) + " " + dic_power_n[n] + 'B'


def TimeFormatter(milliseconds: int) -> str:
    seconds, milliseconds = divmod(int(milliseconds), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    tmp = ((str(days) + "d, ") if days else "") + \
        ((str(hours) + "h, ") if hours else "") + \
        ((str(minutes) + "m, ") if minutes else "") + \
        ((str(seconds) + "s, ") if seconds else "") + \
        ((str(milliseconds) + "ms, ") if milliseconds else "")
    return tmp[:-2] if tmp else "0s"


def convert(seconds):
    seconds = int(seconds) % (24 * 3600)
    hour = seconds // 3600
    seconds %= 3600
    minutes = seconds // 60
    seconds %= 60      
    return "%d:%02d:%02d" % (hour, minutes, seconds)


async def send_log(b, u):
    if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
        curr = datetime.now(timezone("Asia/Kolkata"))
        date = curr.strftime('%d %B, %Y')
        time_str = curr.strftime('%I:%M:%S %p')
        try:
            await b.send_message(
                Config.LOG_CHANNEL,
                f"#New_User\n<b><u>New User Started The Bot</u></b>\n\n"
                f"👤 <b>User Mention :</b> {u.mention}\n"
                f"🆔 <b>User ID :</b> <code>{u.id}</code>\n"
                f"📝 <b>First Name :</b> {u.first_name}\n"
                f"📝 <b>Last Name :</b> {u.last_name or ''}\n"
                f"🌐 <b>Username :</b> @{u.username or 'No Username'}\n"
                f"🔗 <b>User Link :</b> <a href='tg://openmessage?user_id={u.id}'>Click Here</a>\n\n"
                f"📅 <b>Date :</b> <code>{date}</code>\n"
                f"⏰ <b>Time :</b> <code>{time_str}</code>\n\n"
                f"⚡ <b>NeX 4GB Rename Bot</b> : @Nex_bots"
            )
        except Exception:
            pass


async def edit_message_content(query_or_msg, text: str, reply_markup=None, disable_web_page_preview: bool = True, **kwargs):
    """
    Safely edits a message's content whether it is a regular text message
    or a media message (e.g. photo from START_PIC), avoiding caption/text mismatch errors,
    FloodWait, and MessageNotModified. Accepts both CallbackQuery and Message objects.
    """
    if not query_or_msg:
        return None
    message = getattr(query_or_msg, "message", query_or_msg)
    if not message:
        return None

    parse_mode = kwargs.get("parse_mode", None)
    is_media = bool(getattr(message, "photo", None) or getattr(message, "media", None))

    for attempt in range(2):
        try:
            if is_media:
                c_kwargs = {"caption": text, "reply_markup": reply_markup}
                if parse_mode:
                    c_kwargs["parse_mode"] = parse_mode
                return await message.edit_caption(**c_kwargs)
            else:
                t_kwargs = {
                    "text": text,
                    "reply_markup": reply_markup,
                    "disable_web_page_preview": disable_web_page_preview
                }
                if parse_mode:
                    t_kwargs["parse_mode"] = parse_mode
                try:
                    return await message.edit_text(**t_kwargs)
                except TypeError:
                    t_kwargs.pop("disable_web_page_preview", None)
                    return await message.edit_text(**t_kwargs)
        except MessageNotModified:
            return message
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except Exception:
            # Swap media / text on mismatch
            try:
                if is_media:
                    t_kwargs = {
                        "text": text,
                        "reply_markup": reply_markup,
                        "disable_web_page_preview": disable_web_page_preview
                    }
                    if parse_mode:
                        t_kwargs["parse_mode"] = parse_mode
                    try:
                        return await message.edit_text(**t_kwargs)
                    except TypeError:
                        t_kwargs.pop("disable_web_page_preview", None)
                        return await message.edit_text(**t_kwargs)
                else:
                    c_kwargs = {"caption": text, "reply_markup": reply_markup}
                    if parse_mode:
                        c_kwargs["parse_mode"] = parse_mode
                    return await message.edit_caption(**c_kwargs)
            except MessageNotModified:
                return message
            except FloodWait as e:
                await asyncio.sleep(e.value + 1)
            except Exception:
                return None
    return None


# ==================== AUTO-EPISODE BATCH RENAMER ====================
def parse_media_tags(filename: str) -> dict:
    """
    Parses TV series / anime / movie filenames to extract Title, Season, Episode,
    Quality, Codec, Audio tags, and Extension.
    """
    base, ext = os.path.splitext(filename)
    clean_base = base.replace(".", " ").replace("_", " ").strip()

    season = "01"
    episode = "01"
    quality = ""
    codec = ""
    audio = ""

    # Season & Episode extraction
    se_match = re.search(r'(?i)[sS](\d{1,2})\s*[eE](\d{1,3})', clean_base)
    if se_match:
        season = f"{int(se_match.group(1)):02d}"
        episode = f"{int(se_match.group(2)):02d}"
    else:
        x_match = re.search(r'(?i)\b(\d{1,2})[xX](\d{1,3})\b', clean_base)
        if x_match:
            season = f"{int(x_match.group(1)):02d}"
            episode = f"{int(x_match.group(2)):02d}"
        else:
            ep_match = re.search(r'(?i)(?:episode|ep|e)\s*(\d{1,3})\b', clean_base)
            if ep_match:
                episode = f"{int(ep_match.group(1)):02d}"
            s_match = re.search(r'(?i)(?:season|s)\s*(\d{1,2})\b', clean_base)
            if s_match:
                season = f"{int(s_match.group(1)):02d}"

    # Quality extraction
    q_match = re.search(r'(?i)\b(2160p|1080p|720p|480p|4k|uhd|fhd|hd)\b', clean_base)
    if q_match:
        quality = q_match.group(1).upper()

    # Codec extraction
    c_match = re.search(r'(?i)\b(hevc|x265|x264|h265|h264|10bit|8bit)\b', clean_base)
    if c_match:
        codec = c_match.group(1).upper()

    # Audio extraction
    a_match = re.search(r'(?i)\b(dual\s*audio|multi\s*audio|hindi|eng|japanese|tamil|telugu)\b', clean_base)
    if a_match:
        audio = a_match.group(1).title()

    # Extract clean title by taking text before SxxExx or Quality
    title_part = clean_base
    cut_match = re.search(r'(?i)([sS]\d{1,2}|E\d{1,3}|\d{1,2}x\d{1,3}|2160p|1080p|720p|480p)', clean_base)
    if cut_match:
        title_part = clean_base[:cut_match.start()].strip()
    title = re.sub(r'[\[\(].*?[\]\)]', '', title_part).strip(' -_')
    if not title:
        title = "Episode"

    return {
        "title": title,
        "season": season,
        "episode": episode,
        "quality": quality or "720p",
        "codec": codec or "x264",
        "audio": audio or "Original",
        "ext": ext or ".mkv"
    }


def apply_episode_template(filename: str, template: str) -> str:
    """
    Applies custom user template to an extracted media filename.
    Supported placeholders: {Title}, {Season}, {Episode}, {Quality}, {Codec}, {Audio}
    """
    tags = parse_media_tags(filename)
    res = template
    res = res.replace("{Title}", tags["title"]).replace("{title}", tags["title"])
    res = res.replace("{Season}", tags["season"]).replace("{season}", tags["season"])
    res = res.replace("{Episode}", tags["episode"]).replace("{episode}", tags["episode"])
    res = res.replace("{Quality}", tags["quality"]).replace("{quality}", tags["quality"])
    res = res.replace("{Codec}", tags["codec"]).replace("{codec}", tags["codec"])
    res = res.replace("{Audio}", tags["audio"]).replace("{audio}", tags["audio"])
    
    # Clean whitespace and append original extension if missing
    res = re.sub(r'\s+', ' ', res).strip()
    if not res.lower().endswith(tags["ext"].lower()):
        res = f"{res}{tags['ext']}"
    return res


def safe_int(val, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def safe_float(val, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def get_private_mode_markup() -> InlineKeyboardMarkup:
    """Returns inline keyboard markup directing users to the public renamer bot."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 Use Public Renamer Bot", url=Config.PUBLIC_BOT_URL)],
        [InlineKeyboardButton("📢 Updates Channel", url="https://t.me/Nex_bots")]
    ])


async def _bg_auto_delete(client, chat_id: int, message_ids: list, delay_sec: int):
    await asyncio.sleep(max(1, int(delay_sec)))
    if not message_ids:
        return
    try:
        await client.delete_messages(chat_id=chat_id, message_ids=message_ids)
    except Exception:
        pass


async def send_notice_and_schedule_delete(
    client,
    chat_id: int,
    sent_msgs: list,
    include_audio_note: bool = False,
    was_transcoded: bool = False,
    source_msg=None,
):
    """
    Deletes the user's original source file message (if provided) and spawns a background
    asyncio task to auto-delete delivered output messages after AUTO_DELETE_TIME.
    Never sends any extra post-delivery notice message.
    """
    if source_msg is not None:
        src_id = source_msg if isinstance(source_msg, int) else getattr(source_msg, "id", None)
        if src_id:
            try:
                await client.delete_messages(chat_id=chat_id, message_ids=src_id)
            except Exception:
                pass

    try:
        from helper.database import db
        bot_settings = await db.get_bot_settings() or {}
        auto_del_on = bool(bot_settings.get("auto_delete_enabled", True))
    except Exception:
        auto_del_on = True

    delay_sec = max(60, int(getattr(Config, "AUTO_DELETE_TIME", 600) or 600))
    msg_ids = []
    for item in (sent_msgs or []):
        if isinstance(item, int):
            msg_ids.append(item)
        elif getattr(item, "id", None):
            msg_ids.append(item.id)

    if auto_del_on and msg_ids:
        asyncio.create_task(_bg_auto_delete(client, chat_id, msg_ids, delay_sec))



