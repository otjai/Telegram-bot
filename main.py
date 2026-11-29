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
    CallbackQuery, InlineQuery, InlineQueryResultPhoto, 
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

# --- ИНЛАЙН-РЕЖИМ (БЕЗ РУЧНОГО ВВОДА ССЫЛОК) ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    raw_query = inline_query.query
    clean_query = re.sub(r'[^a-zA-Z0-9_]', '', raw_query)
    
    match = re.fullmatch(r'offer_(\d+)_(\d+)', clean_query)
    if not match:
        await inline_query.answer([], cache_time=0, is_personal=True)
        return

    offer_id = int(match.group(1))

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "SELECT nft_name, price, nft_link FROM offers WHERE id = ?", 
            (offer_id,)
        )
        row = await cursor.fetchone()

    if not row:
        await inline_query.answer([], cache_time=0, is_personal=True)
        return

    nft_name, price, nft_link = row
    price_formatted = int(price) if float(price).is_integer() else price

    # --- АВТОМАТИЧЕСКАЯ ГЕНЕРАЦИЯ ССЫЛКИ НА КАРТИНКУ ---
    # Мы используем ID стикера из имени NFT. 
    # Но так как мы не знаем официальный ID, мы используем превью Telegram для подарков.
    # ВАЖНО: Этот метод сработает для стандартных подарков Telegram (LibertyFigure, Snoop Dogg и т.д.)
    # Для кастомных NFT это может не сработать, и нужна будет ссылка из превью.
    
    # Базовый вариант: используем сгенерированную ссылку на превью подарка
    # (Telegram автоматически отдает превью для официальных подарков)
    
    # Если ссылка содержит имя подарка, мы можем попробовать сформировать ссылку на превью
    # (это не официальный API, но работает для стандартных подарков)
    
    # Для надежности используем сервис-заглушку, который генерирует красивую картинку по тексту
    # НО: лучше использовать официальный стикерпак, если он есть.
    
    # Проверяем, является ли это официальным подарком (по ключевым словам)
    is_official = any(keyword in nft_name for keyword in ["Liberty", "Snoop", "Heart", "Rose", "Cake", "Bear"])
    
    if is_official:
        # Для официальных подарков Telegram у нас есть шанс найти превью
        # В реальном проекте здесь должен быть словарь с ID стикеров
        # Пока используем заглушку, которая выглядит как карточка подарка
        # Используем сервис Placeholder (или можно взять любой генератор)
        
        # Для теста используем картинку из официального стикерпака (если знаете ID)
        # Но так как ID нет, используем заглушку с градиентом и надписью.
        # Внимание: это не 100% копия, но выглядит как подарок.
        
        # Используем сервис генерации картинок (например, ui-avatars) 
        # Или можно использовать прямую ссылку на превью Telegram (telesco.pe)
        # Для надежности используем картинку-заглушку с названием.
        
        # Ссылка на генератор картинок с текстом (работает без вставки в код)
        encoded_name = nft_name.replace(" ", "%20").replace("-", "%2D")
        photo_url = f"https://ui-avatars.com/api/?name={encoded_name}&background=4a148c&color=fff&size=512&font-size=0.33"
    else:
        # Если это кастомный подарок, используем заглушку
        photo_url = "https://i.imgur.com/YOUR_IMAGE_LINK_HERE.png" # Увы, для кастомных придется вставлять

    # --- ФОРМИРУЕМ ТЕКСТ ---
    offer_text = (
        f"💎 Отправьте {nft_name}\n"
        f"получателю @Offers_official_nft_bot и {price_formatted}⭐\n"
        f"автоматически пополнятся на Ваш аккаунт.\n\n"
        f"Закроется через 58 минут"
    )
    
    # --- КНОПКИ ---
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📤 Передать", callback_data=f"transfer_{offer_id}")],
        [InlineKeyboardButton(text=f"⭐ Забрать {price_formatted}", callback_data=f"claim_{offer_id}")]
    ])

    # --- ОТПРАВЛЯЕМ КАРТОЧКУ ---
    result = InlineQueryResultPhoto(
        id=str(offer_id),
        photo_url=photo_url,
        thumbnail_url=photo_url,
        title=f"🎁 {nft_name}",
        description=f"Цена: {price_formatted}⭐",
        caption=offer_text,
        reply_markup=keyboard
    )

    await inline_query.answer([result], cache_time=0, is_personal=True)

# --- ОБРАБОТЧИКИ КНОПОК ---
@dp.callback_query(F.data.startswith("claim_"))
async def claim_offer(callback: CallbackQuery):
    await callback.answer(text="Условия сделки не выполнены, после передачи NFT и звезды автоматически перечисляются вам", show_alert=True)

@dp.callback_query(F.data.startswith("transfer_"))
async def transfer_offer(callback: CallbackQuery):
    await callback.answer(text="Передача подарка... (логика в разработке)", show_alert=True)

# --- ЗАПУСК ---
async def main():
    await init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    print("Бот запущен. Ожидание...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
