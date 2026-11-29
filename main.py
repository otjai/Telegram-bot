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

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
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

async def check_access(message: Message) -> bool:
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return False
    return True

# --- ОБРАБОТЧИКИ СОЗДАНИЯ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await check_access(message): return
    await message.answer("👋 Добро пожаловать!\n\n➡️ /create или /createbot — создать оффер.")

@dp.message(Command("create", "createbot"))
async def cmd_create_offer(message: Message, state: FSMContext):
    if not await check_access(message): return
    await state.clear()
    await state.update_data(is_bot_offer=1)
    await message.answer("🤖 Шаг 1 из 3. Отправьте ссылку на NFT-подарок (https://t.me/nft/...):")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    if not message.text: return
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Нужна ссылка формата: https://t.me/nft/...")
        return
    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    await message.answer(f"✅ NFT: {nft_name}\n\n💰 Шаг 2 из 3. Укажите сумму:")
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    if not message.text: return
    try:
        price = float(message.text.strip().replace(',', '.'))
        if price <= 0: raise ValueError
    except ValueError:
        await message.answer("❌ Введите цену числом (например: 100 или 50.5):")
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

    try:
        async with aiosqlite.connect(DB_NAME) as db:
            cursor = await db.execute(
                "INSERT INTO offers (creator_id, nft_link, nft_name, price, currency, is_bot_offer) VALUES (?, ?, ?, ?, ?, ?)",
                (callback.from_user.id, data['nft_link'], data['nft_name'], data['price'], currency, 1)
            )
            offer_id = cursor.lastrowid
            await db.commit()

        await callback.message.edit_text("✅ Оффер создан в базе!")
        
        bot_info = await bot.get_me()
        timestamp = int(time.time())
        
        # ВАЖНО: Без переносов и с HTML-форматированием
        inline_command = f"@{bot_info.username} offer_{offer_id}_{timestamp}"

        await callback.message.answer(
            f"🎁 **Ваш оффер готов!**\n\n"
            f"👉 Нажмите на текст ниже, чтобы скопировать, и вставьте в поле ввода (не отправляйте!):\n\n"
            f"<code>{inline_command}</code>\n\n"
            f"*(Вставьте, подождите 1-2 секунды — появится карточка)*",
            parse_mode="HTML"
        )
    except Exception as e:
        logging.error(f"Ошибка при создании: {e}")
        await callback.message.answer("❌ Ошибка при создании оффера.")
    finally:
        await callback.answer()

# --- ИНЛАЙН-РЕЖИМ (С ЖЕСТКОЙ ОЧИСТКОЙ) ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    raw_query = inline_query.query
    
    # Очищаем от всего, кроме букв, цифр и подчеркиваний
    clean_query = re.sub(r'[^a-zA-Z0-9_]', '', raw_query)
    
    logging.info(f"ИНЛАЙН: Пришло '{raw_query}' -> Очищено '{clean_query}'")

    # Ищем строго формат offer_ID_TIMESTAMP
    match = re.fullmatch(r'offer_(\d+)_(\d+)', clean_query)
    
    if not match:
        logging.info("ИНЛАЙН: Формат не подошел")
        await inline_query.answer([], cache_time=0, is_personal=True)
        return

    offer_id = int(match.group(1))
    logging.info(f"ИНЛАЙН: Ищем оффер ID {offer_id}")

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "SELECT nft_name, price FROM offers WHERE id = ?", 
            (offer_id,)
        )
        row = await cursor.fetchone()

    if not row:
        logging.info("ИНЛАЙН: Оффер не найден в базе!")
        await inline_query.answer([], cache_time=0, is_personal=True)
        return

    nft_name, price = row
    price_formatted = int(price) if float(price).is_integer() else price

    offer_text = f"📦 Отправьте {nft_name} и получите {price_formatted}⭐"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⭐ Забрать {price_formatted}", callback_data=f"claim_{offer_id}")]
    ])

    result = InlineQueryResultArticle(
        id=str(offer_id),
        title=f"Оффер на {price_formatted}⭐",
        description=f"NFT: {nft_name}",
        input_message_content=InputTextMessageContent(message_text=offer_text, parse_mode="Markdown"),
        reply_markup=keyboard
    )
    
    await inline_query.answer([result], cache_time=0, is_personal=True)
    logging.info("ИНЛАЙН: Ответ отправлен!")

# --- КОЛБЭКИ ---
@dp.callback_query(F.data.startswith("claim_"))
async def claim_offer(callback: CallbackQuery):
    await callback.answer(text="Условия сделки не выполнены.", show_alert=True)

# --- ЗАПУСК ---
async def main():
    await init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    print("Бот запущен. Ожидание...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
