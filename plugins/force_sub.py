import time
import asyncio
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery, ChatJoinRequest
from pyrogram.errors import UserNotParticipant
from pyrogram.enums import ChatMemberStatus
from config import Config, Txt, parse_channel_id
from helper.database import db
from helper.utils import get_private_mode_markup

# NeX 4GB Rename Bot - Personal Bot Protection, Access Control & Dynamic Force Sub
# Developed by @Nex_bots

_DB_TIMEOUT = 5  # seconds – max wait for any MongoDB call before fallback
USER_FLOOD_TRACK = {}
PENDING_DEEP_LINK = {}
PENDING_FILE_MSG = {}
_FSUB_CACHE = {}  # (user_id, channel) -> (bool, expires_at)
_FSUB_CACHE_TTL = 300.0  # 5 minutes for subscribed users
_FSUB_FAIL_TTL = 10.0   # 10 seconds for non-subscribed so retry is fast


async def _safe(coro, default=None):
    """Wrap any DB coroutine with a timeout so slow MongoDB never blocks handlers."""
    try:
        return await asyncio.wait_for(coro, timeout=_DB_TIMEOUT)
    except (asyncio.TimeoutError, Exception):
        return default


async def is_subscribed(client: Client, user_id: int, channel=None) -> bool:
    target_channel = channel or Config.FORCE_SUB
    if not target_channel:
        return True
    if user_id in Config.ADMIN:
        return True

    cache_key = (int(user_id), str(target_channel))
    now = time.time()
    cached = _FSUB_CACHE.get(cache_key)
    if cached:
        is_sub, exp = cached
        if now < exp:
            return is_sub

    try:
        chat_id = parse_channel_id(target_channel)
        member = await asyncio.wait_for(
            client.get_chat_member(chat_id, user_id),
            timeout=_DB_TIMEOUT
        )
        if member.status in [
            ChatMemberStatus.OWNER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.RESTRICTED
        ]:
            _FSUB_CACHE[cache_key] = (True, now + _FSUB_CACHE_TTL)
            return True
        _FSUB_CACHE[cache_key] = (False, now + _FSUB_FAIL_TTL)
        return False
    except UserNotParticipant:
        _FSUB_CACHE[cache_key] = (False, now + _FSUB_FAIL_TTL)
        return False
    except Exception as e:
        print(f"[FSUB] Warning checking subscription for user {user_id} in {target_channel}: {e}")
        return True  # fail-open for resilience


async def get_invite_link(client: Client, channel=None, creates_join_request: bool = False) -> str:
    target_channel = channel or Config.FORCE_SUB
    if not target_channel:
        return "https://t.me/Nex_bots"
    
    parsed = parse_channel_id(target_channel)
    if isinstance(parsed, int):
        if creates_join_request:
            try:
                invite = await asyncio.wait_for(
                    client.create_chat_invite_link(parsed, creates_join_request=True),
                    timeout=_DB_TIMEOUT
                )
                if invite and invite.invite_link:
                    return invite.invite_link
            except Exception:
                pass
        try:
            chat = await asyncio.wait_for(client.get_chat(parsed), timeout=_DB_TIMEOUT)
            if chat.invite_link:
                return chat.invite_link
            if chat.username:
                return f"https://t.me/{chat.username}"
        except Exception:
            pass
        return "https://t.me/Nex_bots"
    
    channel_clean = str(parsed or target_channel).replace("@", "").strip()
    return f"https://t.me/{channel_clean}"


# ---------------------------------------------------------------------------
# CHAT JOIN REQUEST LISTENER (for Request-to-Join Force-Sub Mode)
# ---------------------------------------------------------------------------
@Client.on_chat_join_request()
async def join_req_listener(client: Client, request: ChatJoinRequest):
    try:
        await db.add_fsub_request(request.chat.id, request.from_user.id)
    except Exception as e:
        print(f"Error saving chat join request: {e}")


# ---------------------------------------------------------------------------
# MESSAGE INTERCEPTOR (group=-1 → runs BEFORE all other handlers)
# Applies only to NON-admin users (admin always bypass via ~filters.user(ADMIN))
# ---------------------------------------------------------------------------
@Client.on_message(filters.private & ~filters.user(Config.ADMIN), group=-1)
async def force_sub_message_interceptor(client, message):
    user_id = message.from_user.id

    # 0. Private Mode Guard (Owner-Only Instance)
    if Config.PRIVATE_MODE:
        await message.reply_text(
            Txt.PRIVATE_MODE_TXT,
            reply_markup=get_private_mode_markup(),
            quote=True
        )
        message.stop_propagation()
        return

    # 1. Anti-Flood / Anti-Spam Rate Limiter (Max 4 msgs / second)
    now = time.time()
    times = [t for t in USER_FLOOD_TRACK.get(user_id, []) if now - t < 1.0]
    if len(times) >= 4:
        message.stop_propagation()
        return
    times.append(now)
    USER_FLOOD_TRACK[user_id] = times

    # 2. Maintenance Mode Check
    is_maint = await _safe(db.get_maintenance(), default=False)
    if is_maint:
        await message.reply_text(
            "🛠️ <b>Bot Under Maintenance!</b>\n\n"
            "We are currently upgrading the servers for faster 4GB performance. Please try again shortly!\n\n"
            "💬 Support: @NexCRSupportbot",
            quote=True
        )
        message.stop_propagation()
        return

    # 3. Ban Check (with timeout fallback – default=False means pass on timeout)
    is_banned = await _safe(db.is_banned(user_id), default=False)
    if is_banned:
        await message.reply_text(
            "🚫 <b>You are banned from using this bot.</b>\n\n"
            "If you believe this is an error, please contact @NexCRSupportbot.",
            quote=True
        )
        message.stop_propagation()
        return

    # 4. Bot Access Mode (private vs public) – default="private" on timeout/error
    bot_mode = await _safe(db.get_bot_mode(), default="private" if Config.OWNER_ONLY else "public")
    if bot_mode == "private":
        is_auth = await _safe(db.is_auth_user(user_id), default=False)
        if not is_auth:
            await message.reply_text(
                "🔒 <b>NeX 4GB Rename Bot is in Private Mode!</b>\n\n"
                "Only the owner and authorized users can access this bot.\n"
                "Please contact support to request access.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("💬 Contact Support", url="https://t.me/NexCRSupportbot")],
                    [InlineKeyboardButton("📢 Updates Channel", url="https://t.me/Nex_bots")]
                ]),
                quote=True
            )
            message.stop_propagation()
            return

    # 5. Dynamic Force Subscribe Check
    fsub = await _safe(db.get_fsub_settings(), default={"channel": Config.FORCE_SUB, "mode": "normal", "enabled": bool(Config.FORCE_SUB)})
    fsub_enabled = fsub.get("enabled", True)
    fsub_channel = fsub.get("channel")

    if fsub_enabled and fsub_channel and bot_mode != "private":
        mode = fsub.get("mode", "normal")
        chat_id_val = parse_channel_id(fsub_channel)

        if mode == "request":
            # Pass if already a chat member OR has submitted a join request
            is_member = await is_subscribed(client, user_id, fsub_channel)
            has_req = False
            if isinstance(chat_id_val, int):
                has_req = await _safe(db.has_fsub_request(chat_id_val, user_id), default=False)
            
            if not is_member and not has_req:
                if message.text and message.text.startswith("/start "):
                    PENDING_DEEP_LINK[user_id] = message.text.split(maxsplit=1)[1].strip()
                elif message.document or message.video or message.audio:
                    PENDING_FILE_MSG[user_id] = message
                invite_link = await get_invite_link(client, fsub_channel, creates_join_request=True)
                button = InlineKeyboardMarkup([
                    [InlineKeyboardButton("📢 Jᴏɪɴ Cʜᴀɴɴᴇʟ", url=invite_link)],
                    [InlineKeyboardButton("🔄 Vᴇʀɪꜰʏ / Tʀʏ Aɢᴀɪɴ", callback_data="check_sub")]
                ])
                await message.reply_text(
                    f"<b>👋 Hᴇʟʟᴏ {message.from_user.mention}!</b>\n\n"
                    f"<b>⚠️ Pʟᴇᴀꜱᴇ ᴊᴏɪɴ ᴏᴜʀ ᴄʜᴀɴɴᴇʟ ᴛᴏ ᴜꜱᴇ ᴛʜɪꜱ ʙᴏᴛ.</b>\n\n"
                    f"<b>Cʟɪᴄᴋ ʙᴇʟᴏᴡ ᴛᴏ ʀᴇǫᴜᴇꜱᴛ, ᴛʜᴇɴ ᴛᴀᴘ Vᴇʀɪꜰʏ / Tʀʏ Aɢᴀɪɴ!</b>",
                    reply_markup=button,
                    quote=True
                )
                message.stop_propagation()
                return
        else:
            # Normal Mode: must be actual member
            if not await is_subscribed(client, user_id, fsub_channel):
                if message.text and message.text.startswith("/start "):
                    PENDING_DEEP_LINK[user_id] = message.text.split(maxsplit=1)[1].strip()
                elif message.document or message.video or message.audio:
                    PENDING_FILE_MSG[user_id] = message
                invite_link = await get_invite_link(client, fsub_channel, creates_join_request=False)
                button = InlineKeyboardMarkup([
                    [InlineKeyboardButton("📢 Jᴏɪɴ Cʜᴀɴɴᴇʟ", url=invite_link)],
                    [InlineKeyboardButton("🔄 Vᴇʀɪꜰʏ / Tʀʏ Aɢᴀɪɴ", callback_data="check_sub")]
                ])
                await message.reply_text(
                    f"<b>👋 Hᴇʟʟᴏ {message.from_user.mention}!</b>\n\n"
                    f"<b>⚠️ Pʟᴇᴀꜱᴇ ᴊᴏɪɴ ᴏᴜʀ ᴄʜᴀɴɴᴇʟ ᴛᴏ ᴜꜱᴇ ᴛʜɪꜱ ʙᴏᴛ.</b>\n\n"
                    f"<b>Cʟɪᴄᴋ ʙᴇʟᴏᴡ ᴛᴏ ᴊᴏɪɴ, ᴛʜᴇɴ ᴛᴀᴘ Vᴇʀɪꜰʏ / Tʀʏ Aɢᴀɪɴ!</b>",
                    reply_markup=button,
                    quote=True
                )
                message.stop_propagation()
                return

    # Allowed → Continue propagation to other handlers


# ---------------------------------------------------------------------------
# CALLBACK INTERCEPTOR (group=-1 → runs BEFORE all other callback handlers)
# ---------------------------------------------------------------------------
@Client.on_callback_query(~filters.user(Config.ADMIN), group=-1)
async def force_sub_callback_interceptor(client, query: CallbackQuery):
    if Config.PRIVATE_MODE:
        await query.answer("🔒 Private Personal Bot: Reserved for personal use only.", show_alert=True)
        query.stop_propagation()
        return

    if query.data in ("check_sub", "check_fsub", "rfs_ch"):
        return

    user_id = query.from_user.id

    # 1. Maintenance Check
    is_maint = await _safe(db.get_maintenance(), default=False)
    if is_maint:
        await query.answer("🛠️ Bot is currently under maintenance! Please try again shortly.", show_alert=True)
        query.stop_propagation()
        return

    # 2. Ban Check
    is_banned = await _safe(db.is_banned(user_id), default=False)
    if is_banned:
        await query.answer("🚫 You are banned from using this bot.", show_alert=True)
        query.stop_propagation()
        return

    # 3. Access Mode
    bot_mode = await _safe(db.get_bot_mode(), default="private" if Config.OWNER_ONLY else "public")
    if bot_mode == "private":
        is_auth = await _safe(db.is_auth_user(user_id), default=False)
        if not is_auth:
            await query.answer("🔒 NeX 4GB Rename Bot is in Private Mode. Access Denied!", show_alert=True)
            query.stop_propagation()
            return

    # 4. Force Subscribe
    fsub = await _safe(db.get_fsub_settings(), default={"channel": Config.FORCE_SUB, "mode": "normal", "enabled": bool(Config.FORCE_SUB)})
    if fsub.get("enabled", True) and fsub.get("channel") and bot_mode != "private":
        channel = fsub.get("channel")
        mode = fsub.get("mode", "normal")
        chat_id_val = parse_channel_id(channel)
        if mode == "request":
            is_mem = await is_subscribed(client, user_id, channel)
            has_req = False
            if isinstance(chat_id_val, int):
                has_req = await _safe(db.has_fsub_request(chat_id_val, user_id), default=False)
            if not is_mem and not has_req:
                await query.answer("⚠️ Please request to join the channel first!", show_alert=True)
                query.stop_propagation()
                return
        else:
            if not await is_subscribed(client, user_id, channel):
                await query.answer("⚠️ Please join the updates channel first!", show_alert=True)
                query.stop_propagation()
                return


@Client.on_callback_query(filters.regex(r"^(check_sub|check_fsub|rfs_ch)$"))
async def check_sub_callback_handler(client, query: CallbackQuery):
    user_id = query.from_user.id

    if Config.PRIVATE_MODE and user_id not in Config.ADMIN:
        return await query.answer("🔒 Private Personal Bot: Reserved for personal use only.", show_alert=True)

    is_maint = await _safe(db.get_maintenance(), default=False)
    if is_maint:
        return await query.answer("🛠️ Bot is currently under maintenance!", show_alert=True)

    is_banned = await _safe(db.is_banned(user_id), default=False)
    if is_banned:
        return await query.answer("🚫 You are banned from using this bot.", show_alert=True)

    bot_mode = await _safe(db.get_bot_mode(), default="private" if Config.OWNER_ONLY else "public")
    if bot_mode == "private" and not await _safe(db.is_auth_user(user_id), default=False):
        return await query.answer("🔒 The bot is currently in Private Mode. Contact owner!", show_alert=True)

    fsub = await _safe(db.get_fsub_settings(), default={"channel": Config.FORCE_SUB, "mode": "normal", "enabled": bool(Config.FORCE_SUB)})
    channel = fsub.get("channel")
    mode = fsub.get("mode", "normal")
    chat_id_val = parse_channel_id(channel) if channel else None

    # Clear cache so we check freshly
    if channel:
        _FSUB_CACHE.pop((int(user_id), str(channel)), None)
    if chat_id_val is not None:
        _FSUB_CACHE.pop((int(user_id), str(chat_id_val)), None)

    passed = True
    if fsub.get("enabled", True) and channel:
        if mode == "request":
            is_mem = await is_subscribed(client, user_id, channel)
            has_req = False
            if isinstance(chat_id_val, int):
                has_req = await _safe(db.has_fsub_request(chat_id_val, user_id), default=False)
            passed = is_mem or has_req
        else:
            passed = await is_subscribed(client, user_id, channel)

    if passed:
        try:
            await query.message.delete()
        except Exception:
            pass
        deep_param = PENDING_DEEP_LINK.pop(user_id, None)
        if deep_param and deep_param.startswith("trk_"):
            try:
                from plugins.track_share import deliver_tracked_share
                await deliver_tracked_share(client, user_id, deep_param[4:])
                return
            except Exception as de:
                print(f"Deep link resume error: {de}", flush=True)

        pending_msg = PENDING_FILE_MSG.pop(user_id, None)
        if pending_msg:
            try:
                from plugins.file_rename import rename_start
                await rename_start(client, pending_msg)
                return
            except Exception as fe:
                print(f"Pending file resume error: {fe}", flush=True)

        import importlib
        start_mod = importlib.import_module("plugins.start_&_cb")
        s_text, s_markup = await start_mod.build_start_view(user_id, query.from_user.mention)
        await client.send_message(chat_id=user_id, text=s_text, reply_markup=s_markup)
    else:
        await query.answer("❌ Verification pending! Please join the channel first.", show_alert=True)
