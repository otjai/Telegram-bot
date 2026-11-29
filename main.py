import asyncio
import logging
import os
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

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

# --- ХРАНИЛИЩЕ В ПАМЯТИ ---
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

    # Сохраняем ссылку во временное хранилище
    await state.update_data(nft_link=link)
    
    await message.answer("💰 Шаг 2. Введите цену в TON (просто число, например: 5.5):")
    await state.set_state(OfferStates.waiting_for_price)

# 4. Обработка цены и создание оффера
@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    price_text = message.text.strip().replace(',', '.')
    
    try:
        price = float(price_text)
    except ValueError:
        await message.answer("❌ Ошибка! Введите цену числом (например: 5 или 5.5)")
        return

    # Получаем сохраненную ссылку
    data = await state.get_data()
    nft_link = data.get('nft_link')
    
    user_id = message.from_user.id
    user_offers[user_id] = {'link': nft_link, 'price': price}
    
    await state.clear()

    # Кнопки для оффера
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data="accept_offer"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data="decline_offer")]
    ])

    # Отправляем оффер с ценой, ссылкой и кнопками
    # Ссылка автоматически развернется в карточку с картинкой!
    await message.answer(
        f"🎁 **Новый оффер!**\n\n"
        f"💰 **Цена:** {price} TON\n"
        f"🔗 **Предмет:**\n{nft_link}",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )

# 5. Обработка кнопок "Принять / Отклонить"
@dp.callback_query(F.data.in_({"accept_offer", "decline_offer"}))
async def handle_offer_buttons(callback: CallbackQuery):
    action = "Принят" if callback.data == "accept_offer" else "Отклонен"
    
    # Убираем кнопки после нажатия, чтобы не нажимали дважды
    await callback.message.edit_reply_markup(reply_markup=None)
    
    await callback.message.answer(f"Статус оффера: **{action}** ✅")
    await callback.answer(f"Вы {action.lower()}и оффер!")

# --- ЗАПУСК ---
async def main():
    print("Бот успешно запущен и слушает Telegram...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
