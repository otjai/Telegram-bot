import asyncio
import logging
import sqlite3
import os
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.types import (
    Message, 
    InlineKeyboardMarkup, 
    InlineKeyboardButton, 
    CallbackQuery, 
    InlineQuery, 
    InlineQueryResultArticle, 
    InputTextMessageContent
)

# --- НАСТРОЙКИ ---
# Бот ищет токен в переменных окружения (для хостинга). 
# Если не находит, берет токен из кавычек (для локального запуска).
BOT_TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_СЮДА_ТОКЕН")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- БАЗА ДАННЫХ ---
def init_db():
    conn = sqlite3.connect("offers.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, 
            creator_id INTEGER, 
            creator_username TEXT, 
            nft_name TEXT, 
            amount TEXT, 
            currency TEXT
        )
    """)
    conn.commit()
    conn.close()

init_db()

# --- СОСТОЯНИЯ ---
class OfferCreate(StatesGroup):
    waiting_link = State()
    waiting_amount = State()
    waiting_currency = State()

# --- КОМАНДА /START ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    text = (
        "👋 Привет! Я бот для создания NFT-офферов.\n\n"
        "📜 **Доступные команды:**\n"
        "🔹 /create — создать новый оффер\n\n"
        "💡 **Как отправить оффер мамонту:**\n"
        "Напиши в чате с мамонтом: `@Offers_official_nft_bot 1` (где 1 — номер оффера), "
        "и выбери появившуюся карточку."
    )
    await message.answer(text, parse_mode="Markdown")

# --- СОЗДАНИЕ ОФФЕРА (/create) ---
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer("🔗 Пришлите ссылку на NFT (например, https://t.me/nft/PlushPepe-1348):")
    await state.set_state(OfferCreate.waiting_link)

@dp.message(OfferCreate.waiting_link)
async def process_link(message: Message, state: FSMContext):
    link = message.text
    if not link.startswith("http"):
        await message.answer("❌ Пожалуйста, отправьте корректную ссылку (начинающуюся с http).")
        return
    
    nft_raw = link.split("/")[-1] 
    nft_name = nft_raw.split("-")[0] if "-" in nft_raw else nft_raw

    await state.update_data(nft_name=nft_name)
    await message.answer(f"✅ NFT: *{nft_name}* сохранен.\n\n💰 Укажите сумму (например, 1500):", parse_mode="Markdown")
    await state.set_state(OfferCreate.waiting_amount)

@dp.message(OfferCreate.waiting_amount)
async def process_amount(message: Message, state: FSMContext):
    amount = message.text
    if not amount.isdigit():
        await message.answer("❌ Пожалуйста, введите сумму цифрами (например, 1500).")
        return
    
    await state.update_data(amount=amount)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Stars ⭐", callback_data="currency_stars"), 
            InlineKeyboardButton(text="Gram 💎", callback_data="currency_gram")
        ]
    ])
    await message.answer("💱 Выберите валюту:", reply_markup=keyboard)
    await state.set_state(OfferCreate.waiting_currency)

@dp.callback_query(OfferCreate.waiting_currency, F.data.startswith("currency_"))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = "stars⭐" if callback.data == "currency_stars" else "gram💎"
    data = await state.get_data()
    
    creator_id = callback.from_user.id
    username_raw = callback.from_user.username
    creator_username_text = f"@{username_raw}" if username_raw else callback.from_user.first_name
    creator_username_db = username_raw if username_raw else ""

    conn = sqlite3.connect("offers.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO offers (creator_id, creator_username, nft_name, amount, currency) VALUES (?, ?, ?, ?, ?)",
        (creator_id, creator_username_db, data.get('nft_name'), data.get('amount'), currency)
    )
    conn.commit()
    offer_id = cursor.lastrowid
    conn.close()

    await callback.message.edit_text(
        f"✅ **Оффер #{offer_id} создан!**\n\n"
        f"Чтобы отправить его мамонту, напишите в чате с ним:\n"
        f"`@Offers_official_nft_bot {offer_id}`\n\n"
        f"Или нажмите на кнопку ниже, чтобы отправить в этот чат для проверки.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🧪 Проверить здесь", switch_inline_query=str(offer_id))]
        ])
    )
    await state.clear()
    await callback.answer()

# --- ИНЛАЙН-РЕЖИМ ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    query = inline_query.query.strip()
    
    if not query.isdigit():
        return 

    offer_id = query

    conn = sqlite3.connect("offers.db")
    cursor = conn.cursor()
    cursor.execute("SELECT creator_id, creator_username, nft_name, amount, currency FROM offers WHERE id = ?", (offer_id,))
    offer = cursor.fetchone()
    conn.close()

    if not offer:
        return

    creator_id, creator_username, nft_name, amount, currency = offer
    display_name = f"@{creator_username}" if creator_username else "Пользователь"

    text = (
        f"🎁 {display_name} предлагает вам {amount} {currency}\n\n"
        f"📦 Тип: {nft_name}\n\n"
        f"Нажмите кнопку, чтобы принять или отклонить."
    )

    if creator_username:
        accept_url = f"tg://resolve?domain={creator_username}&appname=gift"
    else:
        accept_url = f"tg://user?id={creator_id}"

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Принять", url=accept_url)], 
        [InlineKeyboardButton(text="❌ Отказать", callback_data=f"decline_{offer_id}")]
    ])

    result = InlineQueryResultArticle(
        id=str(offer_id),
        title=f"Оффер #{offer_id} — {nft_name}",
        description=f"{display_name} предлагает {amount} {currency}",
        input_message_content=InputTextMessageContent(
            message_text=text,
            parse_mode="Markdown"
        ),
        reply_markup=keyboard
    )

    await inline_query.answer(results=[result], cache_time=1)

# --- КНОПКА ОТКАЗАТЬ ---
@dp.callback_query(F.data.startswith("decline_"))
async def process_decline(callback: CallbackQuery):
    await callback.answer("Вы отказались от оффера.", show_alert=True)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.reply("❌ Вы отказались от оффера.")

# --- ЗАПУСК ---
async def main():
    print("Бот запущен и готов к работе!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
