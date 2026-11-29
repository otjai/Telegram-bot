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
    await message.answer("Привет! Нажми /create, чтобы создать оффер.")

# --- 2. СОЗДАНИЕ ОФФЕРА ---
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer("🔗 Шаг 1. Пришлите ссылку на NFT:")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return

    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    
    await message.answer(f"✅ NFT: {nft_name} сохранен.\n\n💰 Шаг 2. Укажите сумму:")
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.strip().replace(',', '.'))
    except ValueError:
        await message.answer("❌ Ошибка! Введите цену числом.")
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
    currency = "Stars" if callback.data == "curr_stars" else "GRAM"
    
    data = await state.get_data()
    await state.clear()

    # Сохраняем оффер в БД
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "INSERT INTO offers (creator_id, nft_link, nft_name, price, currency) VALUES (?, ?, ?, ?, ?)",
            (callback.from_user.id, data['nft_link'], data['nft_name'], data['price'], currency)
        )
        offer_id = cursor.lastrowid
        await db.commit()

    await callback.message.edit_text("✅ Оффер создан!")
    
    # Получаем имя бота для инлайн-режима
    bot_info = await bot.get_me()
    inline_command = f"@{bot_info.username} offer_{offer_id}"

    await callback.message.answer(
        f"🎁 **Ваш оффер готов!**\n\n"
        f"ID оффера: `{offer_id}`\n\n"
        f"👉 Чтобы отправить его другу, скопируйте эту команду и вставьте в чат с ним:\n\n"
        f"`{inline_command}`\n\n"
        f"*(Нажмите на текст выше, чтобы скопировать)*",
        parse_mode="Markdown"
    )
    await callback.answer()

# --- 3. ИНЛАЙН-РЕЖИМ (Отправка оффера в чат с другом) ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    query = inline_query.query.strip()

    # Если запрос не начинается с offer_, ничего не показываем
    if not query.startswith("offer_"):
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    try:
        offer_id = int(query.split("_")[1])
    except (IndexError, ValueError):
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    # Достаем оффер из БД
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "SELECT nft_link, nft_name, price, currency, status FROM offers WHERE id = ?", 
            (offer_id,)
        )
        row = await cursor.fetchone()

    if not row or row[4] != 'pending':
        await inline_query.answer([], cache_time=1, is_personal=True)
        return

    nft_link, nft_name, price, currency, status = row

    # Формируем кнопки для оффера прямо в чате с другом
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_{offer_id}"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}")]
    ])

    # Формируем результат для инлайн-режима
    result = InlineQueryResultArticle(
        id=str(offer_id),
        title=f"🎁 Оффер: {nft_name}",
        description=f"Цена: {price} {currency}",
        input_message_content=InputTextMessageContent(
            message_text=f"🎁 **Оффер на NFT**\n\n"
                         f"💰 **Цена:** {price} {currency}\n"
                         f"🔗 **Предмет:**\n{nft_link}",
            parse_mode="Markdown"
        ),
        reply_markup=keyboard
    )

    await inline_query.answer([result], cache_time=1, is_personal=True)

# --- 4. ОБРАБОТКА КНОПОК (ДЛЯ ДРУГА) ---
@dp.callback_query(F.data.startswith("accept_"))
async def accept_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_")[1]
    
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT creator_id, status FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
        
        if not row or row[1] != 'pending':
            await callback.answer("Оффер уже обработан.", show_alert=True)
            return
        
        creator_id = row[0]
        await db.execute("UPDATE offers SET status = 'accepted' WHERE id = ?", (offer_id,))
        await db.commit()

    creator_profile_link = f"tg://user?id={creator_id}"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Перейти в профиль отправителя", url=creator_profile_link)]
    ])
    
    # Убираем кнопки из сообщения в чате
    await callback.message.edit_reply_markup(reply_markup=None)
    
    # Отправляем сообщение от бота (чтобы друг видел инструкцию)
    await bot.send_message(
        chat_id=callback.from_user.id,
        text=f"✅ **Вы приняли оффер!**\n\n"
             f"Перейдите в профиль отправителя и нажмите «Отправить подарок».",
        reply_markup=keyboard
    )
    await callback.answer("Оффер принят!")

@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_")[1]
    
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
        await db.commit()

    await callback.message.edit_reply_markup(reply_markup=None)
    await bot.send_message(chat_id=callback.from_user.id, text="❌ Вы отклонили оффер.")
    await callback.answer("Отклонено")

# --- ЗАПУСК ---
async def main():
    await init_db()
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
