import asyncio
from telethon import TelegramClient
from python_socks.async_.asyncio import Proxy

API_ID = 1234567                # вставь свой api_id
API_HASH = "твой_api_hash"      # вставь свой api_hash
PROXY_URL = "http://g07ddb8c092:ТВОЙ_ПАРОЛЬ@gw.proxy.org:8080"

TARGET_CHAT = "@username"       # кому отправлять оффер (или числовой id)
OFFER_TEXT = "Тест: userbot работает"

proxy = Proxy.from_url(PROXY_URL)

client = TelegramClient(
    "offer_session",
    API_ID,
    API_HASH,
    proxy=proxy
)

async def main():
    await client.start()
    print("Userbot запущен")
    await client.send_message(TARGET_CHAT, OFFER_TEXT)
    print("Сообщение отправлено")
    await client.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
