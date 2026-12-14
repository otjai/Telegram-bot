import asyncio
import logging
import os
import re
import time
import aiosqlite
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
from telethon.tl import functions, types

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

TARIFFS = {
    "stars_trial": {"title": "⭐ Пробный доступ", "price": "50 Stars", "days": 7, "currency": "stars", "amount": 50},
    "stars_forever": {"title": "⭐ Доступ навсегда", "price": "100 Stars", "days": 0, "currency": "stars", "amount": 100},
}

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
        logging.warning("[UB] MTProto Gift Offer недоступен в текущей версии Telethon.")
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
            logging.warning("Сессия не авторизована. Userbot не запущен. Пройди /login.")
    except Exception as e:
        logging.error(f"Ошибка запуска userbot: {e}")

@dp.message(Command("login"))
async def cmd_login(message: Message):
    global _login_client, _pending_phone, _pending_2fa
    if message.from_user.id not in ADMIN_IDS:
        return
    if not API_ID or not API_HASH:
        await message.answer("❌ API_ID или API_HASH не заданы.")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Формат: <code>/login +79001234567</code>", parse_mode="HTML")
        return
    phone = parts[1].strip().replace(" ", "")
    try:
        _login_client = TelegramClient(SESSION_PATH, API_ID, API_HASH)
        await _login_client.connect()
        await _login_client.send_code_request(phone)
        _pending_phone = phone
        _pending_2fa = False
        await message.answer(f"✅ Код отправлен на <code>{phone}</code>.\n\nВведите: <code>/code 12345</code>", parse_mode="HTML")
    except Exception as e:
        logging.error(f"login error: {e}")
        await message.answer(f"❌ Ошибка при отправке кода: <code>{e}</code>", parse_mode="HTML")

@dp.message(Command("code"))
async def cmd_code(message: Message):
    global _login_client, _pending_phone, _pending_2fa
    if message.from_user.id not in ADMIN_IDS:
        return
    if _login_client is None:
        await message.answer("❌ Сначала выполните /login <номер>")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Формат: <code>/code 12345</code>", parse_mode="HTML")
        return
    code = parts[1].strip()
    try:
        await _login_client.sign_in(phone=_pending_phone, code=code)
        me = await _login_client.get_me()
        await _login_client.disconnect()
        _login_client = None
        _pending_phone = None
        _pending_2fa = False
        await message.answer(f"✅ Авторизация прошла!\nАккаунт: <b>{me.username or me.first_name}</b> (<code>{me.id}</code>)", parse_mode="HTML")
        await start_userbot()
    except SessionPasswordNeededError:
        _pending_2fa = True
        await message.answer("🔐 На аккаунте включён 2FA.\n\nВведите: <code>/password ТВОЙ_ПАРОЛЬ</code>", parse_mode="HTML")
    except Exception as e:
        logging.error(f"code error: {e}")
        await message.answer(f"❌ Ошибка: <code>{e}</code>", parse_mode="HTML")

@dp.message(Command("password"))
async def cmd_password(message: Message):
    global _login_client, _pending_phone, _pending_2fa
    if message.from_user.id not in ADMIN_IDS:
        return
    if _login_client is None or not _pending_2fa:
        await message.answer("❌ Сначала выполните /login и /code")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Формат: <code>/password 123456</code>", parse_mode="HTML")
        return
    password = parts[1].strip()
    try:
        await _login_client.sign_in(password=password)
        me = await _login_client.get_me()
        await _login_client.disconnect()
        _login_client = None
        _pending_phone = None
        _pending_2fa = False
        await message.answer(f"✅ Авторизация прошла!\nАккаунт: <b>{me.username or me.first_name}</b> (<code>{me.id}</code>)", parse_mode="HTML")
        await start_userbot()
    except Exception as e:
        logging.error(f"password error: {e}")
        await message.answer(f"❌ Ошибка: <code>{e}</code>", parse_mode="HTML")

@dp.message(Command("menu"))
async def cmd_menu_list(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT user_id, expires_at FROM allowed_users")
        rows = await cursor.fetchall()
        if not rows:
            await message.answer("📭 Список пользователей пуст.")
            return
        text = "👥 <b>Список пользователей с доступом:</b>\n\n"
        for i, (uid, expires_at) in enumerate(rows, 1):
            time_str = "♾ <b>Навсегда</b>" if expires_at is None else datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
            text += f"{i}. <code>{uid}</code> | ⏳ {time_str}\n"
        await message.answer(text, parse_mode="HTML")

@dp.message(Command("allow"))
async def cmd_allow(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("❌ Формат: <code>/allow &lt;user_id&gt; &lt;дни&gt;</code>", parse_mode="HTML")
        return
    try:
        target_id = int(parts[1])
        days = int(parts[2])
        if days < 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Ошибка! user_id и дни должны быть числами.")
        return
    await grant_access(target_id, days)
    await message.answer(f"✅ Доступ выдан <code>{target_id}</code> на {days} дн.", parse_mode="HTML")

@dp.message(Command("deny"))
async def cmd_deny(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        target_id = int(message.text.split()[1])
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("DELETE FROM allowed_users WHERE user_id = ?", (target_id,))
            await db.commit()
            await save_db()
        await message.answer(f"✅ Пользователь <code>{target_id}</code> удален.", parse_mode="HTML")
    except (IndexError, ValueError):
        await message.answer("❌ Формат: /deny 123456789")

@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not await is_allowed(message.from_user.id):
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
            [InlineKeyboardButton(text="🏷 Тарифы и цены", callback_data="show_prices")],
            [InlineKeyboardButton(text="👤 Профиль", callback_data="check_profile")],
            [InlineKeyboardButton(text="🆘 Поддержка", url=f"https://t.me/{SUPPORT_CONTACT.lstrip('@')}")],
        ])
        await message.answer(
            "👋 <b>Добро пожаловать в NFT Offer Bot!</b>\n\n🔐 Доступ закрыт — приобретите тариф.",
            parse_mode="HTML",
            reply_markup=keyboard
        )
        return

    await message.answer(
        "👋 <b>Добро пожаловать в NFT Offer Bot!</b>\n\nВыберите действие:",
        parse_mode="HTML",
        reply_markup=main_menu_kb()
    )

@dp.message(Command("prices"))
async def cmd_prices(message: Message):
    await message.answer("🏷 <b>Тарифы и цены</b>", parse_mode="HTML", reply_markup=prices_kb())

@dp.callback_query(F.data == "show_prices")
async def show_prices(callback: CallbackQuery):
    await callback.message.edit_text("🏷 <b>Тарифы и цены</b>", parse_mode="HTML", reply_markup=prices_kb())
    await callback.answer()

@dp.callback_query(F.data.startswith("buy_"))
async def buy_tariff(callback: CallbackQuery):
    tariff_id = callback.data.split("_", 1)[1]
    if tariff_id not in TARIFFS:
        await callback.answer("❌ Тариф не найден", show_alert=True)
        return
    t = TARIFFS[tariff_id]
    await callback.message.edit_text(
        f"🛒 <b>Оформление заказа</b>\n\n📦 {t['title']}\n💰 {t['price']}",
        parse_mode="HTML",
        reply_markup=confirm_order_kb(tariff_id)
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("confirm_"))
async def confirm_order(callback: CallbackQuery):
    tariff_id = callback.data.split("_", 1)[1]
    if tariff_id not in TARIFFS:
        await callback.answer("❌ Тариф не найден", show_alert=True)
        return
    t = TARIFFS[tariff_id]
    if t["currency"] == "stars":
        await bot.send_invoice(
            chat_id=callback.from_user.id,
            title=t["title"],
            description=f"Доступ: {'навсегда' if t['days'] == 0 else str(t['days']) + ' дней'}",
            payload=tariff_id,
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=t["title"], amount=t["amount"])],
            start_parameter="create_invoice"
        )
        await callback.answer("Счет отправлен!", show_alert=False)
    else:
        await callback.answer("❌ Неизвестная валюта", show_alert=True)

@dp.pre_checkout_query()
async def process_pre_checkout_query(pre_checkout_query: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: Message):
    payment = message.successful_payment
    user_id = message.from_user.id
    tariff_id = payment.invoice_payload
    if tariff_id not in TARIFFS:
        return
    t = TARIFFS[tariff_id]
    now_ts = int(time.time())
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT INTO orders (user_id, tariff_id, amount, currency, status, created_at) VALUES (?, ?, ?, ?, 'paid', ?)", (user_id, tariff_id, t["amount"], "stars", now_ts))
        await db.commit()
    await grant_access(user_id, t["days"])
    await message.answer("✅ Оплата прошла!", reply_markup=main_menu_kb())

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(callback: CallbackQuery):
    await callback.message.edit_text("👋 <b>Главное меню</b>", parse_mode="HTML", reply_markup=main_menu_kb())
    await callback.answer()

@dp.callback_query(F.data == "check_profile")
async def process_check_profile(callback: CallbackQuery):
    text = await _build_profile_text(callback.from_user.id)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
        [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
    ])
    await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)
    await callback.answer()

@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    text = await _build_profile_text(message.from_user.id)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏷 Тарифы", callback_data="show_prices")],
        [InlineKeyboardButton(text="🎁 Создать оффер", callback_data="create_offer")],
    ])
    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)

@dp.message(Command("offer"))
async def cmd_create(message: Message, state: FSMContext):
    if not await is_allowed(message.from_user.id):
        await message.answer("❌ Доступ закрыт.")
        return
    await message.answer("🔗 Шаг 1 из 4. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_nft_link)

@dp.callback_query(F.data == "create_offer")
async def callback_create_offer(callback: CallbackQuery, state: FSMContext):
    if not await is_allowed(callback.from_user.id):
        await callback.answer("❌ Доступ закрыт.", show_alert=True)
        return
    await callback.message.answer("🔗 Шаг 1 из 4. Отправьте ссылку на NFT-подарок.")
    await state.set_state(OfferStates.waiting_for_nft_link)
    await callback.answer()

@dp.message(OfferStates.waiting_for_nft_link)
async def process_nft_link_offer(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith("https://t.me/nft/"):
        await message.answer("❌ Ссылка формата https://t.me/nft/Название-Номер")
        return
    nft_name = link.split('/')[-1]
    await state.update_data(nft_link=link, nft_name=nft_name)
    await message.answer(f"✅ NFT сохранён: {nft_name}\n\n💰 Шаг 2 из 4. Сумма:")
    await state.set_state(OfferStates.waiting_for_price)

@dp.message(OfferStates.waiting_for_price)
async def process_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.strip().replace(',', '.'))
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Введите положительную цену числом.")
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
        [InlineKeyboardButton(text=f"⏱ {OFFER_TTL_MINUTES} минут", callback_data=f"ttl_{OFFER_TTL_MINUTES}")],
        [InlineKeyboardButton(text="⏱ 3 часа", callback_data="ttl_180")],
        [InlineKeyboardButton(text="⏱ 24 часа", callback_data="ttl_1440")],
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

async def _delete_command_message(message: Message):
    try:
        await message.delete()
        return True
    except Exception as e:
        logging.warning(f"[publish] delete failed: {e}")
    try:
        await bot.delete_message(chat_id=message.chat.id, message_id=message.message_id)
        return True
    except Exception as e:
        logging.warning(f"[publish] bot.delete_message failed: {e}")
    try:
        await message.edit_text("\u200b", parse_mode="HTML")
    except Exception as e:
        logging.warning(f"[publish] edit failed: {e}")
    return False

async def _publish_offer(message: Message):
    if not message.text:
        return
    text_clean = message.text.strip()
    if not text_clean.startswith("/offer_"):
        return
    parts = text_clean.split("_")
    try:
        offer_id = int(parts[1].split()[0])
    except (IndexError, ValueError):
        return
    if not await is_allowed(message.from_user.id):
        return
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT nft_link, nft_name, price, currency, status, creator_id, expires_at FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
    if not row:
        return
    nft_link, nft_name, price, currency, status, creator_id, expires_at = row
    now = int(time.time())
    if status != "pending" or (expires_at and expires_at <= now):
        return
    if creator_id != message.from_user.id and message.from_user.id not in ADMIN_IDS:
        return
    price_formatted = int(price) if float(price).is_integer() else price
    currency_formatted = "⭐Stars" if currency == "Stars" else "💎Gram"
    creator_name = "Пользователь"
    try:
        creator = await bot.get_chat(creator_id)
        creator_name = f"@{creator.username}" if creator.username else (creator.first_name or creator_name)
    except Exception:
        pass
    left_min = max(0, (expires_at - now) // 60) if expires_at else 0
    timer_str = f"Предложение действует еще {left_min // 60} ч. {left_min % 60} мин." if left_min >= 60 else f"Предложение действует еще {left_min} мин."
    hidden_link = f"<a href='{nft_link}'>\u200b</a>"
    offer_text = f"{hidden_link}<b>Пользователь {creator_name} предлагает Вам {price_formatted}{currency_formatted}</b> за коллекционный предмет <b>{nft_name}</b>.\n\n{timer_str}"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"decline_{offer_id}"),
        InlineKeyboardButton(text="✅ Принять", callback_data=f"accept_{offer_id}")
    ]])
    sent = await message.answer(offer_text, parse_mode="HTML", link_preview_options=LinkPreviewOptions(url=nft_link, prefer_large_media=True, show_above_text=True), reply_markup=keyboard)
    await _delete_command_message(message)
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE offers SET chat_id = ?, message_id = ? WHERE id = ?", (sent.chat.id, sent.message_id, offer_id))
        await db.commit()

@dp.message(F.text.startswith("/offer_"))
async def publish_offer_command(message: Message):
    await _publish_offer(message)

@dp.business_message(F.text.startswith("/offer_"))
async def publish_offer_command_business(message: Message):
    await _publish_offer(message)

@dp.callback_query(F.data.startswith("accept_"))
async def accept_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_", 1)[1]
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT creator_id, nft_link, nft_name, price, currency, status FROM offers WHERE id = ?", (offer_id,))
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
    price_formatted = int(price) if float(price).is_integer() else price
    currency_formatted = "⭐Stars" if currency == "Stars" else "💎Gram"
    text = f"✅ <b>Оффер принят!</b>\n\n🎁 Подарок: <b>{nft_name}</b>\n💰 Цена: <b>{price_formatted} {currency_formatted}</b>\n\n👇 Нажмите кнопку ниже, чтобы выбрать подарок."
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Выберите подарок", url=profile_url)],
    ])
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=keyboard, disable_web_page_preview=True)
    await callback.answer("Оффер принят.", show_alert=False)

@dp.callback_query(F.data.startswith("decline_"))
async def decline_offer(callback: CallbackQuery):
    offer_id = callback.data.split("_", 1)[1]
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT status, chat_id, message_id FROM offers WHERE id = ?", (offer_id,))
        row = await cursor.fetchone()
        if not row:
            await callback.answer("❌ Оффер не найден.", show_alert=True)
            return
        status, chat_id, message_id = row
        if status != "pending":
            await callback.answer("❌ Оффер уже неактивен.", show_alert=True)
            return
        await db.execute("UPDATE offers SET status = 'declined' WHERE id = ?", (offer_id,))
        await db.commit()
        await save_db()
    await callback.answer("Оффер отклонён.", show_alert=False)
    deleted = False
    try:
        if chat_id and message_id:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
            deleted = True
        else:
            await callback.message.delete()
            deleted = True
    except Exception as e:
        logging.warning(f"[decline] delete failed: {e}")
    if not deleted:
        try:
            await callback.message.delete()
            deleted = True
        except Exception:
            pass
    if not deleted:
        try:
            await callback.message.edit_text("⛔ Оффер недействителен.", parse_mode="HTML")
        except Exception:
            pass

async def _build_profile_text(user_id: int) -> str:
    if user_id in ADMIN_IDS:
        access_text = "👑 Администратор — доступ бессрочный"
    else:
        async with aiosqlite.connect(DB_NAME) as db:
            cursor = await db.execute("SELECT expires_at FROM allowed_users WHERE user_id = ?", (user_id,))
            row = await cursor.fetchone()
            if not row:
                access_text = "❌ <b>Доступ отсутствует</b>"
            else:
                expires_at = row[0]
                if expires_at is None:
                    access_text = "✅ Доступ: <b>навсегда</b>"
                elif expires_at <= int(time.time()):
                    access_text = "❌ <b>Доступ истёк</b>"
                else:
                    until = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
                    left = expires_at - int(time.time())
                    d, h = left // 86400, (left % 86400) // 3600
                    access_text = f"✅ Доступ до <b>{until}</b>\n⏳ Осталось: {d} дн. {h} ч."
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("SELECT COUNT(*) FROM offers WHERE creator_id = ?", (user_id,))
        total = (await cur.fetchone())[0]
        cur = await db.execute("SELECT status, COUNT(*) FROM offers WHERE creator_id = ? GROUP BY status", (user_id,))
        rows = await cur.fetchall()
        stats = {"pending": 0, "declined": 0, "expired": 0, "accepted": 0}
        for status, cnt in rows:
            stats[status] = cnt
    return f"👤 <b>Ваш профиль</b>\n\n🆔 ID: <code>{user_id}</code>\n\n🔐 {access_text}\n\n📊 <b>Статистика:</b>\n• Всего: <b>{total}</b>\n• Активных: {stats.get('pending', 0)}\n• Принято: {stats.get('accepted', 0)}\n• Отклонено: {stats.get('declined', 0)}\n• Истекло: {stats.get('expired', 0)}\n\n📩 Связь: {SUPPORT_CONTACT}"

async def cleanup_expired_offers():
    while True:
        try:
            now_ts = int(time.time())
            async with aiosqlite.connect(DB_NAME) as db:
                cursor = await db.execute("SELECT COUNT(*) FROM offers WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?", (now_ts,))
                count = (await cursor.fetchone())[0]
                if count > 0:
                    await db.execute("UPDATE offers SET status = 'expired' WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?", (now_ts,))
                    await db.commit()
                    await save_db()
        except Exception as e:
            logging.error(f"cleanup_expired_offers: {e}")
        await asyncio.sleep(60)

async def main():
    await init_db()
    await start_userbot()
    asyncio.create_task(cleanup_expired_offers())
    user_commands = [
        BotCommand(command="start", description="Запустить бота / Главное меню"),
        BotCommand(command="offer", description="Создать новый оффер"),
        BotCommand(command="prices", description="Тарифы и цены"),
        BotCommand(command="profile", description="Мой профиль и статистика"),
    ]
    await bot.set_my_commands(user_commands)
    admin_commands = user_commands + [
        BotCommand(command="menu", description="[Админ] Список выданных доступов"),
    ]
    for admin_id in ADMIN_IDS:
        await bot.set_my_commands(
            commands=admin_commands,
            scope=BotCommandScopeChat(chat_id=admin_id)
        )
    print("Бот успешно запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
