import traceback
from pyrogram import Client, filters
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
)
from helper.database import db
from helper.utils import edit_message_content, USER_STATE, safe_reply_params
from config import Config

# NeX 4GB Rename Bot - Stars & UPI Donations
# Developed by @Nex_bots


async def build_donate_panel(file_msg_id: int = None):
    upi_id = await db.get_upi_id()
    settings = await db.get_bot_settings()
    stars_on = bool(settings.get("stars_donations_enabled", True))
    contact = settings.get("admin_contact", "NexCRSupportbot") or "NexCRSupportbot"
    qr_fid = settings.get("upi_qr_file_id")

    text = (
        "<b>💝 ᴅᴏɴᴀᴛᴇ / sᴜᴘᴘᴏʀᴛ ᴛʜᴇ ᴅᴇᴠᴇʟᴏᴘᴇʀ</b>\n\n"
        "ɪғ ʏᴏᴜ ʟɪᴋᴇ ᴛʜɪs ʙᴏᴛ ᴀɴᴅ ᴡᴀɴᴛ 4ɢʙ ʀᴇɴᴀᴍᴇ ʙᴀᴄᴋ, ʏᴏᴜʀ sᴜᴘᴘᴏʀᴛ ʜᴇʟᴘs ᴄᴏᴠᴇʀ "
        "ᴛᴇʟᴇɢʀᴀᴍ ᴘʀᴇᴍɪᴜᴍ &amp; ʜɪɢʜ-sᴘᴇᴇᴅ sᴇʀᴠᴇʀ ᴄᴏsᴛs!\n\n"
        f"▸ <b>💳 ᴜᴘɪ ɪᴅ :</b> <code>{upi_id}</code> <i>(ᴛᴀᴘ ᴛᴏ ᴄᴏᴘʏ)</i>\n"
        f"▸ <b>⭐ ᴛᴇʟᴇɢʀᴀᴍ sᴛᴀʀs :</b> {'ᴀᴠᴀɪʟᴀʙʟᴇ ʙᴇʟᴏᴡ' if stars_on else 'ᴄᴜʀʀᴇɴᴛʟʏ ᴏꜰꜰ'}\n\n"
        "<i>ᴇᴠᴇʀʏ sɪɴɢʟᴇ ᴄᴏɴᴛʀɪʙᴜᴛɪᴏɴ ɪs ᴅᴇᴇᴘʟʏ ᴀᴘᴘʀᴇᴄɪᴀᴛᴇᴅ!</i>\n\n"
        "⚡ @Nex_bots"
    )

    buttons = []
    if stars_on:
        buttons.append([
            InlineKeyboardButton("⭐ 10", callback_data="donate_stars_10"),
            InlineKeyboardButton("⭐ 25", callback_data="donate_stars_25"),
            InlineKeyboardButton("⭐ 50", callback_data="donate_stars_50"),
            InlineKeyboardButton("⭐ 100", callback_data="donate_stars_100"),
        ])
        buttons.append([
            InlineKeyboardButton("✏️ Cᴜꜱᴛᴏᴍ Sᴛᴀʀꜱ", callback_data="donate_stars_custom")
        ])

    buttons.append([
        InlineKeyboardButton("💬 Cᴏɴᴛᴀᴄᴛ Dᴇᴠ / Sᴇɴᴅ Rᴇᴄᴇɪᴘᴛ", url=f"https://t.me/{contact.lstrip('@')}"),
    ])
    back_cb = f"back_to_file:{file_msg_id}" if file_msg_id else "start"
    buttons.append([
        InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data=back_cb),
        InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close"),
    ])
    return text, InlineKeyboardMarkup(buttons), qr_fid


@Client.on_message(filters.private & filters.command(["donate", "donation"]))
async def donate_cmd(client, message: Message):
    try:
        text, markup, qr_fid = await build_donate_panel()
        if qr_fid:
            try:
                await message.reply_photo(photo=qr_fid, caption=text, reply_markup=markup)
                return
            except Exception:
                pass
        await message.reply_text(text, reply_markup=markup)
    except Exception as e:
        traceback.print_exc()
        await message.reply_text("<b>⚠️ Something went wrong. Please try again!</b>")


@Client.on_callback_query(filters.regex(r"^(?:donation|cb_donate|donate_from_file:(\d+))$"))
async def donate_cb(client, query: CallbackQuery):
    try:
        f_id = None
        if query.matches and query.matches[0].groups():
            g1 = query.matches[0].group(1)
            if g1 and int(g1) > 0:
                f_id = int(g1)
        text, markup, qr_fid = await build_donate_panel(file_msg_id=f_id)
        if qr_fid and not query.message.photo:
            try:
                await query.message.reply_photo(photo=qr_fid, caption=text, reply_markup=markup)
                await query.answer()
                return
            except Exception:
                pass
        await edit_message_content(query.message, text, reply_markup=markup)
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^donate_stars_(\d+)$"))
async def donate_stars_cb(client, query: CallbackQuery):
    try:
        settings = await db.get_bot_settings()
        if not settings.get("stars_donations_enabled", True):
            return await query.answer("⭐ Telegram Stars donations are currently disabled.", show_alert=True)
        stars = int(query.matches[0].group(1))
        await client.send_invoice(
            chat_id=query.message.chat.id,
            title=f"NeX Bot Support - {stars} Stars",
            description=f"Support NeX 4GB Rename Bot with {stars} Telegram Stars",
            payload=f"donation_{stars}_stars",
            currency="XTR",
            prices=[LabeledPrice(label=f"Donate {stars} Stars", amount=stars)],
            provider_token="",
        )
        await query.answer(f"⭐ Invoice for {stars} Stars sent!", show_alert=False)
    except Exception as e:
        traceback.print_exc()
        await query.answer("⚠️ Could not create Stars invoice. Please try again!", show_alert=True)


@Client.on_callback_query(filters.regex(r"^donate_stars_custom$"))
async def donate_stars_custom_cb(client, query: CallbackQuery):
    try:
        settings = await db.get_bot_settings()
        if not settings.get("stars_donations_enabled", True):
            return await query.answer("⭐ Telegram Stars donations are currently disabled.", show_alert=True)
        user_id = query.from_user.id
        USER_STATE[user_id] = "waiting_custom_stars"
        await edit_message_content(
            query.message,
            "<b>✏️ ᴄᴜsᴛᴏᴍ ᴛᴇʟᴇɢʀᴀᴍ sᴛᴀʀs ᴅᴏɴᴀᴛɪᴏɴ ⭐</b>\n\n"
            "ᴇɴᴛᴇʀ ᴛʜᴇ ɴᴜᴍʙᴇʀ ᴏꜰ sᴛᴀʀs ʏᴏᴜ ᴡᴀɴᴛ ᴛᴏ ᴅᴏɴᴀᴛᴇ (<code>1</code> – <code>10000</code>):\n"
            "<i>Exᴀᴍᴘʟᴇ: <code>75</code></i>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="cb_donate"),
                    InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input"),
                ]
            ]),
        )
        await query.answer()
    except Exception as e:
        traceback.print_exc()
        await query.answer("⚠️ Something went wrong. Please try again!", show_alert=True)


@Client.on_message(
    filters.private
    & filters.text
    & filters.create(lambda _, __, m: bool(m.from_user and USER_STATE.get(m.from_user.id) == "waiting_custom_stars")),
    group=0,
)
async def custom_stars_input_handler(client, message: Message):
    user_id = message.from_user.id
    raw = (message.text or "").strip()
    if raw.startswith("/"):
        USER_STATE.pop(user_id, None)
        return await message.continue_propagation()

    try:
        amount = int(raw)
        if not (1 <= amount <= 10000):
            return await message.reply_text(
                "❌ <b>Please enter a valid Star amount between <code>1</code> and <code>10000</code>.</b>",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
            )
    except ValueError:
        return await message.reply_text(
            "❌ <b>Invalid number!</b> Please enter an integer between <code>1</code> and <code>10000</code>.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cᴀɴᴄᴇʟ", callback_data="cancel_user_input")]]),
        )

    USER_STATE.pop(user_id, None)
    try:
        await client.send_invoice(
            chat_id=message.chat.id,
            title=f"NeX Bot Support - {amount} Stars",
            description=f"Custom donation of {amount} Telegram Stars to support NeX Bot",
            payload=f"donation_{amount}_stars",
            currency="XTR",
            prices=[LabeledPrice(label=f"Donate {amount} Stars", amount=amount)],
            provider_token="",
        )
    except Exception as e:
        traceback.print_exc()
        await message.reply_text(f"❌ <b>Error creating Stars invoice:</b> <code>{e}</code>")
