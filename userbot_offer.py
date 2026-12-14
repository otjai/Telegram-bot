import asyncio
import logging
import os
from telethon import TelegramClient

try:
    from python_socks.async_.asyncio import Proxy
    HAS_PROXY_LIB = True
except Exception:
    HAS_PROXY_LIB = False

logging.basicConfig(level=logging.INFO)

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
PROXY_URL = os.getenv("PROXY_URL", "").strip()
TARGET_CHAT = os.getenv("TARGET_CHAT", "").strip()
SESSION_NAME = os.getenv("SESSION_NAME", "offer_session")

if not API_ID or not API_HASH:
    raise ValueError("Не заданы API_ID или API_HASH в переменных окружения Railway.")
if not TARGET_CHAT:
    raise ValueError("Не задан TARGET_CHAT в переменных окружения Railway.")

client_kwargs = {}
if PROXY_URL:
    if not HAS_PROXY_LIB:
        raise ValueError("PROXY_URL задан, но библиотека python-socks не установлена. Добавь python-socks[asyncio] в requirements.txt.")
    client_kwargs["proxy"] = Proxy.from_url(PROXY_URL)

client = TelegramClient(SESSION_NAME, API_ID, API_HASH, **client_kwargs)

async def main():
    await client.start()
    print("Userbot запущен")
    print("Текущий аккаунт:", (await client.get_me()).username)

    await client.send_message(TARGET_CHAT, "Тест: userbot работает через Railway")
    print("Тестовое сообщение отправлено")

    await client.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
