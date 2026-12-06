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
import logging
import psutil
from pyrogram import Client, filters, enums, __version__
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery, BotCommandScopeChat
from helper.database import db, TIER_NAMES
from config import Config, Txt, parse_channel_id  
from helper.utils import get_readable_file_size, get_readable_time, humanbytes, edit_message_content, is_duplicate_update, get_private_mode_markup, USER_STATE

logger = logging.getLogger(__name__)
log = logger

_DB_TIMEOUT = 5  # seconds – guard so DB never blocks message handlers


async def _safe(coro, default=None):
    try:
        return await asyncio.wait_for(coro, timeout=_DB_TIMEOUT)
    except (asyncio.TimeoutError, Exception):
        return default


HELP_TEXT_TOOLS = (
    "<b>📚 NᴇX Mᴇᴅɪᴀ Tᴏᴏʟꜱ — Hᴇʟᴘ Gᴜɪᴅᴇ ⚡</b>\n\n"
    "<b>Hᴏᴡ ᴛᴏ Uꜱᴇ:</b>\n"
    "<b>1. Sᴇɴᴅ ᴏʀ ꜰᴏʀᴡᴀʀᴅ ᴀɴʏ ᴠɪᴅᴇᴏ, ᴅᴏᴄᴜᴍᴇɴᴛ, ᴏʀ ᴀᴜᴅɪᴏ ꜰɪʟᴇ.</b>\n"
    "<b>2. Cʜᴏᴏꜱᴇ ᴀ ᴛᴏᴏʟ ꜰʀᴏᴍ ᴛʜᴇ ɪɴʟɪɴᴇ ᴍᴇɴᴜ:</b>\n\n"
    "▸ 🎬 <b>Sᴀᴍᴘʟᴇ Vɪᴅᴇᴏ : Exᴛʀᴀᴄᴛ ᴀɴʏ ᴛɪᴍᴇʟɪɴᴇ ᴄʟɪᴘ ɪɴ ᴏʀɪɢɪɴᴀʟ ǫᴜᴀʟɪᴛʏ.</b>\n"
    "▸ 📸 <b>Hᴅ Sᴄʀᴇᴇɴꜱʜᴏᴛꜱ : Cᴀᴘᴛᴜʀᴇ ᴄᴜꜱᴛᴏᴍ ᴛɪᴍᴇꜱᴛᴀᴍᴘꜱ ᴏʀ 5 ʜᴅ ꜰʀᴀᴍᴇꜱ.</b>\n"
    "▸ 🎧 <b>Exᴛʀᴀᴄᴛ Aᴜᴅɪᴏ / Sᴜʙꜱ : Exᴛʀᴀᴄᴛ ᴀɴʏ ᴀᴜᴅɪᴏ ᴏʀ ꜱᴜʙᴛɪᴛʟᴇ ᴛʀᴀᴄᴋ.</b>\n"
    "▸ 💧 <b>Cᴜꜱᴛᴏᴍ Wᴀᴛᴇʀᴍᴀʀᴋ : Fʀᴇᴇᴢᴇ-ꜰʀᴇᴇ ꜱɪɴɢʟᴇ-ᴘᴀꜱꜱ ᴡᴀᴛᴇʀᴍᴀʀᴋ (ᴍᴀx 1ᴍ).</b>\n"
    "▸ 📊 <b>Fɪʟᴇ Iɴꜰᴏ : Iɴꜱᴛᴀɴᴛ ꜰᴜʟʟ ᴍᴇᴅɪᴀɪɴꜰᴏ ꜱᴜᴍᴍᴀʀʏ + .ᴛxᴛ ᴇxᴘᴏʀᴛ.</b>\n"
    "▸ 🔗 <b>Tʀᴀᴄᴋ Fɪʟᴇ Sʜᴀʀᴇ : Cʀᴇᴀᴛᴇ ᴛʀᴀᴄᴋᴀʙʟᴇ ꜱɪɴɢʟᴇ/ʙᴜʟᴋ ꜱʜᴀʀᴇ ʟɪɴᴋꜱ.</b>\n\n"
    "<b>⚡ @Nex_bots | 💬 Sᴜᴘᴘᴏʀᴛ: @NexCRSupportbot</b>"
)

ABOUT_TEXT_TOOLS = (
    "<b>ℹ️ Aʙᴏᴜᴛ NᴇX Mᴇᴅɪᴀ Tᴏᴏʟꜱ Bᴏᴛ ⚡</b>\n\n"
    "▸ <b>Bᴏᴛ :</b> <b>NᴇX Mᴇᴅɪᴀ Tᴏᴏʟꜱ Bᴏᴛ</b>\n"
    "▸ <b>Eɴɢɪɴᴇ :</b> <b>Pʏʀᴏɢʀᴀᴍ + TɢCʀʏᴘᴛᴏ + FFᴍᴘᴇɢ + MᴇᴅɪᴀIɴꜰᴏ</b>\n"
    "▸ <b>Fᴇᴀᴛᴜʀᴇꜱ :</b> <b>Sᴀᴍᴘʟᴇꜱ, Sᴄʀᴇᴇɴꜱʜᴏᴛꜱ, Aᴜᴅɪᴏ/Sᴜʙ Exᴛʀᴀᴄᴛᴏʀ, Wᴀᴛᴇʀᴍᴀʀᴋ, MᴇᴅɪᴀIɴꜰᴏ &amp; Fɪʟᴇ Tʀᴀᴄᴋɪɴɢ</b>\n"
    "▸ <b>Uᴘᴅᴀᴛᴇꜱ :</b> <b>@Nex_bots</b>\n"
    "▸ <b>Sᴜᴘᴘᴏʀᴛ :</b> <b>@NexCRSupportbot</b>"
)


async def build_start_view(user_id: int, user_mention: str):
    bot_settings = await _safe(db.get_bot_settings(), default={}) or {}
    pub_rename_on = bool(bot_settings.get("public_rename_enabled", False))
    show_ratings = bool(bot_settings.get("show_start_ratings", True))
    is_owner = (user_id in Config.ADMIN)

    rating_line = ""
    if show_ratings:
        r_stats = await _safe(db.get_rating_stats(), default={"avg": 0.0, "count": 0}) or {"avg": 0.0, "count": 0}
        if r_stats.get("count", 0) > 0:
            rating_line = f"\n⭐ <b>Rᴀᴛɪɴɢ :</b> <code>{r_stats['avg']} / 5.0</code> ({r_stats['count']} Rᴇᴠɪᴇᴡs)"

    if pub_rename_on:
        text = (
            f"<b>👋 Hᴇʟʟᴏ {user_mention}!</b>\n\n"
            "<b>Wᴇʟᴄᴏᴍᴇ ᴛᴏ NᴇX 4GB Rᴇɴᴀᴍᴇ &amp; Mᴇᴅɪᴀ Tᴏᴏʟꜱ Bᴏᴛ ⚡</b>\n"
            "<b>A ꜰᴀꜱᴛ, ᴄʟᴇᴀɴ ᴄʟᴏᴜᴅ ᴍᴇᴅɪᴀ ᴘʀᴏᴄᴇꜱꜱᴏʀ ꜰᴏʀ Tᴇʟᴇɢʀᴀᴍ ꜰɪʟᴇꜱ.</b>\n\n"
            "<b>✨ Aᴠᴀɪʟᴀʙʟᴇ Tᴏᴏʟꜱ :</b>\n"
            "▸ <b>⚡ 4GB+ Hɪɢʜ-Sᴘᴇᴇᴅ Rᴇɴᴀᴍɪɴɢ</b>\n"
            "▸ <b>🎬 Sᴀᴍᴘʟᴇ Vɪᴅᴇᴏ (Oʀɪɢɪɴᴀʟ Qᴜᴀʟɪᴛʏ)</b>\n"
            "▸ <b>📸 Hᴅ Sᴄʀᴇᴇɴꜱʜᴏᴛꜱ (Cᴜꜱᴛᴏᴍ Tɪᴍᴇʟɪɴᴇ)</b>\n"
            "▸ <b>🎧 Exᴛʀᴀᴄᴛ Aᴜᴅɪᴏ &amp; Sᴜʙᴛɪᴛʟᴇꜱ</b>\n"
            "▸ <b>💧 Cᴜꜱᴛᴏᴍ Vɪᴅᴇᴏ Wᴀᴛᴇʀᴍᴀʀᴋ (Fʀᴇᴇᴢᴇ-Fʀᴇᴇ)</b>\n"
            "▸ <b>📊 Fɪʟᴇ &amp; Vɪᴅᴇᴏ MᴇᴅɪᴀIɴꜰᴏ Exᴛʀᴀᴄᴛᴏʀ</b>\n"
            "▸ <b>🔗 Tʀᴀᴄᴋᴇᴅ Fɪʟᴇ Sʜᴀʀᴇ (Sɪɴɢʟᴇ &amp; Bᴜʟᴋ)</b>"
            f"{rating_line}\n\n"
            "<b>📤 Sᴇɴᴅ ᴀɴʏ ᴠɪᴅᴇᴏ, ᴅᴏᴄᴜᴍᴇɴᴛ, ᴏʀ ᴀᴜᴅɪᴏ ꜰɪʟᴇ ᴛᴏ ʙᴇɢɪɴ!</b>"
        )
    else:
        text = (
            f"<b>👋 Hᴇʟʟᴏ {user_mention}!</b>\n\n"
            "<b>Wᴇʟᴄᴏᴍᴇ ᴛᴏ NᴇX Mᴇᴅɪᴀ Tᴏᴏʟꜱ Bᴏᴛ ⚡</b>\n"
            "<b>A ꜰᴀꜱᴛ, ᴄʟᴇᴀɴ ᴄʟᴏᴜᴅ ᴍᴇᴅɪᴀ ᴘʀᴏᴄᴇꜱꜱᴏʀ ꜰᴏʀ Tᴇʟᴇɢʀᴀᴍ ꜰɪʟᴇꜱ.</b>\n\n"
            "<b>✨ Aᴠᴀɪʟᴀʙʟᴇ Tᴏᴏʟꜱ :</b>\n"
            "▸ <b>🎬 Sᴀᴍᴘʟᴇ Vɪᴅᴇᴏ (Oʀɪɢɪɴᴀʟ Qᴜᴀʟɪᴛʏ)</b>\n"
            "▸ <b>📸 Hᴅ Sᴄʀᴇᴇɴꜱʜᴏᴛꜱ (Cᴜꜱᴛᴏᴍ Tɪᴍᴇʟɪɴᴇ)</b>\n"
            "▸ <b>🎧 Exᴛʀᴀᴄᴛ Aᴜᴅɪᴏ &amp; Sᴜʙᴛɪᴛʟᴇꜱ</b>\n"
            "▸ <b>💧 Cᴜꜱᴛᴏᴍ Vɪᴅᴇᴏ Wᴀᴛᴇʀᴍᴀʀᴋ (Fʀᴇᴇᴢᴇ-Fʀᴇᴇ)</b>\n"
            "▸ <b>📊 Fɪʟᴇ &amp; Vɪᴅᴇᴏ MᴇᴅɪᴀIɴꜰᴏ Exᴛʀᴀᴄᴛᴏʀ</b>\n"
            "▸ <b>🔗 Tʀᴀᴄᴋᴇᴅ Fɪʟᴇ Sʜᴀʀᴇ (Sɪɴɢʟᴇ &amp; Bᴜʟᴋ)</b>"
            f"{rating_line}\n\n"
            "<b>ℹ️ 4GB Rᴇɴᴀᴍᴇ ɪꜱ ᴛᴇᴍᴘᴏʀᴀʀɪʟʏ ᴘᴀᴜꜱᴇᴅ. Sᴜᴘᴘᴏʀᴛ ᴛʜᴇ ᴅᴇᴠ ᴛᴏ ʙʀɪɴɢ ɪᴛ ʙᴀᴄᴋ!</b>\n"
            "<b>📤 Sᴇɴᴅ ᴀɴʏ ᴠɪᴅᴇᴏ, ᴅᴏᴄᴜᴍᴇɴᴛ, ᴏʀ ᴀᴜᴅɪᴏ ꜰɪʟᴇ ᴛᴏ ʙᴇɢɪɴ!</b>"
        )

    rows = [
        [
            InlineKeyboardButton("👤 Pʀᴏꜰɪʟᴇ", callback_data="open_profile"),
            InlineKeyboardButton("🔗 Tʀᴀᴄᴋ Fɪʟᴇ Sʜᴀʀᴇ", callback_data="open_track_menu"),
        ],
        [
            InlineKeyboardButton("📚 Hᴇʟᴘ Gᴜɪᴅᴇ", callback_data="help"),
            InlineKeyboardButton("ℹ️ Aʙᴏᴜᴛ Bᴏᴛ", callback_data="about"),
        ],
        [
            InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ", callback_data="cb_donate"),
            InlineKeyboardButton("⭐ Rᴀᴛᴇ & Fᴇᴇᴅʙᴀᴄᴋ", callback_data="rate_open:0"),
        ],
        [
            InlineKeyboardButton("💡 Rᴇǫᴜᴇsᴛ Fᴇᴀᴛᴜʀᴇ", callback_data="req_feature"),
        ],
    ]
    if is_owner:
        rows.append([
            InlineKeyboardButton("⚙️ Sᴇᴛᴛɪɴɢꜱ", callback_data="open_settings"),
            InlineKeyboardButton("👑 Oᴡɴᴇʀ Pᴀɴᴇʟ", callback_data="owner_panel"),
        ])
    elif pub_rename_on:
        rows.append([
            InlineKeyboardButton("⚙️ Sᴇᴛᴛɪɴɢꜱ", callback_data="open_settings"),
        ])
    return text, InlineKeyboardMarkup(rows)


def build_start_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("📚 Hᴇʟᴘ Gᴜɪᴅᴇ", callback_data="help"),
            InlineKeyboardButton("ℹ️ Aʙᴏᴜᴛ Bᴏᴛ", callback_data="about"),
        ],
        [
            InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ / Sᴜᴘᴘᴏʀᴛ Dᴇᴠ", callback_data="cb_donate"),
            InlineKeyboardButton("⭐ Rᴀᴛᴇ & Fᴇᴇᴅʙᴀᴄᴋ", callback_data="rate_open:0"),
        ],
    ]
    if user_id in Config.ADMIN:
        rows.append([
            InlineKeyboardButton("⚙️ Sᴇᴛᴛɪɴɢꜱ", callback_data="open_settings"),
            InlineKeyboardButton("👑 Oᴡɴᴇʀ Cᴏɴᴛʀᴏʟ Pᴀɴᴇʟ", callback_data="owner_panel"),
        ])
    return InlineKeyboardMarkup(rows)


async def build_referral_panel(client: Client, user_id: int):
    settings = await db.get_referral_settings()
    if not settings.get("enabled", True):
        text = (
            "😂 <b>Hᴏʟᴅ Uᴘ Bʀᴏ!</b>\n\n"
            "Bro I know you are ready to invite your whole contact list, "
            "<b>but Refer & Earn is not available right now!</b> 🛑😎\n\n"
            "💤 <i>The Owner has paused referrals for now. "
            "Chill & check back later, or grab a VIP plan below!</i>"
        )
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("💎 Vɪᴇᴡ Pʀᴇᴍɪᴜᴍ Pʟᴀɴꜱ", callback_data="open_plans")],
            [InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start"),
             InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
        ])
        return text, markup

    ref_info = await db.get_user_referral_info(user_id)
    req = settings["required"]
    reward_days = settings["reward_days"]
    tier_name = TIER_NAMES.get(settings["reward_tier"], "Gold")

    pts = ref_info.get("points", 0)
    total = ref_info.get("total", 0)
    claimed = ref_info.get("claimed", 0)
    days_won = claimed * reward_days

    bot_me = getattr(client, "me", None) or await client.get_me()
    bot_username = bot_me.username or "Nex_Rename_bot"
    ref_link = f"https://t.me/{bot_username}?start=ref_{user_id}"
    share_url = f"https://t.me/share/url?url={ref_link}&text=⚡%20Rename%20files%20up%20to%204GB%20with%20NeX%20Bot!"

    text = (
        "<b>◈ Rᴇꜰᴇʀ & Eᴀʀɴ Fʀᴇᴇ VIP 🎁</b>\n"
        "\n"
        "Share your invite link with friends!\n"
        f"🎯 <b>Rᴜʟᴇ :</b> Invite {req} = {reward_days} Days {tier_name} VIP!\n\n"
        f"▸ <b>Pʀᴏɢʀᴇꜱꜱ :</b> <code>{pts} / {req}</code> Invites\n"
        f"▸ <b>Tᴏᴛᴀʟ Fʀɪᴇɴᴅꜱ :</b> <code>{total}</code>\n"
        f"▸ <b>VIP Eᴀʀɴᴇᴅ :</b> <code>{days_won} Days</code>\n\n"
        "🔗 <b>Yᴏᴜʀ Pᴇʀꜱᴏɴᴀʟ Iɴᴠɪᴛᴇ Lɪɴᴋ :</b>\n"
        f"<code>{ref_link}</code>\n"
        "\n"
        "⚡ @Nex_bots | 💬 Sᴜᴘᴘᴏʀᴛ : @NexCRSupportbot"
    )

    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("📤 Sʜᴀʀᴇ Iɴᴠɪᴛᴇ Lɪɴᴋ", url=share_url)],
        [InlineKeyboardButton("🔄 Rᴇꜰʀᴇꜱʜ", callback_data="cb_referral"),
         InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")],
        [InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
    ])
    return text, markup


async def build_leaderboard_view(viewer_id: int):
    top_users = await _safe(db.get_top_renamers(10), default=[])
    my_rank_info = await _safe(db.get_user_rank(viewer_id), default={"rank": "-", "files": 0, "bytes": 0})
    my_prem = await _safe(db.get_premium_info(viewer_id), default={})
    
    tier_badges = {
        3: "[💎 PRO - Diamond]",
        2: "[🥇 PRO - Gold]",
        1: "[🥈 PRO - Silver]",
        0: "[🆓 Free]"
    }
    medals = {1: "🥇 1.", 2: "🥈 2.", 3: "🥉 3."}

    lines = [
        "<b>◈ Tᴏᴘ Rᴇɴᴀᴍᴇʀꜱ Lᴇᴀᴅᴇʀʙᴏᴀʀᴅ 🏆</b>\n"
        ""
    ]

    if not top_users:
        lines.append("<i>No active records yet. Rename a file to join!</i>\n")
    else:
        for idx, u in enumerate(top_users, start=1):
            badge = tier_badges.get(u.get("tier", 0), "[🆓 Free]")
            rank_icon = medals.get(idx, f"<b>{idx}.</b>")
            name = (u.get("first_name") or "User")[:12]
            files = u.get("files", 0)
            vol = humanbytes(u.get("bytes", 0))
            lines.append(f"{rank_icon} <b>{name}</b> <code>{badge}</code> — {files} files ({vol})")

    lines.append("\n" + "─" * 26)
    r = my_rank_info.get("rank", "-")
    f = my_rank_info.get("files", 0)
    v = humanbytes(my_rank_info.get("bytes", 0))
    my_badge = tier_badges.get(my_prem.get("tier", 0), "[🆓 Free]")
    lines.append(f"👤 <b>Yᴏᴜʀ Rᴀɴᴋ :</b> #{r} <code>{my_badge}</code> | <code>{f}</code> files ({v})\n")
    lines.append("⚡ @Nex_bots | 💬 Sᴜᴘᴘᴏʀᴛ : @NexCRSupportbot")

    text = "\n".join(lines)
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("💎 Vɪᴇᴡ Pʀᴇᴍɪᴜᴍ Pʟᴀɴꜱ", callback_data="open_plans"),
         InlineKeyboardButton("👤 Mʏ Pʀᴏꜰɪʟᴇ", callback_data="cb_user_profile")],
        [InlineKeyboardButton("🔄 Rᴇꜰʀᴇꜱʜ", callback_data="cb_leaderboard"),
         InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")],
        [InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
    ])
    return text, markup


async def build_server_diagnostics(back_cb: str = "start"):
    uptime = time.strftime("%Hh %Mm %Ss", time.gmtime(time.time() - (Config.BOT_UPTIME or time.time())))
    total, used, free = shutil.disk_usage(".")
    sent = get_readable_file_size(psutil.net_io_counters().bytes_sent)
    recv = get_readable_file_size(psutil.net_io_counters().bytes_recv)
    cpu = psutil.cpu_percent(interval=0.1)
    ram = psutil.virtual_memory().percent
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    text = (
        "<b>◈ Lɪᴠᴇ Sᴇʀᴠᴇʀ Dɪᴀɢɴᴏꜱᴛɪᴄꜱ 📊</b>\n"
        "\n"
        f"▸ <b>Bᴏᴛ Uᴘᴛɪᴍᴇ :</b> <code>{uptime}</code>\n"
        f"▸ <b>CPU Lᴏᴀᴅ :</b> <code>{cpu}%</code>\n"
        f"▸ <b>RAM Uꜱᴇᴅ :</b> <code>{ram}%</code>\n"
        f"▸ <b>Dɪꜱᴋ Fʀᴇᴇ :</b> <code>{get_readable_file_size(free)}</code> / <code>{get_readable_file_size(total)}</code>\n"
        f"▸ <b>Nᴇᴛ Sᴇɴᴛ :</b> <code>{sent}</code>\n"
        f"▸ <b>Nᴇᴛ Rᴇᴄᴠ :</b> <code>{recv}</code>\n"
        f"▸ <b>Pʏᴛʜᴏɴ :</b> <code>v{py_ver}</code> | <b>Pyrogram :</b> <code>v{__version__}</code>\n"
        "\n"
        "⚡ @Nex_bots | 💬 Sᴜᴘᴘᴏʀᴛ : @NexCRSupportbot"
    )

    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Rᴇꜰʀᴇꜱʜ", callback_data="render"),
         InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=back_cb)],
        [InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
    ])
    return text, markup


@Client.on_message(filters.private & filters.command("start") & filters.incoming & ~filters.bot & ~filters.via_bot)
async def start(client, message):
    if not message.from_user or message.from_user.is_bot:
        return
    if message.chat and await is_duplicate_update(f"start_{message.chat.id}_{message.id}"):
        return
    user = message.from_user
    user_id = user.id
    USER_STATE.pop(user_id, None)
    try:
        from plugins.file_rename import USER_RENAME_CACHE
        USER_RENAME_CACHE.pop(user_id, None)
    except Exception:
        pass

    # If PRIVATE_MODE is active and user is not admin, reject immediately without touching MongoDB!
    if Config.PRIVATE_MODE and user_id not in Config.ADMIN:
        await message.reply_text(
            Txt.PRIVATE_MODE_TXT,
            reply_markup=get_private_mode_markup(),
            quote=True
        )
        return

    # Check if user is brand-new BEFORE adding to DB
    is_new = not await _safe(db.is_user_exist(user_id), default=False)

    # Non-blocking add_user: skip on timeout so /start is instant
    await _safe(db.add_user(client, message))

    # Log new user arrival to LOG_CHANNEL
    if is_new and Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
        try:
            log_ch = parse_channel_id(Config.LOG_CHANNEL)
            total_u = await _safe(db.total_users_count(), default=0)
            u_text = (
                "🆕 <b><u>New User Started Bot!</u></b>\n\n"
                f"👤 <b>User :</b> {user.mention} (<code>{user_id}</code>)\n"
                f"🏷 <b>Username :</b> @{user.username or 'No Username'}\n"
                f"📊 <b>Total Users :</b> <code>{total_u}</code>\n"
                f"⏰ <b>Time :</b> <code>{time.strftime('%Y-%m-%d %H:%M:%S')}</code>\n\n"
                "⚡ @Nex_bots"
            )
            asyncio.create_task(client.send_message(log_ch, u_text))
        except Exception:
            pass

    # Process Tracked File Share or Referral Deep Link
    text_parts = message.text.split(maxsplit=1)
    if len(text_parts) > 1:
        param = text_parts[1].strip()
        if param.startswith("trk_"):
            try:
                from plugins.track_share import deliver_tracked_share
                await deliver_tracked_share(client, user_id, param[4:])
                return
            except Exception as te:
                print(f"Tracked share delivery error: {te}", flush=True)
        if param.startswith("ref_") and is_new:
            try:
                inviter_id = int(param.split("ref_")[1])
                ok, res = await _safe(db.process_referral(inviter_id, user_id), default=(False, {}))
                if ok and res.get("reward_triggered"):
                    r_days = res.get("reward_days", 3)
                    r_tier = res.get("reward_tier", 2)
                    t_name = TIER_NAMES.get(r_tier, "Gold")
                    try:
                        await client.send_message(
                            chat_id=inviter_id,
                            text=(
                                "🎉 <b>Referral Reward Unlocked!</b> ⚡\n\n"
                                "A friend joined via your invite link!\n"
                                f"You hit your referral target and earned:\n"
                                f"🎁 <b>{r_days} Days of {t_name} Plan!</b>\n\n"
                                "Keep inviting friends to earn more VIP days!"
                            )
                        )
                    except Exception:
                        pass
                    if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
                        try:
                            await client.send_message(
                                parse_channel_id(Config.LOG_CHANNEL),
                                f"🎁 <b>Referral Milestone Reward!</b>\n\n"
                                f"👤 <b>Inviter:</b> <code>{inviter_id}</code>\n"
                                f"💎 <b>Reward:</b> {r_days} Days of {t_name}\n"
                                f"👥 <b>New User:</b> {user.mention} (<code>{user_id}</code>)\n\n"
                                f"⚡ @Nex_bots"
                            )
                        except Exception:
                            pass
            except Exception:
                pass

    # Dynamically ensure all Owner Commands are registered for Admin
    if user_id in Config.ADMIN:
        try:
            from bot import ALL_OWNER_COMMANDS
            asyncio.create_task(client.set_bot_commands(ALL_OWNER_COMMANDS, scope=BotCommandScopeChat(chat_id=user_id)))
        except Exception:
            pass

    start_text, button = await build_start_view(user_id, user.mention)
    if Config.START_PIC:
        await message.reply_photo(Config.START_PIC, caption=start_text, reply_markup=button)
    else:
        await message.reply_text(text=start_text, reply_markup=button)


@Client.on_message(filters.private & filters.command(["refer", "referral"]))
async def refer_cmd(client, message):
    if Config.PRIVATE_MODE and message.from_user.id not in Config.ADMIN:
        return await message.reply_text(
            Txt.PRIVATE_MODE_TXT,
            reply_markup=get_private_mode_markup(),
            quote=True
        )
    text, markup = await build_referral_panel(client, message.from_user.id)
    await message.reply_text(text, reply_markup=markup)


@Client.on_message(filters.private & filters.command("leaderboard"))
async def leaderboard_cmd(client, message):
    if Config.PRIVATE_MODE and message.from_user.id not in Config.ADMIN:
        return await message.reply_text(
            Txt.PRIVATE_MODE_TXT,
            reply_markup=get_private_mode_markup(),
            quote=True
        )
    text, markup = await build_leaderboard_view(message.from_user.id)
    await message.reply_text(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^(start|back_home|render|help|about|close|cb_leaderboard|cb_referral)$"))
async def cb_handler(client, query: CallbackQuery):
    if await is_duplicate_update(f"cb_{query.id}"):
        return
    data = query.data 
    if data in ("start", "back_home"):
        USER_STATE.pop(query.from_user.id, None)
        try:
            from plugins.file_rename import USER_RENAME_CACHE
            USER_RENAME_CACHE.pop(query.from_user.id, None)
        except Exception:
            pass
        await query.answer()
        start_text, button = await build_start_view(query.from_user.id, query.from_user.mention)
        await edit_message_content(
            query.message,
            text=start_text,
            reply_markup=button
        )
    elif data == "cb_referral":
        await query.answer()
        text, markup = await build_referral_panel(client, query.from_user.id)
        await edit_message_content(query.message, text=text, reply_markup=markup)
    elif data == "cb_leaderboard":
        await query.answer("Leaderboard updated! 🏆")
        text, markup = await build_leaderboard_view(query.from_user.id)
        await edit_message_content(query.message, text=text, reply_markup=markup)
    elif data == "render":
        await query.answer("Diagnostics refreshed! 📊")
        text, markup = await build_server_diagnostics(back_cb="start")
        await edit_message_content(query.message, text=text, reply_markup=markup)
    elif data == "help":
        await query.answer()
        bot_settings = await _safe(db.get_bot_settings(), default={})
        show_set = (query.from_user.id in Config.ADMIN) or bool(bot_settings.get("public_rename_enabled", False))
        row1 = [InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ", callback_data="cb_donate")]
        if show_set:
            row1.append(InlineKeyboardButton("⚙️ Sᴇᴛᴛɪɴɢꜱ", callback_data="open_settings"))
        await edit_message_content(
            query.message,
            text=HELP_TEXT_TOOLS,
            reply_markup=InlineKeyboardMarkup([
                row1,
                [InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start"),
                 InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
            ])
        )
    elif data == "about":
        await query.answer()
        await edit_message_content(
            query.message,
            text=ABOUT_TEXT_TOOLS,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📢 Uᴘᴅᴀᴛᴇꜱ", url="https://t.me/Nex_bots"),
                 InlineKeyboardButton("💬 Sᴜᴘᴘᴏʀᴛ", url="https://t.me/NexCRSupportbot")],
                [InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ", callback_data="cb_donate"),
                 InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")],
                [InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
            ]),
            disable_web_page_preview=True
        )
    elif data == "close":
        try:
            await query.message.delete()
            if query.message.reply_to_message:
                await query.message.reply_to_message.delete()
            await query.message.continue_propagation()
        except Exception:
            try:
                await query.message.delete()
            except Exception:
                pass
            await query.message.continue_propagation()


@Client.on_message(filters.private & filters.command("about"))
async def about_cmd(client, message):
    if Config.PRIVATE_MODE and message.from_user.id not in Config.ADMIN:
        return await message.reply_text(
            Txt.PRIVATE_MODE_TXT,
            reply_markup=get_private_mode_markup(),
            quote=True
        )
    await message.reply_text(
        text=ABOUT_TEXT_TOOLS,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📢 Uᴘᴅᴀᴛᴇꜱ", url="https://t.me/Nex_bots"),
             InlineKeyboardButton("💬 Sᴜᴘᴘᴏʀᴛ", url="https://t.me/NexCRSupportbot")],
            [InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ", callback_data="cb_donate"),
             InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start")],
            [InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
        ]),
        disable_web_page_preview=True
    )


@Client.on_message(filters.private & filters.command("help"))
async def help_cmd(client, message):
    if Config.PRIVATE_MODE and message.from_user.id not in Config.ADMIN:
        return await message.reply_text(
            Txt.PRIVATE_MODE_TXT,
            reply_markup=get_private_mode_markup(),
            quote=True
        )
    bot_settings = await _safe(db.get_bot_settings(), default={})
    show_set = (message.from_user.id in Config.ADMIN) or bool(bot_settings.get("public_rename_enabled", False))
    row1 = [InlineKeyboardButton("💝 Dᴏɴᴀᴛᴇ", callback_data="cb_donate")]
    if show_set:
        row1.append(InlineKeyboardButton("⚙️ Sᴇᴛᴛɪɴɢꜱ", callback_data="open_settings"))
    await message.reply_text(
        text=HELP_TEXT_TOOLS,
        reply_markup=InlineKeyboardMarkup([
            row1,
            [InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start"),
             InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
        ])
    )
