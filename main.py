import asyncio
import logging
import os
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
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

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()

# --- ХРАНИЛИЩЕ ---
user_offers = {}

# 1. /start
@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer("Привет! Нажми /create, чтобы создать оффер.")

# 2. /create
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer("🔗 Пришлите ссылку на NFT (например, https://t.me/nft/PlushPepe-1348):")
    await state.set_state(OfferStates.waiting_for_nft_link)

# 3. Ссылка
@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return

    # Сохраняем название для красоты
    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    
    await message.answer(f"✅ NFT: {nft_name} сохранен.\n\n💰 Укажите сумму (например, 1500):")
    await state.set_state(OfferStates.waiting_for_price)

# 4. Цена
@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.strip().replace(',', '.'))
    except ValueError:
        await message.answer("❌ Ошибка! Введите цену числом (например, 676):")
        return

    await state.update_data(price=price)
    
    # Кнопки выбора валюты
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Stars ⭐", callback_data="curr_stars"),
            InlineKeyboardButton(text="Gram 💎", callback_data="curr_gram")
        ]
    ])
    
    await message.answer("💱 Выберите валюту:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_currency)

# 5. ВЫБОР ВАЛЮТЫ (Исправленный обработчик)
@dp.callback_query(F.data.in_({"curr_stars", "curr_gram"}))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    # Получаем валюту из callback_data
    currency = "Stars" if callback.data == "curr_stars" else "GRAM"
    
    data = await state.get_data()
    nft_link = data.get('nft_link')
    price = data.get('price')
    nft_name = data.get('nft_name')
    
    # Сохраняем оффер
    user_offers[callback.from_user.id] = {
        'link': nft_link, 
        'price': price, 
        'currency': currency,
        'name': nft_name,
        'creator_id': callback.from_user.id
    }
    
    # Сбрасываем состояние (чтобы кнопка не застряла)
    await state.clear()
    
    # Убираем кнопки выбора из старого сообщения
    await callback.message.edit_text("✅ Валюта выбрана. Формирую оффер...")

    # Кнопки готового оффера
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data="accept_offer"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data="decline_offer")]
    ])

    # Отправляем оффер
    await callback.message.answer(
        f"🎁 **Новый оффер!**\n\n"
        f"💰 **Цена:** {price} {currency}\n"
        f"🔗 **Предмет:**\n{nft_link}",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )
    await callback.answer() # Закрываем "часики" на кнопке

# 6. Принять
@dp.callback_query(F.data == "accept_offer")
async def accept_offer(callback: CallbackQuery):
    offer = user_offers.get(callback.from_user.id)
    if not offer:
        await callback.answer("Оффер не найден.", show_alert=True)
        return

    creator_id = offer['creator_id']
    creator_profile_link = f"tg://user?id={creator_id}"

    await callback.message.edit_reply_markup(reply_markup=None)
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Перейти в профиль отправителя", url=creator_profile_link)]
    ])
    
    await callback.message.answer(
        f"✅ **Вы приняли оффер!**\n\n"
        f"Перейдите в профиль отправителя и нажмите «Отправить подарок».",
        reply_markup=keyboard
    )
    await callback.answer("Оффер принят!")

# 7. Отклонить
@dp.callback_query(F.data == "decline_offer")
async def decline_offer(callback: CallbackQuery):
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer("❌ Оффер отклонен.")
    await callback.answer("Отклонено")

# --- ЗАПУСК ---
async def main():
    print("Бот запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
