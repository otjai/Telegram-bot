import asyncio
import logging
import aiosqlite
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

# --- НАСТРОЙКИ ---
BOT_TOKEN = "ВАШ_ТОКЕН_ЗДЕСЬ"
DB_NAME = "offers.db"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()

# --- БАЗА ДАННЫХ ---
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                creator_id INTEGER,
                nft_link TEXT,
                status TEXT DEFAULT 'active'
            )
        """)
        await db.commit()

# --- КОМАНДЫ ---
@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        f"Привет, {message.from_user.first_name}!\n"
        "Это бот для создания офферов на NFT.\n"
        "Нажми /create, чтобы создать оффер."
    )

@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer(
        "🔗 Пришлите ссылку на NFT"
        "⚠️ Ссылку нужно копировать через кнопку «Поделиться» в профиле Telegram."
    )
    await state.set_state(OfferStates.waiting_for_nft_link)

# --- ОБРАБОТКА ССЫЛКИ (ВАША ИДЕЯ) ---
@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()

    # Проверка, что это ссылка Telegram NFT
    if not link.startswith("https://t.me/nft/"):
        await message.answer(
            "❌ Ошибка! Это не ссылка на Telegram NFT.\n"
            "Пожалуйста, отправьте ссылку формата: https://t.me/nft/Название-Номер"
        )
        return

    # Сохраняем в БД
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "INSERT INTO offers (creator_id, nft_link) VALUES (?, ?)",
            (message.from_user.id, link)
        )
        await db.commit()
        offer_id = cursor.lastrowid

    await state.clear()

    # Создаем кнопку для отправки оффера
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📤 Отправить оффер", callback_data=f"send_offer_{offer_id}")]
    ])

    # Отправляем сообщение со ссылкой. Telegram САМ развернет картинку.
    await message.answer(
        f"✅ **Оффер #{offer_id} создан!**\n"
        f"Вот как он будет выглядеть:\n\n"
        f"{link}",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )

# --- ОТПРАВКА ОФФЕРА (ИМИТАЦИЯ) ---
@dp.callback_query(F.data.startswith("send_offer_"))
async def send_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_")[-1]

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT nft_link FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()

    if not row:
        await callback.answer("Оффер не найден!", show_alert=True)
        return

    nft_link = row[0]

    # Отправляем ссылку. Благодаря тому, что это ссылка t.me/nft/..., 
    # Telegram автоматически сгенерирует карточку с картинкой и кнопкой "Показать подарок"
    await callback.message.answer(
        f"🎁 **Вам отправлен оффер!**\n\n"
        f"{nft_link}",
        parse_mode="Markdown"
    )
    await callback.answer("Оффер отправлен!")

# --- ЗАПУСК ---
async def main():
    await init_db()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
