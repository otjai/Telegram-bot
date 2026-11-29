import asyncio
import logging
import os
import re
import time
import aiosqlite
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
    raise ValueError("Токен не найден!")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
DB_NAME = "offers.db"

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
                is_bot_offer INTEGER DEFAULT 0
            )
        """)
        try:
            await db.execute("ALTER TABLE offers ADD COLUMN is_bot_offer INTEGER DEFAULT 0")
        except Exception:
            pass
        await db.execute("""
            CREATE TABLE IF NOT EXISTS allowed_users (user_id INTEGER PRIMARY KEY)
        """)
        await db.commit()

async def is_allowed(user_id: int) -> bool:
    if user_id in ADMIN_IDS: 
        return True
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT 1 FROM allowed_users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        return row is not None

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()

# --- ОБРАБОТЧИКИ КОМАНД ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await message.answer("👋 Добро пожаловать!\n\n➡️ /createbot — создать оффер.")

@dp.message(Command("createbot"))
async def cmd_createbot(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id): 
        return
    await state.update_data(is_bot_offer=1)
    await message.answer("🤖 Шаг 1 из 3. Отправьте ссылку на NFT-подарок:")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Нужна ссылка: https://t.me/nft/...")
        return
    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    await message.answer(f"✅ NFT: {nft_name}\n\n💰 Шаг 2 из 3. Укажите сумму:")
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.strip().replace(',', '.'))
    except ValueError:
        await message.answer("❌ Введите цену числом:")
        return
    await state.update_data(price=price)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Stars ⭐", callback_data="curr_stars"),
         InlineKeyboardButton(text="Gram 💎", callback_data="curr_gram")]
    ])
    await message.answer("💱 Шаг 3 из 3. Выберите валюту:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_currency)

@dp.callback_query(OfferStates.waiting_for_currency, F.data.in_({"curr_stars", "curr_gram"}))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = "Stars" if callback.data == "curr_stars" else "Gram"
    data = await state.get_data()
    await state.clear()

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "INSERT INTO offers (creator_id, nft_link, nft_name, price, currency, is_bot_offer) VALUES (?, ?, ?, ?, ?, ?)",
            (callback.from_user.id, data['nft_link'], data['nft_name'], data['price'], currency, 1)
        )
        offer_id = cursor.lastrowid
        await db.commit()

    await callback.message.edit_text("✅ Оффер создан!")
    
    bot_info = await bot.get_me()
    timestamp = int(time.time())
    inline_command = f"@{bot_info.username} offer_{offer_id}_{timestamp}"

    await callback.message.answer(
        f"🎁 **Ваш оффер готов!**\n\n"
        f"👉 **Скопируйте эту команду и отправьте в чат:**\n\n"
        f"`{inline_command}`\n\n"
        f"*(Вставьте текст, подождите 1-2 секунды, и сверху появится карточка)*",
        parse_mode="Markdown"
    )
    await callback.answer()

# --- ИНЛАЙН-РЕЖИМ (ИСПРАВЛЕНО) ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    # 1. Очищаем от пробелов, переносов строк и невидимых символов
    query = re.sub(r'\s+', '', inline_query.query).strip()
    
    # 2. Проверяем строго по регулярному выражению: offer_(цифры)_(цифры)
    match = re.fullmatch(r'offer_(\d+)_(\d+)', query)
    if not match:
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    offer_id = int(match.group(1))

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            """SELECT o.nft_link, o.nft_name, o.price, o.currency, o.creator_id, o.is_bot_offer 
               FROM offers o WHERE o.id = ?""", 
            (offer_id,)
        )
        row = await cursor.fetchone()

    if not row:
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    nft_link, nft_name, price, currency, creator_id, is_bot_offer = row
    
    # Безопасное форматирование цены (float может быть None или строкой в редких случаях)
    try:
        price_formatted = int(price) if float(price).is_integer() else price
    except (ValueError, TypeError):
        price_formatted = price

    offer_text = f"📦 Отправьте {nft_name} получателю @Offers_official_nft_bot и {price_formatted}⭐ автоматически пополнятся на Ваш аккаунт."
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⭐ Забрать {price_formatted}", callback_data=f"claim_bot_{offer_id}")],
        [InlineKeyboardButton(text="📖 Инструкция", callback_data=f"instruction_{offer_id}")]
    ])

    result = InlineQueryResultArticle(
        id=str(offer_id),
        title=f"🤖 Оффер на {price_formatted}⭐",
        description=f"NFT: {nft_name}",
        input_message_content=InputTextMessageContent(message_text=offer_text, parse_mode="Markdown"),
        reply_markup=keyboard
    )
    
    await inline_query.answer([result], cache_time=1, is_personal=True)

# --- КОЛБЭКИ ---
@dp.callback_query(F.data.startswith("instruction_"))
async def instruction_offer(callback: CallbackQuery):
    await callback.answer(text="📖 1. Жмите «Принять».\n2. «Отправить подарок».\n3. Получите Stars.", show_alert=True)

@dp.callback_query(F.data.startswith("claim_bot_"))
async def claim_bot_offer(callback: CallbackQuery):
    await callback.answer(text="Условия сделки не выполнены, после передачи NFT и звезды автоматически перечисляются вам", show_alert=True)

# --- ЗАПУСК ---
async def main():
    await init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
