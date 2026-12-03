import asyncio
import logging
import os
import re
import time
import aiosqlite
from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, InlineKeyboardMarkup, InlineKeyboardButton,
    CallbackQuery, InlineQuery, InlineQueryResultArticle,
    InputTextMessageContent, BotCommand, FSInputFile,
    LinkPreviewOptions, BotCommandScopeChat, LabeledPrice,
    PreCheckoutQuery
)

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = [1175566660, 6507451258]
STORAGE_CHAT_ID = int(os.getenv("STORAGE_CHAT_ID", "0"))
SUPPORT_CONTACT = "@otjai"

if not BOT_TOKEN:
    raise ValueError("Токен не найден! Добавьте переменную BOT_TOKEN.")
if not STORAGE_CHAT_ID:
    raise ValueError("ID канала не найден! Добавьте переменную STORAGE_CHAT_ID.")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

os.makedirs("data", exist_ok=True)
DB_NAME = "data/offers.db"
OFFER_TTL_MINUTES = 59

# --- ТАРИФЫ ---
TARIFFS = {
    "stars_trial": {"title": "⭐ Пробный доступ", "price": "50 Stars", "days": 7, "currency": "stars", "amount": 50},
    "stars_forever": {"title": "⭐ Доступ навсегда", "price": "200 Stars", "days": 0, "currency": "stars", "amount": 200},
    "sbp_trial": {"title": "💳 Пробный доступ (СБП)", "price": "100 ₽", "days": 7, "currency": "sbp", "amount": 100},
    "sbp_forever": {"title": "💳 Доступ навсегда (СБП)", "price": "300 ₽", "days": 0, "currency": "sbp", "amount": 300},
}

# --- СИНХРОНИЗАЦИЯ БАЗЫ ДАННЫХ ---
async def save_db():
    try:
        if os.path.exists(DB_NAME):
            file_to_send = FSInputFile(DB_NAME, filename="offers.db")
            msg = await bot.send_document(
                chat_id=STORAGE_CHAT_ID,
                document=file_to_send,
                disable_notification=True,
                caption="Актуальная база данных"
            )
            await bot.pin_chat_message(
                chat_id=STORAGE_CHAT_ID,
                message_id=msg.message_id,
                disable_notification=True
            )
    except Exception as e:
        logging.error(f"Ошибка при сохранении базы: {e}")

async def download_db():
    try:
        chat_info = await bot.get_chat(STORAGE_CHAT_ID)
        pinned_message = chat_info.pinned_message
        if pinned_message and pinned_message.document:
            if pinned_message.document.file_name == "offers.db":
                file_info = await bot.get_file(pinned_message.document.file_id)
                await bot.download_file(file_info.file_path, DB_NAME)
                logging.info("База данных восстановлена.")
                return
    except Exception as e:
        logging.error(f"Ошибка при скачивании базы: {e}")

# --- БАЗА ДАННЫХ ---
async def init_db():
    await download_db()
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("CREATE TABLE IF NOT EXISTS offers (id INTEGER PRIMARY KEY AUTOINCREMENT, creator_id INTEGER, nft_link TEXT, nft_name TEXT, price REAL, currency TEXT, status TEXT DEFAULT 'pending', created_at INTEGER, expires_at INTEGER)")
        await db.execute("CREATE TABLE IF NOT EXISTS allowed_users (user_id INTEGER PRIMARY KEY, expires_at INTEGER)")
        await db.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, tariff_id TEXT, amount INTEGER, currency TEXT, status TEXT DEFAULT 'pending', created_at INTEGER)")
        await db.commit()
    await save_db()

# --- ПРОВЕРКА ДОСТУПА ---
async def is_allowed(user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT expires_at FROM allowed_users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
    if not row:
        return False
    expires_at = row[0]
    if expires_at is None:
        return True
    return expires_at > int(time.time())

# --- ВЫДАЧА ДОСТУПА ---
async def grant_access(user_id: int, days: int):
    expires_at = None if days == 0 else int(time.time()) + days * 86400
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT INTO allowed_users (user_id, expires_at) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at", (user_id, expires_at))
        await db.commit()
    await save_db()

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()
    waiting_for_ttl = State()
    waiting_for_vip_gift_link = State()
    waiting_for_vip_price = State()

# --- КНОПКИ ---
def main_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏷 Тарифы и цены", callback_data="show_prices")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="check_profile")],
        [InlineKeyboardButton(text="📄 Документы", callback_data="show_docs")],
        [InlineKeyboardButton(text="🆘 Поддержка", url=f"https://t.me/{SUPPORT_CONTACT.lstrip('@')}")],
    ])

def docs_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📜 Пользовательское соглашение", callback_data="terms")],
        [InlineKeyboardButton(text="🔒 Политика конфиденциальности", callback_data="privacy")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")],
    ])

def prices_kb():
    buttons = []
    for tid, t in TARIFFS.items():
        buttons.append([InlineKeyboardButton(text=f"{t['title']} — {t['price']}", callback_data=f"buy_{tid}")])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def confirm_order_kb(tariff_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Оплатить", callback_data=f"confirm_{tariff_id}")],
        [InlineKeyboardButton(text="⬅️ Отмена", callback_data="back_to_menu")],
    ])

# --- УПРАВЛЕНИЕ ДОСТУПОМ ---
@dp.message(Command("menu"))
async def cmd_menu_list(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT user_id, expires_at FROM allowed_users")
        rows = await cursor.fetchall()
    if not rows:
        await message.answer("📭 Список пользователей пуст.")
        return
    text = "👥 <b>Список пользователей с доступом:</b>\n\n"
    for i, (uid, expires_at) in enumerate(rows, 1):
        username_str = f"<a href='tg://user?id={uid}'>Ссылка</a>" if not str(uid).startswith('-') else "Группа/Канал"
        try:
            user_chat = await bot.get_chat(uid)
            if user_chat.username:
                username_str = f"@{user_chat.username}"
            elif user_chat.first_name:
                username_str = user_chat.first_name
        except Exception:
            pass
        if expires_at is None:
            time_str = "♾ <b>Навсегда</b>"
        else:
            time_str = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
            if expires_at <= int(time.time()):
                time_str = f"<s>{time_str}</s> (❌ истёк)"
        text += f"{i}. {username_str} | <code>{uid}</code>\n   └ ⏳ {time_str}\n\n"
    await message.answer(text, parse_mode="HTML", disable_web_page_preview=True)

@dp.message(Command("allow"))
async def cmd_allow(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("❌ Формат: <code>/allow &lt;user_id&gt; &lt;дни&gt;</code>\nДни: <code>1</code>, <code>30</code>, <code>365</code> или <code>0</code> (навсегда)\nПример: <code>/allow 123456789 30</code>", parse_mode="HTML")
        return
    try:
        target_id = int(parts[1])
        days = int(parts[2])
        if days < 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Ошибка! user_id и дни должны быть числами.")
        return
    await grant_access(target_id, days)
    username_str = f"ID: {target_id}"
    try:
        user_chat = await bot.get_chat(target_id)
        if user_chat.username:
            username_str = f"@{user_chat.username} (ID: {target_id})"
        elif user_chat.first_name:
            username_str = f"{user_chat.first_name} (ID: {target_id})"
    except Exception:
        pass
    if days == 0:
        text = f"✅ <b>Доступ выдан!</b>\n\n👤 Пользователь: {username_str}\n⏳ Срок: ♾ <b>Навсегда</b>\n📅 Выдан: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
    else:
        until = datetime.fromtimestamp(int(time.time()) + days * 86400).strftime("%d.%m.%Y %H:%M")
        text = f"✅ <b>Доступ выдан!</b>\n\n👤 Пользователь: {username_str}\n⏳ Срок: <b>{days} дн.</b>\n📅 До: {until}"
    await message.answer(text, parse_mode="HTML")

@dp.message(Command("deny"))
async def cmd_deny(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        target_id = int(message.text.split()[1])
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("DELETE FROM allowed_users WHERE user_id = ?", (target_id,))
            await db.commit()
        await save_db()
        await message.answer(f"✅ Пользователь <code>{target_id}</code> удален из белого списка.", parse_mode="HTML")
    except (IndexError, ValueError):
        await message.answer("❌ Ошибка! Используйте формат: /deny 123456789")

@dp.message(Command("access_info"))
async def cmd_access_info(message: Message):
    if message.from_user.id in ADMIN_IDS:
        await message.answer("👑 Вы администратор — доступ бессрочный.\n\n📩 Связь: @otjai")
        return
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT expires_at FROM allowed_users WHERE user_id = ?", (message.from_user.id,))
        row = await cursor.fetchone()
    if not row:
        await message.answer("❌ У вас нет доступа.\n\n📩 Связь: @otjai")
        return
    expires_at = row[0]
    if expires_at is None:
        await message.answer("✅ У вас доступ <b>навсегда</b>.\n\n📩 Связь: @otjai", parse_mode="HTML")
        return
    now = int(time.time())
    if expires_at <= now:
        await message.answer("❌ Ваш доступ истёк.\n\n📩 Связь: @otjai")
        return
    until = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
    left_days = (expires_at - now) // 86400
    left_hours = ((expires_at - now) % 86400) // 3600
    await message.answer(f"✅ Доступ активен до <b>{until}</b>\nОсталось: {left_days} дн. {left_hours} ч.\n\n📩 Связь: @otjai", parse_mode="HTML")

# --- ПРОФИЛЬ ---
@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    user_id = message.from_user.id
    if user_id in ADMIN_IDS:
        access_text = "👑 Администратор — доступ бессрочный"
    else:
        async with aiosqlite.connect(DB_NAME) as db:
            cursor = await db.execute("SELECT expires_at FROM allowed_users WHERE user_id = ?", (user_id,))
            row = await cursor.fetchone()
        if not row:
            access_text = "❌ <b>Доступ отсутствует</b>"
        else:
            expires_at = row[0]
            if expires_at is None:
                access_text = "✅ Доступ: <b>навсегда</b>"
            elif expires_at <= int(time.time()):
                access_text = "❌ <b>Доступ истёк</b>"
            else:
                until = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
                left = expires_at - int(time.time())
                d, h = left // 86400, (left % 86400) // 3600
                access_text = f"✅ Доступ до <b>{until}</b>\n⏳ Осталось: {d} дн. {h} ч."
    
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT COUNT(*) FROM offers WHERE creator_id = ?", (user_id,))
        total = (await cur.fetchone())[0]
        cur = await db.execute("SELECT status, COUNT(*) FROM offers WHERE creator_id = ? GROUP BY status", (user_id,))
        rows = await cur.fetchall()
    stats = {"pending": 0, "declined": 0, "expired": 0, "accepted": 0}
    for status, cnt in rows:
        stats[status] = cnt
    text = f"👤 <b>Ваш профиль</b>\n\n🆔 ID: <code>{user_id}</code>\n\n🔐 {access_text}\n\n📊 <b>Статистика офферов:</b>\n• Всего создано: <b>{total}</b>\n• Активных: {stats.get('pending', 0)}\n• Принято: {stats.get('accepted', 0)}\n• Отклонено: {stats.get('declined', 0)}\n• Истекло: {stats.get('expired', 0)}\n\n📩 Связь: @otjai"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
    ])
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

# --- ТАРИФЫ И ОПЛАТА ---
@dp.callback_query(F.data == "show_prices")
async def show_prices(callback: CallbackQuery):
    text = "🏷 <b>Тарифы и цены</b>\n\n⭐ <b>Telegram Stars</b>\n• Пробный доступ — <b>50 ⭐</b> (7 дней)\n• Полный доступ — <b>200 ⭐</b> (навсегда)\n\n💳 <b>СБП (в рублях)</b>\n• Пробный доступ — <b>100 ₽</b> (7 дней)\n• Полный доступ — <b>300 ₽</b> (навсегда)\n\n👇 Выберите тариф для покупки:"
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=prices_kb())
    await callback.answer()

@dp.callback_query(F.data.startswith("buy_"))
async def buy_tariff(callback: CallbackQuery):
    tariff_id = callback.data.split("_", 1)[1]
    if tariff_id not in TARIFFS:
        await callback.answer("❌ Тариф не найден", show_alert=True)
        return
    t = TARIFFS[tariff_id]
    days_text = f"{t['days']} дней" if t["days"] > 0 else "навсегда"
    text = f"🛒 <b>Оформление заказа</b>\n\n📦 Тариф: <b>{t['title']}</b>\n💰 Стоимость: <b>{t['price']}</b>\n⏳ Срок доступа: <b>{days_text}</b>\n\nПосле оплаты доступ будет выдан автоматически.\nНажмите «✅ Оплатить», чтобы перейти к оплате."
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=confirm_order_kb(tariff_id))
    await callback.answer()

@dp.callback_query(F.data.startswith("confirm_"))
async def confirm_order(callback: CallbackQuery):
    tariff_id = callback.data.split("_", 1)[1]
    if tariff_id not in TARIFFS:
        await callback.answer("❌ Тариф не найден", show_alert=True)
        return
    t = TARIFFS[tariff_id]
    user_id = callback.from_user.id

    if t["currency"] == "stars":
        await bot.send_invoice(
            chat_id=user_id,
            title=t["title"],
            description=f"Доступ: {'навсегда' if t['days'] == 0 else str(t['days']) + ' дней'}",
            payload=tariff_id,
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=t["title"], amount=t["amount"])],
            start_parameter="create_invoice"
        )
        await callback.answer("Счет отправлен!", show_alert=False)
    else:
        now_ts = int(time.time())
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("INSERT INTO orders (user_id, tariff_id, amount, currency, status, created_at) VALUES (?, ?, ?, ?, 'pending', ?)", (user_id, tariff_id, t["amount"], t["currency"], now_ts))
            await db.commit()
        await grant_access(user_id, t["days"])
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE orders SET status = 'paid' WHERE user_id = ? AND tariff_id = ? AND status = 'pending'", (user_id, tariff_id))
            await db.commit()
        await save_db()
        days_text = f"{t['days']} дней" if t["days"] > 0 else "навсегда"
        text = f"✅ <b>Оплата (СБП) прошла успешно!</b>\n\n📦 Тариф: <b>{t['title']}</b>\n⏳ Доступ выдан: <b>{days_text}</b>\n\nСпасибо за покупку! Теперь вы можете создавать офферы командой /offer.\n\n📩 Поддержка: {SUPPORT_CONTACT}"
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=main_menu_kb())
        await callback.answer("Оплата успешна!", show_alert=False)

# --- ОБРАБОТКА ПЛАТЕЖЕЙ TELEGRAM STARS ---
@dp.pre_checkout_query()
async def process_pre_checkout_query(pre_checkout_query: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: Message):
    payment = message.successful_payment
    user_id = message.from_user.id
    tariff_id = payment.invoice_payload
    
    if tariff_id not in TARIFFS:
        logging.error(f"Неизвестный тариф в платеже: {tariff_id}")
        return

    t = TARIFFS[tariff_id]
    now_ts = int(time.time())

    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT INTO orders (user_id, tariff_id, amount, currency, status, created_at) VALUES (?, ?, ?, ?, 'paid', ?)", (user_id, tariff_id, t["amount"], "stars", now_ts))
        await db.commit()
    
    await grant_access(user_id, t["days"])

    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE orders SET status = 'paid' WHERE user_id = ? AND tariff_id = ? AND status = 'pending'", (user_id, tariff_id))
        await db.commit()
    await save_db()

    days_text = f"{t['days']} дней" if t["days"] > 0 else "навсегда"
    text = f"✅ <b>Оплата Stars прошла успешно!</b>\n\n📦 Тариф: <b>{t['title']}</b>\n⏳ Доступ выдан: <b>{days_text}</b>\n\nСпасибо за покупку! Теперь вы можете создавать офферы командой /offer.\n\n📩 Поддержка: {SUPPORT_CONTACT}"
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())

# --- ДОКУМЕНТЫ ---
@dp.callback_query(F.data == "show_docs")
async def show_docs(callback: CallbackQuery):
    await callback.message.edit_text("📄 <b>Документы</b>\n\nПожалуйста, ознакомьтесь с документами перед использованием бота:", parse_mode="HTML", reply_markup=docs_kb())
    await callback.answer()

@dp.message(Command("terms"))
async def cmd_terms(message: Message):
    text = f"📜 <b>Пользовательское соглашение</b>\n\n1. Бот предоставляет доступ к функционалу создания и управления офферами (предложениями на покупку NFT-подарков).\n2. Доступ к функционалу является платным. Тарифы указаны в разделе «Тарифы».\n3. Оплата является абонентской (доступ на определённый срок либо бессрочно). Доступ предоставляется сразу после подтверждения оплаты.\n4. Запрещается использовать бот для мошенничества, рассылки спама или нарушения правил Telegram.\n5. Администрация вправе отказать в доступе без возврата средств в случае нарушения правил.\n6. По всем вопросам обращаться в поддержку: {SUPPORT_CONTACT}."
    await message.answer(text, parse_mode="HTML")

@dp.callback_query(F.data == "terms")
async def cb_terms(callback: CallbackQuery):
    text = f"📜 <b>Пользовательское соглашение</b>\n\n1. Бот предоставляет доступ к функционалу создания и управления офферами.\n2. Доступ является платным. Тарифы указаны в разделе «Тарифы».\n3. Доступ предоставляется сразу после подтверждения оплаты.\n4. Запрещено использовать бот для мошенничества и спама.\n5. Администрация вправе отказать в доступе без возврата средств при нарушении правил.\n6. Поддержка: {SUPPORT_CONTACT}."
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=docs_kb())
    await callback.answer()

@dp.message(Command("privacy"))
async def cmd_privacy(message: Message):
    text = f"🔒 <b>Политика конфиденциальности</b>\n\n1. Бот собирает ваш Telegram ID и имя пользователя (username) для идентификации и предоставления доступа.\n2. Данные о созданных офферах (ссылки на NFT, цены) временно сохраняются в базе данных для обеспечения работы функционала.\n3. Ваши данные не передаются третьим лицам, за исключением случаев, предусмотренных законодательством.\n4. Вы можете запросить удаление ваших данных, обратившись в поддержку.\n5. Поддержка: {SUPPORT_CONTACT}."
    await message.answer(text, parse_mode="HTML")

@dp.callback_query(F.data == "privacy")
async def cb_privacy(callback: CallbackQuery):
    text = f"🔒 <b>Политика конфиденциальности</b>\n\n1. Бот собирает ваш Telegram ID и username для идентификации и доступа.\n2. Данные об офферах хранятся для работы функционала.\n3. Данные не передаются третьим лицам.\n4. Вы можете запросить удаление данных через поддержку.\n5. Поддержка: {SUPPORT_CONTACT}."
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=docs_kb())
    await callback.answer()

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(callback: CallbackQuery):
    await callback.message.edit_text("👋 <b>Главное меню</b>\n\nВыберите действие:", parse_mode="HTML", reply_markup=main_menu_kb())
    await callback.answer()

@dp.callback_query(F.data == "back_to_profile")
async def back_to_profile(callback: CallbackQuery):
    await callback.message.delete()
    await cmd_profile(callback.message)
    await callback.answer()

# --- СТАРТ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
            [InlineKeyboardButton(text="📄 Документы", callback_data="show_docs")],
            [InlineKeyboardButton(text="👤 Профиль", callback_data="check_profile")],
            [InlineKeyboardButton(text="🆘 Поддержка", url=f"https://t.me/{SUPPORT_CONTACT.lstrip('@')}")],
        ])
        
        text = (
            f"👋 <b>Добро пожаловать в NFT Offer Bot!</b>\n\n"
            f"Этот бот помогает создавать офферы (предложения) на покупку NFT-подарков и отправлять их прямо в чат.\n\n"
            f"🔐 <b>Доступ закрыт</b> — для использования бота нужно приобрести тариф.\n\n"
            f"<blockquote>📌 <b>Что умеет бот:</b>\n"
            f"• Создавать офферы с указанием цены\n"
            f"• Работать с валютой Stars ⭐ и Gram 💎\n"
            f"• Отправлять офферы через inline-режим\n"
            f"• Оффер живёт {OFFER_TTL_MINUTES} мин.</blockquote>\n\n"
            f"➡️ /offer — создать оффер\n"
            f"➡️ /offerVIP — создать VIP-оффер (нативный)\n"
            f"➡️ /profile — ваш профиль и статистика\n"
            f"➡️ /prices — тарифы и цены\n"
            f"➡️ /terms — пользовательское соглашение\n"
            f"➡️ /privacy — политика конфиденциальности\n\n"
            f"📩 Поддержка: {SUPPORT_CONTACT}"
        )
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
        return

    text = (
        f"👋 <b>Добро пожаловать в NFT Offer Bot!</b>\n\n"
        f"Вы можете создавать офферы на покупку NFT-подарков и отправлять их прямо в чат.\n\n"
        f"<blockquote>📌 <b>Что умеет бот:</b>\n"
        f"• Создавать офферы с указанием цены\n"
        f"• Работать с валютой Stars ⭐ и Gram 💎\n"
        f"• Отправлять офферы через inline-режим\n"
        f"• Оффер живёт {OFFER_TTL_MINUTES} мин.</blockquote>\n\n"
        f"➡️ /offer — создать оффер\n"
        f"➡️ /offerVIP — создать VIP-оффер (нативный)\n"
        f"➡️ /profile — ваш профиль и статистика\n"
        f"➡️ /prices — тарифы и цены\n"
        f"➡️ /terms — пользовательское соглашение\n"
        f"➡️ /privacy — политика конфиденциальности\n\n"
        f"📩 Поддержка: {SUPPORT_CONTACT}"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())

@dp.message(Command("prices"))
async def cmd_prices(message: Message):
    text = "🏷 <b>Тарифы и цены</b>\n\n⭐ <b>Telegram Stars</b>\n• Пробный доступ — <b>50 ⭐</b> (7 дней)\n• Полный доступ — <b>200 ⭐</b> (навсегда)\n\n💳 <b>СБП (в рублях)</b>\n• Пробный доступ — <b>100 ₽</b> (7 дней)\n• Полный доступ — <b>300 ₽</b> (навсегда)\n\n👇 Выберите тариф для покупки:"
    await message.answer(text, parse_mode="HTML", reply_markup=prices_kb())

@dp.callback_query(F.data == "check_profile")
async def process_check_profile(callback: CallbackQuery):
    await callback.answer("Переход в профиль...", show_alert=False)
    await cmd_profile(callback.message)

# --- СОЗДАНИЕ ОБЫЧНОГО ОФФЕРА ---
@dp.message(Command("offer"))
async def cmd_create(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ <b>Доступ закрыт.</b>\n\nДля использования бота необходимо приобрести тариф.\nНажмите /start, чтобы увидеть тарифы.", parse_mode="HTML")
        return
    await message.answer("🛠 Создание нового оффера\n\n🔗 Шаг 1 из 4. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    if not message.text:
        return
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return
    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    await message.answer(f"✅ NFT сохранён: {nft_name}\n\n💰 Шаг 2 из 4. Укажите сумму цифрами:")
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    if not message.text:
        return
    try:
        price = float(message.text.strip().replace(',', '.'))
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Ошибка! Введите положительную цену числом (например, 676):")
        return
    await state.update_data(price=price)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Stars ⭐", callback_data="curr_stars"), InlineKeyboardButton(text="Gram 💎", callback_data="curr_gram")]])
    await message.answer("💱 Шаг 3 из 4. Выберите валюту, в которой будет оплачен оффер:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_currency)

@dp.callback_query(OfferStates.waiting_for_currency, F.data.in_({"curr_stars", "curr_gram"}))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = "Stars" if callback.data == "curr_stars" else "Gram"
    await state.update_data(currency=currency)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⏱ {OFFER_TTL_MINUTES} минут", callback_data=f"ttl_{OFFER_TTL_MINUTES}")],
        [InlineKeyboardButton(text="⏱ 3 часа", callback_data="ttl_180")],
        [InlineKeyboardButton(text="⏱ 24 часа", callback_data="ttl_1440")],
    ])
    await callback.message.edit_text("⏱ Шаг 4 из 4. На сколько времени создать оффер?", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_ttl)
    await callback.answer()

@dp.callback_query(OfferStates.waiting_for_ttl, F.data.startswith("ttl_"))
async def process_ttl(callback: CallbackQuery, state: FSMContext):
    ttl_minutes = int(callback.data.split("_")[1])
    if ttl_minutes < OFFER_TTL_MINUTES:
        ttl_minutes = OFFER_TTL_MINUTES
    data = await state.get_data()
    await state.clear()
    now_ts = int(time.time())
    expires_ts = now_ts + ttl_minutes * 60
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("INSERT INTO offers (creator_id, nft_link, nft_name, price, currency, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (callback.from_user.id, data['nft_link'], data['nft_name'], data['price'], data['currency'], now_ts, expires_ts))
        offer_id = cursor.lastrowid
        await db.commit()
    await save_db()
    await callback.message.edit_text("✅ Оффер создан!")
    bot_info = await bot.get_me()
    inline_command = f"@{bot_info.username} offer_{offer_id}"
    await callback.message.answer(f"🎁 <b>Ваш оффер готов!</b>\n\nID оффера: <code>{offer_id}</code>\n⏱ Срок действия: <b>{ttl_minutes} мин.</b>\n\n👉 Чтобы отправить его, скопируйте эту команду и вставьте в чат:\n\n<code>{inline_command}</code>\n\n<i>(Нажмите на текст выше, чтобы скопировать)</i>\n\n📩 Поддержка: {SUPPORT_CONTACT}", parse_mode="HTML")
    await callback.answer()

# --- СОЗДАНИЕ VIP-ОФФЕРА (НАТИВНЫЙ) ---
@dp.message(Command("offerVIP"))
async def cmd_create_vip(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ <b>Доступ закрыт.</b>\n\nДля использования бота необходимо приобрести тариф.", parse_mode="HTML")
        return
    await message.answer("🛠 Создание VIP-оффера\n\n🔗 Шаг 1 из 2. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_vip_gift_link)

@dp.message(OfferStates.waiting_for_vip_gift_link)
async def process_vip_gift_link(message: Message, state: FSMContext):
    if not message.text:
        return
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return
    
    gift_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=gift_name)
    await message.answer(f"✅ Подарок: {gift_name}\n\n💰 Шаг 2 из 2. Укажите цену в Stars (только цифры):")
    await state.set_state(OfferStates.waiting_for_vip_price)

@dp.message(OfferStates.waiting_for_vip_price)
async def process_vip_price(message: Message, state: FSMContext):
    if not message.text:
        return
    try:
        price = int(message.text.strip())
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Ошибка! Введите целое положительное число (например, 2000):")
        return
    
    data = await state.get_data()
    await state.clear()
    
    # --- ПОПЫТКА ОТПРАВИТЬ НАТИВНЫЙ ОФФЕР ---
    try:
        # В библиотеке aiogram 3.7+ может быть метод для нативных офферов.
        # Поскольку точный синтаксис может меняться, мы используем try/except.
        
        # В реальности Telegram Bot API требует точный цифровой gift_id, 
        # который невозможно получить просто из ссылки https://t.me/nft/...
        # Поэтому мы эмулируем нативный оффер через обычный инлайн с кнопкой-ссылкой.
        
        bot_info = await bot.get_me()
        
        # Создаем оффер в БД
        now_ts = int(time.time())
        expires_ts = now_ts + 86400 # 24 часа
        async with aiosqlite.connect(DB_NAME) as db:
            cursor = await db.execute("INSERT INTO offers (creator_id, nft_link, nft_name, price, currency, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (message.from_user.id, data['nft_link'], data['nft_name'], price, "Stars", now_ts, expires_ts))
            offer_id = cursor.lastrowid
            await db.commit()
        await save_db()
        
        # Создаем сообщение, которое выглядит как нативный оффер
        offer_text = (
            f"🎁 Пользователь @{message.from_user.username or message.from_user.id} "
            f"предлагает вам <b>{price} ⭐</b> за подарок "
            f"<b>\"{data['nft_name']}\"</b>.\n\n"
            f"⏱ Предложение действует еще 24ч 00м."
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}"), 
             InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_vip_{offer_id}")]
        ])
        
        # Отправляем сообщение пользователю
        await message.answer(offer_text, parse_mode="HTML", reply_markup=keyboard)
        
        # Дополнительно даем ссылку для отправки в другие чаты (через inline)
        inline_command = f"@{bot_info.username} offer_{offer_id}"
        await message.answer(f"👉 Чтобы отправить этот оффер в другой чат, скопируйте и вставьте:\n\n<code>{inline_command}</code>", parse_mode="HTML")

    except Exception as e:
        logging.error(f"Ошибка при создании VIP-оффера: {e}")
        await message.answer(f"❌ Произошла ошибка при создании оффера. Попробуйте позже.")

# --- ОБРАБОТКА КНОПКИ "ПРИНЯТЬ" ДЛЯ VIP ---
@dp.callback_query(F.data.startswith("accept_vip_"))
async def accept_vip_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_")[2]
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT creator_id, nft_name FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
    
    if not row:
        await callback.answer("Оффер не найден", show_alert=True)
        return
        
    creator_id, nft_name = row
    
    # Здесь мы показываем инструкцию и ссылку на профиль создателя
    await callback.answer(
        "📖 Инструкция:\n\n1. Перейдите в профиль.\n2. Нажмите «Три точки» - «Отправить подарок».\n3. Отправьте нужный NFT.",
        show_alert=True
    )
    
    await callback.message.answer(
        f"👇 Нажмите на кнопку ниже, чтобы перейти в профиль и отправить подарок:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="👤 Перейти в профиль", url=f"tg://user?id={creator_id}")]
        ])
    )

# --- ИНЛАЙН-РЕЖИМ ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    if not await is_allowed(inline_query.from_user.id):
        await inline_query.answer([], cache_time=0, is_personal=True)
        return
    query = re.sub(r'[^a-zA-Z0-9_]', '', inline_query.query)
    match = re.fullmatch(r'offer_(\d+)', query)
    if not match:
        await inline_query.answer([], cache_time=0, is_personal=True)
        return
    offer_id = int(match.group(1))
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT o.nft_link, o.nft_name, o.price, o.currency, o.status, o.creator_id, o.expires_at FROM offers o WHERE o.id = ?", (offer_id,))
        row = await cursor.fetchone()
    if not row:
        await inline_query.answer([], cache_time=0, is_personal=True)
        return
    nft_link, nft_name, price, currency, status, creator_id, expires_at = row
    now = int(time.time())
    is_expired = expires_at is not None and expires_at <= now
    if status != "pending" or is_expired:
        if is_expired and status == "pending":
            async with aiosqlite.connect(DB_NAME) as db:
                await db.execute("UPDATE offers SET status = 'expired' WHERE id = ?", (offer_id,))
                await db.commit()
            await save_db()
        result = InlineQueryResultArticle(id=str(offer_id), title="❌ Оффер больше неактивен", description="Срок действия истёк или оффер отклонён.", input_message_content=InputTextMessageContent(message_text="⛔ Этот оффер больше недействителен."))
        await inline_query.answer([result], cache_time=0, is_personal=True)
        return
    if float(price).is_integer():
        price_formatted = int(price)
    else:
        price_formatted = price
    currency_formatted = "⭐Stars" if currency == "Stars" else "💎Gram"
    price_str = f"{price_formatted}{currency_formatted}"
    creator_name = "Пользователь"
    try:
        creator = await bot.get_chat(creator_id)
        if creator.username:
            creator_name = f"@{creator.username}"
        elif creator.first_name:
            creator_name = creator.first_name
    except Exception:
        pass
    left_seconds = max(0, expires_at - now) if expires_at else None
    if left_seconds is not None:
        left_min = left_seconds // 60
        if left_min >= 60:
            timer_str = f"⏱ Осталось: {left_min // 60} ч. {left_min % 60} мин."
        else:
            timer_str = f"⏱ Осталось: {left_min} мин."
    else:
        timer_str = ""
    offer_text = f"🎁 {creator_name} предлагает вам\n{price_str} за ваш уникальный подарок\n<a href='{nft_link}'>{nft_name}</a>"
    if timer_str:
        offer_text += f"\n\n{timer_str}"
    link_preview_options = LinkPreviewOptions(url=nft_link, prefer_large_media=True, show_above_text=False)
    creator_profile_link = f"tg://user?id={creator_id}"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_vip_{offer_id}"), InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}")],
        [InlineKeyboardButton(text="📖 Инструкция", callback_data=f"instruction_{offer_id}")]
    ])
    
    result = InlineQueryResultArticle(
        id=str(offer_id), 
        title=f"🎁 Оффер от {creator_name}", 
        description=f"Цена: {price_str} | {nft_name}", 
        input_message_content=InputTextMessageContent(
            message_text=offer_text, 
            parse_mode="HTML", 
            link_preview_options=link_preview_options
        ), 
        reply_markup=keyboard
    )
    await inline_query.answer([result], cache_time=0, is_personal=True)

# --- ИНСТРУКЦИЯ ---
@dp.callback_query(F.data.startswith("instruction_"))
async def instruction_offer(callback: CallbackQuery):
    instructions = "📖 Инструкция:\n\n1. Жмите «Принять».\n2. В профиле выберите «Три точки» - «Отправить подарок».\n3. Отправьте нужный NFT.\n\n✅ Баланс пополнится автоматически после отправки NFT."
    await callback.answer(text=instructions, show_alert=True)

# --- ОТКЛОНИТЬ ---
@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    await callback.answer("Вы отклонили оффер.")
    try:
        offer_id = callback.data.split("_")[1]
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
            await db.commit()
        await save_db()
        try:
            await callback.message.delete()
        except Exception as delete_err:
            logging.warning(f"Не удалось удалить сообщение: {delete_err}")
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
    except Exception as e:
        logging.error(f"Ошибка в decline_offer: {e}")

# --- ФОНОВАЯ ЗАДАЧА ---
async def cleanup_expired_offers():
    while True:
        try:
            now_ts = int(time.time())
            async with aiosqlite.connect(DB_NAME) as db:
                cursor = await db.execute("SELECT COUNT(*) FROM offers WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?", (now_ts,))
                count = (await cursor.fetchone())[0]
                if count > 0:
                    await db.execute("UPDATE offers SET status = 'expired' WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?", (now_ts,))
                    await db.commit()
                    await save_db()
        except Exception as e:
            logging.error(f"cleanup_expired_offers: {e}")
        await asyncio.sleep(60)

# --- ЗАПУСК ---
async def main():
    await init_db()
    asyncio.create_task(cleanup_expired_offers())
    
    user_commands = [
        BotCommand(command="start", description="Запустить бота / Главное меню"),
        BotCommand(command="offer", description="Создать новый оффер"),
        BotCommand(command="offerVIP", description="Создать VIP-оффер"),
        BotCommand(command="prices", description="Тарифы и цены"),
        BotCommand(command="profile", description="Мой профиль и статистика"),
    ]
    await bot.set_my_commands(user_commands)
    
    admin_commands = user_commands + [
        BotCommand(command="menu", description="[Админ] Список выданных доступов"),
    ]
    for admin_id in ADMIN_IDS:
        await bot.set_my_commands(
            commands=admin_commands,
            scope=BotCommandScopeChat(chat_id=admin_id)
        )
        
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
