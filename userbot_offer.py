import asyncio
import logging
import os
import re
import aiosqlite
from telethon import TelegramClient, events
from telethon.tl import functions, types

logging.basicConfig(level=logging.INFO)

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
SESSION_PATH = os.getenv("SESSION_PATH", "offer_session")
DB_NAME = "data/offers.db"

if not API_ID or not API_HASH:
    raise ValueError("API_ID / API_HASH не заданы.")

client = TelegramClient(SESSION_PATH, API_ID, API_HASH)

async def send_native_offer(offer_id: int, target_chat):
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "SELECT nft_link, nft_name, price, currency, expires_at FROM offers WHERE id = ?",
            (offer_id,)
        )
        row = await cur.fetchone()

    if not row:
        logging.error(f"Оффер {offer_id} не найден в БД")
        return

    nft_link, nft_name, price, currency, expires_at = row

    # В публичном Telethon API Gift Offer пока нет (или сильно зависит от слоя).
    # Пробуем найти подходящий метод динамически и вызвать его.
    method = None
    for name in dir(functions.messages):
        if "Gift" in name and ("Offer" in name or "Send" in name):
            method = getattr(functions.messages, name)
            logging.info(f"Найден метод: {name}")
            break

    if method is None:
        logging.warning("В текущей версии Telethon нет метода для Gift Offer. Публичный API его не предоставляет.")
        await client.send_message(
            target_chat,
            f"🎁 Оффер #{offer_id}: {price} {currency} за {nft_name}\n"
            f"NFT: {nft_link}\n"
            f"(нативный Gift Offer недоступен в этой версии Telethon)"
        )
        return

    try:
        # Здесь аргументы зависят от версии метода.
        # Это заготовка — смотри лог выше, там будет имя метода.
        logging.info(f"Пытаюсь вызвать {method.__name__}")
        # await client(method(...))
        await client.send_message(
            target_chat,
            f"🎁 Оффер #{offer_id}: {price} {currency} за {nft_name}\nNFT: {nft_link}"
        )
    except Exception as e:
        logging.error(f"Ошибка вызова {method.__name__}: {e}")

@client.on(events.NewMessage(pattern=r'^/offer_(\d+)$'))
async def handler_offer(event):
    offer_id = int(event.pattern_match.group(1))
    await send_native_offer(offer_id, event.chat_id)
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
