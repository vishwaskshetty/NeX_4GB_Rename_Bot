import os
import re
import time
import html
import random
import shutil
import asyncio
import traceback
from typing import List, Optional, Tuple

from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
)

from config import Config
from helper.database import db
from helper.utils import (
    USER_STATE,
    ExpiringStateDict,
    edit_message_content,
    progress_for_pyrogram,
    safe_reply_params,
    send_notice_and_schedule_delete,
    safe_int,
    safe_float,
    prepare_crisp_thumbnail,
)
from helper.fast_transfer import fast_download, _cleanup_memory
from helper.ffmpeg_utils import (
    format_hhmmss,
    get_video_duration_and_dims,
    apply_clip_watermark,
    generate_sample_range,
    generate_screenshots_at_timestamps,
    extract_mediainfo,
    list_extractable_tracks,
    extract_audio_track,
    extract_subtitle_track,
)
from plugins.file_rename import (
    ACTIVE_USER_TASKS,
    ACTIVE_WORK_DIRS,
    USER_FILE_CONTEXT,
    get_optimal_work_dir,
)
from bot import app_4gb
from route import register_stream_token, unregister_stream_token, get_stream_url

TOOL_CTX = ExpiringStateDict(DEFAULT_TTL=600.0)
MEDIAINFO_CACHE = ExpiringStateDict(DEFAULT_TTL=600.0)
FEEDBACK_CTX = ExpiringStateDict(DEFAULT_TTL=600.0)
USED_SAMPLE_STARTS = ExpiringStateDict(DEFAULT_TTL=3600.0)
SAMPLE_WM_TOGGLE = ExpiringStateDict(DEFAULT_TTL=3600.0)
USED_SS_TIMESTAMPS = ExpiringStateDict(DEFAULT_TTL=3600.0)

WM_LIFETIME_LIMIT_SEC = 300
WM_PER_CLIP_LIMIT_SEC = 60

AUDIO_EXT_MAP = {
    "aac": ".m4a",
    "ac3": ".ac3",
    "eac3": ".eac3",
    "mp3": ".mp3",
    "opus": ".opus",
    "flac": ".flac",
    "vorbis": ".ogg",
    "dts": ".dts",
    "truehd": ".mka",
    "pcm_s16le": ".wav",
}


def _fmt_mmss(seconds: int) -> str:
    sec = max(0, int(seconds))
    return f"{sec // 60}ᴍ {sec % 60:02d}s"


def parse_ts_to_seconds(token: str) -> Optional[float]:
    s = str(token or "").strip().lower()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?s?", s):
        return float(s.rstrip("s"))
    m_hm = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s?)?", s)
    if m_hm and any(m_hm.groups()):
        h = float(m_hm.group(1) or 0)
        m = float(m_hm.group(2) or 0)
        sec = float(m_hm.group(3) or 0)
        return h * 3600 + m * 60 + sec
    parts = s.split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None
    return None


def parse_time_range(text: str) -> Optional[Tuple[float, float]]:
    raw = str(text or "").strip()
    if not raw:
        return None
    m_dash = re.split(r"\s*(?:-|to|–)\s*", raw, maxsplit=1, flags=re.IGNORECASE)
    if len(m_dash) == 2:
        s_val = parse_ts_to_seconds(m_dash[0])
        e_val = parse_ts_to_seconds(m_dash[1])
        if s_val is not None and e_val is not None:
            return (s_val, e_val)
    parts = raw.split()
    if len(parts) == 2:
        s_val = parse_ts_to_seconds(parts[0])
        dur_val = parse_ts_to_seconds(parts[1])
        if s_val is not None and dur_val is not None:
            return (s_val, s_val + dur_val)
    return None


async def _resolve_file_msg(client: Client, chat_id: int, user_id: int, f_id: int = 0):
    ctx = USER_FILE_CONTEXT.get(user_id) or {}
    target_id = f_id or ctx.get("file_msg_id")
    if target_id:
        try:
            msg = await client.get_messages(chat_id, int(target_id))
            if msg and (msg.document or msg.video or msg.audio):
                return msg
        except Exception:
            pass
    cached_msg = ctx.get("file_msg")
    if cached_msg and (not f_id or ctx.get("file_msg_id") == f_id):
        if getattr(cached_msg, "document", None) or getattr(cached_msg, "video", None) or getattr(cached_msg, "audio", None):
            return cached_msg
    return None


def _get_msg_duration(file_msg) -> int:
    if not file_msg:
        return 0
    if getattr(file_msg, "video", None):
        return safe_int(getattr(file_msg.video, "duration", 0), 0)
    if getattr(file_msg, "document", None) and getattr(file_msg.document, "attributes", None):
        for attr in file_msg.document.attributes:
            d = safe_int(getattr(attr, "duration", 0), 0)
            if d > 0:
                return d
    return 0


async def _get_or_probe_duration(client: Client, user_id: int, file_msg) -> int:
    dur = safe_int(_get_msg_duration(file_msg), 0)
    if dur > 0:
        return dur
    cached_dur = safe_int((USER_FILE_CONTEXT.get(user_id) or {}).get("duration"), 0)
    if cached_dur > 0:
        return cached_dur
    media = getattr(file_msg, "document", None) or getattr(file_msg, "video", None) or getattr(file_msg, "audio", None)
    file_size = safe_int(getattr(media, "file_size", 0), 0)
    if file_size <= 0:
        return 0
    token = register_stream_token(client, file_msg, file_size)
    try:
        probed_dur, _, _ = await get_video_duration_and_dims(get_stream_url(token))
        dur = safe_int(probed_dur, 0)
        if dur > 0:
            USER_FILE_CONTEXT.setdefault(user_id, {})["duration"] = dur
        return dur
    except Exception:
        return 0
    finally:
        unregister_stream_token(token)


def _pick_random_sample_range(user_id: int, file_msg, dur: int) -> Tuple[float, float]:
    dur = max(1, int(dur or 60))
    if dur <= 30:
        return 0.0, float(dur)
    media = getattr(file_msg, "video", None) or getattr(file_msg, "document", None)
    uniq = getattr(media, "file_unique_id", None) or str(getattr(file_msg, "id", 0))
    key = f"{user_id}_{uniq}"
    used = list(USED_SAMPLE_STARTS.get(key) or [])

    min_s = max(0.0, dur * 0.10)
    max_s = max(min_s, min(float(dur - 30), dur * 0.85))
    if max_s <= min_s:
        min_s, max_s = 0.0, float(max(0, dur - 30))

    chosen = None
    best_cand = None
    best_dist = -1.0
    for _ in range(30):
        cand = round(random.uniform(min_s, max_s), 1)
        min_dist = min((abs(cand - u) for u in used), default=999999.0)
        if min_dist >= 60.0:
            chosen = cand
            break
        if min_dist > best_dist:
            best_dist = min_dist
            best_cand = cand

    if chosen is None:
        chosen = best_cand if best_cand is not None else round(random.uniform(min_s, max_s), 1)
    used.append(chosen)
    if len(used) > 20:
        used = used[-20:]
    USED_SAMPLE_STARTS[key] = used
    return chosen, min(float(dur), chosen + 30.0)


def _pick_random_ss_timestamps(user_id: int, file_msg, dur: int, count: int = 5) -> List[float]:
    dur = max(1, safe_int(dur, 300))
    count = max(1, min(10, safe_int(count, 5)))
    media = getattr(file_msg, "video", None) or getattr(file_msg, "document", None)
    uniq = getattr(media, "file_unique_id", None) or str(getattr(file_msg, "id", 0))
    key = f"{user_id}_{uniq}"
    used = list(USED_SS_TIMESTAMPS.get(key) or [])

    start_bound = max(1.0, dur * 0.04)
    end_bound = max(start_bound + 1.0, dur * 0.96)
    span = end_bound - start_bound
    seg_len = span / float(count)

    chosen_list: List[float] = []
    for i in range(count):
        seg_s = start_bound + i * seg_len
        seg_e = min(end_bound, seg_s + seg_len * 0.92)
        if seg_e <= seg_s:
            seg_e = seg_s + 0.5
        best_cand = round(random.uniform(seg_s, seg_e), 1)
        best_dist = -1.0
        min_target = max(5.0, seg_len * 0.25)
        for _ in range(15):
            cand = round(random.uniform(seg_s, seg_e), 1)
            dist = min((abs(cand - u) for u in used), default=999999.0)
            if dist >= min_target:
                best_cand = cand
                break
            if dist > best_dist:
                best_dist = dist
                best_cand = cand
        chosen_list.append(min(float(dur - 0.5), max(0.5, best_cand)))

    chosen_list = sorted(set(chosen_list))
    used.extend(chosen_list)
    if len(used) > 50:
        used = used[-50:]
    USED_SS_TIMESTAMPS[key] = used
    return chosen_list


async def _prepare_user_thumb(client: Client, user_id: int, work_dir: str) -> Optional[str]:
    try:
        settings = await db.get_user_settings(user_id)
        if not settings.get("thumb_enabled", True):
            return None
        thumb_id = settings.get("thumbnail")
        if not thumb_id:
            return None
        raw_path = os.path.join(work_dir, "raw_thumb.jpg")
        dl = await client.download_media(thumb_id, file_name=raw_path)
        if dl and os.path.exists(dl) and os.path.getsize(dl) > 0:
            crisp_path = os.path.join(work_dir, "thumb.jpg")
            return prepare_crisp_thumbnail(dl, crisp_path)
    except Exception:
        pass
    return None


async def _download_with_fallback(client, file_msg, dest_path, status_msg, tag: str, user_tier: int):
    start_time = time.time()
    dl_ok = False
    try:
        dl_res = await fast_download(
            client=client,
            message_or_file=file_msg,
            file_path=dest_path,
            progress=progress_for_pyrogram,
            progress_args=(tag, status_msg, start_time, client, user_tier),
        )
        dl_ok = bool(dl_res and os.path.exists(dest_path) and os.path.getsize(dest_path) > 0)
    except Exception as e:
        print(f"⚠️ fast_download error ({tag}): {e}", flush=True)
        dl_ok = False

    if not dl_ok:
        await client.download_media(
            message=file_msg,
            file_name=dest_path,
            progress=progress_for_pyrogram,
            progress_args=(f"{tag} (ꜰᴀʟʟʙᴀᴄᴋ)", status_msg, start_time, client, user_tier),
        )
    return os.path.exists(dest_path) and os.path.getsize(dest_path) > 0


async def send_rating_prompt(client: Client, chat_id: int):
    try:
        settings = await db.get_bot_settings() or {}
        if not settings.get("feedback_enabled", True):
            return
        if await db.get_user_rating(chat_id):
            return  # Already rated: never spam again
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("⭐ 1", callback_data="rate_star_1"),
                InlineKeyboardButton("⭐⭐ 2", callback_data="rate_star_2"),
            ],
            [
                InlineKeyboardButton("⭐⭐⭐ 3", callback_data="rate_star_3"),
                InlineKeyboardButton("⭐⭐⭐⭐ 4", callback_data="rate_star_4"),
            ],
            [
                InlineKeyboardButton("⭐⭐⭐⭐⭐ 5", callback_data="rate_star_5"),
                InlineKeyboardButton("💡 Rᴇǫᴜᴇsᴛ Fᴇᴀᴛᴜʀᴇ", callback_data="req_feature"),
            ],
            [
                InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ", callback_data="cb_donate"),
                InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
            ],
        ])
        await client.send_message(
            chat_id=chat_id,
            text=(
                "<b>⭐ ʀᴀᴛᴇ ʏᴏᴜʀ ᴇxᴘᴇʀɪᴇɴᴄᴇ!</b>\n\n"
                "ʜᴏᴡ ᴡᴀs ᴛʜᴇ sᴘᴇᴇᴅ &amp; ǫᴜᴀʟɪᴛʏ? ᴛᴀᴘ ᴀ ʀᴀᴛɪɴɢ ʙᴇʟᴏᴡ:"
            ),
            reply_markup=markup,
        )
    except Exception:
        pass


# ==================== 1. SAMPLE VIDEO (AUTO + CUSTOM, IN-PLACE) ====================

@Client.on_callback_query(filters.regex(r"^pub_sample_(\d+)$"))
async def pub_sample_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        f_id = int(query.matches[0].group(1))
        file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
        if not file_msg:
            return await query.answer("❌ Media file expired or not found. Please resend it.", show_alert=True)

        USER_STATE.pop(user_id, None)
        dur = await _get_or_probe_duration(client, user_id, file_msg)
        dur_str = format_hhmmss(dur) if dur > 0 else "Unknown"
        TOOL_CTX[user_id] = {"file_msg_id": f_id, "chat_id": query.message.chat.id, "duration": dur}

        wm_info = await db.get_watermark(user_id)
        has_wm = bool(wm_info.get("text") or wm_info.get("image_id")) or (user_id in Config.ADMIN)
        if user_id not in SAMPLE_WM_TOGGLE:
            SAMPLE_WM_TOGGLE[user_id] = bool(wm_info.get("enabled", False)) if has_wm else False
        wm_on = bool(SAMPLE_WM_TOGGLE.get(user_id, False))

        rows = [
            [
                InlineKeyboardButton("🎲 Aᴜᴛᴏ (Nᴇᴡ 30s)", callback_data=f"pub_sample_auto_{f_id}"),
                InlineKeyboardButton("⏱ Cᴜsᴛᴏᴍ Tɪᴍᴇ", callback_data=f"pub_sample_cust_{f_id}"),
            ]
        ]
        if has_wm:
            rows.append([
                InlineKeyboardButton(
                    f"💧 Sᴀᴍᴘʟᴇ + Wᴍ: {'✅ ON' if wm_on else '❌ OFF'}",
                    callback_data=f"pub_sample_wm_tog_{f_id}",
                )
            ])
        rows.append([
            InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
            InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="close"),
        ])

        await edit_message_content(
            query.message,
            "<b>🎬 sᴀᴍᴘʟᴇ ᴠɪᴅᴇᴏ (ᴏʀɪɢɪɴᴀʟ ǫᴜᴀʟɪᴛʏ)</b>\n\n"
            f"▸ <b>⏱ ᴛᴏᴛᴀʟ ᴅᴜʀᴀᴛɪᴏɴ :</b> <code>{dur_str}</code>\n"
            + (f"▸ <b>💧 ᴡᴀᴛᴇʀᴍᴀʀᴋ ᴏɴ sᴀᴍᴘʟᴇ :</b> <b>{'✅ ON' if wm_on else '❌ OFF'}</b>\n" if has_wm else "")
            + "\n<b>ᴄʜᴏᴏsᴇ ᴀᴜᴛᴏ (ɴᴇᴡ 30s) ᴏʀ ᴄᴜsᴛᴏᴍ ᴛɪᴍᴇʟɪɴᴇ:</b>",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^pub_sample_wm_tog_(\d+)$"))
async def pub_sample_wm_tog_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        f_id = int(query.matches[0].group(1))
        wm_info = await db.get_watermark(user_id)
        if not (wm_info.get("text") or wm_info.get("image_id")) and (user_id not in Config.ADMIN):
            return await query.answer("⚠️ Please set a watermark text or PNG logo in /settings first!", show_alert=True)
        cur = bool(SAMPLE_WM_TOGGLE.get(user_id, wm_info.get("enabled", False)))
        new_val = not cur
        SAMPLE_WM_TOGGLE[user_id] = new_val
        await query.answer(f"💧 Sample Watermark {'Enabled ✅' if new_val else 'Disabled ❌'}")
        await pub_sample_cb(client, query)
    except Exception:
        traceback.print_exc()
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


async def _prepare_sample_with_audio_picker(
    client: Client,
    ui_msg: Message,
    user_id: int,
    f_id: int,
    start_sec: Optional[float],
    end_sec: Optional[float],
    auto_middle: bool = False,
    is_callback: bool = True,
):
    file_msg = await _resolve_file_msg(client, ui_msg.chat.id, user_id, f_id)
    if not file_msg:
        if is_callback:
            return await edit_message_content(ui_msg, "❌ <b>Media file expired or not found. Please resend it.</b>")
        return await ui_msg.reply_text("❌ <b>Media file expired or not found. Please resend it.</b>")

    media = file_msg.document or file_msg.video
    filename = getattr(media, "file_name", None) or "video.mkv"
    file_size = getattr(media, "file_size", 0) or 0

    status_msg = (
        await edit_message_content(ui_msg, "<b>🔍 ᴄʜᴇᴄᴋɪɴɢ ᴀᴜᴅɪᴏ ᴛʀᴀᴄᴋꜱ... ⏳</b>")
        if is_callback
        else await ui_msg.reply_text("<b>🔍 ᴄʜᴇᴄᴋɪɴɢ ᴀᴜᴅɪᴏ ᴛʀᴀᴄᴋꜱ... ⏳</b>")
    ) or ui_msg

    try:
        audio_tracks = []
        token = register_stream_token(client, file_msg, file_size)
        try:
            tracks = await asyncio.wait_for(list_extractable_tracks(get_stream_url(token)), timeout=12.0)
            audio_tracks = tracks.get("audio", [])
        except Exception:
            audio_tracks = []
        finally:
            unregister_stream_token(token)

        if not audio_tracks:
            try:
                tracks = await asyncio.wait_for(
                    _probe_tracks_fast(client, file_msg, user_id, file_size, filename, allow_full_download=False),
                    timeout=14.0,
                )
                audio_tracks = tracks.get("audio", [])
            except Exception:
                audio_tracks = []

        if len(audio_tracks) >= 2:
            TOOL_CTX[user_id] = {
                "f_id": f_id,
                "start_sec": start_sec,
                "end_sec": end_sec,
                "auto_middle": auto_middle,
            }
            rows = []
            for t in audio_tracks[:10]:
                lbl = f"🎧 {t['a_idx']+1}. [{t['lang']}] {t['codec'].upper()} {t['channels']}"
                rows.append([InlineKeyboardButton(lbl[:30], callback_data=f"smp_aud_{f_id}_{t['a_idx']}")])
            rows.append([
                InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"pub_sample_{f_id}"),
                InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="close"),
            ])
            return await edit_message_content(
                status_msg,
                f"<b>🎧 Sᴇʟᴇᴄᴛ Aᴜᴅɪᴏ Tʀᴀᴄᴋ ꜰᴏʀ Sᴀᴍᴘʟᴇ ({len(audio_tracks)} Tʀᴀᴄᴋꜱ):</b>\n\n"
                "<b>ᴛᴀᴘ ᴛʜᴇ ᴀᴜᴅɪᴏ ʟᴀɴɢᴜᴀɢᴇ ʏᴏᴜ ᴡᴀɴᴛ ɪɴ ʏᴏᴜʀ ꜱᴀᴍᴘʟᴇ ᴠɪᴅᴇᴏ:</b>",
                reply_markup=InlineKeyboardMarkup(rows),
            )

        return await _run_sample_range_task(
            client,
            ui_msg,
            user_id,
            f_id,
            start_sec=start_sec,
            end_sec=end_sec,
            auto_middle=auto_middle,
            audio_idx=0,
            existing_msg=status_msg,
        )
    except Exception:
        traceback.print_exc()
        await edit_message_content(
            status_msg,
            "<b>⚠️ Failed while checking audio tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🔄 Tʀʏ Aɢᴀɪɴ", callback_data=f"pub_sample_{f_id}"),
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                ]
            ]),
        )


@Client.on_callback_query(filters.regex(r"^pub_sample_auto_(\d+)$"))
async def pub_sample_auto_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        f_id = int(query.matches[0].group(1))
        USER_STATE.pop(user_id, None)
        await query.answer("🎲 Checking audio tracks...")
        await _prepare_sample_with_audio_picker(
            client, query.message, user_id, f_id, start_sec=None, end_sec=None, auto_middle=True, is_callback=True
        )
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^smp_aud_(\d+)_(\d+)$"))
async def smp_aud_select_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        f_id = int(query.matches[0].group(1))
        a_idx = int(query.matches[0].group(2))
        ctx = TOOL_CTX.pop(user_id, {}) or {}
        await query.answer(f"🎧 Using Audio Track #{a_idx + 1}...")
        await _run_sample_range_task(
            client,
            query.message,
            user_id,
            f_id,
            start_sec=ctx.get("start_sec"),
            end_sec=ctx.get("end_sec"),
            auto_middle=bool(ctx.get("auto_middle", False)),
            audio_idx=a_idx,
            existing_msg=query.message,
        )
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^pub_sample_cust_(\d+)$"))
async def pub_sample_cust_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        f_id = int(query.matches[0].group(1))
        file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
        if not file_msg:
            return await query.answer("❌ Media file expired or not found.", show_alert=True)

        dur = await _get_or_probe_duration(client, user_id, file_msg)
        dur_str = format_hhmmss(dur) if dur > 0 else "Unknown"
        USER_STATE[user_id] = "waiting_sample_range"
        TOOL_CTX[user_id] = {"file_msg_id": f_id, "chat_id": query.message.chat.id, "duration": dur}

        await edit_message_content(
            query.message,
            "<b>⏱ ᴄᴜsᴛᴏᴍ sᴀᴍᴘʟᴇ ᴛɪᴍᴇʟɪɴᴇ</b>\n\n"
            f"▸ <b>⏱ ᴛᴏᴛᴀʟ ᴅᴜʀᴀᴛɪᴏɴ :</b> <code>{dur_str}</code>\n\n"
            "sᴇɴᴅ <b>sᴛᴀʀᴛ - ᴇɴᴅ</b> ᴏʀ <b>sᴛᴀʀᴛ ᴅᴜʀᴀᴛɪᴏɴ</b>:\n"
            "• <code>00:10:00 - 00:10:30</code>\n"
            "• <code>00:10:00 30s</code>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"pub_sample_{f_id}"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input"),
                ]
            ]),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


# ==================== 2. SCREENSHOTS (AUTO + CUSTOM, IN-PLACE) ====================

@Client.on_callback_query(filters.regex(r"^pub_ss_(\d+)$"))
async def pub_ss_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        f_id = int(query.matches[0].group(1))
        file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
        if not file_msg:
            return await query.answer("❌ Media file expired or not found. Please resend it.", show_alert=True)

        USER_STATE.pop(user_id, None)
        dur = await _get_or_probe_duration(client, user_id, file_msg)
        dur_str = format_hhmmss(dur) if dur > 0 else "Unknown"
        TOOL_CTX[user_id] = {"file_msg_id": f_id, "chat_id": query.message.chat.id, "duration": dur}

        await edit_message_content(
            query.message,
            "<b>📸 ʜᴅ sᴄʀᴇᴇɴsʜᴏᴛs (ᴏʀɪɢɪɴᴀʟ ʀᴇsᴏʟᴜᴛɪᴏɴ)</b>\n\n"
            f"▸ <b>⏱ ᴛᴏᴛᴀʟ ᴅᴜʀᴀᴛɪᴏɴ :</b> <code>{dur_str}</code>\n\n"
            "<b>ᴄʜᴏᴏsᴇ ʜᴏᴡ ᴍᴀɴʏ ꜰʀᴀᴍᴇs ᴛᴏ ᴄᴀᴘᴛᴜʀᴇ (ꜰʀᴇꜱʜ ꜰʀᴀᴍᴇꜱ ᴇᴠᴇʀʏ ᴛɪᴍᴇ):</b>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("📸 4 Sᴄʀᴇᴇɴꜱ", callback_data=f"pub_ss_cnt_{f_id}_4"),
                    InlineKeyboardButton("📸 6 Sᴄʀᴇᴇɴꜱ", callback_data=f"pub_ss_cnt_{f_id}_6"),
                ],
                [
                    InlineKeyboardButton("📸 8 Sᴄʀᴇᴇɴꜱ", callback_data=f"pub_ss_cnt_{f_id}_8"),
                    InlineKeyboardButton("📸 10 Sᴄʀᴇᴇɴꜱ", callback_data=f"pub_ss_cnt_{f_id}_10"),
                ],
                [
                    InlineKeyboardButton("⏱ Cᴜsᴛᴏᴍ Tɪᴍᴇ", callback_data=f"pub_ss_cust_{f_id}"),
                ],
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="close"),
                ],
            ]),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^pub_ss_cust_(\d+)$"))
async def pub_ss_cust_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        f_id = int(query.matches[0].group(1))
        file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
        if not file_msg:
            return await query.answer("❌ Media file expired or not found.", show_alert=True)

        dur = await _get_or_probe_duration(client, user_id, file_msg)
        dur_str = format_hhmmss(dur) if dur > 0 else "Unknown"
        USER_STATE[user_id] = "waiting_ss_times"
        TOOL_CTX[user_id] = {"file_msg_id": f_id, "chat_id": query.message.chat.id, "duration": dur}

        await edit_message_content(
            query.message,
            "<b>⏱ ᴄᴜsᴛᴏᴍ sᴄʀᴇᴇɴsʜᴏᴛ ᴛɪᴍᴇsᴛᴀᴍᴘs</b>\n\n"
            f"▸ <b>⏱ ᴛᴏᴛᴀʟ ᴅᴜʀᴀᴛɪᴏɴ :</b> <code>{dur_str}</code>\n\n"
            "sᴇɴᴅ ᴄᴏᴍᴍᴀ-sᴇᴘᴀʀᴀᴛᴇᴅ ᴛɪᴍᴇsᴛᴀᴍᴘs (ᴍᴀx 10):\n"
            "• <code>00:05:00, 00:20:00, 00:45:00</code>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"pub_ss_{f_id}"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input"),
                ]
            ]),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^pub_ss_cnt_(\d+)_(4|6|8|10)$"))
async def pub_ss_cnt_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        USER_STATE.pop(user_id, None)
        f_id = int(query.matches[0].group(1))
        count = int(query.matches[0].group(2))
        await query.answer(f"📸 Extracting {count} fresh HD screenshots...")
        await _run_screenshots_task(client, query.message, user_id, f_id, timestamps=None, count=count)
    except Exception:
        traceback.print_exc()
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^pub_ss_auto_(\d+)$"))
async def pub_ss_auto_cb(client: Client, query: CallbackQuery):
    user_id = query.from_user.id
    USER_STATE.pop(user_id, None)
    f_id = int(query.matches[0].group(1))
    await query.answer("📸 Extracting 5 fresh HD screenshots...")
    await _run_screenshots_task(client, query.message, user_id, f_id, timestamps=None, count=5)


# ==================== 3. AUDIO & SUBTITLES EXTRACTOR ====================

async def _probe_tracks_fast(
    client: Client, file_msg, user_id: int, file_size: int, filename: str, allow_full_download: bool = True
) -> dict:
    work_dir = get_optimal_work_dir(user_id, 32 * 1024 * 1024)
    os.makedirs(work_dir, exist_ok=True)
    safe_name = re.sub(r'[\\/*?:"<>|]', "_", filename)
    probe_path = os.path.join(work_dir, safe_name)

    async def _stream_header():
        with open(probe_path, "wb") as f:
            async for chunk in client.stream_media(file_msg, limit=10):
                if chunk:
                    f.write(chunk)

    try:
        streamed = False
        try:
            await asyncio.wait_for(_stream_header(), timeout=15.0)
            streamed = os.path.exists(probe_path) and os.path.getsize(probe_path) > 0
        except Exception:
            streamed = False

        tracks = await list_extractable_tracks(probe_path) if streamed else {"audio": [], "subtitles": []}
        if allow_full_download and not tracks["audio"] and not tracks["subtitles"] and safe_int(file_size, 0) <= (2 * 1024 * 1024 * 1024):
            await client.download_media(file_msg, file_name=probe_path)
            tracks = await list_extractable_tracks(probe_path)
        return tracks
    finally:
        if os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)


@Client.on_callback_query(filters.regex(r"^pub_ext_(a|s)_(\d+)$"))
async def pub_extract_menu_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        kind = query.matches[0].group(1)  # 'a' or 's'
        f_id = int(query.matches[0].group(2))
        file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
        if not file_msg:
            return await query.answer("❌ Media file expired or not found.", show_alert=True)

        media = file_msg.document or file_msg.video or file_msg.audio
        filename = getattr(media, "file_name", None) or "media.mkv"
        file_size = getattr(media, "file_size", 0) or 0

        await query.answer("🔍 Scanning tracks...")
        await edit_message_content(query.message, "<b>🔍 sᴄᴀɴɴɪɴɢ ᴍᴇᴅɪᴀ ᴛʀᴀᴄᴋs... ⏳</b>")

        tracks = await _probe_tracks_fast(client, file_msg, user_id, file_size, filename)
        TOOL_CTX[user_id] = {"file_msg_id": f_id, "tracks": tracks}

        if kind == "a":
            items = tracks.get("audio", [])
            if not items:
                return await edit_message_content(
                    query.message,
                    "❌ <b>ɴᴏ ᴀᴜᴅɪᴏ ᴛʀᴀᴄᴋs ꜰᴏᴜɴᴅ ɪɴ ᴛʜɪs ꜰɪʟᴇ.</b>",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}")]]),
                )
            rows = []
            for t in items[:12]:
                lbl = f"{t['a_idx']+1}. [{t['lang']}] {t['codec'].upper()} {t['channels']}"
                rows.append([InlineKeyboardButton(lbl[:30], callback_data=f"ext_a_one_{f_id}_{t['a_idx']}")])
            rows.append([InlineKeyboardButton("📦 Exᴛʀᴀᴄᴛ Aʟʟ Aᴜᴅɪᴏ", callback_data=f"ext_a_all_{f_id}")])
            rows.append([
                InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="close"),
            ])
            await edit_message_content(
                query.message,
                f"<b>🎧 ᴇxᴛʀᴀᴄᴛ ᴀᴜᴅɪᴏ ({len(items)} ᴛʀᴀᴄᴋs)</b>\n\nᴛᴀᴘ ᴀ ᴛʀᴀᴄᴋ ᴛᴏ ᴇxᴛʀᴀᴄᴛ ɪɴ ᴏʀɪɢɪɴᴀʟ ǫᴜᴀʟɪᴛʏ:",
                reply_markup=InlineKeyboardMarkup(rows),
            )
        else:
            items = tracks.get("subtitles", [])
            if not items:
                return await edit_message_content(
                    query.message,
                    "❌ <b>ɴᴏ sᴜʙᴛɪᴛʟᴇ ᴛʀᴀᴄᴋs ꜰᴏᴜɴᴅ ɪɴ ᴛʜɪs ꜰɪʟᴇ.</b>",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}")]]),
                )
            rows = []
            for t in items[:12]:
                t_name = f" ({t['title'][:10]})" if t.get("title") else ""
                lbl = f"{t['s_idx']+1}. [{t['lang']}] {t['codec'].upper()}{t_name}"
                rows.append([InlineKeyboardButton(lbl[:30], callback_data=f"ext_s_one_{f_id}_{t['s_idx']}")])
            rows.append([InlineKeyboardButton("📦 Exᴛʀᴀᴄᴛ Aʟʟ Sᴜʙs", callback_data=f"ext_s_all_{f_id}")])
            rows.append([
                InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="close"),
            ])
            await edit_message_content(
                query.message,
                f"<b>💬 ᴇxᴛʀᴀᴄᴛ sᴜʙᴛɪᴛʟᴇs ({len(items)} ᴛʀᴀᴄᴋs)</b>\n\nᴛᴀᴘ ᴀ ᴛʀᴀᴄᴋ ᴛᴏ ᴇxᴛʀᴀᴄᴛ:",
                reply_markup=InlineKeyboardMarkup(rows),
            )
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^ext_(a|s)_(one|all)_(\d+)(?:_(\d+))?$"))
async def pub_extract_run_cb(client: Client, query: CallbackQuery):
    user_id = query.from_user.id
    kind = query.matches[0].group(1)  # 'a' or 's'
    mode = query.matches[0].group(2)  # 'one' or 'all'
    f_id = int(query.matches[0].group(3))
    one_idx = int(query.matches[0].group(4)) if query.matches[0].group(4) is not None else None

    file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
    if not file_msg:
        return await query.answer("❌ Media file expired or not found.", show_alert=True)

    media = file_msg.document or file_msg.video or file_msg.audio
    filename = getattr(media, "file_name", None) or "media.mkv"
    file_size = getattr(media, "file_size", 0) or 0
    user_tier = (await db.get_premium_info(user_id)).get("tier", 0)

    await query.answer("⏳ Extracting...")
    ACTIVE_USER_TASKS[user_id] = ACTIVE_USER_TASKS.get(user_id, 0) + 1
    ms = await edit_message_content(query.message, "<b>📥 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰɪʟᴇ ꜰᴏʀ ᴛʀᴀᴄᴋ ᴇxᴛʀᴀᴄᴛɪᴏɴ...</b>") or query.message
    work_dir = get_optimal_work_dir(user_id, file_size)
    os.makedirs(work_dir, exist_ok=True)
    ACTIVE_WORK_DIRS.add(os.path.abspath(work_dir))
    safe_name = re.sub(r'[\\/*?:"<>|]', "_", filename)
    base_name = os.path.splitext(safe_name)[0]
    input_path = os.path.join(work_dir, safe_name)

    try:
        if not await _download_with_fallback(client, file_msg, input_path, ms, "<b>📥 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰᴏʀ ᴇxᴛʀᴀᴄᴛɪᴏɴ...</b>", user_tier):
            return await edit_message_content(ms, "❌ <b>Download failed. Please try again.</b>")

        tracks = await list_extractable_tracks(input_path)
        items = tracks["audio"] if kind == "a" else tracks["subtitles"]
        if not items:
            return await edit_message_content(ms, "❌ <b>No matching tracks found in file.</b>")

        targets = [t for t in items if (mode == "all" or (t["a_idx"] if kind == "a" else t["s_idx"]) == one_idx)]
        if not targets:
            return await edit_message_content(ms, "❌ <b>Selected track not found.</b>")

        await edit_message_content(ms, f"<b>⚡ ᴇxᴛʀᴀᴄᴛɪɴɢ {len(targets)} ᴛʀᴀᴄᴋ(s)...</b>")
        sent_cnt = 0
        sent_docs = []
        for t in targets:
            if kind == "a":
                idx = t["a_idx"]
                ext = AUDIO_EXT_MAP.get(t["codec"], ".mka")
                out_p = os.path.join(work_dir, f"{base_name}_A{idx+1}_{t['lang']}{ext}")
                ok, err = await extract_audio_track(input_path, idx, out_p)
                cap = f"🎧 <b>Audio Track #{idx+1}</b> [{t['lang']}] {t['codec'].upper()} {t['channels']}\n⚡ @Nex_bots"
            else:
                idx = t["s_idx"]
                c_low = t["codec"]
                ext = ".mks" if c_low in ("hdmv_pgs_subtitle", "dvd_subtitle", "pgssub", "vobsub") else (".ass" if c_low in ("ass", "ssa") else ".srt")
                out_p = os.path.join(work_dir, f"{base_name}_S{idx+1}_{t['lang']}{ext}")
                ok, err = await extract_subtitle_track(input_path, idx, c_low, out_p)
                cap = f"💬 <b>Subtitle Track #{idx+1}</b> [{t['lang']}] {c_low.upper()}\n⚡ @Nex_bots"

            if ok and os.path.exists(out_p):
                doc_msg = await client.send_document(chat_id=user_id, document=out_p, caption=cap)
                if doc_msg:
                    sent_docs.append(doc_msg)
                sent_cnt += 1

        if sent_cnt > 0:
            await edit_message_content(
                ms,
                f"✅ <b>ᴇxᴛʀᴀᴄᴛᴇᴅ {sent_cnt} ᴛʀᴀᴄᴋ(s) sᴜᴄᴄᴇssꜰᴜʟʟʏ!</b>",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Fɪʟᴇ", callback_data=f"back_to_file:{f_id}")]]),
            )
            await send_notice_and_schedule_delete(client, user_id, sent_docs, include_audio_note=False, source_msg=file_msg)
            await send_rating_prompt(client, user_id)
        else:
            await edit_message_content(ms, "❌ <b>Failed to extract selected track(s).</b>")
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            ms,
            "<b>⚠️ Something went wrong while extracting tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}")]]),
        )
    finally:
        ACTIVE_USER_TASKS[user_id] = max(0, ACTIVE_USER_TASKS.get(user_id, 1) - 1)
        ACTIVE_WORK_DIRS.discard(os.path.abspath(work_dir))
        if os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
        _cleanup_memory(client, getattr(client, "app_4gb", None) or app_4gb)


# ==================== 4. FREEZE-FREE WATERMARK (QUOTA ENFORCED, IN-PLACE) ====================

@Client.on_callback_query(filters.regex(r"^pub_wm_(\d+)$"))
async def pub_wm_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        is_owner = user_id in Config.ADMIN
        f_id = int(query.matches[0].group(1))
        file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
        if not file_msg:
            return await query.answer("❌ Media file expired or not found. Please resend it.", show_alert=True)

        used_sec = await db.get_wm_used_seconds(user_id)
        remaining_sec = max(0, WM_LIFETIME_LIMIT_SEC - used_sec)
        if not is_owner and remaining_sec <= 0:
            await edit_message_content(
                query.message,
                "⛔ <b>ᴡᴀᴛᴇʀᴍᴀʀᴋ ǫᴜᴏᴛᴀ ᴇxʜᴀᴜsᴛᴇᴅ (5ᴍ 00s / 5ᴍ 00s)</b>\n\n"
                "ʏᴏᴜ ʜᴀᴠᴇ ʀᴇᴀᴄʜᴇᴅ ᴛʜᴇ 5-ᴍɪɴᴜᴛᴇ ʟɪꜰᴇᴛɪᴍᴇ ꜰʀᴇᴇ ᴡᴀᴛᴇʀᴍᴀʀᴋ ʟɪᴍɪᴛ.\n"
                "💝 <i>sᴜᴘᴘᴏʀᴛ ᴛʜᴇ ᴅᴇᴠᴇʟᴏᴘᴇʀ ᴛᴏ ʜᴇʟᴘ ᴜɴʟᴏᴄᴋ ᴍᴏʀᴇ ᴄᴀᴘᴀᴄɪᴛʏ!</i>",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ", callback_data=f"donate_from_file:{f_id}")],
                    [
                        InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                        InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="close"),
                    ],
                ]),
            )
            return await query.answer("Quota reached (5m/5m)", show_alert=True)

        dur = await _get_or_probe_duration(client, user_id, file_msg)
        dur_str = format_hhmmss(dur) if dur > 0 else "Unknown"
        max_clip = WM_PER_CLIP_LIMIT_SEC if is_owner else min(WM_PER_CLIP_LIMIT_SEC, remaining_sec)
        quota_line = (
            "▸ <b>⏱ ǫᴜᴏᴛᴀ :</b> <code>Unlimited (Owner)</code>\n"
            if is_owner
            else f"▸ <b>⏱ ʀᴇᴍᴀɪɴɪɴɢ ǫᴜᴏᴛᴀ :</b> <code>{_fmt_mmss(remaining_sec)} / 5ᴍ 00s</code>\n"
        )

        USER_STATE[user_id] = "waiting_clip_wm_range"
        TOOL_CTX[user_id] = {
            "file_msg_id": f_id,
            "chat_id": query.message.chat.id,
            "duration": dur,
            "max_clip": max_clip,
        }

        await edit_message_content(
            query.message,
            "<b>💧 ꜰʀᴇᴇᴢᴇ-ꜰʀᴇᴇ ᴡᴀᴛᴇʀᴍᴀʀᴋ</b>\n\n"
            f"▸ <b>⏱ ᴛᴏᴛᴀʟ ᴅᴜʀᴀᴛɪᴏɴ :</b> <code>{dur_str}</code>\n"
            f"{quota_line}"
            f"▸ <b>📏 ᴍᴀx ᴄʟɪᴘ :</b> <code>{max_clip}s</code>\n\n"
            "sᴇɴᴅ ᴛʜᴇ <b>ᴛɪᴍᴇʟɪɴᴇ ᴛᴏ ᴡᴀᴛᴇʀᴍᴀʀᴋ</b>:\n"
            "• <code>00:01:00 - 00:01:45</code>\n"
            "• <code>00:01:00 30s</code>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input"),
                ]
            ]),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


# ==================== 5. FILE & VIDEO INFO EXTRACTOR ====================

@Client.on_callback_query(filters.regex(r"^pub_mediainfo_(\d+)$"))
async def pub_mediainfo_cb(client: Client, query: CallbackQuery):
    user_id = query.from_user.id
    f_id = int(query.matches[0].group(1))
    file_msg = await _resolve_file_msg(client, query.message.chat.id, user_id, f_id)
    if not file_msg:
        return await query.answer("❌ Media file expired or not found. Please resend it.", show_alert=True)

    media = file_msg.document or file_msg.video or file_msg.audio
    filename = getattr(media, "file_name", None) or "media.mkv"
    file_size = getattr(media, "file_size", 0) or 0

    user_tier = (await db.get_premium_info(user_id)).get("tier", 0)
    if ACTIVE_USER_TASKS.get(user_id, 0) >= 2 and user_id not in Config.ADMIN:
        return await query.answer("⚠️ Please wait for your active task to finish.", show_alert=True)

    await query.answer("📊 Extracting full MediaInfo...")
    ACTIVE_USER_TASKS[user_id] = ACTIVE_USER_TASKS.get(user_id, 0) + 1
    ms = await edit_message_content(query.message, "<b>📊 sᴛʀᴇᴀᴍɪɴɢ ᴍᴇᴅɪᴀ ʜᴇᴀᴅᴇʀs (ꜰᴀsᴛ ᴍᴏᴅᴇ)... ⏳</b>") or query.message
    work_dir = get_optimal_work_dir(user_id, min(file_size, 64 * 1024 * 1024))
    os.makedirs(work_dir, exist_ok=True)
    ACTIVE_WORK_DIRS.add(os.path.abspath(work_dir))
    safe_name = re.sub(r'[\\/*?:"<>|]', "_", filename)
    input_path = os.path.join(work_dir, safe_name)
    txt_path = os.path.join(work_dir, f"{os.path.splitext(safe_name)[0]}_MediaInfo.txt")

    async def _stream_mi_head():
        with open(input_path, "wb") as f:
            async for chunk in client.stream_media(file_msg, limit=10):
                if chunk:
                    f.write(chunk)

    async def _stream_mi_tail(tail_off: int):
        with open(input_path, "ab") as f:
            async for chunk in client.stream_media(file_msg, offset=tail_off, limit=10):
                if chunk:
                    f.write(chunk)

    try:
        streamed_ok = False
        try:
            await asyncio.wait_for(_stream_mi_head(), timeout=20.0)
            streamed_ok = os.path.exists(input_path) and os.path.getsize(input_path) > 0
        except Exception as st_err:
            print(f"⚠️ stream_media header probe note: {st_err}", flush=True)
            streamed_ok = False

        summary, raw_txt = ("", "")
        has_streams = False
        if streamed_ok:
            summary, raw_txt = await extract_mediainfo(input_path, filename, file_size)
            has_streams = ("<b>🎬 ᴠɪᴅᴇᴏ (0):</b>" not in summary) or ("<b>🔊 ᴀᴜᴅɪᴏ (0):</b>" not in summary)

        if not has_streams:
            if file_size <= (2 * 1024 * 1024 * 1024):
                await edit_message_content(ms, "<b>📊 ʀᴇᴀᴅɪɴɢ ꜰᴜʟʟ ꜰɪʟᴇ ꜰᴏʀ ᴍᴏᴏᴠ/ᴍᴇᴛᴀᴅᴀᴛᴀ... 📥</b>")
                ok = await _download_with_fallback(client, file_msg, input_path, ms, "<b>📊 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰᴏʀ ᴍᴇᴅɪᴀɪɴꜰᴏ... 📥</b>", user_tier)
                if not ok:
                    return await edit_message_content(
                        ms,
                        "❌ <b>Failed to download file for MediaInfo inspection.</b>",
                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}")]]),
                    )
                summary, raw_txt = await extract_mediainfo(input_path, filename, file_size)
            else:
                try:
                    tail_offset = max(0, (file_size // (1024 * 1024)) - 10)
                    await asyncio.wait_for(_stream_mi_tail(tail_offset), timeout=20.0)
                    summary, raw_txt = await extract_mediainfo(input_path, filename, file_size)
                except Exception as tail_err:
                    print(f"⚠️ tail stream_media note: {tail_err}", flush=True)

        MEDIAINFO_CACHE[user_id] = {"filename": filename, "raw_txt": raw_txt}
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("📄 Exᴘᴏʀᴛ Fᴜʟʟ .ᴛxᴛ", callback_data=f"mediainfo_txt_{f_id}")],
            [
                InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
            ],
        ])
        await edit_message_content(ms, summary, reply_markup=markup)

        with open(txt_path, "w", encoding="utf-8") as tf:
            tf.write(raw_txt)
        await client.send_document(
            chat_id=user_id,
            document=txt_path,
            caption=f"📄 <b>Complete MediaInfo Report</b>\n📁 <code>{html.escape(filename)}</code>\n\n⚡ @Nex_bots",
        )
        await send_rating_prompt(client, user_id)
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            ms,
            "<b>⚠️ Something went wrong while reading MediaInfo. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🔄 Tʀʏ Aɢᴀɪɴ", callback_data=f"pub_mediainfo_{f_id}"),
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                ]
            ]),
        )
    finally:
        ACTIVE_USER_TASKS[user_id] = max(0, ACTIVE_USER_TASKS.get(user_id, 1) - 1)
        ACTIVE_WORK_DIRS.discard(os.path.abspath(work_dir))
        if os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
        _cleanup_memory(client, getattr(client, "app_4gb", None) or app_4gb)


@Client.on_callback_query(filters.regex(r"^mediainfo_txt_(\d+)$"))
async def mediainfo_txt_cb(client: Client, query: CallbackQuery):
    user_id = query.from_user.id
    cached = MEDIAINFO_CACHE.get(user_id)
    if not cached:
        return await query.answer("⚠️ MediaInfo report expired. Please tap File Info again.", show_alert=True)

    tmp_dir = get_optimal_work_dir(user_id, 1024 * 1024)
    os.makedirs(tmp_dir, exist_ok=True)
    base = os.path.splitext(cached["filename"])[0]
    txt_path = os.path.join(tmp_dir, f"{base}_MediaInfo.txt")
    try:
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(cached["raw_txt"])
        await client.send_document(
            chat_id=user_id,
            document=txt_path,
            caption=f"📄 <b>Full MediaInfo Report</b>\n📁 <code>{html.escape(cached['filename'])}</code>\n\n⚡ @Nex_bots",
        )
        await query.answer("📄 MediaInfo .txt exported!")
    except Exception as e:
        traceback.print_exc()
        await query.answer("⚠️ Export failed. Please try again!", show_alert=True)
    finally:
        if os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)


# ==================== 6. RATINGS, FEEDBACK & FEATURE REQUESTS ====================

@Client.on_callback_query(filters.regex(r"^rate_open:(\d+)$"))
async def rate_open_cb(client: Client, query: CallbackQuery):
    try:
        settings = await db.get_bot_settings() or {}
        if not settings.get("feedback_enabled", True):
            return await query.answer("💬 Feedback & Ratings are currently paused.", show_alert=True)
        f_id = int(query.matches[0].group(1))
        back_cb = f"back_to_file:{f_id}" if f_id > 0 else "start"
        existing = await db.get_user_rating(query.from_user.id)
        if existing:
            stars = int(existing.get("rating", 5))
            await edit_message_content(
                query.message,
                f"<b>✅ Yᴏᴜ Hᴀᴠᴇ Aʟʀᴇᴀᴅʏ Sᴜʙᴍɪᴛᴛᴇᴅ Yᴏᴜʀ Rᴀᴛɪɴɢ ({stars}⭐)! Tʜᴀɴᴋ Yᴏᴜ!</b>\n\n"
                "<b>ʏᴏᴜ ᴄᴀɴ ꜱᴛɪʟʟ ꜱᴇɴᴅ ᴡʀɪᴛᴛᴇɴ ꜰᴇᴇᴅʙᴀᴄᴋ ᴏʀ ʀᴇǫᴜᴇꜱᴛ ᴀ ɴᴇᴡ ꜰᴇᴀᴛᴜʀᴇ ʙᴇʟᴏᴡ:</b>",
                reply_markup=InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("💬 Sᴇɴᴅ Fᴇᴇᴅʙᴀᴄᴋ", callback_data="send_feedback_only"),
                        InlineKeyboardButton("💡 Rᴇǫᴜᴇsᴛ Fᴇᴀᴛᴜʀᴇ", callback_data="req_feature"),
                    ],
                    [
                        InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=back_cb),
                        InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
                    ],
                ]),
            )
            return await query.answer()

        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("⭐ 1", callback_data="rate_star_1"),
                InlineKeyboardButton("⭐⭐ 2", callback_data="rate_star_2"),
            ],
            [
                InlineKeyboardButton("⭐⭐⭐ 3", callback_data="rate_star_3"),
                InlineKeyboardButton("⭐⭐⭐⭐ 4", callback_data="rate_star_4"),
            ],
            [
                InlineKeyboardButton("⭐⭐⭐⭐⭐ 5", callback_data="rate_star_5"),
                InlineKeyboardButton("💡 Rᴇǫᴜᴇsᴛ Fᴇᴀᴛᴜʀᴇ", callback_data="req_feature"),
            ],
            [
                InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=back_cb),
                InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
            ],
        ])
        await edit_message_content(
            query.message,
            "<b>⭐ ʀᴀᴛᴇ &amp; ꜰᴇᴇᴅʙᴀᴄᴋ</b>\n\n"
            "ʜᴏᴡ ᴡᴀs ʏᴏᴜʀ ᴇxᴘᴇʀɪᴇɴᴄᴇ? ᴛᴀᴘ ᴀ ʀᴀᴛɪɴɢ ᴏʀ ʀᴇǫᴜᴇsᴛ ᴀ ɴᴇᴡ ꜰᴇᴀᴛᴜʀᴇ:",
            reply_markup=markup,
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^req_feature$"))
async def req_feature_cb(client: Client, query: CallbackQuery):
    try:
        settings = await db.get_bot_settings() or {}
        if not settings.get("feedback_enabled", True):
            return await query.answer("💬 Feature requests are currently paused.", show_alert=True)
        user_id = query.from_user.id
        USER_STATE[user_id] = "waiting_feature_text"
        await edit_message_content(
            query.message,
            "<b>💡 ʀᴇǫᴜᴇsᴛ ᴀ ɴᴇᴡ ꜰᴇᴀᴛᴜʀᴇ</b>\n\n"
            "ᴛʏᴘᴇ ᴀɴᴅ sᴇɴᴅ ʏᴏᴜʀ ꜰᴇᴀᴛᴜʀᴇ ɪᴅᴇᴀ ᴏʀ sᴜɢɢᴇsᴛɪᴏɴ ɴᴏᴡ:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="start"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input"),
                ]
            ]),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^send_feedback_only$"))
async def send_feedback_only_cb(client: Client, query: CallbackQuery):
    try:
        settings = await db.get_bot_settings() or {}
        if not settings.get("feedback_enabled", True):
            return await query.answer("💬 Feedback is currently paused.", show_alert=True)
        USER_STATE[query.from_user.id] = "waiting_written_feedback"
        await edit_message_content(
            query.message,
            "<b>💬 sᴇɴᴅ ᴡʀɪᴛᴛᴇɴ ꜰᴇᴇᴅʙᴀᴄᴋ</b>\n\n"
            "<b>ᴛʏᴘᴇ ᴀɴᴅ sᴇɴᴅ ʏᴏᴜʀ ꜰᴇᴇᴅʙᴀᴄᴋ ᴍᴇssᴀɢᴇ ɴᴏᴡ:</b>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="start"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input"),
                ]
            ]),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^rate_star_([1-5])$"))
async def rate_star_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        existing = await db.get_user_rating(user_id)
        if existing:
            stars = int(existing.get("rating", 5))
            await edit_message_content(
                query.message,
                f"<b>✅ Yᴏᴜ Hᴀᴠᴇ Aʟʀᴇᴀᴅʏ Sᴜʙᴍɪᴛᴛᴇᴅ Yᴏᴜʀ Rᴀᴛɪɴɢ ({stars}⭐)! Tʜᴀɴᴋ Yᴏᴜ!</b>",
                reply_markup=InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("💬 Sᴇɴᴅ Fᴇᴇᴅʙᴀᴄᴋ", callback_data="send_feedback_only"),
                        InlineKeyboardButton("💡 Rᴇǫᴜᴇsᴛ Fᴇᴀᴛᴜʀᴇ", callback_data="req_feature"),
                    ],
                    [InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")],
                ]),
            )
            return await query.answer(f"✅ You have already submitted your rating ({stars}⭐)! Thank you!", show_alert=True)
        rating = int(query.matches[0].group(1))
        FEEDBACK_CTX[user_id] = {"rating": rating}
        USER_STATE[user_id] = "waiting_feedback_text"
        await edit_message_content(
            query.message,
            f"<b>⭐ ᴛʜᴀɴᴋ ʏᴏᴜ ꜰᴏʀ ʏᴏᴜʀ {'⭐' * rating} ({rating}/5) ʀᴀᴛɪɴɢ!</b>\n\n"
            "ᴡᴏᴜʟᴅ ʏᴏᴜ ʟɪᴋᴇ ᴛᴏ sʜᴀʀᴇ ᴀ sʜᴏʀᴛ ꜰᴇᴇᴅʙᴀᴄᴋ ᴍᴇssᴀɢᴇ? (ᴏᴘᴛɪᴏɴᴀʟ)",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⏭ Sᴋɪᴘ", callback_data=f"rate_skip_{rating}"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input"),
                ]
            ]),
        )
        await query.answer(f"Rated {rating}/5 ⭐")
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


async def _dump_to_log_channel(client: Client, user, kind_label: str, rating: Optional[int], message_text: str):
    if rating is not None:
        await db.save_feedback(user.id, user.first_name, rating, message_text, context=kind_label)
    else:
        try:
            await db.db.feedback.insert_one({
                "user_id": int(user.id),
                "name": str(user.first_name or "User"),
                "username": str(getattr(user, "username", "") or ""),
                "rating": 0,
                "comment": str(message_text or "").strip(),
                "context": kind_label,
                "ts": time.time(),
            })
        except Exception:
            pass

    uname = f"@{user.username}" if getattr(user, "username", None) else "No Username"
    star_line = f"⭐ <b>Stars:</b> {'⭐' * rating} (<code>{rating}/5</code>)\n" if rating else ""
    alert = (
        f"📬 <b>{kind_label}</b>\n\n"
        f"👤 <b>User:</b> {user.mention} ({uname})\n"
        f"🆔 <b>User ID:</b> <code>{user.id}</code>\n"
        f"{star_line}"
        f"💬 <b>Message:</b> {html.escape(message_text) if message_text else '<i>None</i>'}\n\n"
        "⚡ @Nex_bots"
    )
    targets = set()
    if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
        targets.add(Config.LOG_CHANNEL)
    if getattr(Config, "OWNER_ID", None):
        targets.add(Config.OWNER_ID)
    for tgt in targets:
        try:
            await client.send_message(tgt, alert)
        except Exception:
            pass


@Client.on_callback_query(filters.regex(r"^rate_skip_([1-5])$"))
async def rate_skip_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        existing = await db.get_user_rating(user_id)
        if existing:
            stars = int(existing.get("rating", 5))
            USER_STATE.pop(user_id, None)
            FEEDBACK_CTX.pop(user_id, None)
            return await query.answer(f"✅ You have already submitted your rating ({stars}⭐)! Thank you!", show_alert=True)
        rating = int(query.matches[0].group(1))
        USER_STATE.pop(user_id, None)
        FEEDBACK_CTX.pop(user_id, None)
        await _dump_to_log_channel(client, query.from_user, "Rating", rating, "")
        await edit_message_content(
            query.message,
            f"✅ <b>ᴛʜᴀɴᴋ ʏᴏᴜ! ʏᴏᴜʀ {rating}/5 ⭐ ʀᴀᴛɪɴɢ ʜᴀs ʙᴇᴇɴ ʀᴇᴄᴏʀᴅᴇᴅ.</b>\n\n⚡ @Nex_bots",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")]]),
        )
        await query.answer("Feedback saved! ❤️")
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            query.message,
            "<b>⚠️ Failed to scan tracks. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{query.matches[0].group(2)}")]]),
        )
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


# ==================== 7. INTERACTIVE INPUT ROUTER (GROUP 0) ====================

_TOOL_STATES = {
    "waiting_sample_range",
    "waiting_ss_times",
    "waiting_clip_wm_range",
    "waiting_feedback_text",
    "waiting_written_feedback",
    "waiting_feature_text",
}


@Client.on_message(
    filters.private
    & filters.text
    & filters.create(lambda _, __, m: bool(m.from_user and USER_STATE.get(m.from_user.id) in _TOOL_STATES)),
    group=0,
)
async def tools_state_input_handler(client: Client, message: Message):
    user_id = message.from_user.id
    text_val = (message.text or "").strip()
    if text_val.startswith("/"):
        USER_STATE.pop(user_id, None)
        TOOL_CTX.pop(user_id, None)
        FEEDBACK_CTX.pop(user_id, None)
        return await message.continue_propagation()

    state = USER_STATE.get(user_id)
    try:
        if state == "waiting_feedback_text":
            USER_STATE.pop(user_id, None)
            ctx = FEEDBACK_CTX.pop(user_id, {}) or {}
            rating = int(ctx.get("rating", 5))
            await _dump_to_log_channel(client, message.from_user, "Rating & Feedback", rating, text_val)
            return await message.reply_text(
                f"✅ <b>ᴛʜᴀɴᴋ ʏᴏᴜ! ʏᴏᴜʀ {rating}/5 ⭐ ʀᴀᴛɪɴɢ &amp; ꜰᴇᴇᴅʙᴀᴄᴋ ʜᴀᴠᴇ ʙᴇᴇɴ sᴇɴᴛ.</b>\n\n⚡ @Nex_bots",
                **safe_reply_params(message.id),
            )

        if state == "waiting_written_feedback":
            USER_STATE.pop(user_id, None)
            await _dump_to_log_channel(client, message.from_user, "Written Feedback", None, text_val)
            return await message.reply_text(
                "✅ <b>ᴛʜᴀɴᴋ ʏᴏᴜ! ʏᴏᴜʀ ꜰᴇᴇᴅʙᴀᴄᴋ ʜᴀs ʙᴇᴇɴ sᴇɴᴛ ᴛᴏ ᴛʜᴇ ᴅᴇᴠᴇʟᴏᴘᴇʀ. 💬</b>\n\n⚡ @Nex_bots",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")]]),
                **safe_reply_params(message.id),
            )

        if state == "waiting_feature_text":
            USER_STATE.pop(user_id, None)
            await _dump_to_log_channel(client, message.from_user, "Feature Request", None, text_val)
            return await message.reply_text(
                "✅ <b>ᴛʜᴀɴᴋ ʏᴏᴜ! ʏᴏᴜʀ ꜰᴇᴀᴛᴜʀᴇ ʀᴇǫᴜᴇsᴛ ʜᴀs ʙᴇᴇɴ sᴇɴᴛ ᴛᴏ ᴛʜᴇ ᴅᴇᴠᴇʟᴏᴘᴇʀ. 💡</b>\n\n⚡ @Nex_bots",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")]]),
                **safe_reply_params(message.id),
            )

        ctx = TOOL_CTX.get(user_id) or {}
        f_id = int(ctx.get("file_msg_id") or 0)
        known_dur = int(ctx.get("duration") or 0)

        if state == "waiting_sample_range":
            parsed = parse_time_range(text_val)
            if not parsed:
                return await message.reply_text(
                    "❌ <b>Invalid time format!</b>\nUse <code>00:10:00 - 00:10:30</code> or <code>00:10:00 30s</code>.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            start_sec, end_sec = parsed
            if start_sec < 0 or end_sec <= start_sec:
                return await message.reply_text(
                    "❌ <b>End time must be greater than start time!</b>",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            if known_dur > 0 and end_sec > known_dur:
                return await message.reply_text(
                    f"❌ <b>Out of bounds!</b> Video duration is <code>{format_hhmmss(known_dur)}</code>.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            USER_STATE.pop(user_id, None)
            TOOL_CTX.pop(user_id, None)
            return await _prepare_sample_with_audio_picker(
                client, message, user_id, f_id, start_sec=start_sec, end_sec=end_sec, auto_middle=False, is_callback=False
            )

        if state == "waiting_ss_times":
            tokens = [t.strip() for t in re.split(r"[,\s]+", text_val) if t.strip()]
            timestamps = []
            for tok in tokens[:10]:
                ts = parse_ts_to_seconds(tok)
                if ts is None or ts < 0 or (known_dur > 0 and ts > known_dur):
                    return await message.reply_text(
                        f"❌ <b>Invalid or out-of-bounds timestamp:</b> <code>{html.escape(tok)}</code>\n"
                        f"Total duration: <code>{format_hhmmss(known_dur) if known_dur else 'Unknown'}</code>.",
                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                    )
                timestamps.append(ts)
            if not timestamps:
                return await message.reply_text(
                    "❌ <b>Please enter at least one valid timestamp</b> (e.g., <code>00:05:00, 00:20:00</code>).",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            USER_STATE.pop(user_id, None)
            TOOL_CTX.pop(user_id, None)
            return await _run_screenshots_task(client, message, user_id, f_id, timestamps=timestamps)

        if state == "waiting_clip_wm_range":
            parsed = parse_time_range(text_val)
            if not parsed:
                return await message.reply_text(
                    "❌ <b>Invalid time format!</b>\nUse <code>00:01:00 - 00:01:45</code> or <code>00:01:00 30s</code>.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            start_sec, end_sec = parsed
            clip_dur = end_sec - start_sec
            is_owner = user_id in Config.ADMIN
            max_clip = int(ctx.get("max_clip") or WM_PER_CLIP_LIMIT_SEC)
            if start_sec < 0 or clip_dur <= 0:
                return await message.reply_text(
                    "❌ <b>End time must be greater than start time!</b>",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            if not is_owner and clip_dur > max_clip:
                return await message.reply_text(
                    f"❌ <b>Clip exceeds your allowed limit of {max_clip}s!</b>\n"
                    f"You requested <code>{int(clip_dur)}s</code>. Please select a shorter range.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            if known_dur > 0 and end_sec > known_dur:
                return await message.reply_text(
                    f"❌ <b>Out of bounds!</b> Video duration is <code>{format_hhmmss(known_dur)}</code>.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
                )
            USER_STATE.pop(user_id, None)
            TOOL_CTX.pop(user_id, None)
            return await _run_clip_watermark_task(client, message, user_id, f_id, start_sec, clip_dur)
    except Exception as e:
        traceback.print_exc()
        USER_STATE.pop(user_id, None)
        await message.reply_text("<b>⚠️ Invalid input or something went wrong. Please try again!</b>")


# ==================== TASK RUNNERS (GUARANTEED CLEANUP) ====================

async def _run_sample_range_task(
    client: Client,
    reply_target: Message,
    user_id: int,
    f_id: int,
    start_sec: Optional[float],
    end_sec: Optional[float],
    auto_middle: bool = False,
    audio_idx: int = 0,
    existing_msg: Optional[Message] = None,
):
    file_msg = await _resolve_file_msg(client, reply_target.chat.id, user_id, f_id)
    if not file_msg:
        if existing_msg:
            return await edit_message_content(existing_msg, "❌ <b>Media message not found. Please resend the file.</b>")
        return await reply_target.reply_text("❌ <b>Media message not found. Please resend the file.</b>")

    media = file_msg.document or file_msg.video
    filename = getattr(media, "file_name", None) or "video.mkv"
    file_size = safe_int(getattr(media, "file_size", 0), 0)
    user_tier = (await db.get_premium_info(user_id)).get("tier", 0)

    ACTIVE_USER_TASKS[user_id] = ACTIVE_USER_TASKS.get(user_id, 0) + 1
    if existing_msg:
        ms = (await edit_message_content(existing_msg, "<b>🎬 ꜱᴛʀᴇᴀᴍɪɴɢ ꜰᴏʀ ɪɴꜱᴛᴀɴᴛ ᴏʀɪɢɪɴᴀʟ-ǫᴜᴀʟɪᴛʏ ꜱᴀᴍᴘʟᴇ... ⚡</b>")) or existing_msg
    else:
        ms = await reply_target.reply_text("<b>🎬 ꜱᴛʀᴇᴀᴍɪɴɢ ꜰᴏʀ ɪɴꜱᴛᴀɴᴛ ᴏʀɪɢɪɴᴀʟ-ǫᴜᴀʟɪᴛʏ ꜱᴀᴍᴘʟᴇ... ⚡</b>")
    work_dir = get_optimal_work_dir(user_id, 32 * 1024 * 1024)
    os.makedirs(work_dir, exist_ok=True)
    ACTIVE_WORK_DIRS.add(os.path.abspath(work_dir))
    input_path = os.path.join(work_dir, re.sub(r'[\\/*?:"<>|]', "_", filename))
    base_name, _ = os.path.splitext(filename)
    sample_path = os.path.join(work_dir, f"sample_{base_name}.mp4")
    stream_token = register_stream_token(client, file_msg, file_size)
    stream_url = get_stream_url(stream_token)

    try:
        actual_dur = _get_msg_duration(file_msg)
        if not actual_dur:
            actual_dur, _, _ = await get_video_duration_and_dims(stream_url)
        if auto_middle or start_sec is None or end_sec is None:
            dur = actual_dur or 60
            start_sec, end_sec = _pick_random_sample_range(user_id, file_msg, dur)
        elif actual_dur > 0 and end_sec > actual_dur:
            return await ms.edit(f"❌ <b>Requested end ({format_hhmmss(end_sec)}) exceeds video duration ({format_hhmmss(actual_dur)}).</b>")

        wm_info = await db.get_watermark(user_id)
        has_wm = bool(wm_info.get("text") or wm_info.get("image_id")) or (user_id in Config.ADMIN)
        use_wm = bool(SAMPLE_WM_TOGGLE.get(user_id, wm_info.get("enabled", False) if has_wm else False)) and bool(wm_info.get("text") or wm_info.get("image_id"))

        if use_wm:
            wm_type = wm_info.get("type", "text")
            wm_text = wm_info.get("text") or "@Nex_bots"
            logo_path = None
            if wm_type == "image" and wm_info.get("image_id"):
                logo_target = os.path.join(work_dir, "wm_logo.png")
                try:
                    dl_logo = await client.download_media(wm_info.get("image_id"), file_name=logo_target)
                    if dl_logo and os.path.exists(dl_logo):
                        logo_path = dl_logo
                except Exception:
                    wm_type = "text"
            else:
                wm_type = "text"

            clip_dur = max(1.0, float(end_sec) - float(start_sec))
            await ms.edit(f"<b>💧 ᴄᴜᴛᴛɪɴɢ + ᴡᴀᴛᴇʀᴍᴀʀᴋɪɴɢ sᴀᴍᴘʟᴇ ({format_hhmmss(start_sec)} - {format_hhmmss(end_sec)})... ⚡</b>")
            ok, err_msg = await apply_clip_watermark(
                input_path=stream_url,
                output_path=sample_path,
                start_sec=start_sec,
                dur_sec=clip_dur,
                text=wm_text,
                wm_type=wm_type,
                image_path=logo_path,
                position=wm_info.get("position", "top_left"),
                opacity=wm_info.get("opacity", 0.78),
                color=wm_info.get("color", "white"),
                size=wm_info.get("size", 28),
                audio_idx=audio_idx,
            )
            was_transcoded = False
            if not ok:
                await ms.edit("<b>📥 ꜱᴛʀᴇᴀᴍ ꜱᴇᴇᴋ ꜰᴀʟʟʙᴀᴄᴋ: ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰɪʟᴇ ꜰᴀꜱᴛ...</b>")
                if not await _download_with_fallback(client, file_msg, input_path, ms, "<b>🎬 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰᴏʀ sᴀᴍᴘʟᴇ... 📥</b>", user_tier):
                    return await ms.edit("❌ <b>Download failed. Please try again.</b>")
                ok, err_msg = await apply_clip_watermark(
                    input_path=input_path,
                    output_path=sample_path,
                    start_sec=start_sec,
                    dur_sec=clip_dur,
                    text=wm_text,
                    wm_type=wm_type,
                    image_path=logo_path,
                    position=wm_info.get("position", "top_left"),
                    opacity=wm_info.get("opacity", 0.78),
                    color=wm_info.get("color", "white"),
                    size=wm_info.get("size", 28),
                    audio_idx=audio_idx,
                )
        else:
            await ms.edit(f"<b>🎬 ᴄᴜᴛᴛɪɴɢ sᴀᴍᴘʟᴇ ({format_hhmmss(start_sec)} - {format_hhmmss(end_sec)}) ᴠɪᴀ ꜱᴛʀᴇᴀᴍ... ⚡</b>")
            ok, err_msg, was_transcoded = await generate_sample_range(stream_url, sample_path, start_sec, end_sec, audio_idx=audio_idx)
            if not ok:
                await ms.edit("<b>📥 ꜱᴛʀᴇᴀᴍ ꜱᴇᴇᴋ ꜰᴀʟʟʙᴀᴄᴋ: ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰɪʟᴇ ꜰᴀꜱᴛ...</b>")
                if not await _download_with_fallback(client, file_msg, input_path, ms, "<b>🎬 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰᴏʀ sᴀᴍᴘʟᴇ... 📥</b>", user_tier):
                    return await ms.edit("❌ <b>Download failed. Please try again.</b>")
                ok, err_msg, was_transcoded = await generate_sample_range(input_path, sample_path, start_sec, end_sec, audio_idx=audio_idx)
        if not ok:
            return await ms.edit(f"❌ <b>Sample extraction failed:</b> <code>{html.escape(err_msg)}</code>")

        await ms.edit("<b>🚀 ᴜᴘʟᴏᴀᴅɪɴɢ ᴏʀɪɢɪɴᴀʟ-ǫᴜᴀʟɪᴛʏ sᴀᴍᴘʟᴇ...</b>")
        s_dur, s_w, s_h = await get_video_duration_and_dims(sample_path)
        thumb_path = await _prepare_user_thumb(client, user_id, work_dir)
        send_kwargs = {
            "chat_id": user_id,
            "video": sample_path,
            "caption": (
                f"🎬 <b>{'Watermarked Sample' if use_wm else 'Original-Quality Sample'}</b>\n"
                f"⏱ <code>{format_hhmmss(start_sec)} - {format_hhmmss(end_sec)}</code>\n"
                f"📁 <code>{html.escape(filename)}</code>\n\n⚡ @Nex_bots"
            ),
            "duration": s_dur or int(end_sec - start_sec),
            "width": s_w or 1280,
            "height": s_h or 720,
            "supports_streaming": True,
            "progress": progress_for_pyrogram,
            "progress_args": ("<b>🚀 ᴜᴘʟᴏᴀᴅɪɴɢ sᴀᴍᴘʟᴇ...</b>", ms, time.time(), client, user_tier),
        }
        if thumb_path:
            send_kwargs["thumb"] = thumb_path
        sent_sample = await client.send_video(**send_kwargs)
        try:
            await ms.delete()
        except Exception:
            pass
        try:
            await db.increment_stat(user_id, "total_samples_generated", 1)
        except Exception:
            pass
        await send_notice_and_schedule_delete(
            client, user_id, [sent_sample], include_audio_note=True, was_transcoded=was_transcoded, source_msg=file_msg
        )
        await send_rating_prompt(client, user_id)
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            ms,
            "<b>⚠️ Something went wrong while generating the sample. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🔄 Tʀʏ Aɢᴀɪɴ", callback_data=f"pub_sample_{f_id}"),
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                ]
            ]),
        )
    finally:
        unregister_stream_token(stream_token)
        ACTIVE_USER_TASKS[user_id] = max(0, ACTIVE_USER_TASKS.get(user_id, 1) - 1)
        ACTIVE_WORK_DIRS.discard(os.path.abspath(work_dir))
        if os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
        _cleanup_memory(client, getattr(client, "app_4gb", None) or app_4gb)


async def _run_screenshots_task(client: Client, reply_target: Message, user_id: int, f_id: int, timestamps: Optional[List[float]], count: int = 5):
    file_msg = await _resolve_file_msg(client, reply_target.chat.id, user_id, f_id)
    if not file_msg:
        return await reply_target.reply_text("❌ <b>Media message not found. Please resend the file.</b>")

    media = file_msg.document or file_msg.video
    filename = getattr(media, "file_name", None) or "video.mkv"
    file_size = getattr(media, "file_size", 0) or 0
    user_tier = (await db.get_premium_info(user_id)).get("tier", 0)

    ACTIVE_USER_TASKS[user_id] = ACTIVE_USER_TASKS.get(user_id, 0) + 1
    ms = await reply_target.reply_text("<b>📸 ꜱᴛʀᴇᴀᴍɪɴɢ ɪɴꜱᴛᴀɴᴛ ʜᴅ ꜱᴄʀᴇᴇɴꜱʜᴏᴛꜱ... ⚡</b>")
    work_dir = get_optimal_work_dir(user_id, 32 * 1024 * 1024)
    os.makedirs(work_dir, exist_ok=True)
    ACTIVE_WORK_DIRS.add(os.path.abspath(work_dir))
    input_path = os.path.join(work_dir, re.sub(r'[\\/*?:"<>|]', "_", filename))
    ss_dir = os.path.join(work_dir, "screenshots")
    stream_token = register_stream_token(client, file_msg, file_size)
    stream_url = get_stream_url(stream_token)

    try:
        actual_dur = _get_msg_duration(file_msg)
        if not actual_dur:
            actual_dur, _, _ = await get_video_duration_and_dims(stream_url)
        dur = actual_dur or 300
        if not timestamps:
            timestamps = _pick_random_ss_timestamps(user_id, file_msg, dur, count=count)
        else:
            timestamps = [ts for ts in timestamps if 0 <= ts <= dur]
            if not timestamps:
                return await ms.edit(f"❌ <b>All timestamps exceed video duration ({format_hhmmss(dur)}).</b>")

        await ms.edit(f"<b>📸 ᴇxᴛʀᴀᴄᴛɪɴɢ {len(timestamps)} ʜᴅ sᴄʀᴇᴇɴsʜᴏᴛ(s) ᴠɪᴀ ꜱᴛʀᴇᴀᴍ... ⚡</b>")
        shots = await generate_screenshots_at_timestamps(stream_url, ss_dir, timestamps)
        if not shots:
            await ms.edit("<b>📥 ꜱᴛʀᴇᴀᴍ ꜱᴇᴇᴋ ꜰᴀʟʟʙᴀᴄᴋ: ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰɪʟᴇ ꜰᴀꜱᴛ...</b>")
            if not await _download_with_fallback(client, file_msg, input_path, ms, "<b>📸 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰᴏʀ sᴄʀᴇᴇɴsʜᴏᴛs... 📥</b>", user_tier):
                return await ms.edit("❌ <b>Download failed. Please try again.</b>")
            shots = await generate_screenshots_at_timestamps(input_path, ss_dir, timestamps)
        if not shots:
            return await ms.edit("❌ <b>Failed to extract screenshots.</b>")

        await ms.edit("<b>🚀 ᴜᴘʟᴏᴀᴅɪɴɢ sᴄʀᴇᴇɴsʜᴏᴛs...</b>")
        media_group = []
        for idx, shot in enumerate(shots):
            cap = f"📸 <b>HD Screenshots ({len(shots)} Frames)</b>\n📁 <code>{html.escape(filename)}</code>\n\n⚡ @Nex_bots" if idx == 0 else ""
            media_group.append(InputMediaPhoto(shot, caption=cap))
        sent_album = await client.send_media_group(chat_id=user_id, media=media_group)
        try:
            await ms.delete()
        except Exception:
            pass
        try:
            await db.increment_stat(user_id, "total_screenshots_generated", len(shots))
        except Exception:
            pass
        await send_notice_and_schedule_delete(client, user_id, sent_album or [], include_audio_note=False, source_msg=file_msg)
        await send_rating_prompt(client, user_id)
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            ms,
            "<b>⚠️ Something went wrong while capturing screenshots. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🔄 Tʀʏ Aɢᴀɪɴ", callback_data=f"pub_ss_{f_id}"),
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                ]
            ]),
        )
    finally:
        unregister_stream_token(stream_token)
        ACTIVE_USER_TASKS[user_id] = max(0, ACTIVE_USER_TASKS.get(user_id, 1) - 1)
        ACTIVE_WORK_DIRS.discard(os.path.abspath(work_dir))
        if os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
        _cleanup_memory(client, getattr(client, "app_4gb", None) or app_4gb)


async def _run_clip_watermark_task(client: Client, reply_target: Message, user_id: int, f_id: int, start_sec: float, clip_dur: float):
    is_owner = user_id in Config.ADMIN
    if not is_owner:
        used_sec = await db.get_wm_used_seconds(user_id)
        remaining = max(0, WM_LIFETIME_LIMIT_SEC - used_sec)
        if clip_dur > remaining or clip_dur > WM_PER_CLIP_LIMIT_SEC:
            return await reply_target.reply_text("❌ <b>Watermark quota exceeded!</b>")

    file_msg = await _resolve_file_msg(client, reply_target.chat.id, user_id, f_id)
    if not file_msg:
        return await reply_target.reply_text("❌ <b>Media message not found. Please resend the file.</b>")

    media = file_msg.document or file_msg.video
    filename = getattr(media, "file_name", None) or "video.mkv"
    file_size = getattr(media, "file_size", 0) or 0
    user_tier = (await db.get_premium_info(user_id)).get("tier", 0)

    ACTIVE_USER_TASKS[user_id] = ACTIVE_USER_TASKS.get(user_id, 0) + 1
    ms = await reply_target.reply_text("<b>💧 ꜱᴛʀᴇᴀᴍɪɴɢ ꜰᴏʀ ɪɴꜱᴛᴀɴᴛ ꜰʀᴇᴇᴢᴇ-ꜰʀᴇᴇ ᴡᴀᴛᴇʀᴍᴀʀᴋ... ⚡</b>")
    work_dir = get_optimal_work_dir(user_id, 32 * 1024 * 1024)
    os.makedirs(work_dir, exist_ok=True)
    ACTIVE_WORK_DIRS.add(os.path.abspath(work_dir))
    input_path = os.path.join(work_dir, re.sub(r'[\\/*?:"<>|]', "_", filename))
    base_name, _ = os.path.splitext(filename)
    out_path = os.path.join(work_dir, f"wm_{base_name}.mp4")
    logo_path = None
    stream_token = register_stream_token(client, file_msg, file_size)
    stream_url = get_stream_url(stream_token)

    try:
        actual_dur = _get_msg_duration(file_msg)
        if not actual_dur:
            actual_dur, _, _ = await get_video_duration_and_dims(stream_url)
        if actual_dur > 0 and (start_sec + clip_dur) > actual_dur:
            return await ms.edit(f"❌ <b>Requested range exceeds video duration ({format_hhmmss(actual_dur)}).</b>")

        wm_info = await db.get_watermark(user_id)
        wm_type = wm_info.get("type", "text")
        wm_text = wm_info.get("text") or "@Nex_bots"
        if wm_type == "image" and wm_info.get("image_id"):
            logo_target = os.path.join(work_dir, "wm_logo.png")
            try:
                dl_logo = await client.download_media(wm_info.get("image_id"), file_name=logo_target)
                if dl_logo and os.path.exists(dl_logo):
                    logo_path = dl_logo
            except Exception:
                wm_type = "text"
        else:
            wm_type = "text"

        await ms.edit(
            f"<b>💧 ʙᴜʀɴɪɴɢ ꜰʀᴇᴇᴢᴇ-ꜰʀᴇᴇ ᴡᴀᴛᴇʀᴍᴀʀᴋ ({int(clip_dur)}s) ᴠɪᴀ ꜱᴛʀᴇᴀᴍ... ⚡</b>\n\n"
            "<i>Single-pass CFR encoding for 100% smooth playback...</i>"
        )
        ok, err_msg = await apply_clip_watermark(
            input_path=stream_url,
            output_path=out_path,
            start_sec=start_sec,
            dur_sec=clip_dur,
            text=wm_text,
            wm_type=wm_type,
            image_path=logo_path,
            position=wm_info.get("position", "top_left"),
            opacity=wm_info.get("opacity", 0.78),
            color=wm_info.get("color", "white"),
        )
        if not ok:
            await ms.edit("<b>📥 ꜱᴛʀᴇᴀᴍ ꜱᴇᴇᴋ ꜰᴀʟʟʙᴀᴄᴋ: ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰɪʟᴇ ꜰᴀꜱᴛ...</b>")
            if not await _download_with_fallback(client, file_msg, input_path, ms, "<b>💧 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰᴏʀ ᴡᴀᴛᴇʀᴍᴀʀᴋ... 📥</b>", user_tier):
                return await ms.edit("❌ <b>Download failed. Please try again.</b>")
            ok, err_msg = await apply_clip_watermark(
                input_path=input_path,
                output_path=out_path,
                start_sec=start_sec,
                dur_sec=clip_dur,
                text=wm_text,
                wm_type=wm_type,
                image_path=logo_path,
                position=wm_info.get("position", "top_left"),
                opacity=wm_info.get("opacity", 0.78),
                color=wm_info.get("color", "white"),
            )
        if not ok:
            return await ms.edit(f"❌ <b>Watermark failed:</b> <code>{html.escape(err_msg)}</code>")

        if not is_owner:
            new_used = await db.add_wm_used_seconds(user_id, int(round(clip_dur)))
            rem_after = max(0, WM_LIFETIME_LIMIT_SEC - new_used)
            quota_cap = f"\n⏱ <b>Remaining Quota:</b> <code>{_fmt_mmss(rem_after)} / 5ᴍ 00s</code>"
        else:
            quota_cap = ""

        await ms.edit("<b>🚀 ᴜᴘʟᴏᴀᴅɪɴɢ ᴡᴀᴛᴇʀᴍᴀʀᴋᴇᴅ ᴄʟɪᴘ...</b>")
        s_dur, s_w, s_h = await get_video_duration_and_dims(out_path)
        thumb_path = await _prepare_user_thumb(client, user_id, work_dir)
        wm_send_kwargs = {
            "chat_id": user_id,
            "video": out_path,
            "caption": (
                f"💧 <b>Watermarked Clip ({int(round(clip_dur))}s)</b>\n"
                f"⏱ <code>{format_hhmmss(start_sec)} - {format_hhmmss(start_sec + clip_dur)}</code>"
                f"{quota_cap}\n\n⚡ @Nex_bots"
            ),
            "duration": s_dur or int(round(clip_dur)),
            "width": s_w or 1280,
            "height": s_h or 720,
            "supports_streaming": True,
            "progress": progress_for_pyrogram,
            "progress_args": ("<b>🚀 ᴜᴘʟᴏᴀᴅɪɴɢ ᴡᴀᴛᴇʀᴍᴀʀᴋᴇᴅ ᴄʟɪᴘ...</b>", ms, time.time(), client, user_tier),
        }
        if thumb_path:
            wm_send_kwargs["thumb"] = thumb_path
        sent_wm = await client.send_video(**wm_send_kwargs)
        try:
            await ms.delete()
        except Exception:
            pass
        try:
            await db.increment_stat(user_id, "total_watermarks_applied", 1)
        except Exception:
            pass
        await send_notice_and_schedule_delete(client, user_id, [sent_wm], include_audio_note=True, was_transcoded=False, source_msg=file_msg)
        await send_rating_prompt(client, user_id)
    except Exception as e:
        traceback.print_exc()
        await edit_message_content(
            ms,
            "<b>⚠️ Something went wrong while applying watermark. Please try again!</b>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🔄 Tʀʏ Aɢᴀɪɴ", callback_data=f"pub_wm_{f_id}"),
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=f"back_to_file:{f_id}"),
                ]
            ]),
        )
    finally:
        unregister_stream_token(stream_token)
        ACTIVE_USER_TASKS[user_id] = max(0, ACTIVE_USER_TASKS.get(user_id, 1) - 1)
        ACTIVE_WORK_DIRS.discard(os.path.abspath(work_dir))
        if os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
        _cleanup_memory(client, getattr(client, "app_4gb", None) or app_4gb)
