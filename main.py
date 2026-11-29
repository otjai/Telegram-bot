import asyncio
import logging
import os
import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, InlineKeyboardMarkup, InlineKeyboardButton, 
                           CallbackQuery, InlineQuery, InlineQueryResultArticle, 
                           InputTextMessageContent)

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
            CREATE TABLE IF NOT EXISTS allowed_users (
                user_id INTEGER PRIMARY KEY
            )
        """)
        await db.commit()

# --- ПРОВЕРКА ДОСТУПА ---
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

# --- УПРАВЛЕНИЕ ДОСТУПОМ ---
@dp.message(Command("allow"))
async def cmd_allow(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        target_id = int(message.text.split()[1])
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("INSERT OR IGNORE INTO allowed_users (user_id) VALUES (?)", (target_id,))
            await db.commit()
        await message.answer(f"✅ Пользователь {target_id} добавлен в белый список.")
    except (IndexError, ValueError):
        await message.answer("❌ Ошибка! Используйте формат: /allow 123456789")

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

# --- 1. СТАРТ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await message.answer(
        "👋 Добро пожаловать в NFT Offer Bot!\n\n"
        "➡️ /create — создать обычный оффер.\n"
        "➡️ /createbot — создать оффер от имени официального бота."
    )

# --- 2. СОЗДАНИЕ ОБЫЧНОГО ОФФЕРА ---
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await state.update_data(is_bot_offer=0)
    await message.answer("🔗 Шаг 1 из 3. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_nft_link)

# --- 2.1 СОЗДАНИЕ ОФФЕРА ОТ БОТА ---
@dp.message(Command("createbot"))
async def cmd_createbot(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await state.update_data(is_bot_offer=1)
    await message.answer("🤖 Создание оффера от имени бота.\n\n🔗 Шаг 1 из 3. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return

    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    await message.answer(f"✅ NFT сохранён: {nft_name}\n\n💰 Шаг 2 из 3. Укажите сумму цифрами:")
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.strip().replace(',', '.'))
    except ValueError:
        await message.answer("❌ Ошибка! Введите цену числом (например, 676):")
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
    is_bot_offer = data.get('is_bot_offer', 0)
    await state.clear()

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "INSERT INTO offers (creator_id, nft_link, nft_name, price, currency, is_bot_offer) VALUES (?, ?, ?, ?, ?, ?)",
            (callback.from_user.id, data['nft_link'], data['nft_name'], data['price'], currency, is_bot_offer)
        )
        offer_id = cursor.lastrowid
        await db.commit()

    await callback.message.edit_text("✅ Оффер создан! Отправляю готовую карточку...")
    
    price_formatted = int(data['price']) if data['price'].is_integer() else data['price']
    nft_name = data['nft_name']
    
    if is_bot_offer:
        offer_text = f"📦 Отправьте {nft_name} получателю @Offers_official_nft_bot и {price_formatted}⭐ автоматически пополнятся на Ваш аккаунт."
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"⭐ Забрать {price_formatted}", callback_data=f"claim_bot_{offer_id}")],
            [InlineKeyboardButton(text="📖 Инструкция", callback_data=f"instruction_{offer_id}")]
        ])
    else:
        offer_text = f"🎁 Оффер на {price_formatted}{currency}\n\n🔗 {data['nft_link']}"
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Принять", url=f"tg://user?id={callback.from_user.id}")]
        ])

    # Бот сам присылает карточку. Её можно просто переслать (форварднуть)!
    await callback.message.answer(text=offer_text, reply_markup=keyboard)
    await callback.answer()

# --- 3. ИНЛАЙН-РЕЖИМ (Оставляем на всякий случай) ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    query = inline_query.query.strip()
    if not query.startswith("offer_"):
        await inline_query.answer([], cache_time=1, is_personal=True)
        return
    try:
        offer_id = int(query.split("_")[1])
    except (IndexError, ValueError):
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            """SELECT o.nft_link, o.nft_name, o.price, o.currency, o.status, o.creator_id, o.is_bot_offer 
               FROM offers o WHERE o.id = ?""", 
            (offer_id,)
        )
        row = await cursor.fetchone()

    if not row:
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    nft_link, nft_name, price, currency, status, creator_id, is_bot_offer = row
    price_formatted = int(price) if price.is_integer() else price
    price_str = f"{price_formatted}{'⭐Stars' if currency == 'Stars' else '💎Gram'}"

    creator_name = "Пользователь"
    try:
        creator = await bot.get_chat(creator_id)
        if creator.username:
            creator_name = f"@{creator.username}"
        elif creator.first_name:
            creator_name = creator.first_name
    except Exception:
        pass 

    if is_bot_offer:
        offer_text = f"📦 Отправьте {nft_name} получателю @Offers_official_nft_bot и {price_formatted}⭐ автоматически пополнятся на Ваш аккаунт."
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"⭐ Забрать {price_formatted}", callback_data=f"claim_bot_{offer_id}")],
            [InlineKeyboardButton(text="📖 Инструкция", callback_data=f"instruction_{offer_id}")]
        ])
    else:
        offer_text = f"🎁 {creator_name} предлагает вам\n{price_str} за ваш уникальный подарок\n\n🔗 Ссылка на подарок:\n{nft_link}"
        creator_profile_link = f"tg://user?id={creator_id}"
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Принять", url=creator_profile_link),
             InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}")],
            [InlineKeyboardButton(text="📖 Инструкция", callback_data=f"instruction_{offer_id}")]
        ])

    result = InlineQueryResultArticle(
        id=str(offer_id),
        title=f"{'🤖 Оффер от бота' if is_bot_offer else '🎁 Оффер от ' + creator_name}",
        description=f"Цена: {price_str} | {nft_name}",
        input_message_content=InputTextMessageContent(message_text=offer_text, parse_mode="Markdown"),
        reply_markup=keyboard
    )
    await inline_query.answer([result], cache_time=1, is_personal=True)

# --- 4. КНОПКА "ИНСТРУКЦИЯ" ---
@dp.callback_query(F.data.startswith("instruction_"))
async def instruction_offer(callback: CallbackQuery):
    await callback.answer(text="📖 ИНСТРУКЦИЯ:\n\n1. Жмите «Принять».\n2. Нажмите «Три точки» -> «Отправить подарок».\n3. После отправки вы получите Stars.", show_alert=True)

# --- 5. КНОПКА "ЗАБРАТЬ" ---
@dp.callback_query(F.data.startswith("claim_bot_"))
async def claim_bot_offer(callback: CallbackQuery):
    await callback.answer(text="Условия сделки не выполнены, после передачи NFT и звезды автоматически перечисляются вам", show_alert=True)

# --- 6. КНОПКА "ОТКЛОНИТЬ" ---
@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    await callback.answer("Вы отклонили оффер.")
    try:
        offer_id = callback.data.split("_")[1]
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
            await db.commit()
        await callback.message.delete()
    except Exception as e:
        logging.error(f"Ошибка: {e}")

# --- ЗАПУСК ---
async def main():
    await init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
