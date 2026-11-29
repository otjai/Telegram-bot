import asyncio
import os
from aiogram import Bot, Dispatcher
from aiogram.types import InlineQuery, InlineQueryResultArticle, InputTextMessageContent, InlineKeyboardMarkup, InlineKeyboardButton

BOT_TOKEN = os.getenv("BOT_TOKEN")
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

@dp.inline_query()
async def test_inline(inline_query: InlineQuery):
    print(f"ПОЛУЧЕН ЗАПРОС: '{inline_query.query}'") # Вы увидите это в консоли
    
    # Создаем карточку ВСЕГДА, на любой запрос
    result = InlineQueryResultArticle(
        id="1",
        title="✅ РАБОТАЕТ!",
        description=f"Ваш запрос: {inline_query.query}",
        input_message_content=InputTextMessageContent(message_text="Тест прошел!"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Кнопка", callback_data="test")]])
    )
    await inline_query.answer([result], cache_time=0, is_personal=True)

async def main():
    print("Бот запущен. Жду запросы...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
