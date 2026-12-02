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
    InputTextMessageContent
)

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = [1175566660, 6507451258]

if not BOT_TOKEN:
    raise ValueError("Токен не найден! Добавьте переменную BOT_TOKEN.")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

DB_NAME = "offers.db"
OFFER_TTL_MINUTES = 59


# --- БАЗА ДАННЫХ ---
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                creator_id INTEGER,
                nft_link TEXT,
                nft_name TEXT,
                price REAL,
                currency TEXT,
                status TEXT DEFAULT 'pending',
                created_at INTEGER,
                expires_at INTEGER
            )
        """)
        cursor = await db.execute("PRAGMA table_info(offers)")
        cols = [row[1] for row in await cursor.fetchall()]
        if "created_at" not in cols:
            await db.execute("ALTER TABLE offers ADD COLUMN created_at INTEGER")
        if "expires_at" not in cols:
            await db.execute("ALTER TABLE offers ADD COLUMN expires_at INTEGER")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS allowed_users (
                user_id INTEGER PRIMARY KEY,
                expires_at INTEGER
            )
        """)
        cursor = await db.execute("PRAGMA table_info(allowed_users)")
        cols = [row[1] for row in await cursor.fetchall()]
        if "expires_at" not in cols:
            await db.execute("ALTER TABLE allowed_users ADD COLUMN expires_at INTEGER")

        await db.commit()


# --- ПРОВЕРКА ДОСТУПА ---
async def is_allowed(user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "SELECT expires_at FROM allowed_users WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
    if not row:
        return False
    expires_at = row[0]
    if expires_at is None:
        return True
    return expires_at > int(time.time())


# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()
    waiting_for_ttl = State()


# --- УПРАВЛЕНИЕ ДОСТУПОМ ---
@dp.message(Command("allow"))
async def cmd_allow(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    parts = message.text.split()
    if len(parts) < 3:
        await message.answer(
            "❌ Формат: <code>/allow &lt;user_id&gt; &lt;дни&gt;</code>\n"
            "Дни: <code>1</code>, <code>30</code>, <code>365</code> или <code>0</code> (навсегда)\n"
            "Пример: <code>/allow 123456789 30</code>",
            parse_mode="HTML"
        )
        return

    try:
        target_id = int(parts[1])
        days = int(parts[2])
        if days < 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Ошибка! user_id и дни должны быть числами.")
        return

    expires_at = None if days == 0 else int(time.time()) + days * 86400

    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT INTO allowed_users (user_id, expires_at) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at",
            (target_id, expires_at)
        )
        await db.commit()

    if days == 0:
        text = f"✅ Пользователь {target_id} получил доступ <b>навсегда</b>."
    else:
        until = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
        text = f"✅ Пользователь {target_id} получил доступ на <b>{days} дн.</b> (до {until})."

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
        await message.answer(f"✅ Пользователь {target_id} удален из белого списка.")
    except (IndexError, ValueError):
        await message.answer("❌ Ошибка! Используйте формат: /deny 123456789")


@dp.message(Command("access_info"))
async def cmd_access_info(message: Message):
    if message.from_user.id in ADMIN_IDS:
        await message.answer("👑 Вы администратор — доступ бессрочный.\n\n📩 Связь: @otjai")
        return

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "SELECT expires_at FROM allowed_users WHERE user_id = ?",
            (message.from_user.id,)
        )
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
    await message.answer(
        f"✅ Доступ активен до <b>{until}</b>\n"
        f"Осталось: {left_days} дн. {left_hours} ч.\n\n"
        f"📩 Связь: @otjai",
        parse_mode="HTML"
    )


# --- ПРОФИЛЬ ---
@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    user_id = message.from_user.id

    if user_id in ADMIN_IDS:
        access_text = "👑 Администратор — доступ бессрочный"
    else:
        async with aiosqlite.connect(DB_NAME) as db:
            cursor = await db.execute(
                "SELECT expires_at FROM allowed_users WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()

        if not row:
            # ТУТ СДЕЛАНО ЖИРНЫМ ПО ВАШЕЙ ПРОСЬБЕ
            access_text = "❌ <b>Доступ отсутствует</b>\n<b>Оплата у менеджера 👇</b> @otjai\n<b>Профиль: /profile</b>"
        else:
            expires_at = row[0]
            if expires_at is None:
                access_text = "✅ Доступ: <b>навсегда</b>"
            elif expires_at <= int(time.time()):
                # ТУТ ТОЖЕ СДЕЛАНО ЖИРНЫМ
                access_text = "❌ <b>Доступ истёк</b>\n<b>Оплата у менеджера 👇</b> @otjai\n<b>Профиль: /profile</b>"
            else:
                until = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
                left = expires_at - int(time.time())
                d, h = left // 86400, (left % 86400) // 3600
                access_text = (
                    f"✅ Доступ до <b>{until}</b>\n"
                    f"⏳ Осталось: {d} дн. {h} ч."
                )

    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT COUNT(*) FROM offers WHERE creator_id = ?", (user_id,)
        )
        total = (await cur.fetchone())[0]

        cur = await db.execute(
            "SELECT status, COUNT(*) FROM offers WHERE creator_id = ? GROUP BY status",
            (user_id,)
        )
        rows = await cur.fetchall()

    stats = {"pending": 0, "declined": 0, "expired": 0, "accepted": 0}
    for status, cnt in rows:
        stats[status] = cnt

    text = (
        f"👤 <b>Ваш профиль</b>\n\n"
        f"🆔 ID: <code>{user_id}</code>\n\n"
        f"🔐 {access_text}\n\n"
        f"📊 <b>Статистика офферов:</b>\n"
        f"• Всего создано: <b>{total}</b>\n"
        f"• Активных: {stats.get('pending', 0)}\n"
        f"• Принято: {stats.get('accepted', 0)}\n"
        f"• Отклонено: {stats.get('declined', 0)}\n"
        f"• Истекло: {stats.get('expired', 0)}\n\n"
        f"📩 Связь: @otjai"
    )
    await message.answer(text, parse_mode="HTML")


# --- СТАРТ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        await message.answer(
            # И ТУТ СДЕЛАНО ЖИРНЫМ
            "❌ <b>Доступ закрыт.</b>\n<b>Оплата у менеджера 👇</b>\n<b>Профиль: /profile</b>\n\n📩 Связь: @otjai",
            parse_mode="HTML"
        )
        return
    await message.answer(
        "👋 Добро пожаловать в NFT Offer Bot!\n\n"
        "Здесь вы можете создавать офферы на покупку NFT-подарков и отправлять их прямо в чат.\n\n"
        "📌 Что умеет бот:\n"
        "• Создавать офферы с указанием цены\n"
        "• Работать с валютой Stars ⭐ и Gram 💎\n"
        "• Отправлять офферы через inline-режим\n"
        f"• Оффер живёт {OFFER_TTL_MINUTES} мин.\n\n"
        "➡️ /offer — создать оффер\n"
        "➡️ /profile — ваш профиль и статистика\n\n"
        "📩 Связь: @otjai"
    )


# --- СОЗДАНИЕ ОФФЕРА ---
@dp.message(Command("offer"))
async def cmd_create(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer(
            # И ТУТ СДЕЛАНО ЖИРНЫМ
            "❌ <b>Доступ закрыт.</b>\n<b>Оплата у менеджера 👇</b>\n<b>Профиль: /profile</b>\n\n📩 Связь: @otjai",
            parse_mode="HTML"
        )
        return
    await message.answer(
        "🛠 Создание нового оффера\n\n"
        "🔗 Шаг 1 из 4. Отправьте ссылку на NFT-подарок."
    )
    await state.set_state(OfferStates.waiting_for_nft_link)


@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    if not message.text:
        return
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer(  # ВОТ ЗДЕСЬ БЫЛО ОБОРВАНО В ВАШЕМ ИСХОДНИКЕ
            "❌ Неверная ссылка. Отправьте ссылку вида:\n"
            "<code>https://t.me/nft/...</code>",
            parse_mode="HTML"
        )
        return

    # Возвращен ваш исходный код с кнопками, которые я ранее удалил
    nft_name = link.rstrip("/").split("/")[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)

    await message.answer(
        "💰 Шаг 2 из 4. Введите цену (число):\n"
        "Пример: <code>10.5</code>",
        parse_mode="HTML"
    )
    await state.set_state(OfferStates.waiting_for_price)


@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    if not message.text:
        return
    try:
        price = float(message.text.strip().replace(",", "."))
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer(
            "❌ Введите корректное число больше нуля.\n"
            "Пример: <code>10.5</code>",
            parse_mode="HTML"
        )
        return

    await state.update_data(price=price)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⭐ Stars", callback_data="currency_stars"),
            InlineKeyboardButton(text="💎 Gram", callback_data="currency_gram"),
        ]
    ])
    await message.answer(
        "💱 Шаг 3 из 4. Выберите валюту:",
        reply_markup=kb
    )
    await state.set_state(OfferStates.waiting_for_currency)


@dp.callback_query(OfferStates.waiting_for_currency, F.data.startswith("currency_"))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = "Stars" if callback.data == "currency_stars" else "Gram"
    await state.update_data(currency=currency)

    await callback.message.edit_text(
        f"✅ Валюта: <b>{currency}</b>\n\n"
        "⏱ Шаг 4 из 4. Введите время жизни оффера в минутах:\n"
        f"По умолчанию: <code>{OFFER_TTL_MINUTES}</code>",
        parse_mode="HTML"
    )
    await state.set_state(OfferStates.waiting_for_ttl)
    await callback.answer()


@dp.message(OfferStates.waiting_for_ttl)
async def process_ttl(message: Message, state: FSMContext):
    if not message.text:
        return
    try:
        ttl = int(message.text.strip())
        if ttl <= 0:
            raise ValueError
    except ValueError:
        await message.answer(
            "❌ Введите корректное число минут больше нуля.\n"
            f"Пример: <code>{OFFER_TTL_MINUTES}</code>",
            parse_mode="HTML"
        )
        return

    data = await state.get_data()
    nft_link = data["nft_link"]
    nft_name = data["nft_name"]
    price = data["price"]
    currency = data["currency"]

    now = int(time.time())
    expires_at = now + ttl * 60

    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "INSERT INTO offers (creator_id, nft_link, nft_name, price, currency, "
            "status, created_at, expires_at) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
            (message.from_user.id, nft_link, nft_name, price, currency, now, expires_at)
        )
        offer_id = cur.lastrowid
        await db.commit()

    bot_info = await bot.get_me()
    inline_link = f"https://t.me/{bot_info.username}?start=offer_{offer_id}"

    await message.answer(
        f"✅ <b>Оффер создан!</b>\n\n"
        f"🆔 ID: <code>{offer_id}</code>\n"
        f"🎁 NFT: {nft_name}\n"
        f"💰 Цена: <b>{price} {currency}</b>\n"
        f"⏱ Живёт: {ttl} мин.\n\n"
        f"🔗 Ссылка для отправки:\n<code>{inline_link}</code>\n\n"
        f"Или используйте inline-режим: <code>@{bot_info.username} offer {offer_id}</code>",
        parse_mode="HTML"
    )
    await state.clear()


# --- ЗАПУСК ---
async def main():
    await init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
