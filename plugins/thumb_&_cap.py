import os
from pyrogram import Client, filters
from pyrogram.types import ForceReply
from helper.database import db
from helper.utils import is_duplicate_update, USER_STATE

# NeX 4GB Rename Bot - Thumbnail & Caption Manager
# Developed by @Nex_bots


@Client.on_message(filters.private & filters.command('set_caption'))
async def add_caption(client, message):
    if len(message.command) == 1:
        return await message.reply_text(
            "<b>Please provide a custom caption!</b>\n\n"
            "<b>Available Format Tags:</b>\n"
            "• <code>{filename}</code> - Renamed file name\n"
            "• <code>{filesize}</code> - Human-readable file size\n"
            "• <code>{duration}</code> - Video/audio duration\n\n"
            "<b>Example:</b>\n"
            "<code>/set_caption 📕 <b>Name :</b> {filename}\n🔗 <b>Size :</b> {filesize}\n⏰ <b>Duration :</b> {duration}\n\n⚡ @Nex_bots</code>"
        )
    caption = message.text.split(" ", 1)[1]
    await db.set_caption(message.from_user.id, caption=caption)
    await message.reply_text("✅ <b>Your Custom Caption has been saved successfully!</b>\n\n⚡ @Nex_bots")
   

@Client.on_message(filters.private & filters.command('del_caption'))
async def delete_caption(client, message):
    caption = await db.get_caption(message.from_user.id)  
    if not caption:
        return await message.reply_text("❌ <b>You do not have any active custom caption!</b>")
    await db.set_caption(message.from_user.id, caption=None)
    await message.reply_text("🗑️ <b>Custom Caption Deleted Successfully!</b>\n\n⚡ @Nex_bots")
                                        

@Client.on_message(filters.private & filters.command(['see_caption', 'view_caption']))
async def see_caption(client, message):
    caption = await db.get_caption(message.from_user.id)  
    if caption:
        await message.reply_text(f"📑 <b><u>Your Current Custom Caption</u>:</b>\n\n<code>{caption}</code>\n\n⚡ @Nex_bots")
    else:
        await message.reply_text("❌ <b>You do not have any custom caption set!</b>\n\nUse <code>/set_caption &lt;text&gt;</code> to set one.")


# ==================== BOTTOM CAPTION / FOOTER COMMANDS ====================

@Client.on_message(filters.private & filters.command(['set_bottom_caption', 'bottom_caption']))
async def add_bottom_caption(client, message):
    if len(message.command) == 1:
        return await message.reply_text(
            "<b>Please provide a bottom caption / footer!</b>\n\n"
            "This caption appears automatically beneath your clean renamed file name on every file.\n\n"
            "<b>Example:</b>\n"
            "<code>/set_bottom_caption ⚡ Powered by @Nex_bots\n📢 Join @Nex_Update</code>"
        )
    bottom_caption = message.text.split(" ", 1)[1]
    await db.set_bottom_caption(message.from_user.id, bottom_caption=bottom_caption)
    await message.reply_text("✅ <b>Your Bottom Caption / Footer has been saved successfully!</b>\n\n⚡ @Nex_bots")


@Client.on_message(filters.private & filters.command(['del_bottom_caption', 'delbottom_caption', 'delete_bottom_caption']))
async def delete_bottom_caption(client, message):
    b_cap = await db.get_bottom_caption(message.from_user.id)
    if not b_cap:
        return await message.reply_text("❌ <b>You do not have any active bottom caption!</b>")
    await db.set_bottom_caption(message.from_user.id, bottom_caption=None)
    await message.reply_text("🗑️ <b>Bottom Caption Deleted Successfully!</b>\n\n⚡ @Nex_bots")


@Client.on_message(filters.private & filters.command(['see_bottom_caption', 'view_bottom_caption']))
async def see_bottom_caption(client, message):
    b_cap = await db.get_bottom_caption(message.from_user.id)
    if b_cap:
        await message.reply_text(f"📝 <b><u>Your Current Bottom Caption</u>:</b>\n\n<code>{b_cap}</code>\n\n⚡ @Nex_bots")
    else:
        await message.reply_text("❌ <b>You do not have any bottom caption set!</b>\n\nUse <code>/set_bottom_caption &lt;text&gt;</code> to set one.")


@Client.on_message(filters.private & filters.command(['view_thumb', 'viewthumb']))
async def viewthumb(client, message):    
    thumb = await db.get_thumbnail(message.from_user.id)
    if thumb:
        await client.send_photo(
            chat_id=message.chat.id,
            photo=thumb,
            caption="🖼️ <b>Your Active Custom Thumbnail</b>\n\n<i>This image will be attached to all renamed files.</i>\n\n⚡ @Nex_bots"
        )
    else:
        await message.reply_text("❌ <b>You do not have any custom thumbnail set!</b>\n\n<i>Send any photo to set it as your thumbnail.</i>") 
		

@Client.on_message(filters.private & filters.command(['del_thumb', 'delthumb']))
async def removethumb(client, message):
    thumb = await db.get_thumbnail(message.from_user.id)
    if not thumb:
        return await message.reply_text("❌ <b>You do not have any custom thumbnail to delete!</b>")
    await db.set_thumbnail(message.from_user.id, file_id=None)
    await message.reply_text("🗑️ <b>Custom Thumbnail Deleted Successfully!</b>\n\n⚡ @Nex_bots")
	

@Client.on_message(filters.private & filters.photo & filters.incoming & ~filters.bot & ~filters.via_bot)
async def addthumbs(client, message):
    if not message.from_user or message.from_user.is_bot:
        return
    if (message.caption and message.caption.strip().startswith("/")) or (message.text and message.text.strip().startswith("/")):
        return
    if await is_duplicate_update(f"photo_{message.chat.id}_{message.id}"):
        return
    user_id = message.from_user.id
    if user_id in USER_STATE and USER_STATE[user_id] == "waiting_wm_logo":
        USER_STATE.pop(user_id, None)
        await db.set_watermark(user_id, image_id=message.photo.file_id, type="image", enabled=True)
        from plugins.extra_features import build_watermark_view
        t, m = await build_watermark_view(user_id)
        return await message.reply_text(
            "✅ <b>Wᴀᴛᴇʀᴍᴀʀᴋ Lᴏɢᴏ Sᴀᴠᴇᴅ Sᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ!</b>\n\n▸ <b>Tʏᴘᴇ :</b> Iᴍᴀɢᴇ Lᴏɢᴏ 🖼️\n▸ <b>Sᴛᴀᴛᴜꜱ :</b> Eɴᴀʙʟᴇᴅ 🟢\n\n⚡ @Nex_bots",
            reply_markup=m
        )

    USER_STATE.pop(user_id, None)
    ms = await message.reply_text("⏳ <i>Verifying and saving custom thumbnail...</i>")
    file_id = message.photo.file_id
    tmp_check = f"/tmp/verify_thumb_{user_id}_{message.id}.jpg"
    try:
        dl = await client.download_media(file_id, file_name=tmp_check)
        if not dl or not os.path.exists(dl) or os.path.getsize(dl) == 0:
            return await ms.edit("❌ <b>Failed to verify thumbnail image. Please re-upload a valid photo!</b>\n\n⚡ @Nex_bots")
    except Exception as e:
        print(f"⚠️ Thumbnail verification failed for {user_id}: {e}", flush=True)
        return await ms.edit("❌ <b>Failed to verify thumbnail image. Please re-upload a valid photo!</b>\n\n⚡ @Nex_bots")
    finally:
        if os.path.exists(tmp_check):
            try:
                os.remove(tmp_check)
            except Exception:
                pass

    await db.set_thumbnail(user_id, file_id=file_id)
    await ms.edit("✅ <b>Custom Thumbnail Saved &amp; Enabled!</b>\n\n<i>It will be attached in crisp 320px HD to your renamed files.</i>\n\n⚡ @Nex_bots")
