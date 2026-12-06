import html
import time
import traceback
from datetime import datetime
from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from config import Config, parse_channel_id
from helper.database import db
from helper.utils import USER_STATE, ExpiringStateDict, edit_message_content, safe_reply_params

TRACK_COLLECT = ExpiringStateDict(DEFAULT_TTL=900.0)
WM_LIFETIME_LIMIT_SEC = 300


def _fmt_mmss(sec: int) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}ᴍ {sec % 60:02d}s"


async def build_profile_view(user_id: int, user_name: str):
    is_owner = user_id in Config.ADMIN
    user_doc = await db.col.find_one({"_id": int(user_id)}) or {}
    used_wm = await db.get_wm_used_seconds(user_id)
    rem_wm = max(0, WM_LIFETIME_LIMIT_SEC - used_wm)
    track_stats = await db.get_user_track_stats(user_id)

    join_ts = user_doc.get("join_date")
    if join_ts:
        try:
            join_str = datetime.fromtimestamp(float(join_ts)).strftime("%d %b %Y")
        except Exception:
            join_str = "Recent"
    else:
        join_str = "Registered"

    wm_str = (
        "<b>Unlimited (Owner)</b>"
        if is_owner
        else f"<b>{_fmt_mmss(used_wm)} Uꜱᴇᴅ / {_fmt_mmss(rem_wm)} Lᴇꜰᴛ (5ᴍ 00s Mᴀx)</b>"
    )

    text = (
        "<b>👤 ᴜꜱᴇʀ ᴘʀᴏꜰɪʟᴇ &amp; ǫᴜᴏᴛᴀꜱ</b>\n\n"
        f"▸ <b>🏷 ɴᴀᴍᴇ :</b> <b>{html.escape(user_name or 'User')}</b>\n"
        f"▸ <b>🆔 ᴜꜱᴇʀ ɪᴅ :</b> <code>{user_id}</code>\n"
        f"▸ <b>💧 ᴡᴀᴛᴇʀᴍᴀʀᴋ ǫᴜᴏᴛᴀ :</b> {wm_str}\n"
        f"▸ <b>🔗 ᴛʀᴀᴄᴋᴇᴅ ʟɪɴᴋꜱ ᴄʀᴇᴀᴛᴇᴅ :</b> <code>{track_stats['links']}</code>\n"
        f"▸ <b>📥 ᴛᴏᴛᴀʟ ꜰɪʟᴇ ꜱʜᴀʀᴇꜱ / ᴠɪᴇᴡꜱ :</b> <code>{track_stats['views']}</code>\n"
        f"▸ <b>📅 ᴊᴏɪɴ ᴅᴀᴛᴇ :</b> <code>{join_str}</code>\n\n"
        "<b>⚡ @Nex_bots</b>"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔗 Tʀᴀᴄᴋ Fɪʟᴇ Sʜᴀʀᴇ", callback_data="open_track_menu"),
        ],
        [
            InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="back_home"),
            InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
        ],
    ])
    return text, markup


@Client.on_message(filters.private & filters.command("profile"))
async def profile_cmd(client: Client, message: Message):
    try:
        USER_STATE.pop(message.from_user.id, None)
        text, markup = await build_profile_view(message.from_user.id, message.from_user.first_name)
        await message.reply_text(text, reply_markup=markup, **safe_reply_params(message.id))
    except Exception as e:
        traceback.print_exc()
        await message.reply_text(f"<b>❌ Error:</b> <code>{html.escape(str(e)[:200])}</code>")


@Client.on_callback_query(filters.regex(r"^open_profile$"))
async def open_profile_cb(client: Client, query: CallbackQuery):
    try:
        text, markup = await build_profile_view(query.from_user.id, query.from_user.first_name)
        await edit_message_content(query.message, text, reply_markup=markup)
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await query.answer(f"❌ Error: {e}", show_alert=True)


# ==================== TRACKED FILE SHARE MENU & DASHBOARD ====================

async def build_track_menu():
    text = (
        "<b>🔗 ᴛʀᴀᴄᴋ ꜰɪʟᴇ ꜱʜᴀʀᴇ (ꜱɪɴɢʟᴇ &amp; ʙᴜʟᴋ)</b>\n\n"
        "<b>ᴄʀᴇᴀᴛᴇ ᴀ ᴛʀᴀᴄᴋᴀʙʟᴇ ꜱʜᴀʀᴇ ʟɪɴᴋ ꜰᴏʀ 1 ᴏʀ ᴍᴜʟᴛɪᴘʟᴇ ꜰɪʟᴇꜱ (ᴠɪᴅᴇᴏ, ᴅᴏᴄᴜᴍᴇɴᴛ, ᴀᴜᴅɪᴏ).</b>\n"
        "<b>ᴡʜᴇɴ ᴜꜱᴇʀꜱ ᴏᴘᴇɴ ʏᴏᴜʀ ʟɪɴᴋ, ᴛʜᴇʏ ᴍᴜꜱᴛ ᴊᴏɪɴ ᴛʜᴇ ᴄʜᴀɴɴᴇʟ ꜰɪʀꜱᴛ ᴀɴᴅ ʏᴏᴜ ɢᴇᴛ ʟɪᴠᴇ ᴄʟɪᴄᴋ/ᴅᴏᴡɴʟᴏᴀᴅ ꜱᴛᴀᴛꜱ!</b>\n\n"
        "<b>⚡ @Nex_bots</b>"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("➕ Nᴇᴡ Tʀᴀᴄᴋᴇᴅ Sʜᴀʀᴇ", callback_data="trk_new"),
        ],
        [
            InlineKeyboardButton("📊 Mʏ Tʀᴀᴄᴋᴇᴅ Fɪʟᴇꜱ", callback_data="trk_list_0"),
        ],
        [
            InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="back_home"),
            InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
        ],
    ])
    return text, markup


@Client.on_message(filters.private & filters.command("track"))
async def track_cmd(client: Client, message: Message):
    try:
        USER_STATE.pop(message.from_user.id, None)
        TRACK_COLLECT.pop(message.from_user.id, None)
        text, markup = await build_track_menu()
        await message.reply_text(text, reply_markup=markup, **safe_reply_params(message.id))
    except Exception as e:
        traceback.print_exc()
        await message.reply_text(f"<b>❌ Error:</b> <code>{html.escape(str(e)[:200])}</code>")


@Client.on_callback_query(filters.regex(r"^open_track_menu$"))
async def open_track_menu_cb(client: Client, query: CallbackQuery):
    try:
        USER_STATE.pop(query.from_user.id, None)
        TRACK_COLLECT.pop(query.from_user.id, None)
        text, markup = await build_track_menu()
        await edit_message_content(query.message, text, reply_markup=markup)
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await query.answer(f"❌ Error: {e}", show_alert=True)


@Client.on_callback_query(filters.regex(r"^trk_new$"))
async def trk_new_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        USER_STATE[user_id] = "track_collect"
        TRACK_COLLECT[user_id] = {"files": [], "status_msg_id": query.message.id, "chat_id": query.message.chat.id}
        await edit_message_content(
            query.message,
            "<b>📦 ᴛʀᴀᴄᴋ ᴄᴏʟʟᴇᴄᴛ ᴍᴏᴅᴇ ᴀᴄᴛɪᴠᴇ!</b>\n\n"
            "<b>ꜱᴇɴᴅ 1 ᴏʀ ᴍᴜʟᴛɪᴘʟᴇ ꜰɪʟᴇꜱ ɪɴ ʙᴜʟᴋ (ᴠɪᴅᴇᴏꜱ, ᴅᴏᴄᴜᴍᴇɴᴛꜱ, ᴀᴜᴅɪᴏ) ɴᴏᴡ.</b>\n"
            "<b>▸ 📦 Cᴏʟʟᴇᴄᴛᴇᴅ :</b> <code>0 Fɪʟᴇꜱ</code>\n\n"
            "<b>ᴡʜᴇɴ ᴅᴏɴᴇ, ᴛᴀᴘ ✅ Gᴇɴᴇʀᴀᴛᴇ Tʀᴀᴄᴋ Lɪɴᴋ ʙᴇʟᴏᴡ!</b>",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Gᴇɴᴇʀᴀᴛᴇ Tʀᴀᴄᴋ Lɪɴᴋ", callback_data="trk_done")],
                [InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="trk_cancel")],
            ]),
        )
        await query.answer("Send files now! 📦")
    except Exception as e:
        traceback.print_exc()
        await query.answer(f"❌ Error: {e}", show_alert=True)


@Client.on_callback_query(filters.regex(r"^trk_cancel$"))
async def trk_cancel_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        USER_STATE.pop(user_id, None)
        TRACK_COLLECT.pop(user_id, None)
        text, markup = await build_track_menu()
        await edit_message_content(query.message, text, reply_markup=markup)
        await query.answer("Track collection cancelled.")
    except Exception as e:
        traceback.print_exc()
        await query.answer(f"❌ Error: {e}", show_alert=True)


@Client.on_message(
    filters.private
    & (filters.document | filters.video | filters.audio)
    & filters.create(lambda _, __, m: bool(m.from_user and USER_STATE.get(m.from_user.id) == "track_collect")),
    group=0,
)
async def track_collect_media_handler(client: Client, message: Message):
    user_id = message.from_user.id
    try:
        media = message.document or message.video or message.audio
        if not media:
            return
        fname = getattr(media, "file_name", None) or "File"
        f_id = media.file_id
        f_type = "video" if message.video else ("audio" if message.audio else "document")

        dump_ch = parse_channel_id(Config.LOG_CHANNEL or Config.FILES_CHANNEL)
        copied_msg_id = None
        if dump_ch and dump_ch != 0:
            try:
                copied = await message.copy(chat_id=dump_ch)
                copied_msg_id = copied.id
            except Exception as ce:
                print(f"⚠️ Track copy to LOG_CHANNEL note: {ce}", flush=True)

        ctx = TRACK_COLLECT.get(user_id) or {"files": [], "status_msg_id": None, "chat_id": message.chat.id}
        ctx["files"].append({
            "channel_id": dump_ch if copied_msg_id else None,
            "msg_id": copied_msg_id,
            "file_id": f_id,
            "file_type": f_type,
            "file_name": fname,
        })
        TRACK_COLLECT[user_id] = ctx
        count = len(ctx["files"])

        status_id = ctx.get("status_msg_id")
        if status_id:
            try:
                await client.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=status_id,
                    text=(
                        "<b>📦 ᴛʀᴀᴄᴋ ᴄᴏʟʟᴇᴄᴛ ᴍᴏᴅᴇ ᴀᴄᴛɪᴠᴇ!</b>\n\n"
                        "<b>ꜱᴇɴᴅ ᴍᴏʀᴇ ꜰɪʟᴇꜱ ᴏʀ ᴛᴀᴘ ✅ Gᴇɴᴇʀᴀᴛᴇ Tʀᴀᴄᴋ Lɪɴᴋ.</b>\n"
                        f"<b>▸ 📦 Cᴏʟʟᴇᴄᴛᴇᴅ :</b> <code>{count} Fɪʟᴇ(ꜱ)</code>\n"
                        f"<b>▸ 📄 Lᴀꜱᴛ :</b> <code>{html.escape(fname[:40])}</code>"
                    ),
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("✅ Gᴇɴᴇʀᴀᴛᴇ Tʀᴀᴄᴋ Lɪɴᴋ", callback_data="trk_done")],
                        [InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="trk_cancel")],
                    ]),
                )
            except Exception:
                pass
        message.stop_propagation()
    except Exception as e:
        traceback.print_exc()
        await message.reply_text(f"<b>❌ Track Collect Error:</b> <code>{html.escape(str(e)[:200])}</code>")


@Client.on_callback_query(filters.regex(r"^trk_done$"))
async def trk_done_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        ctx = TRACK_COLLECT.get(user_id) or {}
        files = ctx.get("files") or []
        if not files:
            return await query.answer("⚠️ Please send at least 1 file first!", show_alert=True)

        USER_STATE.pop(user_id, None)
        TRACK_COLLECT.pop(user_id, None)

        title = files[0].get("file_name") or "Tracked Share"
        code_id = await db.create_tracked_share(user_id, files, title=title)
        me = getattr(client, "me", None) or await client.get_me()
        share_link = f"https://t.me/{me.username}?start=trk_{code_id}"

        await edit_message_content(
            query.message,
            "<b>✅ ᴛʀᴀᴄᴋᴇᴅ ꜰɪʟᴇ ʟɪɴᴋ ɢᴇɴᴇʀᴀᴛᴇᴅ!</b>\n\n"
            f"▸ <b>📦 ꜰɪʟᴇꜱ :</b> <code>{len(files)}</code>\n"
            f"▸ <b>🔗 ꜱʜᴀʀᴇ ʟɪɴᴋ :</b> <code>{share_link}</code>\n\n"
            "<b>ᴀɴʏᴏɴᴇ ᴏᴘᴇɴɪɴɢ ᴛʜɪꜱ ʟɪɴᴋ ᴡɪʟʟ ʙᴇ ᴛʀᴀᴄᴋᴇᴅ ɪɴ ʏᴏᴜʀ ᴅᴀꜱʜʙᴏᴀʀᴅ!</b>",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔗 Oᴘᴇɴ Sʜᴀʀᴇ Lɪɴᴋ", url=share_link)],
                [InlineKeyboardButton("📊 Mʏ Tʀᴀᴄᴋᴇᴅ Fɪʟᴇꜱ", callback_data="trk_list_0")],
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="open_track_menu"),
                    InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
                ],
            ]),
        )
        await query.answer("Track link created! 🔗")
    except Exception as e:
        traceback.print_exc()
        await query.answer(f"❌ Error: {e}", show_alert=True)


async def deliver_tracked_share(client: Client, viewer_id: int, code_id: str):
    try:
        share = await db.get_tracked_share(code_id)
        if not share or not share.get("files"):
            return await client.send_message(
                chat_id=viewer_id,
                text="<b>❌ ᴛʀᴀᴄᴋᴇᴅ ꜰɪʟᴇ ʟɪɴᴋ ɴᴏᴛ ꜰᴏᴜɴᴅ ᴏʀ ᴅᴇʟᴇᴛᴇᴅ.</b>",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="back_home")]]),
            )

        await db.record_tracked_view(code_id, viewer_id)
        files = share.get("files", [])
        sent = 0
        for item in files:
            ch_id = item.get("channel_id")
            msg_id = item.get("msg_id")
            f_id = item.get("file_id")
            try:
                if ch_id and msg_id:
                    await client.copy_message(chat_id=viewer_id, from_chat_id=ch_id, message_id=msg_id)
                    sent += 1
                elif f_id:
                    await client.send_cached_media(chat_id=viewer_id, file_id=f_id)
                    sent += 1
            except Exception as send_err:
                print(f"⚠️ Track deliver item note: {send_err}", flush=True)
                if f_id:
                    try:
                        await client.send_cached_media(chat_id=viewer_id, file_id=f_id)
                        sent += 1
                    except Exception:
                        pass

        if sent == 0:
            await client.send_message(
                chat_id=viewer_id,
                text="<b>❌ ꜰᴀɪʟᴇᴅ ᴛᴏ ᴅᴇʟɪᴠᴇʀ ᴛʀᴀᴄᴋᴇᴅ ꜰɪʟᴇ(ꜱ).</b>",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="back_home")]]),
            )
    except Exception as e:
        traceback.print_exc()
        await client.send_message(chat_id=viewer_id, text=f"<b>❌ Error:</b> <code>{html.escape(str(e)[:200])}</code>")


@Client.on_callback_query(filters.regex(r"^trk_list_(\d+)$"))
async def trk_list_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        shares = await db.get_user_tracked_shares(user_id, limit=10)
        me = getattr(client, "me", None) or await client.get_me()

        if not shares:
            return await edit_message_content(
                query.message,
                "<b>📊 ᴍʏ ᴛʀᴀᴄᴋᴇᴅ ꜰɪʟᴇꜱ</b>\n\n<b>ʏᴏᴜ ʜᴀᴠᴇ ɴᴏ ᴛʀᴀᴄᴋᴇᴅ ʟɪɴᴋꜱ ʏᴇᴛ.</b>",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ Nᴇᴡ Tʀᴀᴄᴋᴇᴅ Sʜᴀʀᴇ", callback_data="trk_new")],
                    [
                        InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="open_track_menu"),
                        InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
                    ],
                ]),
            )

        lines = ["<b>📊 ᴍʏ ᴛʀᴀᴄᴋᴇᴅ ꜰɪʟᴇꜱ</b>\n"]
        rows = []
        for idx, sh in enumerate(shares[:8], start=1):
            cid = sh["_id"]
            fcnt = len(sh.get("files", []))
            views = int(sh.get("views", 0))
            uniq = len(sh.get("unique_viewers", []))
            title = str(sh.get("title") or cid)[:24]
            link = f"https://t.me/{me.username}?start=trk_{cid}"
            lines.append(
                f"<b>{idx}. {html.escape(title)}</b>\n"
                f"   ▸ <b>📦 Fɪʟᴇꜱ :</b> <code>{fcnt}</code> | <b>👁 ᴠɪᴇᴡꜱ :</b> <code>{views}</code> (<code>{uniq}</code> ᴜɴɪǫᴜᴇ)\n"
                f"   ▸ <code>{link}</code>"
            )
            rows.append([
                InlineKeyboardButton(f"🔗 #{idx} Oᴘᴇɴ", url=link),
                InlineKeyboardButton(f"🗑️ Dᴇʟ #{idx}", callback_data=f"trk_del_{cid}"),
            ])

        rows.append([
            InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="open_track_menu"),
            InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
        ])
        await edit_message_content(query.message, "\n\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await query.answer(f"❌ Error: {e}", show_alert=True)


@Client.on_callback_query(filters.regex(r"^trk_del_([A-Za-z0-9]+)$"))
async def trk_del_cb(client: Client, query: CallbackQuery):
    try:
        user_id = query.from_user.id
        cid = query.matches[0].group(1)
        ok = await db.delete_tracked_share(user_id, cid)
        await query.answer("🗑️ Tracked link deleted!" if ok else "⚠️ Link not found.")
        query.matches = [type("M", (), {"group": lambda self, i: "0"})()]
        await trk_list_cb(client, query)
    except Exception as e:
        traceback.print_exc()
        await query.answer(f"❌ Error: {e}", show_alert=True)
