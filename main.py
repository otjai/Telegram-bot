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
if not BOT_TOKEN:
    raise ValueError("Токен не найден! Добавьте переменную BOT_TOKEN в панели Railway.")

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
                status TEXT DEFAULT 'pending'
            )
        """)
        await db.commit()

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()

# --- 1. СТАРТ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer("Привет! Это бот для создания офферов. Нажми /create, чтобы создать оффер.")

# --- 2. СОЗДАНИЕ ОФФЕРА ---
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer("🔗 Шаг 1. Пришлите ссылку на NFT")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return

    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    
    await message.answer(f"✅ NFT: {nft_name} сохранен.\n\n💰 Шаг 2. Укажите сумму (например, 1500):")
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
    
    await message.answer("💱 Шаг 3. Выберите валюту:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_currency)

@dp.callback_query(OfferStates.waiting_for_currency, F.data.in_({"curr_stars", "curr_gram"}))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = "Stars" if callback.data == "curr_stars" else "Gram"
    
    data = await state.get_data()
    await state.clear()

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "INSERT INTO offers (creator_id, nft_link, nft_name, price, currency) VALUES (?, ?, ?, ?, ?)",
            (callback.from_user.id, data['nft_link'], data['nft_name'], data['price'], currency)
        )
        offer_id = cursor.lastrowid
        await db.commit()

    await callback.message.edit_text("✅ Оффер создан!")
    
    bot_info = await bot.get_me()
    inline_command = f"@{bot_info.username} offer_{offer_id}"

    await callback.message.answer(
        f"🎁 **Ваш оффер готов!**\n\n"
        f"ID оффера: `{offer_id}`\n\n"
        f"👉 Чтобы отправить его получателю, скопируйте эту команду и вставьте в чат с ним:\n\n"
        f"`{inline_command}`\n\n"
        f"*(Нажмите на текст выше, чтобы скопировать)*",
        parse_mode="Markdown"
    )
    await callback.answer()

# --- 3. ИНЛАЙН-РЕЖИМ ---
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
            """SELECT o.nft_link, o.nft_name, o.price, o.currency, o.status, o.creator_id 
               FROM offers o WHERE o.id = ?""", 
            (offer_id,)
        )
        row = await cursor.fetchone()

    if not row:
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    nft_link, nft_name, price, currency, status, creator_id = row

    # --- ФОРМАТИРОВАНИЕ ЦЕНЫ ---
    if price.is_integer():
        price_formatted = int(price)
    else:
        price_formatted = price

    if currency == "Stars":
        currency_formatted = "⭐Stars"
    else: 
        currency_formatted = "💎Gram"

    price_str = f"{price_formatted}{currency_formatted}"

    # Получаем имя создателя
    creator_name = "Пользователь"
    try:
        creator = await bot.get_chat(creator_id)
        if creator.username:
            creator_name = f"@{creator.username}"
        elif creator.first_name:
            creator_name = creator.first_name
    except Exception:
        pass 

    offer_text = (
        f"🎁 {creator_name} предлагает вам\n"
        f"{price_str} за ваш уникальный подарок\n\n"
        f"🔗 Ссылка на подарок:\n{nft_link}"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_{offer_id}"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}")]
    ])

    result = InlineQueryResultArticle(
        id=str(offer_id),
        title=f"🎁 Оффер от {creator_name}",
        description=f"Цена: {price_str} | {nft_name}",
        input_message_content=InputTextMessageContent(
            message_text=offer_text,
            parse_mode="Markdown" 
        ),
        reply_markup=keyboard
    )

    await inline_query.answer([result], cache_time=1, is_personal=True)

# --- 4. ОБРАБОТКА КНОПКИ "ПРИНЯТЬ" (ИСПРАВЛЕНО) ---
@dp.callback_query(F.data.startswith("accept_"))
async def accept_offer(callback: CallbackQuery):
    # 1. МГНОВЕННО отвечаем на колбэк, чтобы кнопка не зависала
    await callback.answer()

    offer_id = callback.data.split("_")[1]
    
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT creator_id, status FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
        
        if not row:
            await callback.answer("Оффер больше не существует.", show_alert=True)
            return
            
        creator_id = row[0]
        status = row[1]

    # Если статус 'pending' - меняем на 'accepted' в БД (для статистики)
    if status == 'pending':
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE offers SET status = 'accepted' WHERE id = ?", (offer_id,))
            await db.commit()

    # 2. ПОКАЗЫВАЕМ ИНСТРУКЦИЮ (Алерт)
    rules_text = (
        "⚠️ ЧТОБЫ ВАС НЕ ОБМАНУЛИ, СЛЕДУЙТЕ ПРАВИЛАМ:\n\n"
        "1️⃣ Убедитесь, что вы отправляете NFT именно ему, а не кому-либо другому.\n"
        "2️⃣ Не переходите ни в каких сторонних ботов.\n"
        "3️⃣ Нажмите кнопку ниже, чтобы передать NFT за плату, указанную в оффере."
    )
    
    # ПОКАЗЫВАЕМ АЛЕРТ (это не блокирует кнопку)
    await callback.answer(text=rules_text, show_alert=True)

    # 3. ПЫТАЕМСЯ ЗАМЕНИТЬ КНОПКИ (только если это наше сообщение)
    creator_profile_link = f"tg://user?id={creator_id}"
    new_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Перейти в профиль продавца", url=creator_profile_link)]
    ])
    
    try:
        # Если сообщение отправлено самим ботом — кнопки поменяются.
        # Если это инлайн-сообщение в чужом чате — выскочит ошибка, 
        # но мы ее проигнорируем (кнопка уже была нажата, инструкция показана).
        await callback.message.edit_reply_markup(reply_markup=new_keyboard)
    except Exception as e:
        # Игнорируем ошибку, чтобы кнопка не зависала
        logging.warning(f"Не удалось изменить кнопки (это нормально для инлайн-сообщений): {e}")
        pass

# --- 5. ОБРАБОТКА КНОПКИ "ОТКЛОНИТЬ" (ИСПРАВЛЕНО) ---
@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    # 1. МГНОВЕННО отвечаем на колбэк
    await callback.answer("Вы отклонили оффер.", show_alert=True)

    offer_id = callback.data.split("_")[1]
    
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT status FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
        
        if not row:
            return

        # Если оффер уже обработан, просто выходим (кнопка все равно уже нажалась)
        if row[0] != 'pending':
             return

        # Меняем статус на 'declined'
        await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
        await db.commit()

    # 2. ПЫТАЕМСЯ УБРАТЬ КНОПКИ (только если можем)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception as e:
        logging.warning(f"Не удалось убрать кнопки: {e}")
        pass

# --- ЗАПУСК ---
async def main():
    await init_db()
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
