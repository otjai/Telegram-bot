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
    InputTextMessageContent, InlineQueryResultPhoto
)

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")

# ВАЖНО: Вставьте сюда ДВА ваших Telegram ID (узнать можно в @userinfobot)
ADMIN_IDS = [1175566660, 6507451258] 

if not BOT_TOKEN:
    raise ValueError("Токен не найден! Добавьте переменную BOT_TOKEN.")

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
        # Добавляем колонку, если база старая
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

# --- СТАРТ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт. Вы не авторизованы для использования этого бота.")
        return
    await message.answer(
        "👋 Добро пожаловать в NFT Offer Bot!\n\n"
        "Здесь вы можете создавать офферы на покупку NFT-подарков и отправлять их прямо в чат.\n\n"
        "📌 Что умеет бот:\n"
        "• Создавать офферы с указанием цены\n"
        "• Работать с валютой Stars ⭐ и Gram 💎\n"
        "• Отправлять офферы через inline-режим\n\n"
        "➡️ /create — создать стандартный оффер.\n"
        "➡️ /createbot — создать красивый оффер с картинкой."
    )

# --- 1. СТАРЫЙ ОФФЕР (/create) ---
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await state.update_data(is_bot_offer=0)
    await message.answer(
        "🛠 Создание нового оффера\n\n"
        "🔗 Шаг 1 из 3. Отправьте ссылку на NFT-подарок."
    )
    await state.set_state(OfferStates.waiting_for_nft_link)

# --- 2. НОВЫЙ ОФФЕР С КАРТИНКОЙ (/createbot) ---
@dp.message(Command("createbot"))
async def cmd_createbot(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await state.update_data(is_bot_offer=1)
    await message.answer(
        "🛠 Создание красивого оффера\n\n"
        "🔗 Шаг 1 из 3. Отправьте ссылку на NFT-подарок."
    )
    await state.set_state(OfferStates.waiting_for_nft_link)

# --- ОБЩИЕ ШАГИ СОЗДАНИЯ (ДЛЯ ОБЕИХ КОМАНД) ---
@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    if not message.text: return
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return

    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    
    await message.answer(
        f"✅ NFT сохранён: {nft_name}\n\n"
        f"💰 Шаг 2 из 3. Укажите сумму цифрами:"
    )
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    if not message.text: return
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
    
    await message.answer(
        "💱 Шаг 3 из 3. Выберите валюту, в которой будет оплачен оффер:",
        reply_markup=keyboard
    )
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

    await callback.message.edit_text("✅ Оффер создан!")
    
    bot_info = await bot.get_me()
    
    # Генерируем команду (без таймстампа, чтобы работало как в старом коде)
    inline_command = f"@{bot_info.username} offer_{offer_id}"

    await callback.message.answer(
        f"🎁 **Ваш оффер готов!**\n\n"
        f"ID оффера: `{offer_id}`\n\n"
        f"👉 Чтобы отправить его, скопируйте эту команду и вставьте в чат:\n\n"
        f"`{inline_command}`\n\n"
        f"*(Нажмите на текст выше, чтобы скопировать)*",
        parse_mode="Markdown"
    )
    await callback.answer()

# --- 3. ИНЛАЙН-РЕЖИМ ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    # Очищаем от пробелов и переносов
    query = re.sub(r'[^a-zA-Z0-9_]', '', inline_query.query)

    match = re.fullmatch(r'offer_(\d+)', query)
    if not match:
        await inline_query.answer([], cache_time=0, is_personal=True)
        return

    offer_id = int(match.group(1))

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            """SELECT o.nft_link, o.nft_name, o.price, o.currency, o.status, o.creator_id, o.is_bot_offer 
               FROM offers o WHERE o.id = ?""", 
            (offer_id,)
        )
        row = await cursor.fetchone()

    if not row:
        await inline_query.answer([], cache_time=0, is_personal=True)
        return

    nft_link, nft_name, price, currency, status, creator_id, is_bot_offer = row

    # Форматирование цены
    if float(price).is_integer():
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

    # --- ЕСЛИ ЭТО СТАРЫЙ ОФФЕР (/create) ---
    if is_bot_offer == 0:
        offer_text = (
            f"🎁 {creator_name} предлагает вам\n"
            f"{price_str} за ваш уникальный подарок\n\n"
            f"🔗 Ссылка на подарок:\n{nft_link}"
        )

        creator_profile_link = f"tg://user?id={creator_id}"

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Принять", url=creator_profile_link),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}")
            ],
            [
                InlineKeyboardButton(text="📖 Инструкция", callback_data=f"instruction_{offer_id}")
            ]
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
        await inline_query.answer([result], cache_time=0, is_personal=True)
        return

    # --- ЕСЛИ ЭТО НОВЫЙ ОФФЕР (/createbot) ---
    encoded_name = nft_name.split('-')[0] # Берем только название
    photo_url = f"https://ui-avatars.com/api/?name={encoded_name}&background=4a148c&color=fff&size=512&font-size=0.33"
    
    offer_text = (
        f"💎 Отправьте {nft_name}\n"
        f"получателю @Offers_official_nft_bot и {price_str}\n"
        f"автоматически пополнятся на Ваш аккаунт.\n\n"
        f"Закроется через 58 минут"
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📤 Передать", url=creator_profile_link)], # Или callback, если нужна логика
        [InlineKeyboardButton(text=f"⭐ Забрать {price_formatted}", callback_data=f"claim_{offer_id}")]
    ])

    result = InlineQueryResultPhoto(
        id=str(offer_id),
        photo_url=photo_url,
        thumbnail_url=photo_url,
        title=f"🎁 {nft_name}",
        description=f"Цена: {price_str}",
        caption=offer_text,
        reply_markup=keyboard
    )

    await inline_query.answer([result], cache_time=0, is_personal=True)

# --- 4. ОБРАБОТКА КНОПКИ "ИНСТРУКЦИЯ" ---
@dp.callback_query(F.data.startswith("instruction_"))
async def instruction_offer(callback: CallbackQuery):
    instructions = (
        "📖 ИНСТРУКЦИЯ:\n\n"
        "1. Жмите «Принять», чтобы перейти в профиль.\n"
        "2. Нажмите «Три точки» -> «Отправить подарок», выберите NFT из оффера.\n"
        "3. После отправки вы получите Stars или Gram."
    )
    await callback.answer(text=instructions, show_alert=True)

# --- 5. ОБРАБОТКА КНОПКИ "ОТКЛОНИТЬ" (УДАЛЕНИЕ СООБЩЕНИЯ) ---
@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    await callback.answer("Вы отклонили оффер.")
    try:
        offer_id = callback.data.split("_")[1]
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
            await db.commit()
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

# --- ОБРАБОТКА КНОПКИ "ЗАБРАТЬ" (ДЛЯ /createbot) ---
@dp.callback_query(F.data.startswith("claim_"))
async def claim_offer(callback: CallbackQuery):
    await callback.answer(text="Условия сделки не выполнены, после передачи NFT звезды автоматически перечисляются вам", show_alert=True)

# --- ЗАПУСК ---
async def main():
    await init_db()
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
