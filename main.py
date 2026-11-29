import asyncio
import logging
import os
import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, InlineKeyboardMarkup, InlineKeyboardButton, 
                           CallbackQuery)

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

# --- 1. СТАРТ (С ОБРАБОТКОЙ ССЫЛКИ НА ОФФЕР) ---
@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    # Проверяем, есть ли параметр (например, /start offer_1)
    args = message.text.split()
    if len(args) > 1 and args[1].startswith("offer_"):
        offer_id = args[1].split("_")[1]
        
        # Достаем оффер из БД
        async with aiosqlite.connect(DB_NAME) as db:
            cursor = await db.execute(
                "SELECT nft_link, nft_name, price, currency, creator_id FROM offers WHERE id = ?", 
                (offer_id,)
            )
            row = await cursor.fetchone()
            
        if not row:
            await message.answer("❌ Этот оффер не найден.")
            return

        nft_link, nft_name, price, currency, creator_id = row
        
        # Форматируем цену
        price_formatted = int(price) if price.is_integer() else price
        currency_formatted = "⭐Stars" if currency == "Stars" else "💎Gram"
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

        # ОТПРАВЛЯЕМ ОФФЕР ОТ ИМЕНИ БОТА
        await message.answer(text=offer_text, reply_markup=keyboard)
        return

    # Обычный старт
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
    # ВМЕСТО ИНЛАЙН-КОМАНДЫ ДАЕМ ПРЯМУЮ ССЫЛКУ
    deep_link = f"https://t.me/{bot_info.username}?start=offer_{offer_id}"

    await callback.message.answer(
        f"🎁 **Ваш оффер готов!**\n\n"
        f"ID оффера: `{offer_id}`\n\n"
        f"👉 Отправьте эту ссылку получателю. Когда он перейдет по ней и нажмет Start, бот пришлет ему оффер:\n\n"
        f"{deep_link}",
        parse_mode="Markdown"
    )
    await callback.answer()

# --- 4. ОБРАБОТКА КНОПКИ "ПРИНЯТЬ" ---
@dp.callback_query(F.data.startswith("accept_"))
async def accept_offer(callback: CallbackQuery):
    try:
        offer_id = callback.data.split("_")[1]
        
        async with aiosqlite.connect(DB_NAME) as db:
            cursor = await db.execute("SELECT creator_id FROM offers WHERE id = ?", (offer_id,))
            row = await cursor.fetchone()
            
            if not row:
                await callback.answer("Оффер не найден.", show_alert=True)
                return
                
            creator_id = row[0]

        # 1. Текст инструкции
        rules_text = (
            "⚠️ ВНИМАНИЕ!\n\n"
            "1. Отправляйте NFT только этому пользователю.\n"
            "2. Не переходите в сторонние боты.\n"
            "3. Нажмите кнопку ниже для перехода."
        )
        
        await callback.answer(text=rules_text, show_alert=True)

        # 2. Меняем кнопки в сообщении (теперь это сработает, т.к. оффер от бота)
        creator_profile_link = f"tg://user?id={creator_id}"
        new_keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="👤 Перейти в профиль", url=creator_profile_link)]
        ])
        
        await callback.message.edit_reply_markup(reply_markup=new_keyboard)

    except Exception as e:
        logging.error(f"Ошибка в accept_offer: {e}")
        try:
            await callback.answer("Произошла ошибка. Попробуйте еще раз.", show_alert=True)
        except:
            pass

# --- 5. ОБРАБОТКА КНОПКИ "ОТКЛОНИТЬ" ---
@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    await callback.answer("Вы отклонили оффер.", show_alert=True)

    try:
        offer_id = callback.data.split("_")[1]
        
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
            await db.commit()

        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception as e:
        logging.error(f"Ошибка в decline_offer: {e}")

# --- ЗАПУСК ---
async def main():
    await init_db()
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
