import asyncio
import logging
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

# --- НАСТРОЙКИ ---
BOT_TOKEN = "ВАШ_ТОКЕН_ЗДЕСЬ"  # Вставьте ваш токен

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- СОСТОЯНИЯ ---
class OfferStates(StatesGroup):
    waiting_for_nft_link = State()

# --- ХРАНИЛИЩЕ В ПАМЯТИ (вместо базы данных) ---
# Здесь будут храниться ссылки: {user_id: "ссылка"}
user_nft_links = {}

# 1. Команда /start
@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        f"Привет, {message.from_user.first_name}!\n"
        "Я бот для создания офферов на NFT.\n"
        "Нажми /create, чтобы создать оффер."
    )

# 2. Команда /create - просим ссылку
@dp.message(Command("create"))
async def cmd_create(message: Message, state: FSMContext):
    await message.answer(
        "🔗 Пришлите ссылку на NFT (например, https://t.me/nft/PlushPepe-1348):\n\n"
        "⚠️ Ссылку нужно копировать через кнопку «Поделиться» в профиле Telegram."
    )
    await state.set_state(OfferStates.waiting_for_nft_link)

# 3. Обработка ссылки (Ваша мысль)
@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link(message: Message, state: FSMContext):
    link = message.text.strip()

    # Проверяем, что это ссылка Telegram NFT
    if not link.startswith("https://t.me/nft/"):
        await message.answer(
            "❌ Ошибка! Это не ссылка на Telegram NFT.\n"
            "Пожалуйста, отправьте ссылку формата: https://t.me/nft/Название-Номер"
        )
        return

    # Сохраняем ссылку в памяти (словаре)
    user_id = message.from_user.id
    user_nft_links[user_id] = link

    await state.clear()

    # Создаем кнопку для имитации отправки
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📤 Проверить, как выглядит оффер", callback_data="send_offer")]
    ])

    # Отправляем сообщение со ссылкой. Telegram САМ сделает превью с картинкой.
    await message.answer(
        f"✅ **Оффер сформирован!**\n"
        f"Вот как он будет выглядеть у получателя:\n\n"
        f"{link}",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )

# 4. Отправка оффера (Имитация)
@dp.callback_query(F.data == "send_offer")
async def send_offer(callback: CallbackQuery):
    user_id = callback.from_user.id
    link = user_nft_links.get(user_id)

    if not link:
        await callback.answer("Ссылка не найдена. Создайте оффер заново.", show_alert=True)
        return

    # Отправляем ссылку. Благодаря тому, что это ссылка t.me/nft/..., 
    # Telegram автоматически сгенерирует карточку с картинкой.
    await callback.message.answer(
        f"🎁 **Вам отправлен оффер!**\n\n"
        f"{link}",
        parse_mode="Markdown"
    )
    await callback.answer("Оффер отправлен!")

# --- ЗАПУСК ---
async def main():
    print("Бот запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
