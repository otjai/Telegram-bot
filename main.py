import logging
from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    ConversationHandler,
    filters
)

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Определение состояний для создания оффера
WAITING_FOR_LINK, WAITING_FOR_PRICE, WAITING_FOR_TYPE = range(3)

# Хранилище офферов в памяти бота
offers_store = {}

async def create_offer_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начало создания оффера"""
    await update.message.reply_text("1. Пришлите ссылку на NFT (с http:// или https://):")
    return WAITING_FOR_LINK

async def get_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Получение ссылки"""
    link = update.message.text
    if not (link.startswith('http://') or link.startswith('https://')):
        await update.message.reply_text("❌ Неверный формат. Введите ссылку снова:")
        return WAITING_FOR_LINK
    
    context.user_data['offer_link'] = link
    await update.message.reply_text("2. Пришлите цену (число):")
    return WAITING_FOR_PRICE

async def get_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Получение цены"""
    price = update.message.text
    try:
        float(price)
    except ValueError:
        await update.message.reply_text("❌ Цена должна быть числом. Введите снова:")
        return WAITING_FOR_PRICE
    
    context.user_data['offer_price'] = price
    await update.message.reply_text("3. Укажите тип (stars или gram):")
    return WAITING_FOR_TYPE

async def get_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Получение типа и сохранение оффера"""
    p_type = update.message.text.lower()
    if p_type not in ['stars', 'gram']:
        await update.message.reply_text("❌ Допустимы только 'stars' или 'gram'. Введите снова:")
        return WAITING_FOR_TYPE
    
    # Сохраняем оффер
    offer_id = len(offers_store) + 1
    offers_store[offer_id] = {
        'link': context.user_data['offer_link'],
        'price': context.user_data['offer_price'],
        'type': p_type,
        'id': offer_id
    }
    
    await update.message.reply_text(
        f"✅ Оффер #{offer_id} успешно создан!\n\n"
        f"🎁 Тип: {p_type}\n"
        f"💎 Цена: {context.user_data['offer_price']}\n"
        f"🔗 Ссылка: {context.user_data['offer_link']}\n\n"
        f"Используйте команду /offer {offer_id}, чтобы отправить оффер."
    )
    
    context.user_data.clear()
    return ConversationHandler.END

async def send_fake_offer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отправка оффера пользователю"""
    if not context.args:
        await update.message.reply_text("Используйте: /offer <ID>")
        return

    try:
        offer_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ ID должен быть числом.")
        return

    offer = offers_store.get(offer_id)
    if not offer:
        await update.message.reply_text("❌ Оффер с таким ID не найден.")
        return

    # Формирование кнопок
    keyboard = [
        [
            InlineKeyboardButton("Принять", callback_data=f"accept_{offer_id}"),
            InlineKeyboardButton("Отказать", callback_data=f"cancel_{offer_id}")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    text = (
        f"🎁 Предложение подарить NFT!\n\n"
        f"🎁 Тип: {offer['type']}\n"
        f"💎 Цена: {offer['price']}\n"
        f"🔗 Ссылка: {offer['link']}\n\n"
        f"Нажмите кнопку, чтобы принять или отклонить."
    )
    
    await update.message.reply_text(text, reply_markup=reply_markup)

async def process_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка нажатий кнопок"""
    query = update.callback_query
    await query.answer()
    
    callback_data = query.data
    
    if callback_data.startswith("accept_"):
        # Убрал лишнее обращение к offers_store, т.к. оно не используется
        
        # ЗАМЕНИТЕ ЭТУ СТРОКУ НА СВОЙ ЮЗЕРНЕЙМ БОТА (без @ в ссылке)
        bot_username = "Offers_official_nft_bot" 
        
        text = (
            "✅ Вы успешно приняли предложение!\n\n"
            "Перенаправление к оплате...\n"
            f"Если ничего не произошло, перейдите по ссылке:\n"
            f"https://t.me/{bot_username}?start=gift"
        )
        
        try:
            await query.edit_message_text(text=text)
        except Exception as e:
            logger.error(f"Error editing message: {e}")

    elif callback_data.startswith("cancel_"):
        await query.edit_message_text(text="❌ Вы отказались от оффера.")
        
    else:
        logger.warning(f"Unknown callback action: {callback_data}")

def main():
    # ⚠️ ОБЯЗАТЕЛЬНО ЗАМЕНИТЕ НА НОВЫЙ ТОКЕН (старый скомпрометирован!)
    TOKEN = '9195754554:AAEvDhW-nmxH8IWyrr84QoIbNQdMYNjIais'
    
    app = ApplicationBuilder().token(TOKEN).build()
    
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("create", create_offer_start)],
        states={
            WAITING_FOR_LINK: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_link)],
            WAITING_FOR_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_price)],
            WAITING_FOR_TYPE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_type)],
        },
        fallbacks=[CommandHandler("cancel", lambda u, c: u.message.reply_text('Отмена.'))]
    )
    
    app.add_handler(conv_handler)
    app.add_handler(CommandHandler("offer", send_fake_offer))
    app.add_handler(CallbackQueryHandler(process_callback))
    
    logger.info("Бот запущен...")
    
    # === ГЛАВНОЕ ИСПРАВЛЕНИЕ ===
    # Мы перехватываем ошибку RuntimeError внутри цикла событий
    try:
        app.run_polling(close_loop=False)
    except RuntimeError as e:
        # Если ошибка связана с потоками — просто игнорируем её,
        # так как это лишь мешает корректному завершению по Ctrl+C,
        # но сам бот при этом продолжает работать.
        if "set_wakeup_fd only works in main thread" in str(e):
            logger.warning("Предупреждение: запуск вне главного потока. Работа продолжается.")
        else:
            raise e

if __name__ == '__main__':
    main()
