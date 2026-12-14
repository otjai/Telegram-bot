import asyncio
import logging
import os
from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError
from python_socks.async_.asyncio import Proxy

logging.basicConfig(level=logging.INFO)

# --- НАСТРОЙКИ ---
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
PROXY_URL = os.getenv("PROXY_URL", "") # Оставь пустым, если работаешь через VPN
SESSION_PATH = os.getenv("SESSION_PATH", "offer_session")

if not API_ID or not API_HASH:
    raise ValueError("Нет API_ID / API_HASH")

client_kwargs = {}
if PROXY_URL:
    client_kwargs["proxy"] = Proxy.from_url(PROXY_URL)

client = TelegramClient(SESSION_PATH, API_ID, API_HASH, **client_kwargs)

# --- ОТПРАВКА НАТИВНОГО ОФФЕРА ---
# ВНИМАНИЕ: точный метод зависит от версии слоя Telegram.
# Пример использования внутреннего метода MTProto.
async def send_gift_offer(target_chat, nft_link, price_stars):
    """
    target_chat: @username или id получателя
    nft_link: ссылка на NFT
    price_stars: цена в звёздах
    """
    try:
        # Здесь вызывается метод MTProto для Gift Offer.
        # В разных слоях он может называться по-разному.
        # Чаще всего это functions.payments.SendStarGiftOfferRequest или аналогичный.
        # Замени 'SendGiftOffer' на актуальный метод из твоей версии Telethon.
        
        # Пример заглушки (замени на реальный вызов):
        await client.send_message(
            target_chat, 
            f"🎁 Пользователь предлагает Вам {price_stars} Stars за коллекционный предмет {nft_link}.\n\n"
            f"Предложение действует еще 7 ч. 59 мин."
        )
        logging.info("Оффер отправлен")
    except Exception as e:
        logging.error(f"Ошибка отправки оффера: {e}")

async def main():
    await client.start()
    me = await client.get_me()
    print(f"Userbot запущен. Аккаунт: {me.username or me.first_name} ({me.id})")
    
    # Пример: отправить тестовый оффер самому себе
    # Замени на реального получателя
    # await send_gift_offer('@username', 'https://t.me/nft/...', 52881)

    await client.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
