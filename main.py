import asyncio
import logging
import sqlite3
import os
import re
import requests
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
    InlineQueryResultPhoto, 
    InputTextMessageContent
)

# --- НАСТРОЙКИ ---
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
            currency TEXT,
            image_url TEXT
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
        "Напиши в чате с другом: `@Offers_official_nft_bot 1` (где 1 — номер оффера), "
        "и выбери появившуюся карточку."
    )
    await message.answer(text, parse_mode="Markdown")

# --- СОЗДАНИЕ ОФФЕРА (/create) ---
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer("🔗 Пришлите ссылку на NFT ")
    await state.set_state(OfferCreate.waiting_link)

@dp.message(OfferCreate.waiting_link)
async def process_link(message: Message, state: FSMContext):
    link = message.text
    if not link.startswith("http"):
        await message.answer("❌ Пожалуйста, отправьте корректную ссылку (начинающуюся с http).")
        return
    
    nft_raw = link.split("/")[-1] 
    nft_name = nft_raw.split("-")[0] if "-" in nft_raw else nft_raw

    await message.answer("⏳ Загружаю данные об NFT...")
    image_url = ""
    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        response = requests.get(link, headers=headers, timeout=5)
        match = re.search(r'<meta property="og:image" content="(.*?)"', response.text)
        if match:
            image_url = match.group(1)
    except Exception as e:
        print(f"Ошибка парсинга: {e}")

    if not image_url:
        image_url = "https://cdn-icons-png.flaticon.com/512/4213/4213179.png"

    await state.update_data(nft_name=nft_name, image_url=image_url)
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

@dp.callback_query(F.data.startswith("currency_"))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    current_state = await state.get_state()
    if current_state != OfferCreate.waiting_currency.state:
        await callback.answer("⚠️ Сессия устарела. Начните заново с /create", show_alert=True)
        return

    currency = "stars⭐" if callback.data == "currency_stars" else "gram💎"
    data = await state.get_data()
    
    creator_id = callback.from_user.id
    username_raw = callback.from_user.username
    creator_username_text = f"@{username_raw}" if username_raw else callback.from_user.first_name
    creator_username_db = username_raw if username_raw else ""
    
    image_url = data.get('image_url', 'https://cdn-icons-png.flaticon.com/512/4213/4213179.png')

    conn = sqlite3.connect("offers.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO offers (creator_id, creator_username, nft_name, amount, currency, image_url) VALUES (?, ?, ?, ?, ?, ?)",
        (creator_id, creator_username_db, data.get('nft_name'), data.get('amount'), currency, image_url)
    )
    conn.commit()
    offer_id = cursor.lastrowid
    conn.close()

    await callback.message.edit_text(
        f"✅ **Оффер #{offer_id} создан!**\n\n"
        f"Чтобы отправить его другу, напиши в чате с ним:\n"
        f"`@имя_твоего_бота {offer_id}`\n\n"
        f"Или нажми на кнопку ниже, чтобы отправить в этот чат для проверки.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🧪 Проверить здесь", switch_inline_query=str(offer_id))]
        ])
    )
    await state.clear()
    await callback.answer("Валюта выбрана!")

# --- ИНЛАЙН-РЕЖИМ ---
@dp.inline_query()
async def inline_offer_handler(inline_query: InlineQuery):
    query = inline_query.query.strip()
    
    if not query.isdigit():
        return 

    offer_id = query

    conn = sqlite3.connect("offers.db")
    cursor = conn.cursor()
    cursor.execute("SELECT creator_id, creator_username, nft_name, amount, currency, image_url FROM offers WHERE id = ?", (offer_id,))
    offer = cursor.fetchone()
    conn.close()

    if not offer:
        return

    creator_id, creator_username, nft_name, amount, currency, image_url = offer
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
        [
            InlineKeyboardButton(text="✅ Принять", url=accept_url), 
            InlineKeyboardButton(text="❌ Отказать", callback_data=f"decline_{offer_id}")
        ]
    ])

    result = InlineQueryResultPhoto(
        id=str(offer_id),
        photo_url=image_url,
        thumbnail_url=image_url,
        title=f"Оффер #{offer_id} — {nft_name}",
        description=f"{display_name} предлагает {amount} {currency}",
        caption=text,
        parse_mode="Markdown",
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
