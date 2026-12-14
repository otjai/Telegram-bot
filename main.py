import asyncio
import logging
import os
import sys
import subprocess
import time
import aiosqlite
import requests
from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, InlineKeyboardMarkup, InlineKeyboardButton,
    CallbackQuery, BotCommand, FSInputFile,
    LinkPreviewOptions, BotCommandScopeChat, LabeledPrice,
    PreCheckoutQuery
)
from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError
from telethon.tl import functions

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
ADMIN_IDS = [1175566660, 6507451258]
STORAGE_CHAT_ID = int(os.getenv("STORAGE_CHAT_ID", "0"))
SUPPORT_CONTACT = "@assgb"
SESSION_PATH = os.getenv("SESSION_PATH", "offer_session")

if not BOT_TOKEN:
    raise ValueError("Токен не найден! Добавьте переменную BOT_TOKEN.")
if not STORAGE_CHAT_ID:
    raise ValueError("ID канала не найден! Добавьте переменную STORAGE_CHAT_ID.")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

os.makedirs("data", exist_ok=True)
DB_NAME = "data/offers.db"
OFFER_TTL_MINUTES = 59

_login_client = None
_pending_phone = None
_pending_2fa = False
ub_client = None
CUSTOM_TL = None

TARIFFS = {
    "stars_trial": {"title": "⭐ Пробный доступ", "price": "50 Stars", "days": 7, "currency": "stars", "amount": 50},
    "stars_forever": {"title": "⭐ Доступ навсегда", "price": "100 Stars", "days": 0, "currency": "stars", "amount": 100},
}

# --- СКАЧИВАНИЕ И ГЕНЕРАЦИЯ TL ---
TL_SCHEME_URLS = [
    "https://raw.githubusercontent.com/telegramdesktop/tdesktop/dev/Telegram/SourceFiles/mtproto/scheme.tl",
    "https://raw.githubusercontent.com/telegramdesktop/tdesktop/master/Telegram/SourceFiles/mtproto/scheme.tl",
]

def download_tl_scheme():
    for url in TL_SCHEME_URLS:
        try:
            r = requests.get(url, timeout=20)
            if r.status_code == 200 and len(r.text) > 1000:
                with open("scheme.tl", "w", encoding="utf-8") as f:
                    f.write(r.text)
                logging.info(f"TL-схема скачана: {url}")
                return True
        except Exception as e:
            logging.warning(f"Не удалось скачать {url}: {e}")
    return False

def generate_custom_tl():
    if not os.path.exists("scheme.tl"):
        logging.warning("scheme.tl отсутствует — кастомная TL не будет сгенерирована.")
        return False
    try:
        subprocess.check_call([
            sys.executable, "-m", "telethon_generator",
            "scheme.tl", "--output", "custom_tl"
        ])
        logging.info("Кастомная TL сгенерирована в папку custom_tl")
        return True
    except Exception as e:
        logging.error(f"Ошибка генерации TL: {e}")
        return False

def load_custom_tl():
    global CUSTOM_TL
    if not os.path.isdir("custom_tl"):
        return None
    try:
        sys.path.insert(0, os.path.abspath("custom_tl"))
        import importlib
        custom_functions = importlib.import_module("custom_tl.functions")
        CUSTOM_TL = custom_functions
        logging.info("custom_tl успешно импортирована.")
        return custom_functions
    except Exception as e:
        logging.error(f"Не удалось импортировать custom_tl: {e}")
        return None

# --- СИНХРОНИЗАЦИЯ БД ---
async def save_db():
    try:
        if os.path.exists(DB_NAME):
            file_to_send = FSInputFile(DB_NAME, filename="offers.db")
            msg = await bot.send_document(
                chat_id=STORAGE_CHAT_ID,
                document=file_to_send,
                disable_notification=True,
                caption="Актуальная база данных"
            )
            await bot.pin_chat_message(
                chat_id=STORAGE_CHAT_ID,
                message_id=msg.message_id,
                disable_notification=True
            )
    except Exception as e:
        logging.error(f"Ошибка при сохранении базы: {e}")

async def download_db():
    try:
        chat_info = await bot.get_chat(STORAGE_CHAT_ID)
        pinned_message = chat_info.pinned_message
        if pinned_message and pinned_message.document:
            if pinned_message.document.file_name == "offers.db":
                file_info = await bot.get_file(pinned_message.document.file_id)
                await bot.download_file(file_info.file_path, DB_NAME)
                logging.info("База данных восстановлена.")
                return
    except Exception as e:
        logging.error(f"Ошибка при скачивании базы: {e}")

async def init_db():
    await download_db()
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("CREATE TABLE IF NOT EXISTS offers (id INTEGER PRIMARY KEY AUTOINCREMENT, creator_id INTEGER, nft_link TEXT, nft_name TEXT, price REAL, currency TEXT, status TEXT DEFAULT 'pending', created_at INTEGER, expires_at INTEGER, chat_id INTEGER, message_id INTEGER, preview_message_id INTEGER)")
        await db.execute("CREATE TABLE IF NOT EXISTS allowed_users (user_id INTEGER PRIMARY KEY, expires_at INTEGER)")
        await db.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, tariff_id TEXT, amount INTEGER, currency TEXT, status TEXT DEFAULT 'pending', created_at INTEGER)")
        await db.commit()

    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("PRAGMA table_info(offers)")
        cols = [r[1] for r in await cur.fetchall()]
        if "chat_id" not in cols:
            await db.execute("ALTER TABLE offers ADD COLUMN chat_id INTEGER")
        if "message_id" not in cols:
            await db.execute("ALTER TABLE offers ADD COLUMN message_id INTEGER")
        if "preview_message_id" not in cols:
            await db.execute("ALTER TABLE offers ADD COLUMN preview_message_id INTEGER")
        await db.commit()

    await save_db()

async def is_allowed(user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT expires_at FROM allowed_users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        if not row:
            return False
        expires_at = row[0]
        if expires_at is None:
            return True
        return expires_at > int(time.time())

async def grant_access(user_id: int, days: int):
    expires_at = None if days == 0 else int(time.time()) + days * 86400
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT INTO allowed_users (user_id, expires_at) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at", (user_id, expires_at))
        await db.commit()
        await save_db()

class OfferStates(StatesGroup):
    waiting_for_nft_link = State()
    waiting_for_price = State()
    waiting_for_currency = State()
    waiting_for_ttl = State()

def main_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
        [InlineKeyboardButton(text="🏷 Тарифы и цены", callback_data="show_prices")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="check_profile")],
        [InlineKeyboardButton(text="🆘 Поддержка", url=f"https://t.me/{SUPPORT_CONTACT.lstrip('@')}")],
    ])

def prices_kb():
    buttons = []
    for tid, t in TARIFFS.items():
        buttons.append([InlineKeyboardButton(text=f"{t['title']} — {t['price']}", callback_data=f"buy_{tid}")])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def confirm_order_kb(tariff_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Оплатить", callback_data=f"confirm_{tariff_id}")],
        [InlineKeyboardButton(text="⬅️ Отмена", callback_data="back_to_menu")],
    ])

# --- MTProto USERBOT С КАСТОМНОЙ TL ---
async def start_userbot():
    global ub_client
    if not API_ID or not API_HASH:
        logging.warning("API_ID / API_HASH не заданы — userbot не запущен.")
        return

    ub_client = TelegramClient(SESSION_PATH, API_ID, API_HASH)

    @ub_client.on(events.NewMessage(pattern=r'^/offer_(\d+)$'))
    async def handler_offer(event):
        offer_id = int(event.pattern_match.group(1))
        logging.info(f"[UB] Поймал /offer_{offer_id} в чате {event.chat_id}")

        async with aiosqlite.connect(DB_NAME) as db:
            cur = await db.execute(
                "SELECT nft_link, nft_name, price, currency, status FROM offers WHERE id = ?",
                (offer_id,)
            )
            row = await cur.fetchone()

        if not row or row[4] != "pending":
            return

        nft_link, nft_name, price, currency, status = row

        # Ищем Gift Offer метод в стандартном TL
        found_in = {}
        for mod_name in ("messages", "payments", "premium"):
            mod = getattr(functions, mod_name, None)
            if mod:
                names = [n for n in dir(mod) if "Gift" in n or "Offer" in n]
                found_in[mod_name] = names
                logging.info(f"[UB] std {mod_name}: {names}")

        # Если в стандартном нет — ищем в кастомной TL
        if CUSTOM_TL is not None:
            for mod_name in ("messages", "payments", "premium"):
                mod = getattr(CUSTOM_TL, mod_name, None)
                if mod:
                    names = [n for n in dir(mod) if "Gift" in n or "Offer" in n]
                    logging.info(f"[UB] custom {mod_name}: {names}")

        # Пока нет подтверждённого метода — отправляем обычное сообщение
        await ub_client.send_message(
            event.chat_id,
            f"🎁 Оффер #{offer_id}: {price} {currency} за {nft_name}\nNFT: {nft_link}"
        )

        try:
            await event.delete()
        except Exception:
            pass

    try:
        await ub_client.connect()
        if await ub_client.is_user_authorized():
            me = await ub_client.get_me()
            logging.info(f"Userbot запущен: {me.username or me.first_name} ({me.id})")
            asyncio.create_task(ub_client.run_until_disconnected())
        else:
            logging.warning("Сессия не авторизована. Пройди /login.")
    except Exception as e:
        logging.error(f"Ошибка запуска userbot: {e}")

# --- ЛОГИН USERBOT ---
@dp.message(Command("login"))
async def cmd_login(message: Message):
    global _login_client, _pending_phone, _pending_2fa
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ /login +79001234567")
        return
    phone = parts[1].strip().replace(" ", "")
    try:
        _login_client = TelegramClient(SESSION_PATH, API_ID, API_HASH)
        await _login_client.connect()
        await _login_client.send_code_request(phone)
        _pending_phone = phone
        _pending_2fa = False
        await message.answer(f"✅ Код отправлен на {phone}. /code 12345")
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")

@dp.message(Command("code"))
async def cmd_code(message: Message):
    global _login_client, _pending_phone, _pending_2fa
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = message.text.split(maxsplit=1)
    code = parts[1].strip()
    try:
        await _login_client.sign_in(phone=_pending_phone, code=code)
        me = await _login_client.get_me()
        await _login_client.disconnect()
        _login_client = None
        _pending_phone = None
        _pending_2fa = False
        await message.answer(f"✅ Авторизация: {me.username or me.first_name}")
        await start_userbot()
    except SessionPasswordNeededError:
        _pending_2fa = True
        await message.answer("🔐 Введите /password ТВОЙ_ПАРОЛЬ")
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")

@dp.message(Command("password"))
async def cmd_password(message: Message):
    global _login_client, _pending_phone, _pending_2fa
    if message.from_user.id not in ADMIN_IDS:
        return
    password = message.text.split(maxsplit=1)[1].strip()
    try:
        await _login_client.sign_in(password=password)
        me = await _login_client.get_me()
        await _login_client.disconnect()
        _login_client = None
        _pending_phone = None
        _pending_2fa = False
        await message.answer(f"✅ Авторизация: {me.username or me.first_name}")
        await start_userbot()
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}")

# --- ОСТАЛЬНОЙ ФУНКЦИОНАЛ ---
@dp.message(Command("menu"))
async def cmd_menu_list(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT user_id, expires_at FROM allowed_users")
        rows = await cursor.fetchall()
        if not rows:
            await message.answer("📭 Список пуст.")
            return
        text = "👥 Пользователи:\n\n"
        for i, (uid, expires_at) in enumerate(rows, 1):
            time_str = "♾ Навсегда" if expires_at is None else datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
            text += f"{i}. <code>{uid}</code> — {time_str}\n"
        await message.answer(text, parse_mode="HTML")

@dp.message(Command("allow"))
async def cmd_allow(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("❌ /allow <user_id> <дни>")
        return
    target_id, days = int(parts[1]), int(parts[2])
    await grant_access(target_id, days)
    await message.answer(f"✅ Доступ выдан {target_id} на {days} дн.")

@dp.message(Command("deny"))
async def cmd_deny(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    target_id = int(message.text.split()[1])
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("DELETE FROM allowed_users WHERE user_id = ?", (target_id,))
        await db.commit()
        await save_db()
    await message.answer(f"✅ {target_id} удален.")

@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
            [InlineKeyboardButton(text="🆘 Поддержка", url=f"https://t.me/{SUPPORT_CONTACT.lstrip('@')}")],
        ]))
        return
    await message.answer("👋 Добро пожаловать!", reply_markup=main_menu_kb())

@dp.message(Command("offer"))
async def cmd_create(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await message.answer("🔗 Шаг 1 из 4. Отправьте ссылку на NFT:")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.callback_query(F.data == "create_offer")
async def callback_create_offer(callback: CallbackQuery, state: FSMContext):
    if not await is_allowed(callback.from_user.id):
        await callback.answer("❌ Доступ закрыт.", show_alert=True)
        return
    await callback.message.answer("🔗 Шаг 1 из 4. Отправьте ссылку на NFT:")
    await state.set_state(OfferStates.waiting_for_nft_link)
    await callback.answer()

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link_offer(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ссылка формата https://t.me/nft/...")
        return
    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    await message.answer(f"✅ NFT: {nft_name}\n💰 Шаг 2 из 4. Сумма:")
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.strip().replace(',', '.'))
    except ValueError:
        await message.answer("❌ Введите число:")
        return
    await state.update_data(price=price)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Stars ⭐", callback_data="curr_stars"),
        InlineKeyboardButton(text="Gram 💎", callback_data="curr_gram")
    ]])
    await message.answer("💱 Шаг 3 из 4. Валюта:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_currency)

@dp.callback_query(OfferStates.waiting_for_currency, F.data.in_({"curr_stars", "curr_gram"}))
async def process_currency(callback: CallbackQuery, state: FSMContext):
    currency = "Stars" if callback.data == "curr_stars" else "Gram"
    await state.update_data(currency=currency)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⏱ {OFFER_TTL_MINUTES} мин", callback_data=f"ttl_{OFFER_TTL_MINUTES}")],
        [InlineKeyboardButton(text="⏱ 3 ч", callback_data="ttl_180")],
        [InlineKeyboardButton(text="⏱ 24 ч", callback_data="ttl_1440")],
    ])
    await callback.message.edit_text("⏱ Шаг 4 из 4. Время:", reply_markup=keyboard)
    await state.set_state(OfferStates.waiting_for_ttl)
    await callback.answer()

@dp.callback_query(OfferStates.waiting_for_ttl, F.data.startswith("ttl_"))
async def process_ttl(callback: CallbackQuery, state: FSMContext):
    ttl_minutes = int(callback.data.split("_")[1])
    data = await state.get_data()
    await state.clear()
    now_ts = int(time.time())
    expires_ts = now_ts + ttl_minutes * 60
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "INSERT INTO offers (creator_id, nft_link, nft_name, price, currency, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (callback.from_user.id, data['nft_link'], data['nft_name'], data['price'], data['currency'], now_ts, expires_ts)
        )
        offer_id = cursor.lastrowid
        await db.commit()
        await save_db()
    await callback.message.edit_text("✅ Оффер создан!")
    await callback.message.answer(f"👉 Отправьте в чат:\n<code>/offer_{offer_id}</code>", parse_mode="HTML")
    await callback.answer()

@dp.message(F.text.startswith("/offer_"))
async def aiogram_ignore_offer(message: Message):
    return

@dp.business_message(F.text.startswith("/offer_"))
async def aiogram_ignore_offer_business(message: Message):
    return

@dp.callback_query(F.data.startswith("accept_"))
async def accept_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_", 1)[1]
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            "SELECT creator_id, nft_link, nft_name, price, currency, status FROM offers WHERE id = ?",
            (offer_id,)
        )
        row = await cursor.fetchone()
        if not row:
            await callback.answer("❌ Оффер не найден.", show_alert=True)
            return
        creator_id, nft_link, nft_name, price, currency, status = row
        if status != "pending":
            await callback.answer("❌ Оффер уже неактивен.", show_alert=True)
            return
        await db.execute("UPDATE offers SET status = 'accepted' WHERE id = ?", (offer_id,))
        await db.commit()
        await save_db()

    creator_username = None
    try:
        creator_chat = await bot.get_chat(creator_id)
        creator_username = creator_chat.username
    except Exception:
        pass

    profile_url = f"https://t.me/{creator_username}" if creator_username else f"tg://user?id={creator_id}"

    text = "✅ Оффер принят!"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Выберите подарок", url=profile_url)],
    ])
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    await callback.answer("Оффер принят.", show_alert=False)

@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    await callback.answer("Оффер отклонён.", show_alert=False)
    try:
        await callback.message.delete()
    except Exception:
        pass

async def cleanup_expired_offers():
    while True:
        try:
            now_ts = int(time.time())
            async with aiosqlite.connect(DB_NAME) as db:
                await db.execute("UPDATE offers SET status = 'expired' WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?", (now_ts,))
                await db.commit()
        except Exception as e:
            logging.error(f"cleanup: {e}")
        await asyncio.sleep(60)

async def main():
    download_tl_scheme()
    generate_custom_tl()
    load_custom_tl()

    await init_db()
    await start_userbot()
    asyncio.create_task(cleanup_expired_offers())
    print("Бот запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
