import asyncio
import logging
import os
import re
import aiosqlite
from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError
from telethon.tl import functions, types
from telethon.tl.types import (
    InputMediaGiftItem,
    InputUser,
    InputPeerUser,
    DataJSON
)

logging.basicConfig(level=logging.INFO)

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
SESSION_PATH = os.getenv("SESSION_PATH", "offer_session")
DB_NAME = "data/offers.db"

if not API_ID or not API_HASH:
    raise ValueError("API_ID / API_HASH не заданы.")

client = TelegramClient(SESSION_PATH, API_ID, API_HASH)

# --- ОТПРАВКА НАТИВНОГО ОФФЕРА ---
async def send_native_offer(offer_id: int, target_chat: str):
    """
    Отправляет нативный Gift Offer в чат target_chat по данным оффера из БД.
    """
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT creator_id, nft_link, nft_name, price, currency, expires_at FROM offers WHERE id = ?",
            (offer_id,)
        )
        row = await cur.fetchone()

    if not row:
        logging.error(f"Оффер {offer_id} не найден")
        return

    creator_id, nft_link, nft_name, price, currency, expires_at = row

    # Парсим слаг NFT из ссылки: https://t.me/nft/SnoopDogg-232260
    m = re.search(r'/nft/([A-Za-z0-9_-]+)', nft_link)
    if not m:
        logging.error(f"Не удалось распарсить NFT из {nft_link}")
        return

    nft_slug = m.group(1)
    # Формируем объект подарка
    gift = types.InputMediaGiftItem(
        slug=nft_slug,
        document_id=0, # подтянется по слагу
    )

    try:
        # Внутренний MTProto-запрос Gift Offer
        # Название метода может отличаться в зависимости от слоя Telegram
        res = await client(functions.messages.SendGiftOfferRequest(
            peer=target_chat,
            gift=gift,
            stars=int(price),
            random_id=int.from_bytes(os.urandom(8), 'big')
        ))
        logging.info(f"Нативный оффер отправлен: {res}")
    except AttributeError:
        logging.error("Метод SendGiftOfferRequest отсутствует в текущей версии Telethon. Обнови Telethon до latest.")
    except Exception as e:
        logging.error(f"Ошибка отправки нативного оффера: {e}")

# --- ПЕРЕХВАТ КОМАНДЫ /offer_XX В БОТЕ-ЧАТЕ ---
@client.on(events.NewMessage(pattern=r'^/offer_(\d+)$'))
async def handler_offer(event):
    offer_id = int(event.pattern_match.group(1))
    # отправляем нативный оффер в этот же чат
    await send_native_offer(offer_id, event.chat_id)
    # удаляем сообщение с командой
    try:
        await event.delete()
    except Exception:
        pass

async def main():
    await client.start()
    me = await client.get_me()
    logging.info(f"Userbot запущен: {me.username or me.first_name} ({me.id})")
    await client.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
