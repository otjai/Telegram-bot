import asyncio
import logging
import os
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, User

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("Токен не найден! Добавьте переменную BOT_TOKEN в панели Railway.")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()

# --- ХРАНИЛИЩЕ В ПАМЯТИ ---
# Теперь храним больше данных: {user_id: {'link': ..., 'price': ..., 'currency': ...}}
user_offers = {}

# 1. Команда /start
@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        f"Привет, {message.from_user.first_name}!\n"
        "Я бот для создания офферов на NFT.\n"
        "Нажми /create, чтобы создать оффер."
    )

# 2. Команда /create
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer(
        "🔗 Шаг 1. Пришлите ссылку на NFT (например, https://t.me/nft/PlushPepe-1348):\n\n"
        "⚠️ Ссылку нужно копировать через кнопку «Поделиться» в профиле Telegram."
    )
    await state.set_state(OfferStates.waiting_for_nft_link)

# 3. Обработка ссылки
@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()

    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return

    await state.update_data(nft_link=link)
    await message.answer("💰 Шаг 2. Введите цену (просто число, например: 8.888):")
    await state.set_state(OfferStates.waiting_for_price)

# 4. Обработка цены и выбор валюты
@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    price_text = message.text.strip().replace(',', '.')
    
    try:
        price = float(price_text)
    except ValueError:
        await message.answer("❌ Ошибка! Введите цену числом (например: 5 или 5.5)")
        return

    await state.update_data(price=price)
    
    # Кнопки выбора валюты
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💎 TON", callback_data="curr_TON"),
            InlineKeyboardButton(text="⭐ Stars", callback_data="curr_Stars")
        ]
    ])
    
    await message.answer("💱 Шаг 3. Выберите валюту для оплаты:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_currency)

# 5. Обработка выбора валюты и финальный вывод оффера
@dp.callback_query(OfferStates.waiting_for_currency, F.data.startswith("curr_"))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = callback.data.split("_")[1] # Получаем "TON" или "Stars"
    
    data = await state.get_data()
    nft_link = data.get('nft_link')
    price = data.get('price')
    
    user_id = callback.from_user.id
    
    # Сохраняем оффер в память (включая ID отправителя для профиля)
    user_offers[user_id] = {
        'link': nft_link, 
        'price': price, 
        'currency': currency,
        'creator_id': user_id
    }
    
    await state.clear()
    
    # Убираем кнопки выбора валюты из старого сообщения
    await callback.message.edit_text("✅ Валюта выбрана. Формирую оффер...")

    # Кнопки для готового оффера
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data="accept_offer"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data="decline_offer")]
    ])

    # Отправляем финальный оффер с картинкой
    await callback.message.answer(
        f"🎁 **Новый оффер!**\n\n"
        f"💰 **Цена:** {price} {currency}\n"
        f"🔗 **Предмет:**\n{nft_link}",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )

# 6. Обработка кнопки "Принять" (Перенаправление в профиль)
@dp.callback_query(F.data == "accept_offer")
async def accept_offer(callback: CallbackQuery):
    user_id = callback.from_user.id
    offer = user_offers.get(user_id)

    if not offer:
        await callback.answer("Оффер не найден или устарел.", show_alert=True)
        return

    creator_id = offer['creator_id']
    
    # Формируем ссылку на профиль создателя (отправителя)
    # Формат: tg://user?id=123456789 (работает внутри Telegram)
    creator_profile_link = f"tg://user?id={creator_id}"

    # Убираем старые кнопки
    await callback.message.edit_reply_markup(reply_markup=None)
    
    # Отправляем сообщение с инструкцией и ссылкой на профиль
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Перейти в профиль отправителя", url=creator_profile_link)]
    ])
    
    await callback.message.answer(
        f"✅ **Вы приняли оффер!**\n\n"
        f"Чтобы завершить сделку, перейдите в профиль отправителя и нажмите «Отправить подарок».\n"
        f"Ссылка на профиль: {creator_profile_link}",
        reply_markup=keyboard
    )
    await callback.answer("Оффер принят!")

# 7. Обработка кнопки "Отклонить"
@dp.callback_query(F.data == "decline_offer")
async def decline_offer(callback: CallbackQuery):
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer("❌ Вы отклонили оффер.")
    await callback.answer("Оффер отклонен")

# --- ЗАПУСК ---
async def main():
    print("Бот успешно запущен и слушает Telegram...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
