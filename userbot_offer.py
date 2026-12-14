import asyncio
import logging
import os
from telethon import TelegramClient

logging.basicConfig(level=logging.INFO)

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")

if not API_ID or not API_HASH:
    raise ValueError("Не заданы API_ID или API_HASH")

client = TelegramClient("offer_session", API_ID, API_HASH)

async def main():
    await client.start()
    me = await client.get_me()
    print("Userbot запущен, аккаунт:", me.username)
    await client.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
