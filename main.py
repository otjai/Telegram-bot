import asyncio
import logging
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

# --- НАСТРОЙКИ ---
BOT_TOKEN = "ВАШ_ТОКЕН_БОТА_ЗДЕСЬ"  # Замените на токен от @BotFather
SELLER_USERNAME = "maybe_cake_arisha" # Никнейм продавца (без @)

# Настройка логирования
logging.basicConfig(level=logging.INFO)

# Инициализация
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- КЛАВИАТУРЫ ---
def get_offer_keyboard():
    """Клавиатура для начального оффера"""
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Принять", callback_data="accept_offer")
    builder.button(text="❌ Отклонить", callback_data="decline_offer")
    builder.adjust(2) # Кнопки в один ряд
    return builder.as_markup()

def get_profile_keyboard():
    """Клавиатура с ссылкой на профиль после принятия"""
    builder = InlineKeyboardBuilder()
    # Ссылка ведет прямо в профиль продавца
    builder.button(
        text="👤 Перейти в профиль продавца", 
        url=f"https://t.me/{SELLER_USERNAME}"
    )
    return builder.as_markup()

# --- ОБРАБОТЧИКИ ---

@dp.message(CommandStart())
async def cmd_start(message: Message):
    """Команда /start для теста"""
    await message.answer(
        "Привет! Это тестовый бот для демонстрации офферов.\n"
        "Нажми на кнопку ниже, чтобы увидеть, как работает оффер.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📩 Получить тестовый оффер", callback_data="send_test_offer")]
        ])
    )

@dp.callback_query(F.data == "send_test_offer")
async def send_test_offer(callback: CallbackQuery):
    """Отправляем сообщение с оффером (имитация)"""
    text = (
        "💎 **8.887 Gram** за ваш уникальный подарок\n\n"
        "🔗 Ссылка на подарок:\n"
        "https://t.me/nft/LowRider-14689\n\n"
        "**Telegram**\n"
        "Low Rider #14689\n\n"
        "⚠️ Это тестовое предложение."
    )
    await callback.message.answer(text, reply_markup=get_offer_keyboard(), parse_mode="Markdown")
    await callback.answer()

@dp.callback_query(F.data == "accept_offer")
async def accept_offer_handler(callback: CallbackQuery):
    """Обработка кнопки 'Принять'"""
    await callback.answer() # Убираем часики загрузки

    # Текст инструкции, который ЗАМЕНИТ текст оффера
    instruction_text = (
        "✅ **Оффер принят!**\n\n"
        "⚠️ **Чтобы вас не обманули, следуйте правилам:**\n\n"
        "1️⃣ Внимательно смотрите на цены.\n"
        "2️⃣ Проверяйте профиль отправителя.\n"
        "3️⃣ Для крупных сделок используйте гаранта.\n\n"
        "👇 Если вы уверены в сделке, перейдите в профиль продавца "
        "и нажмите «Отправить подарок»."
    )

    # РЕДАКТИРУЕМ ИСХОДНОЕ СООБЩЕНИЕ (а не отправляем новое)
    await callback.message.edit_text(
        text=instruction_text,
        reply_markup=get_profile_keyboard(),
        parse_mode="Markdown"
    )

@dp.callback_query(F.data == "decline_offer")
async def decline_offer_handler(callback: CallbackQuery):
    """Обработка кнопки 'Отклонить'"""
    # Всплывающее уведомление об отказе
    await callback.answer("Вы отклонили предложение.", show_alert=True)
    
    # РЕДАКТИРУЕМ ИСХОДНОЕ СООБЩЕНИЕ, убирая кнопки
    await callback.message.edit_text(
        text="❌ Вы отклонили это предложение.\nОффер закрыт.",
        reply_markup=None
    )

# --- ЗАПУСК ---
async def main():
    print("Бот запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
