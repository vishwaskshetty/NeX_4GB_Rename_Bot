import html
import traceback
from datetime import datetime
from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from config import Config
from helper.database import db
from helper.utils import USER_STATE, edit_message_content, safe_reply_params

WM_LIFETIME_LIMIT_SEC = 300


def _fmt_mmss(sec: int) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}ᴍ {sec % 60:02d}s"


async def build_profile_view(user_id: int, user_name: str):
    is_owner = user_id in Config.ADMIN
    user_doc = await db.col.find_one({"_id": int(user_id)}) or {}
    used_wm = await db.get_wm_used_seconds(user_id)
    rem_wm = max(0, WM_LIFETIME_LIMIT_SEC - used_wm)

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
        f"▸ <b>📅 ᴊᴏɪɴ ᴅᴀᴛᴇ :</b> <code>{join_str}</code>\n\n"
        "<b>⚡ @Nex_bots</b>"
    )
    markup = InlineKeyboardMarkup([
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
        await message.reply_text("<b>⚠️ Something went wrong. Please try again!</b>")


@Client.on_callback_query(filters.regex(r"^open_profile$"))
async def open_profile_cb(client: Client, query: CallbackQuery):
    try:
        text, markup = await build_profile_view(query.from_user.id, query.from_user.first_name)
        await edit_message_content(query.message, text, reply_markup=markup)
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)
