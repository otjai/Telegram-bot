import asyncio
import logging
import os
import re
import time
import sqlite3
import random
import string
import aiosqlite
import aiohttp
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
from urllib.parse import quote

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = [1175566660, 6507451258]
STORAGE_CHAT_ID = int(os.getenv("STORAGE_CHAT_ID", "0"))
SUPPORT_CONTACT = "@assgb"

# Сюда вставьте ссылку, на которую должен перекидывать пользователя
REDIRECT_URL = "https://ya.ru" 

if not BOT_TOKEN:
    raise ValueError("Токен не найден! Добавьте переменную BOT_TOKEN.")
if not STORAGE_CHAT_ID:
    raise ValueError("ID канала не найден! Добавьте переменную STORAGE_CHAT_ID.")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

os.makedirs("data", exist_ok=True)
DB_NAME = "data/offers.db"
DB_SCAM_NAME = "data/scam_links.db"
OFFER_TTL_MINUTES = 59

# --- ТАРИФЫ ---
TARIFFS = {
    "stars_trial": {"title": "⭐ Пробный доступ", "price": "50 Stars", "days": 7, "currency": "stars", "amount": 50},
    "stars_forever": {"title": "⭐ Доступ навсегда", "price": "100 Stars", "days": 0, "currency": "stars", "amount": 100},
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

    conn = sqlite3.connect(DB_SCAM_NAME)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            creator_id INTEGER,
            original_link TEXT,
            tiktok_formatted_link TEXT UNIQUE,
            status TEXT DEFAULT 'pending',
            created_at INTEGER
        )
    ''')
    conn.commit()
    conn.close()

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

# --- ГЕНЕРАЦИЯ ССЫЛКИ ---
async def shorten_url(long_url: str) -> str:
    """Сокращает ссылку через is.gd для красивого вида"""
    api_url = f"https://is.gd/create.php?format=simple&url={quote(long_url)}"
    async with aiohttp.ClientSession() as session:
        async with session.get(api_url) as response:
            if response.status == 200:
                return await response.text()
            return long_url

def generate_random_id(length=9):
    """Генерирует случайную строку, похожую на TikTok ID"""
    characters = string.ascii_letters + string.digits
    return ''.join(random.choice(characters) for _ in range(length))

async def create_tiktok_style_link(original_link: str, redirect_url: str) -> tuple:
    """
    Генерирует HTML-ссылку, которая выглядит как TikTok, но ведет на redirect_url.
    Возвращает кортеж (HTML_ссылка_для_бота, чистый_текст_для_друга)
    """
    # 1. Сокращаем реальную ссылку
    shortened_real_url = await shorten_url(redirect_url)
    
    # 2. Генерируем фейковый вид ссылки
    fake_id = generate_random_id()
    fake_tiktok_url = f"https://vm.tiktok.com/{fake_id}/"
    
    # 3. Формируем HTML-ссылку
    # Внутри бота мы будем показывать html-маску, а другу нужно отправить чистый текст, 
    # чтобы Telegram сам сделал его кликабельным (но с нашим href)
    # Для этого используем тот же подход с <a href="">, но обернутый в HTML
    html_masked_link = f'<a href="{shortened_real_url}">{fake_tiktok_url}</a>'
    
    return html_masked_link, fake_tiktok_url, shortened_real_url

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()
    waiting_for_ttl = State()

class LinkStates(StatesGroup):
    waiting_for_nft = State()

# --- КНОПКИ ---
def main_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
        [InlineKeyboardButton(text="🏷 Тарифы и цены", callback_data="show_prices")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="check_profile")],
        [InlineKeyboardButton(text="🔗 Создать TikTok-ссылку", callback_data="create_link")],
        [InlineKeyboardButton(text="🆘 Поддержка", url=f"https://t.me/{SUPPORT_CONTACT.lstrip('@')}")],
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
            text += f"{i}. {username_str} | <code>{uid}</code>\n    └ ⏳ {time_str}\n\n"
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
        await message.answer(f"👑 Вы администратор — доступ бессрочный.\n\n📩 Связь: {SUPPORT_CONTACT}")
        return
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT expires_at FROM allowed_users WHERE user_id = ?", (message.from_user.id,))
        row = await cursor.fetchone()
        if not row:
            await message.answer(f"❌ У вас нет доступа.\n\n📩 Связь: {SUPPORT_CONTACT}")
            return
        expires_at = row[0]
        if expires_at is None:
            await message.answer(f"✅ У вас доступ <b>навсегда</b>.\n\n📩 Связь: {SUPPORT_CONTACT}", parse_mode="HTML")
            return
        now = int(time.time())
        if expires_at <= now:
            await message.answer(f"❌ Ваш доступ истёк.\n\n📩 Связь: {SUPPORT_CONTACT}")
            return
        until = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
        left_days = (expires_at - now) // 86400
        left_hours = ((expires_at - now) % 86400) // 3600
        await message.answer(f"✅ Доступ активен до <b>{until}</b>\nОсталось: {left_days} дн. {left_hours} ч.\n\n📩 Связь: {SUPPORT_CONTACT}", parse_mode="HTML")

# --- ПРОФИЛЬ ---
async def _build_profile_text(user_id: int) -> str:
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
    return f"👤 <b>Ваш профиль</b>\n\n🆔 ID: <code>{user_id}</code>\n\n🔐 {access_text}\n\n📊 <b>Статистика офферов:</b>\n• Всего создано: <b>{total}</b>\n• Активных: {stats.get('pending', 0)}\n• Принято: {stats.get('accepted', 0)}\n• Отклонено: {stats.get('declined', 0)}\n• Истекло: {stats.get('expired', 0)}\n\n📩 Связь: {SUPPORT_CONTACT}"

@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    text = await _build_profile_text(message.from_user.id)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
        [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
    ])
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

# --- ТАРИФЫ И ОПЛАТА ---
@dp.callback_query(F.data == "show_prices")
async def show_prices(callback: CallbackQuery):
    text = "🏷 <b>Тарифы и цены</b>\n\n⭐ <b>Telegram Stars</b>\n• Пробный доступ — <b>50 ⭐</b> (7 дней)\n• Полный доступ — <b>100 ⭐</b> (навсегда)\n\n👇 Выберите тариф для покупки:"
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
        await callback.answer("❌ Неизвестная валюта", show_alert=True)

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
    text = f"✅ <b>Оплата Stars прошла успешно!</b>\n\n📦 Тариф: <b>{t['title']}</b>\n⏳ Доступ выдан: <b>{days_text}</b>\n\nСпасибо за покупку! Теперь вы можете создавать офферы командой /offer или через кнопку меню.\n\n📩 Поддержка: {SUPPORT_CONTACT}"
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(callback: CallbackQuery):
    await callback.message.edit_text("👋 <b>Главное меню</b>\n\nВыберите действие:", parse_mode="HTML", reply_markup=main_menu_kb())
    await callback.answer()

@dp.callback_query(F.data == "back_to_profile")
async def back_to_profile(callback: CallbackQuery):
    await callback.message.delete()
    text = await _build_profile_text(callback.from_user.id)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
        [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
    ])
    await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)
    await callback.answer()

# --- СТАРТ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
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
        f"📩 Поддержка: {SUPPORT_CONTACT}"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())

@dp.message(Command("prices"))
async def cmd_prices(message: Message):
    text = "🏷 <b>Тарифы и цены</b>\n\n⭐ <b>Telegram Stars</b>\n• Пробный доступ — <b>50 ⭐</b> (7 дней)\n• Полный доступ — <b>100 ⭐</b> (навсегда)\n\n👇 Выберите тариф для покупки:"
    await message.answer(text, parse_mode="HTML", reply_markup=prices_kb())

@dp.callback_query(F.data == "check_profile")
async def process_check_profile(callback: CallbackQuery):
    await callback.answer("Переход в профиль...", show_alert=False)
    text = await _build_profile_text(callback.from_user.id)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
        [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
    ])
    await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)

# --- СОЗДАНИЕ ОФФЕРА ---
@dp.message(Command("offer"))
async def cmd_create(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ <b>Доступ закрыт.</b>\n\nДля использования бота необходимо приобрести тариф.\nНажмите /start, чтобы увидеть тарифы.", parse_mode="HTML")
        return
    await message.answer("🛠 Создание нового оффера\n\n🔗 Шаг 1 из 4. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.callback_query(F.data == "create_offer")
async def callback_create_offer(callback: CallbackQuery, state: FSMContext):
    if not await is_allowed(callback.from_user.id):
        await callback.answer("❌ Доступ закрыт. Приобретите тариф.", show_alert=True)
        return

    await callback.message.answer("🛠 Создание нового оффера\n\n🔗 Шаг 1 из 4. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_nft_link)
    await callback.answer()

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link_offer(message: Message, state: FSMContext):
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

# --- КОМАНДА /SCAMURL (TIKTOK ССЫЛКИ) ---
@dp.message(Command("scamurl"))
async def cmd_scamurl(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("❌ Команда доступна только администраторам.")
        return
    await message.answer("🔗 Команда <b>/scamurl</b> активирована.\n\nОтправьте ссылку на NFT или GIF:")
    await state.set_state(LinkStates.waiting_for_nft)

@dp.message(LinkStates.waiting_for_nft)
async def process_nft_link_scam(message: Message, state: FSMContext):
    link_text = message.text.strip()
    try:
        conn = sqlite3.connect(DB_SCAM_NAME)
        cursor = conn.cursor()

        # 1. Сохраняем оригинальную ссылку
        cursor.execute(
            "INSERT INTO links (creator_id, original_link, tiktok_formatted_link, status, created_at) VALUES (?, ?, ?, ?, ?)",
            (message.from_user.id, link_text, "", 'pending', int(datetime.now().timestamp()))
        )
        link_id = cursor.lastrowid
        conn.commit()
        conn.close()

        # 2. Формируем замаскированную ссылку
        html_link, fake_text, real_url = await create_tiktok_style_link(link_text, REDIRECT_URL)

        # 3. Обновляем БД готовой ссылкой (сохраняем чистый вид для дальнейшего использования)
        conn = sqlite3.connect(DB_SCAM_NAME)
        cursor = conn.cursor()
        cursor.execute("UPDATE links SET tiktok_formatted_link = ? WHERE id = ?", (html_link, link_id))
        conn.commit()
        conn.close()

        await state.clear()

        text = (
            f"✅ <b>Ссылка сгенерирована!</b>\n\n"
            f"📥 <b>Ссылка для отправки другу (готовая):</b>\n\n"
            f"{html_link}\n\n"
            f"📋 <b>Как это работает:</b>\n"
            f"1. Скопируй ссылку выше.\n"
            f"2. Отправь другу.\n"
            f"3. В сообщении он увидит <b>{fake_text}</b>, но при нажатии его перекинет на {REDIRECT_URL}.\n\n"
            f"⚠️ <i>Внимание: если нажать на ссылку правой кнопкой мыши (или зажать), можно увидеть реальный адрес.</i>\n\n"
            f"📩 Поддержка: {SUPPORT_CONTACT}"
        )
        await message.answer(text, parse_mode="HTML", disable_web_page_preview=True)

    except sqlite3.IntegrityError:
        await message.answer("❌ Ссылка уже есть в списке.")
    except Exception as e:
        logging.error(e)
        await message.answer("❌ Произошла ошибка.")

@dp.callback_query(F.data == "create_link")
async def callback_create_link(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("❌ Доступ закрыт.", show_alert=True)
        return
    await callback.message.answer("🔗 Отправьте ссылку на NFT или GIF:")
    await state.set_state(LinkStates.waiting_for_nft)
    await callback.answer()

@dp.callback_query(F.data.startswith("copy_link_"))
async def callback_copy_link(callback: CallbackQuery):
    link_id = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_SCAM_NAME)
    cursor = conn.cursor()
    cursor.execute("SELECT tiktok_formatted_link FROM links WHERE id = ?", (link_id,))
    row = cursor.fetchone()
    conn.close()

    if row:
        link = row[0]
        await callback.message.answer(f"📋 <b>Ссылка для друга:</b>\n\n{link}", parse_mode="HTML", disable_web_page_preview=False)
        await callback.answer()
    else:
        await callback.answer("❌ Ссылка не найдена.", show_alert=True)

@dp.callback_query(F.data.startswith("delete_link_"))
async def callback_delete_link(callback: CallbackQuery):
    link_id = int(callback.data.split("_")[2])
    conn = sqlite3.connect(DB_SCAM_NAME)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM links WHERE id = ?", (link_id,))
    conn.commit()
    conn.close()

    try:
        await callback.message.edit_text("🗑 Ссылка удалена.")
    except Exception:
        pass
    await callback.answer()

# --- ИНЛАЙН-РЕЖИМ (ОФФЕРЫ И ССЫЛКИ) ---
@dp.inline_query()
async def inline_handler(inline_query: InlineQuery):
    query = re.sub(r'[^a-zA-Z0-9_]', '', inline_query.query)
    match = re.fullmatch(r'offer_(\d+)', query)

    if match:
        if not await is_allowed(inline_query.from_user.id):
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
            accept_button = InlineKeyboardButton(text="✅ Принять", url=f"tg://user?id={creator_id}")
            decline_button = InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}")
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [accept_button, decline_button],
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
            return

    conn = sqlite3.connect(DB_SCAM_NAME)
    cursor = conn.cursor()

    if inline_query.query == "all":
        cursor.execute("SELECT id, tiktok_formatted_link FROM links")
    else:
        cursor.execute("SELECT id, tiktok_formatted_link FROM links WHERE creator_id = ?", (inline_query.from_user.id,))

    rows = cursor.fetchall()
    conn.close()

    results = []
    for link_id, link_text in rows:
        results.append(
            InlineQueryResultArticle(
                id=str(link_id),
                title="🔗 TikTok Ссылка",
                description=f"Скопируйте и отправьте другу.",
                input_message_content=InputTextMessageContent(
                    message_text=f"🎁 <b>Ваш подарок:</b>\n\n{link_text}\n\n💡 Ссылка сгенерирована автоматически.",
                    parse_mode="HTML"
                ),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="📋 Копировать", callback_data=f"copy_link_{link_id}")]
                ])
            )
        )

    await inline_query.answer(results, cache_time=0, is_personal=True)

# --- ИНСТРУКЦИЯ ---
@dp.callback_query(F.data.startswith("instruction_"))
async def instruction_offer(callback: CallbackQuery):
    instructions = "📖 Инструкция:\n\n1. Жмите «Принять».\n2. В профиле выберите «Три точки» - «Отправить подарок».\n3. Отправьте нужный NFT.\n\n✅ Баланс пополнится автоматически после отправки NFT."
    await callback.answer(text=instructions, show_alert=True)

# --- ПРИНЯТЬ ОФФЕР (URL МЕТОД) ---
@dp.callback_query(F.data.startswith("accept_"))
async def accept_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_", 1)[1]
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT creator_id FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
        if not row:
            await callback.answer("❌ Оффер не найден.", show_alert=True)
            return
        creator_id = row[0]

    accept_url = f"tg://user?id={creator_id}"

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", url=accept_url)],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}")]
    ])

    await callback.message.edit_text(
        text="🎁 <b>Оффер принят!</b>\n\nНажмите кнопку ниже, чтобы открыть профиль создателя и отправить подарок.",
        parse_mode="HTML",
        reply_markup=keyboard
    )
    await callback.answer()

# --- ОТКЛОНИТЬ ---
@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_", 1)[1]

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT status FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
        if not row:
            await callback.answer("❌ Оффер не найден.", show_alert=True)
            return
        if row[0] != "pending":
            await callback.answer("❌ Оффер уже неактивен.", show_alert=True)
            return
        await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
        await db.commit()
        await save_db()

    await callback.answer("Вы отклонили оффер.")

    try:
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup())
    except Exception as edit_err:
        logging.warning(f"Не удалось убрать клавиатуру: {edit_err}")
    try:
        await callback.message.edit_text(text="❌ <b>Оффер отклонён</b>\n\nЭтот оффер больше недействителен.", parse_mode="HTML")
    except Exception:
        pass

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
        BotCommand(command="prices", description="Тарифы и цены"),
        BotCommand(command="profile", description="Мой профиль и статистика"),
    ]
    await bot.set_my_commands(user_commands)

    admin_commands = user_commands + [
        BotCommand(command="menu", description="[Админ] Список выданных доступов"),
        BotCommand(command="scamurl", description="Создать TikTok-ссылку"),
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
