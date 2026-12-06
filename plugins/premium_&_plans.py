import re
import time
import asyncio
from datetime import datetime
import pytz
from pyrogram import Client, filters, enums
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    PreCheckoutQuery
)

from config import Config
from helper.database import db, TIER_NAMES, TIER_LIMITS, PLAN_DURATIONS, PLAN_PRICING, format_user_time
from helper.utils import get_readable_file_size, humanbytes, edit_message_content, sanitize_secrets, calc_plan_prices

# NeX 4GB Rename Bot - Dynamic Month Stepper Premium Plans, Stars/UPI/USD Payments & Profiles
# Developed by @Nex_bots

_DB_TIMEOUT = 5

async def _safe(coro, default=None):
    try:
        return await asyncio.wait_for(coro, timeout=_DB_TIMEOUT)
    except Exception:
        return default


TIER_INFO = {
    0: {"name": "Free", "icon": "🆓", "badge": "🆓", "speed": "Turbo (40-80 MB/s)"},
    1: {"name": "Silver Plan", "icon": "🥈", "badge": "🥈", "speed": "Turbo (40-80 MB/s)"},
    2: {"name": "Gold Plan", "icon": "🥇", "badge": "🥇", "speed": "Turbo (40-80 MB/s)"},
    3: {"name": "Diamond VIP", "icon": "💎", "badge": "💎", "speed": "Unlimited Max Speed"},
}
DURATION_LABELS = {
    30: "1 Month (30 Days)",
    90: "3 Months (90 Days)",
    180: "6 Months (180 Days)",
    365: "1 Year (365 Days)"
}


async def build_tier_durations_view(tier: int):
    return await build_plans_panel(0, selected_tier=tier)


async def build_checkout_view(tier: int, days: int):
    months = max(1, days // 30)
    return await build_plans_panel(0, selected_tier=tier, months=months)


# ==================== DYNAMIC 3-TIER PLANS HUB BUILDER ====================

async def build_plans_panel(user_id: int, selected_tier: int = 2, months: int = 1):
    selected_tier = int(selected_tier) if int(selected_tier) in [1, 2, 3] else 2
    months = max(1, min(24, int(months)))
    days = months * 30

    bot_settings = await db.get_bot_settings()
    p1_base = bot_settings.get("plan_1_base_inr", 129)
    p2_base = bot_settings.get("plan_2_base_inr", 180)
    p3_base = bot_settings.get("plan_3_base_inr", 259)

    p1_inr, p1_stars, p1_usd = calc_plan_prices(1, p1_base)
    p2_inr, p2_stars, p2_usd = calc_plan_prices(1, p2_base)
    p3_inr, p3_stars, p3_usd = calc_plan_prices(1, p3_base)

    tier_bases = {1: p1_base, 2: p2_base, 3: p3_base}
    total_inr, total_stars, total_usd = calc_plan_prices(months, tier_bases[selected_tier])

    tier_titles = {
        1: "🥈 Silver Plan (Starter)",
        2: "🥇 Gold Plan (Pro)",
        3: "💎 Diamond Plan (VIP Ultimate)"
    }
    selected_plan_name = tier_titles[selected_tier]

    text = (
        "<b>◈ NᴇX Pʀᴇᴍɪᴜᴍ Pʟᴀɴꜱ 💎</b>\n"
        "\n\n"
        "🥈 <b>1. Sɪʟᴠᴇʀ Pʟᴀɴ (Sᴛᴀʀᴛᴇʀ)</b>\n"
        f"▸ <b>Pʀɪᴄᴇ :</b> ₹{p1_inr}/mo  |  {p1_stars} ⭐  |  ${p1_usd:.2f}\n"
        "▸ <b>Mᴀx Fɪʟᴇ :</b> 4.00 GB <i>(Top Speed)</i>\n"
        "▸ <b>Qᴜᴏᴛᴀ :</b> 50 GB / Day\n"
        "▸ <b>Qᴜᴇᴜᴇ :</b> 2 Parallel Tasks (5 Queued)\n\n"
        "🥇 <b>2. Gᴏʟᴅ Pʟᴀɴ (Pʀᴏ)</b>\n"
        f"▸ <b>Pʀɪᴄᴇ :</b> ₹{p2_inr}/mo  |  {p2_stars} ⭐  |  ${p2_usd:.2f}\n"
        "▸ <b>Mᴀx Fɪʟᴇ :</b> 4.00 GB <i>(Top Speed)</i>\n"
        "▸ <b>Qᴜᴏᴛᴀ :</b> 150 GB / Day\n"
        "▸ <b>Qᴜᴇᴜᴇ :</b> 3 Parallel Tasks (10 Queued)\n"
        "▸ <b>Exᴛʀᴀꜱ :</b> Batch Rename + Sample & Screenshots\n\n"
        "💎 <b>3. Dɪᴀᴍᴏɴᴅ Pʟᴀɴ (VIP Uʟᴛɪᴍᴀᴛᴇ)</b>\n"
        f"▸ <b>Pʀɪᴄᴇ :</b> ₹{p3_inr}/mo  |  {p3_stars} ⭐  |  ${p3_usd:.2f}\n"
        "▸ <b>Mᴀx Fɪʟᴇ :</b> 4.00 GB <i>(RAM-Disk Priority)</i>\n"
        "▸ <b>Qᴜᴏᴛᴀ :</b> Unlimited Daily Bandwidth\n"
        "▸ <b>Qᴜᴇᴜᴇ :</b> 4 Parallel Tasks (15 Queued)\n"
        "▸ <b>Aʟʟ Tᴏᴏʟꜱ :</b> Audio/Sub Remover, Remux & Archive\n\n"
        "\n"
        "🎯 <b>Yᴏᴜʀ Sᴇʟᴇᴄᴛᴇᴅ Cʜᴇᴄᴋᴏᴜᴛ :</b>\n"
        f"▸ <b>Sᴇʟᴇᴄᴛᴇᴅ Tɪᴇʀ :</b> {selected_plan_name}\n"
        f"▸ <b>Dᴜʀᴀᴛɪᴏɴ :</b> {months} Month(s) ({days} Days)\n"
        f"▸ <b>Tᴏᴛᴀʟ Pʀɪᴄᴇ :</b> <b>₹{total_inr}</b>  |  <b>{total_stars} ⭐</b>  |  <b>${total_usd:.2f}</b>\n"
        ""
    )

    btn_s = f"{'✅ ' if selected_tier == 1 else ''}🥈 Sɪʟᴠᴇʀ"
    btn_g = f"{'✅ ' if selected_tier == 2 else ''}🥇 Gᴏʟᴅ"
    btn_d = f"{'✅ ' if selected_tier == 3 else ''}💎 Dɪᴀᴍᴏɴᴅ"

    dec_target = max(1, months - 1)
    inc_target = min(24, months + 1)

    buttons = [
        # Row 1: Plan selection
        [
            InlineKeyboardButton(btn_s, callback_data=f"plan_sel_1_{months}"),
            InlineKeyboardButton(btn_g, callback_data=f"plan_sel_2_{months}"),
            InlineKeyboardButton(btn_d, callback_data=f"plan_sel_3_{months}")
        ],
        # Row 2: Duration stepper
        [
            InlineKeyboardButton("➖", callback_data=f"plan_step_{selected_tier}_{dec_target}"),
            InlineKeyboardButton(f"📅 {months} Mᴏɴᴛʜ(ꜱ)", callback_data=f"plan_step_curr_{selected_tier}_{months}"),
            InlineKeyboardButton("➕", callback_data=f"plan_step_{selected_tier}_{inc_target}")
        ],
        # Row 3: Instant payment
        [
            InlineKeyboardButton(f"⭐ Pᴀʏ {total_stars} Sᴛᴀʀꜱ", callback_data=f"pay_stars_{selected_tier}_{months}"),
            InlineKeyboardButton(f"🇮🇳 Pᴀʏ ₹{total_inr} (UPI)", callback_data=f"pay_upi_{selected_tier}_{months}")
        ],
        # Row 4: USD payment
        [
            InlineKeyboardButton(f"💵 Pᴀʏ ${total_usd:.2f} (USD)", callback_data=f"pay_usd_{selected_tier}_{months}")
        ]
    ]

    # Row 5: Free trial (ONLY shown if trial_claimed == False and not Premium)
    prem_info = await db.get_premium_info(user_id)
    has_trial = await db.has_claimed_trial(user_id)
    u_tier = prem_info.get("tier", 0)
    is_prem = (u_tier > 0) or prem_info.get("is_owner", False)
    trial_enabled = bot_settings.get("trial_enabled", True)

    if not has_trial and not is_prem and trial_enabled:
        buttons.append([InlineKeyboardButton("🎁 Cʟᴀɪᴍ Fʀᴇᴇ Tʀɪᴀʟ", callback_data="claim_trial_cb")])

    # Row 6: Profile & Redeem
    buttons.append([
        InlineKeyboardButton("👤 Mʏ Pʀᴏꜰɪʟᴇ", callback_data="cb_user_profile"),
        InlineKeyboardButton("🎟️ Rᴇᴅᴇᴇᴍ Cᴏᴜᴘᴏɴ", callback_data="redeem_coupon_btn")
    ])

    # Row 7: Support & Back
    buttons.append([
        InlineKeyboardButton("💬 Sᴜᴘᴘᴏʀᴛ", url="https://t.me/NexCRSupportbot"),
        InlineKeyboardButton("⬅️ Bᴀᴄᴋ", callback_data="start")
    ])

    # Row 8: Close
    buttons.append([
        InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")
    ])

    return text, InlineKeyboardMarkup(buttons)


async def build_upi_payment_view(tier: int = 2, months: int = 1, base_inr: int = None):
    tier = int(tier) if int(tier) in [1, 2, 3] else 2
    months = max(1, min(24, int(months)))
    days = months * 30
    bot_settings = await db.get_bot_settings()
    if base_inr is None:
        tier_bases = {
            1: bot_settings.get("plan_1_base_inr", 99),
            2: bot_settings.get("plan_2_base_inr", 139),
            3: bot_settings.get("plan_3_base_inr", 199)
        }
        base_inr = tier_bases[tier]

    inr_price, _, _ = calc_plan_prices(months, base_inr)
    upi_id = await db.get_upi_id()
    month_str = "1 Month" if months == 1 else f"{months} Months"
    tier_names = {1: "Silver", 2: "Gold", 3: "Diamond"}
    t_name = tier_names.get(tier, "Premium")

    text = (
        "<b>◈ UPI Pᴀʏᴍᴇɴᴛ 🇮🇳</b>\n"
        "\n"
        f"▸ 💎 <b>Pʟᴀɴ :</b> {t_name} ({month_str})\n"
        f"▸ 📅 <b>Dᴜʀᴀᴛɪᴏɴ :</b> {days} Days\n"
        f"▸ 💵 <b>Aᴍᴏᴜɴᴛ :</b> <b>₹{inr_price} INR</b>\n"
        f"▸ 💳 <b>UPI ID :</b> <code>{upi_id}</code>\n"
        "\n"
        f"1. Send ₹{inr_price} to <code>{upi_id}</code> via GPay / PhonePe / Paytm / BHIM\n"
        "2. Take a screenshot showing UTR/Ref number\n"
        "3. Send screenshot to @NexCRSupportbot\n"
        "\n\n"
        "<i>⚡ Active in 5-15 mins upon verification!</i>"
    )
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("📤 Sᴇɴᴅ Sᴄʀᴇᴇɴꜱʜᴏᴛ (@NexCRSupportbot)", url="https://t.me/NexCRSupportbot")],
        [InlineKeyboardButton("🔔 Nᴏᴛɪꜰʏ Aᴅᴍɪɴ ᴏꜰ Tʀᴀɴꜱꜰᴇʀ", callback_data=f"notify_upi_paid_{tier}_{months}")],
        [InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Pʟᴀɴꜱ", callback_data=f"plan_sel_{tier}_{months}"),
         InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
    ])
    return text, markup


async def build_usd_payment_view(tier: int = 2, months: int = 1, base_inr: int = None):
    tier = int(tier) if int(tier) in [1, 2, 3] else 2
    months = max(1, min(24, int(months)))
    days = months * 30
    bot_settings = await db.get_bot_settings()
    if base_inr is None:
        tier_bases = {
            1: bot_settings.get("plan_1_base_inr", 99),
            2: bot_settings.get("plan_2_base_inr", 139),
            3: bot_settings.get("plan_3_base_inr", 199)
        }
        base_inr = tier_bases[tier]

    _, _, usd_price = calc_plan_prices(months, base_inr)
    month_str = "1 Month" if months == 1 else f"{months} Months"
    tier_names = {1: "Silver", 2: "Gold", 3: "Diamond"}
    t_name = tier_names.get(tier, "Premium")

    text = (
        "<b>◈ USD Pᴀʏᴍᴇɴᴛ 💵</b>\n"
        "\n"
        f"▸ 💎 <b>Pʟᴀɴ :</b> {t_name} ({month_str})\n"
        f"▸ 📅 <b>Dᴜʀᴀᴛɪᴏɴ :</b> {days} Days\n"
        f"▸ 💵 <b>Pʀɪᴄᴇ (USD) :</b> <b>${usd_price:.2f}</b>\n"
        "\n"
        "International payments accepted via:\n"
        "• Crypto (USDT TRC20 / TON / BTC)\n"
        "• PayPal / International Cards\n\n"
        "Contact @NexCRSupportbot to complete!\n"
        ""
    )
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 Cᴏɴᴛᴀᴄᴛ Sᴜᴘᴘᴏʀᴛ ᴛᴏ Pᴀʏ", url="https://t.me/NexCRSupportbot")],
        [InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Pʟᴀɴꜱ", callback_data=f"plan_sel_{tier}_{months}"),
         InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
    ])
    return text, markup


# ==================== PROFILE CARD BUILDER ====================

async def build_profile_card(user_id: int):
    prem_info = await db.get_premium_info(user_id)
    usage = await db.get_user_usage(user_id)
    tz_name = await db.get_timezone(user_id)
    g_stats = await db.get_user_granular_stats(user_id)
    ref_settings = await db.get_referral_settings()

    tier = prem_info.get("tier", 0)
    limits = TIER_LIMITS.get(tier, TIER_LIMITS[0])
    daily_limit = limits["daily_bytes"]

    used_bytes = usage.get("daily_bytes", 0)
    used_gb = used_bytes / (1024 ** 3)
    limit_gb = daily_limit / (1024 ** 3)

    tier_badges = {3: "💎 Diamond VIP", 2: "🥇 Gold Plan", 1: "🥈 Silver Plan", 0: "🆓 Free User"}
    badge = tier_badges.get(tier, "🆓 Free User")

    if prem_info.get("is_owner"):
        badge = "👑 Bot Owner"
        expiry_str = "Lifetime VIP"
        speed_str = "Unlimited"
    elif tier > 0:
        d = prem_info.get("days_left", 0)
        h = prem_info.get("hours_left", 0)
        expiry_str = f"{d}d {h}h left"
        speed_str = TIER_INFO.get(tier, {}).get("speed", "Fast")
    else:
        expiry_str = "Free Tier"
        speed_str = "Turbo (40-80 MB/s)"

    pct = min(100, int((used_bytes / daily_limit) * 100)) if (tier < 3 and not prem_info.get("is_owner")) else 0
    blocks = min(10, pct // 10)
    bar = "■" * blocks + "□" * (10 - blocks)

    req_ref = ref_settings.get("required", 3)
    pts_ref = g_stats.get("referral_points", 0)
    tot_ref = g_stats.get("referrals", 0)

    text = (
        "<b>◈ NᴇX Uꜱᴇʀ Pʀᴏꜰɪʟᴇ 👤</b>\n"
        "\n"
        f"▸ <b>Uꜱᴇʀ ID :</b> <code>{user_id}</code>\n"
        f"▸ <b>Pʟᴀɴ :</b> <b>{badge}</b>\n"
        f"▸ <b>Exᴘɪʀʏ :</b> <code>{expiry_str}</code>\n"
        f"▸ <b>Sᴘᴇᴇᴅ Cᴀᴘ :</b> <code>{speed_str}</code>\n\n"
        "▸ <b>Tᴏᴅᴀʏ'ꜱ Bᴀɴᴅᴡɪᴅᴛʜ :</b>\n"
        f"  <code>[{bar}]</code> {used_gb:.1f} / {limit_gb:.0f} GB\n\n"
        "▸ <b>Yᴏᴜʀ Aᴄᴛɪᴠɪᴛʏ Sᴛᴀᴛꜱ :</b>\n"
        f"  • 📁 Renamed : <code>{g_stats['files_renamed']}</code> files\n"
        f"  • 💾 Data : <code>{humanbytes(g_stats['bytes_processed'])}</code>\n"
        f"  • 🎬 Samples : <code>{g_stats['samples_generated']}</code>\n"
        f"  • 📸 Shots : <code>{g_stats['screenshots_generated']}</code>\n"
        f"  • 💧 Watermarks : <code>{g_stats['watermarks_applied']}</code>\n"
        f"  • 🎁 Invites : <code>{tot_ref}</code> ({pts_ref}/{req_ref})\n\n"
        "⚡ @Nex_bots | 💬 @NexCRSupportbot"
    )

    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("💎 Pʀᴇᴍɪᴜᴍ Pʟᴀɴꜱ", callback_data="open_plans"),
         InlineKeyboardButton("🎁 Rᴇꜰᴇʀ & Eᴀʀɴ", callback_data="cb_referral")],
        [InlineKeyboardButton("⚙️ Sᴇᴛᴛɪɴɢꜱ", callback_data="open_settings"),
         InlineKeyboardButton("🔄 Rᴇꜰʀᴇꜱʜ", callback_data="cb_user_profile")],
        [InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴛᴀʀᴛ", callback_data="start"),
         InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")]
    ])
    return text, markup


# ==================== TIMEZONE MENU BUILDER ====================

async def build_timezone_menu(user_id: int):
    current_tz = await db.get_timezone(user_id)
    now_str = format_user_time(time.time(), current_tz)
    text = (
        "<b>◈ Tɪᴍᴇᴢᴏɴᴇ Cᴏɴꜰɪɢᴜʀᴀᴛɪᴏɴ 🌍</b>\n"
        "\n"
        f"▸ <b>Aᴄᴛɪᴠᴇ Tɪᴍᴇᴢᴏɴᴇ :</b> <code>{current_tz}</code>\n"
        f"▸ <b>Cᴜʀʀᴇɴᴛ Lᴏᴄᴀʟ Tɪᴍᴇ :</b> <code>{now_str}</code>\n\n"
        "<i>Select a region below or type <code>/timezone Region/City</code>:</i>\n\n"
        "⚡ @Nex_bots | 💬 Sᴜᴘᴘᴏʀᴛ: @NexCRSupportbot"
    )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🇮🇳 IST (India)", callback_data="select_tz_Asia/Kolkata"),
            InlineKeyboardButton("🌐 UTC", callback_data="select_tz_UTC")
        ],
        [
            InlineKeyboardButton("🇺🇸 New York (EST)", callback_data="select_tz_America/New_York"),
            InlineKeyboardButton("🇬🇧 London (GMT)", callback_data="select_tz_Europe/London")
        ],
        [
            InlineKeyboardButton("🇦🇪 Dubai (GST)", callback_data="select_tz_Asia/Dubai"),
            InlineKeyboardButton("🇸🇬 Singapore (SGT)", callback_data="select_tz_Asia/Singapore")
        ],
        [
            InlineKeyboardButton("🇦🇺 Sydney (AEST)", callback_data="select_tz_Australia/Sydney")
        ],
        [
            InlineKeyboardButton("⬅️ Bᴀᴄᴋ ᴛᴏ Sᴇᴛᴛɪɴɢꜱ", callback_data="open_settings"),
            InlineKeyboardButton("❌ Cʟᴏꜱᴇ", callback_data="close")
        ]
    ])
    return text, keyboard


# ==================== COMMAND HANDLERS ====================

@Client.on_message(filters.private & filters.command(["plan", "plans", "premium"]))
async def plans_cmd(client, message):
    text, markup = await build_plans_panel(message.from_user.id)
    await message.reply_text(text, reply_markup=markup)


@Client.on_message(filters.private & filters.command(["profile", "myplan", "usage"]))
async def profile_cmd(client, message):
    text, markup = await build_profile_card(message.from_user.id)
    await message.reply_text(text, reply_markup=markup)


@Client.on_message(filters.private & filters.command(["trial", "free_trial"]))
async def trial_cmd(client, message):
    user_id = message.from_user.id
    if await db.has_claimed_trial(user_id):
        return await message.reply_text(
            "⚠️ <b>You have already claimed your one-time 3-Day Free Trial!</b>\n\n"
            "To continue enjoying 4GB high-speed uploads, view our affordable plans via <code>/plan</code>.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💎 View Plans", callback_data="open_plans")]])
        )

    success = await db.claim_free_trial(user_id)
    if success:
        prem_info = await db.get_premium_info(user_id)
        tz_name = await db.get_timezone(user_id)
        expiry_str = format_user_time(prem_info.get("expiry", 0), tz_name)
        await db.log_activity(user_id, message.from_user.first_name, "claim_trial", "3-Day Free Gold Trial")
        await message.reply_text(
            "🎉 <b>Congratulations! 3-Day Gold Trial Activated!</b> ⚡\n\n"
            "◈ <b>Tier :</b> 🥇 Level 2 - Gold (4GB Mode)\n"
            "◈ <b>Daily Limit :</b> 100 GB / day\n"
            f"◈ <b>Valid Until :</b> <code>{expiry_str}</code>\n\n"
            "Enjoy ultra-fast 4GB transfers! Powered by @Nex_bots",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⚙️ Settings", callback_data="open_settings"),
                 InlineKeyboardButton("👤 My Profile", callback_data="cb_user_profile")]
            ])
        )
        if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
            try:
                await client.send_message(
                    Config.LOG_CHANNEL,
                    f"🎁 <b>3-Day Free Trial Claimed!</b>\n\n"
                    f"👤 <b>User:</b> {message.from_user.mention} (<code>{user_id}</code>)\n"
                    f"📅 <b>Expires:</b> <code>{expiry_str}</code>\n\n"
                    f"⚡ @Nex_bots"
                )
            except Exception:
                pass


@Client.on_message(filters.private & filters.command(["redeem", "coupon"]))
async def redeem_cmd(client, message):
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        return await message.reply_text(
            "⚠️ <b>Usage:</b> <code>/redeem &lt;coupon_code&gt;</code>\n\n"
            "<i>Example:</i> <code>/redeem NEXGOLD</code>\n\n"
            "⚡ @Nex_bots"
        )
    code = args[1].strip()
    success, reply_msg = await db.redeem_coupon(message.from_user.id, code)
    if success:
        await db.log_activity(message.from_user.id, message.from_user.first_name, "redeem_coupon", f"Code: {code}")
    await message.reply_text(reply_msg)


@Client.on_message(filters.private & filters.command("timezone"))
async def timezone_cmd(client, message):
    args = message.text.split(maxsplit=1)
    user_id = message.from_user.id
    if len(args) > 1:
        tz_target = args[1].strip()
        ok = await db.set_timezone(user_id, tz_target)
        if ok:
            now_str = format_user_time(time.time(), tz_target)
            return await message.reply_text(
                f"✅ <b>Timezone Updated!</b>\n\n"
                f"◈ <b>Zone :</b> <code>{tz_target}</code>\n"
                f"◈ <b>Local Time :</b> <code>{now_str}</code>\n\n"
                f"⚡ @Nex_bots"
            )
        else:
            return await message.reply_text("❌ <b>Invalid Timezone!</b> Example: <code>/timezone Asia/Kolkata</code>")

    text, markup = await build_timezone_menu(user_id)
    await message.reply_text(text, reply_markup=markup)


# ==================== CALLBACK QUERY ROUTING ====================

@Client.on_callback_query(filters.regex(r"^open_plans$"))
async def open_plans_cb(client, query: CallbackQuery):
    text, markup = await build_plans_panel(query.from_user.id, selected_tier=2, months=1)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^plan_sel_(\d+)_(\d+)$"))
async def plan_sel_cb(client, query: CallbackQuery):
    tier = int(query.matches[0].group(1))
    months = int(query.matches[0].group(2))
    text, markup = await build_plans_panel(query.from_user.id, selected_tier=tier, months=months)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^plan_step_(\d+)_(\d+)$"))
async def plan_step_tier_cb(client, query: CallbackQuery):
    tier = int(query.matches[0].group(1))
    months = int(query.matches[0].group(2))
    text, markup = await build_plans_panel(query.from_user.id, selected_tier=tier, months=months)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^plan_step_(\d+)$"))
async def plan_step_cb(client, query: CallbackQuery):
    months = int(query.matches[0].group(1))
    text, markup = await build_plans_panel(query.from_user.id, selected_tier=2, months=months)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^plan_step_curr_(?:(\d+)_)?(\d+)$"))
async def plan_step_curr_cb(client, query: CallbackQuery):
    months = int(query.matches[0].group(2) if query.matches[0].group(2) else query.matches[0].group(1))
    month_str = "1 Month" if months == 1 else f"{months} Months"
    await query.answer(f"Selected: {month_str} ({months*30} Days) 💎")


@Client.on_callback_query(filters.regex(r"^pay_stars_(?:(\d+)_)?(\d+)$"))
async def pay_stars_month_cb(client, query: CallbackQuery):
    g1 = query.matches[0].group(1)
    g2 = query.matches[0].group(2)
    if g1 is not None and g1.isdigit():
        tier = int(g1)
        months = int(g2)
    else:
        tier = 2
        months = int(g2)

    tier = tier if tier in [1, 2, 3] else 2
    months = max(1, min(24, int(months)))
    days = months * 30
    bot_settings = await db.get_bot_settings()
    tier_bases = {
        1: bot_settings.get("plan_1_base_inr", 99),
        2: bot_settings.get("plan_2_base_inr", 139),
        3: bot_settings.get("plan_3_base_inr", 199)
    }
    _, stars_price, _ = calc_plan_prices(months, tier_bases[tier])
    month_str = "1 Month" if months == 1 else f"{months} Months"
    tier_names = {1: "Silver", 2: "Gold", 3: "Diamond"}
    t_name = tier_names.get(tier, "Premium")

    try:
        await client.send_invoice(
            chat_id=query.message.chat.id,
            title=f"NeX 4GB - {t_name} ({month_str})",
            description=f"{days} Days of NeX 4GB {t_name} Access",
            payload=f"premium_{tier}_{months}",
            currency="XTR",
            prices=[LabeledPrice(label=f"NeX {t_name} ({days} Days)", amount=stars_price)],
            provider_token=""
        )
        await query.answer("⭐ Invoice sent! Tap 'Pay' on the invoice above.", show_alert=False)
    except Exception as e:
        await query.answer(f"❌ Error creating Stars invoice: {e}", show_alert=True)


@Client.on_callback_query(filters.regex(r"^pay_stars_m_(\d+)$"))
async def pay_stars_m_legacy_cb(client, query: CallbackQuery):
    months = int(query.matches[0].group(1))
    query.matches = [type("Match", (), {"group": lambda self, x: "2" if x == 1 else str(months)})()]
    await pay_stars_month_cb(client, query)


@Client.on_callback_query(filters.regex(r"^pay_upi_(?:(\d+)_)?(\d+)$"))
async def pay_upi_month_cb(client, query: CallbackQuery):
    g1 = query.matches[0].group(1)
    g2 = query.matches[0].group(2)
    if g1 is not None and g1.isdigit():
        tier = int(g1)
        months = int(g2)
    else:
        tier = 2
        months = int(g2)
    text, markup = await build_upi_payment_view(tier=tier, months=months)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^pay_upi_m_(\d+)$"))
async def pay_upi_m_legacy_cb(client, query: CallbackQuery):
    months = int(query.matches[0].group(1))
    text, markup = await build_upi_payment_view(tier=2, months=months)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^notify_upi_paid_(?:(\d+)_)?(\d+)$"))
async def notify_upi_paid_month_cb(client, query: CallbackQuery):
    g1 = query.matches[0].group(1)
    g2 = query.matches[0].group(2)
    if g1 is not None and g1.isdigit():
        tier = int(g1)
        months = int(g2)
    else:
        tier = 2
        months = int(g2)
    days = months * 30
    user = query.from_user
    month_str = "1 Month" if months == 1 else f"{months} Months"
    tier_names = {1: "Silver", 2: "Gold", 3: "Diamond"}
    t_name = tier_names.get(tier, "VIP")

    if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
        try:
            alert = (
                "🔔 <b>UPI Payment Claimed!</b>\n\n"
                f"👤 <b>User:</b> {user.mention} (<code>{user.id}</code>)\n"
                f"💎 <b>Requested Plan:</b> {t_name} ({month_str} / {days} Days)\n"
                f"⏰ <b>Time:</b> <code>{format_user_time(time.time())}</code>\n\n"
                f"<i>Please verify screenshot at @NexCRSupportbot and approve via <code>/add_prem {user.id} {tier} {days}</code>.</i>\n\n"
                "⚡ @Nex_bots"
            )
            await client.send_message(Config.LOG_CHANNEL, sanitize_secrets(alert))
        except Exception:
            pass

    await query.answer("🔔 Support & Admin notified! Please make sure to forward your payment screenshot to @NexCRSupportbot.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^notify_upi_paid_m_(\d+)$"))
async def notify_upi_paid_m_legacy_cb(client, query: CallbackQuery):
    months = int(query.matches[0].group(1))
    query.matches = [type("Match", (), {"group": lambda self, x: "2" if x == 1 else str(months)})()]
    await notify_upi_paid_month_cb(client, query)


@Client.on_callback_query(filters.regex(r"^pay_usd_(?:(\d+)_)?(\d+)$"))
async def pay_usd_month_cb(client, query: CallbackQuery):
    g1 = query.matches[0].group(1)
    g2 = query.matches[0].group(2)
    if g1 is not None and g1.isdigit():
        tier = int(g1)
        months = int(g2)
    else:
        tier = 2
        months = int(g2)
    text, markup = await build_usd_payment_view(tier=tier, months=months)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^pay_usd_m_(\d+)$"))
async def pay_usd_m_legacy_cb(client, query: CallbackQuery):
    months = int(query.matches[0].group(1))
    text, markup = await build_usd_payment_view(tier=2, months=months)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^(cb_user_profile|my_plan_cb)$"))
async def user_profile_cb(client, query: CallbackQuery):
    text, markup = await build_profile_card(query.from_user.id)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^claim_trial_cb$"))
async def claim_trial_cb(client, query: CallbackQuery):
    user_id = query.from_user.id
    prem_info = await db.get_premium_info(user_id)
    tier = prem_info.get("tier", 0)
    is_prem = (tier > 0) or prem_info.get("is_owner", False)
    if await db.has_claimed_trial(user_id) or is_prem:
        await query.answer("❌ You have already used your one-time Free Trial!", show_alert=True)
        text, markup = await build_plans_panel(user_id)
        return await edit_message_content(query.message, text, reply_markup=markup)

    success = await db.claim_free_trial(user_id)
    if success:
        await db.log_activity(user_id, query.from_user.first_name, "claim_trial", "3-Day Free Gold Trial")
        await query.answer("🎉 3-Day Gold Trial Activated Successfully!", show_alert=True)
        text, markup = await build_plans_panel(user_id)
        await edit_message_content(query.message, text, reply_markup=markup)
        if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
            try:
                await client.send_message(
                    Config.LOG_CHANNEL,
                    f"🎁 <b>3-Day Free Trial Claimed!</b>\n\n"
                    f"👤 <b>User:</b> {query.from_user.mention} (<code>{user_id}</code>)\n"
                    f"⚡ @Nex_bots"
                )
            except Exception:
                pass
    else:
        await query.answer("❌ Failed to claim trial.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^plan_tier_(\d+)$"))
async def plan_tier_cb(client, query: CallbackQuery):
    tier = int(query.matches[0].group(1))
    text, markup = await build_tier_durations_view(tier)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^buy_(\d+)_(\d+)$"))
async def buy_tier_dur_cb(client, query: CallbackQuery):
    tier = int(query.matches[0].group(1))
    days = int(query.matches[0].group(2))
    text, markup = await build_checkout_view(tier, days)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^pay_upi_(\d+)_(\d+)$"))
async def pay_upi_cb(client, query: CallbackQuery):
    tier = int(query.matches[0].group(1))
    days = int(query.matches[0].group(2))
    upi_id = await db.get_upi_id()
    pricing = await db.get_premium_pricing()
    prices = pricing.get(tier, {}).get(days, PLAN_PRICING.get(tier, {}).get(days, {"inr": 103, "stars": 103}))
    tier_info = TIER_INFO.get(tier, TIER_INFO[1])
    dur_label = DURATION_LABELS.get(days, f"{days} Days")

    text = (
        f"🇮🇳 <b><u>UPI Payment - {tier_info['name']}</u></b> ⚡\n\n"
        f"◈ <b>Plan :</b> {tier_info['icon']} <b>{tier_info['name']}</b> ({dur_label})\n"
        f"◈ <b>Amount to Pay :</b> <code>₹{prices['inr']}</code> INR\n"
        f"◈ <b>UPI ID :</b> <code>{upi_id}</code> (tap to copy)\n\n"
        "<b>Steps to Complete:</b>\n"
        f"1. Send <b>₹{prices['inr']}</b> to <code>{upi_id}</code> via GPay / PhonePe / Paytm / BHIM.\n"
        "2. Take a clear screenshot showing Transaction / UTR ID.\n"
        f"3. Send screenshot to <b>@NexCRSupportbot</b> with your User ID (<code>{query.from_user.id}</code>).\n\n"
        "<i>Activation completes in 5-15 minutes upon verification!</i>\n\n"
        "⚡ @Nex_bots"
    )

    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("📤 Send Screenshot (@NexCRSupportbot)", url="https://t.me/NexCRSupportbot")],
        [InlineKeyboardButton("🔔 Notify Admin of Transfer", callback_data=f"notify_upi_paid_{tier}_{days}")],
        [InlineKeyboardButton("⬅️ Back to Checkout", callback_data=f"buy_{tier}_{days}"),
         InlineKeyboardButton("❌ Close", callback_data="close")]
    ])
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^notify_upi_paid_(\d+)_(\d+)$"))
async def notify_upi_paid_cb(client, query: CallbackQuery):
    tier = int(query.matches[0].group(1))
    days = int(query.matches[0].group(2))
    tier_info = TIER_INFO.get(tier, TIER_INFO[1])
    user = query.from_user

    if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
        try:
            await client.send_message(
                Config.LOG_CHANNEL,
                f"🔔 <b>UPI Payment Claimed!</b>\n\n"
                f"👤 <b>User:</b> {user.mention} (<code>{user.id}</code>)\n"
                f"💎 <b>Requested Tier:</b> {tier_info['name']} ({days} Days)\n"
                f"⏰ <b>Time:</b> <code>{format_user_time(time.time())}</code>\n\n"
                f"<i>Please verify screenshot at @NexCRSupportbot and approve via <code>/add_prem {user.id} {tier} {days}</code>.</i>\n\n"
                f"⚡ @Nex_bots"
            )
        except Exception:
            pass

    await query.answer("🔔 Support & Admin notified! Please make sure to forward your payment screenshot to @NexCRSupportbot.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^pay_stars_(\d+)_(\d+)$"))
async def pay_stars_cb(client, query: CallbackQuery):
    tier = int(query.matches[0].group(1))
    days = int(query.matches[0].group(2))
    pricing = await db.get_premium_pricing()
    prices = pricing.get(tier, {}).get(days, PLAN_PRICING.get(tier, {}).get(days, {"inr": 103, "stars": 103}))
    stars = prices["stars"]
    tier_info = TIER_INFO.get(tier, TIER_INFO[1])
    dur_label = DURATION_LABELS.get(days, f"{days} Days")

    try:
        await client.send_invoice(
            chat_id=query.message.chat.id,
            title=f"NeX 4GB - {tier_info['name']}",
            description=f"{dur_label} of {tier_info['name']} 4GB High-Speed Rename Access",
            payload=f"premium_tier_{tier}_{days}d",
            currency="XTR",
            prices=[LabeledPrice(label=f"{tier_info['name']} ({days}D)", amount=stars)],
            provider_token=""
        )
        await query.answer("⭐ Invoice sent! Tap 'Pay' on the invoice above.", show_alert=False)
    except Exception as e:
        await query.answer(f"❌ Error creating Stars invoice: {e}", show_alert=True)


@Client.on_pre_checkout_query()
async def pre_checkout_handler(client, pre_checkout_query: PreCheckoutQuery):
    try:
        await pre_checkout_query.answer(ok=True)
    except Exception:
        pass


@Client.on_message(filters.successful_payment)
async def successful_payment_handler(client, message: Message):
    payload = message.successful_payment.invoice_payload
    user_id = message.from_user.id
    user_name = message.from_user.first_name

    # Donation check
    if payload.startswith("donation_"):
        match_don = re.search(r'donation_(\d+)_stars', payload)
        don_amount = int(match_don.group(1)) if match_don else message.successful_payment.total_amount
        charge_id = getattr(message.successful_payment, "telegram_payment_charge_id", "N/A")
        await db.log_activity(user_id, user_name, "donation", f"{don_amount} Stars (charge: {charge_id})")
        await message.reply_text(
            f"❤️ <b>Thank you so much for your donation of {don_amount} Telegram Stars!</b>\n\n"
            f"Your generous support helps keep NeX Media Tools fast, free, and continuously updated! ⚡\n\n"
            f"⚡ @Nex_bots",
            quote=True
        )
        alert = (
            "❤️ <b>New Stars Donation!</b>\n\n"
            f"👤 <b>Donor:</b> {message.from_user.mention} (<code>{user_id}</code>)\n"
            f"⭐ <b>Amount:</b> {don_amount} Stars\n"
            f"🧾 <b>Charge ID:</b> <code>{charge_id}</code>\n\n"
            "⚡ @Nex_bots"
        )
        targets = set()
        if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
            targets.add(Config.LOG_CHANNEL)
        if getattr(Config, "OWNER_ID", None):
            targets.add(Config.OWNER_ID)
        for tgt in targets:
            try:
                await client.send_message(tgt, sanitize_secrets(alert))
            except Exception:
                pass
        return

    # Dynamic Tier + Month Stepper Payment check (e.g. premium_1_3 or premium_2_1)
    m_tm = re.match(r"^premium_(\d+)_(\d+)$", payload)
    if m_tm:
        tier = int(m_tm.group(1))
        months = int(m_tm.group(2))
        days = months * 30
        tier_names = {1: "Silver (Starter)", 2: "Gold (Pro)", 3: "Diamond (VIP Ultimate)"}
        plan_title = tier_names.get(tier, f"Tier {tier}")
        await db.set_user_premium(user_id, tier=tier, days=days, plan_name=plan_title)
        tz_name = await db.get_timezone(user_id)
        prem_info = await db.get_premium_info(user_id)
        expiry_str = format_user_time(prem_info.get("expiry", 0), tz_name)
        stars_paid = message.successful_payment.total_amount

        await db.log_activity(user_id, user_name, "buy_premium", f"{plan_title} ({months}M/{days}D) for {stars_paid} Stars")

        month_str = "1 Month" if months == 1 else f"{months} Months"
        await message.reply_text(
            f"🎉 <b>Payment Successful!</b>\n\n"
            f"Your <b>4GB {plan_title} Access</b> is active for <b>{month_str} ({days} days)</b>!\n"
            f"◈ <b>Expires :</b> <code>{expiry_str}</code>\n\n"
            f"⚡ Thank you for supporting @Nex_bots!",
            quote=True
        )

        if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
            try:
                alert = (
                    "⭐ <b>Telegram Stars Payment!</b>\n\n"
                    f"👤 <b>User:</b> {message.from_user.mention} (<code>{user_id}</code>)\n"
                    f"💎 <b>Plan:</b> {plan_title} ({month_str} / {days} Days)\n"
                    f"💰 <b>Stars:</b> {stars_paid} XTR\n"
                    f"📅 <b>Expiry:</b> <code>{expiry_str}</code>\n\n"
                    "⚡ @Nex_bots"
                )
                await client.send_message(Config.LOG_CHANNEL, sanitize_secrets(alert))
            except Exception:
                pass
        return

    # Dynamic Month Stepper Payment check
    if payload.startswith("premium_months_"):
        try:
            months = int(payload.split("_")[-1])
        except Exception:
            months = 1
        days = months * 30
        await db.set_user_premium(user_id, tier=3, days=days, plan_name="Diamond VIP")
        tz_name = await db.get_timezone(user_id)
        prem_info = await db.get_premium_info(user_id)
        expiry_str = format_user_time(prem_info.get("expiry", 0), tz_name)
        stars_paid = message.successful_payment.total_amount

        await db.log_activity(user_id, user_name, "buy_premium", f"{months}M VIP ({days}D) for {stars_paid} Stars")

        month_str = "1 Month" if months == 1 else f"{months} Months"
        await message.reply_text(
            f"🎉 <b>Payment Successful!</b>\n\n"
            f"Your <b>4GB Diamond VIP Access</b> is active for <b>{month_str} ({days} days)</b>!\n"
            f"◈ <b>Expires :</b> <code>{expiry_str}</code>\n\n"
            f"⚡ Thank you for supporting @Nex_bots!",
            quote=True
        )

        if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
            try:
                alert = (
                    "⭐ <b>Telegram Stars Payment!</b>\n\n"
                    f"👤 <b>User:</b> {message.from_user.mention} (<code>{user_id}</code>)\n"
                    f"💎 <b>Plan:</b> {month_str} ({days} Days 4GB VIP)\n"
                    f"💰 <b>Stars:</b> {stars_paid} XTR\n"
                    f"📅 <b>Expiry:</b> <code>{expiry_str}</code>\n\n"
                    "⚡ @Nex_bots"
                )
                await client.send_message(Config.LOG_CHANNEL, sanitize_secrets(alert))
            except Exception:
                pass
        return

    # Premium Tier check
    match = re.search(r'premium_tier_(\d+)_(\d+)d', payload)
    if match:
        tier = int(match.group(1))
        days = int(match.group(2))
        await db.set_user_premium(user_id, tier=tier, days=days)
        tier_title = TIER_NAMES.get(tier, "Premium")
        tz_name = await db.get_timezone(user_id)
        prem_info = await db.get_premium_info(user_id)
        expiry_str = format_user_time(prem_info.get("expiry", 0), tz_name)
        stars_paid = message.successful_payment.total_amount

        await db.log_activity(user_id, user_name, "buy_premium", f"{tier_title} ({days}D) for {stars_paid} Stars")

        await message.reply_text(
            f"🎉 <b>Payment Successful!</b>\n\n"
            f"Your <b>{tier_title}</b> is active for <b>{days} days</b>!\n"
            f"◈ <b>Expires :</b> <code>{expiry_str}</code>\n\n"
            f"⚡ Thank you for supporting @Nex_bots!",
            quote=True
        )

        if Config.LOG_CHANNEL and Config.LOG_CHANNEL != 0:
            try:
                alert = (
                    "⭐ <b>Telegram Stars Payment!</b>\n\n"
                    f"👤 <b>User:</b> {message.from_user.mention} (<code>{user_id}</code>)\n"
                    f"💎 <b>Tier:</b> {tier_title} ({days} Days)\n"
                    f"💰 <b>Stars:</b> {stars_paid} XTR\n"
                    f"📅 <b>Expiry:</b> <code>{expiry_str}</code>\n\n"
                    "⚡ @Nex_bots"
                )
                await client.send_message(Config.LOG_CHANNEL, sanitize_secrets(alert))
            except Exception:
                pass


@Client.on_callback_query(filters.regex(r"^redeem_coupon_btn$"))
async def redeem_coupon_btn_cb(client, query: CallbackQuery):
    text = (
        "🎟️ <b><u>Redeem Coupon Code</u></b> ⚡\n\n"
        "To redeem a coupon code, simply send:\n"
        "<code>/redeem &lt;your_code&gt;</code>\n\n"
        "<i>Example:</i> <code>/redeem NEXGOLD</code>\n\n"
        "<i>Coupon codes grant instant free days of Silver, Gold, or Diamond 4GB Premium!</i>\n\n"
        "⚡ @Nex_bots"
    )
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Plans", callback_data="open_plans")]])
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^open_timezone_menu$"))
async def open_timezone_menu_cb(client, query: CallbackQuery):
    text, markup = await build_timezone_menu(query.from_user.id)
    await edit_message_content(query.message, text, reply_markup=markup)
    await query.answer()


@Client.on_callback_query(filters.regex(r"^select_tz_(.+)$"))
async def select_tz_cb(client, query: CallbackQuery):
    tz_target = query.matches[0].group(1)
    ok = await db.set_timezone(query.from_user.id, tz_target)
    if ok:
        await query.answer(f"Timezone set to {tz_target}! 🌍", show_alert=True)
        text, markup = await build_timezone_menu(query.from_user.id)
        await edit_message_content(query.message, text, reply_markup=markup)
    else:
        await query.answer("❌ Invalid timezone selected.", show_alert=True)
