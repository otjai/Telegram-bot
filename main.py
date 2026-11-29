import asyncio
import logging
import os
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, InlineKeyboardMarkup, InlineKeyboardButton, 
                           CallbackQuery, InlineQueryResultArticle, InputTextMessageContent)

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
    await message.answer("🔗 Шаг 1. Пришлите ссылку на NFT:")
    await state.set_state(OfferStates.waiting_for_nft_link)

# 3. Обработка ссылки
@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ошибка! Отправьте ссылку формата: https://t.me/nft/Название-Номер")
        return

    await state.update_data(nft_link=link)
    await message.answer("💰 Шаг 2. Введите цену (просто число):")
    await state.set_state(OfferStates.waiting_for_price)

# 4. Обработка цены
@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.strip().replace(',', '.'))
    except ValueError:
        await message.answer("❌ Ошибка! Введите цену числом.")
        return

    await state.update_data(price=price)
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💎 GRAM", callback_data="curr_GRAM"),
            InlineKeyboardButton(text="⭐ Stars", callback_data="curr_Stars")
        ]
    ])
    
    await message.answer("💱 Шаг 3. Выберите валюту:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_currency)

# 5. Выбор валюты и создание оффера
@dp.callback_query(OfferStates.waiting_for_currency, F.data.startswith("curr_"))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = callback.data.split("_")[1]
    data = await state.get_data()
    nft_link, price = data.get('nft_link'), data.get('price')
    
    # Сохраняем данные
    user_offers[callback.from_user.id] = {
        'link': nft_link, 'price': price, 'currency': currency, 'creator_id': callback.from_user.id
    }
    
    await state.clear()
    await callback.message.edit_text("✅ Валюта выбрана. Оффер готов!")

    # --- ВАЖНОЕ ИЗМЕНЕНИЕ: Кнопка "Поделиться" для отправки другу ---
    # Ссылка, которая откроется при нажатии "Поделиться". 
    # В данном случае это ссылка на бота, чтобы друг зашел и увидел оффер.
    share_url = f"https://t.me/{(await bot.get_me()).username}?start=offer_{callback.from_user.id}"
    
    share_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📤 Отправить оффер другу", url=f"https://t.me/share/url?url={share_url}&text=Оффер на {nft_link} за {price} {currency}")],
        [InlineKeyboardButton(text="👀 Посмотреть оффер", callback_data="view_offer")]
    ])

    await callback.message.answer(
        f"🎁 **Оффер готов!**\n\n"
        f"💰 **Цена:** {price} {currency}\n"
        f"🔗 **Предмет:**\n{nft_link}\n\n"
        f"👇 Нажмите на кнопку ниже, чтобы отправить его другу.",
        reply_markup=share_keyboard,
        parse_mode="Markdown"
    )

# 6. Просмотр оффера (если нажали "Посмотреть")
@dp.callback_query(F.data == "view_offer")
async def view_offer(callback: CallbackQuery):
    offer = user_offers.get(callback.from_user.id)
    if not offer:
        await callback.answer("Оффер не найден.", show_alert=True)
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", callback_data="accept_offer"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data="decline_offer")]
    ])

    await callback.message.answer(
        f"🎁 **Ваш оффер:**\n💰 Цена: {offer['price']} {offer['currency']}\n\n{offer['link']}",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )

# 7. Принятие оффера (переход в профиль)
@dp.callback_query(F.data == "accept_offer")
async def accept_offer(callback: CallbackQuery):
    # Ищем оффер по ID создателя (если друг перешел по ссылке, его ID будет другим)
    # В реальном боте здесь нужно сопоставлять ID оффера, а не ID пользователя. 
    # Для теста берем последний созданный оффер из памяти.
    
    # Находим любой оффер (для теста)
    offer = next(iter(user_offers.values())) if user_offers else None
    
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
        f"✅ **Оффер принят!**\n\n"
        f"Перейдите в профиль отправителя, чтобы отправить подарок.",
        reply_markup=keyboard
    )
    await callback.answer("Принято!")

# 8. Отклонение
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
