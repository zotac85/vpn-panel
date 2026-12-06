from incydecrypt import extract_and_decode_incy
import sqlite3

def _wal_connect(db_path, timeout=25.0):
    c = sqlite3.connect(db_path, timeout=timeout)
    try:
        c.execute("PRAGMA journal_mode=WAL;")
        c.execute("PRAGMA busy_timeout=25;")
    except Exception:
        pass
    return c

from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import asyncio, logging, re, html
from datetime import datetime
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from sqlalchemy import select, func
from aiogram.exceptions import TelegramBadRequest
from app.core.config import settings
from app.core.database import async_session, init_db
from app.services.subscription import create_or_extend_sub, get_user_by_tg_id, regenerate_token, delete_subscription
from app.bot.middlewares import CleanChatMiddleware
from app.bot.balance import router as balance_router
from app.bot.posts import router as posts_router
from app.bot.admin import router as admin_router, kb_admin_root
from app.bot.file_handler import router as file_router
from app.bot.keyboards import get_main_menu, get_vip_menu, get_back_menu, get_admin_menu, get_parser_menu, get_profile_menu, get_empty_profile_menu, get_test_done_menu, get_reply_menu
from app.models.user import Sponsor, User, SourceChannel

bot = Bot(token=settings.BOT_TOKEN)
dp = Dispatcher()
dp.message.outer_middleware(CleanChatMiddleware())
dp.callback_query.outer_middleware(CleanChatMiddleware())

class States(StatesGroup):
    add_sponsor = State()
    add_source = State()
    waiting_for_name = State()
    add_cdn_ip = State()
    add_parse_interval = State()
    add_parse_limit = State()

@dp.errors()
async def error_handler(event: types.ErrorEvent):
    logging.error(f"Error: {event.exception}")

import os
from aiogram.types import FSInputFile, InputMediaPhoto

BANNERS_DIR = "/root/vpn-subscription/assets/banners"
_BANNER_CACHE = {}

def get_banner_media(banner_name: str):
    if not banner_name:
        return None
    path = os.path.join(BANNERS_DIR, f"{banner_name}.jpg")
    if not os.path.exists(path):
        return None
    mtime = os.path.getmtime(path)
    cached = _BANNER_CACHE.get(banner_name)
    if cached and cached[0] == mtime:
        return cached[1]
    return FSInputFile(path)

def cache_banner_file_id(banner_name: str, sent_msg: types.Message):
    if banner_name and sent_msg and getattr(sent_msg, "photo", None):
        path = os.path.join(BANNERS_DIR, f"{banner_name}.jpg")
        if os.path.exists(path):
            _BANNER_CACHE[banner_name] = (os.path.getmtime(path), sent_msg.photo[-1].file_id)

async def send_with_banner(message: types.Message, text: str, markup=None, banner: str = None, reply_markup=None):
    markup = reply_markup if reply_markup is not None else markup
    media = get_banner_media(banner)
    if media:
        sent = await message.answer_photo(photo=media, caption=text[:1024], reply_markup=markup, parse_mode="HTML")
        cache_banner_file_id(banner, sent)
        return sent
    return await message.answer(text, reply_markup=markup, parse_mode="HTML")

async def safe_edit(message: types.Message, text: str, markup=None, banner: str = None):
    media = get_banner_media(banner)
    has_photo = bool(getattr(message, "photo", None))
    try:
        if media and has_photo:
            edited = await message.edit_media(
                media=InputMediaPhoto(media=media, caption=text[:1024], parse_mode="HTML"),
                reply_markup=markup
            )
            if isinstance(edited, types.Message):
                cache_banner_file_id(banner, edited)
            return
        elif not media and not has_photo:
            await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            return
    except Exception as e:
        if "message is not modified" in str(e).lower():
            return

    # Переход между фото и текстом (или если edit невозможен) — чисто заменяем сообщение
    try:
        await message.delete()
    except Exception:
        pass
    try:
        await send_with_banner(message, text, markup=markup, banner=banner)
    except Exception as e:
        logging.error(f"Send error: {e}")

@dp.message(F.photo, lambda m: (m.caption or "").strip().lower().startswith("/banner"))
async def admin_save_banner(message: types.Message):
    if message.from_user.id != settings.ADMIN_ID:
        return
    parts = (message.caption or "").strip().split()
    if len(parts) < 2:
        await message.answer("Укажите имя баннера: <code>/banner main</code> (или profile, vip, balance, ref, guide)", parse_mode="HTML")
        return
    b_name = parts[1].strip().lower().replace(".jpg", "").replace(".png", "")
    os.makedirs(BANNERS_DIR, exist_ok=True)
    save_path = os.path.join(BANNERS_DIR, f"{b_name}.jpg")
    file_info = await message.bot.get_file(message.photo[-1].file_id)
    await message.bot.download_file(file_info.file_path, save_path)
    _BANNER_CACHE.pop(b_name, None)
    await message.answer(f"✅ Баннер <b>{b_name}.jpg</b> сохранён и сразу активирован!", parse_mode="HTML")
@dp.message(Command("cancel"))
async def cmd_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменено.", reply_markup=get_reply_menu(message.from_user.id == settings.ADMIN_ID))

@dp.message(F.text.in_({"👤 Профиль", "👤 Мой профиль"}))
async def text_profile(message: types.Message):
    try: await message.delete()
    except: pass
    await show_profile_logic(message, message.from_user.id)

def build_vip_screen(user_id: int, back_cb: str = "menu_main"):
    import sqlite3
    conn = _wal_connect("/root/vpn-subscription/subscriptions.db", timeout=25.0)
    row = conn.execute("SELECT balance FROM users WHERE telegram_id = ?", (user_id,)).fetchone()
    conn.close()
    balance = float(row[0]) if (row and row[0] is not None) else 0.0

    if balance < 1.0:
        hint = "⚠️ <i>Для покупки тарифа сначала пополните баланс (от 1 USDT / 20 TMT).</i>"
    elif balance < 8.0:
        hint = "💡 <i>Зелёные тарифы доступны сразу. Для более длинного срока пополните баланс.</i>"
    else:
        hint = "✨ <i>Баланса достаточно для любого тарифа — выберите срок ниже:</i>"

    text = (
        f"💎 <b>VIP Подписка</b>\n\n"
        f"Вы получаете доступ к <b>более чем 100</b> самым быстрым и стабильным серверам.\n\n"
        f"<b>Преимущества:</b>\n"
        f"✅ Безлимитный трафик\n"
        f"✅ Высокая скорость\n"
        f"✅ Работает в ТМ без сбоев\n\n"
        f"💰 <b>Ваш баланс: <code>{balance:.2f} USDT</code></b>\n"
        f"{hint}"
    )
    return text, get_vip_menu(balance, back_cb=back_cb)

@dp.message(F.text.in_({"💎 VIP", "💎 Купить VIP"}))
async def text_vip(message: types.Message):
    try: await message.delete()
    except: pass
    text, kb = build_vip_screen(message.from_user.id)
    sent = await message.answer(text, reply_markup=kb, parse_mode="HTML")
    await replace_user_link_msg(message.from_user.id, sent.message_id)

@dp.message(F.text == "👨‍💻 Админка")
async def text_admin(message: types.Message):
    if message.from_user.id == settings.ADMIN_ID:
        await message.answer("👨‍💻 <b>Админ-панель</b>", reply_markup=kb_admin_root(), parse_mode="HTML")

def build_main_text(first_name: str) -> str:
    import html
    safe_name = html.escape(first_name or "друг")
    return (
        f"👋 <b>Привет, {safe_name}!</b>\n"
        f"🚀 <b>ArsenKeys ⚡</b> — быстрый VPN с обходом блокировок в ТМ.\n\n"
        f"<b>Что здесь можно сделать:</b>\n"
        f"• <b>🎁 Попробовать бесплатно</b> — бесплатный тест скорости на 2 часа (24 ч по приглашению)\n"
        f"• <b>💎 Купить VIP</b> — 100+ серверов без ограничений\n"
        f"• <b>👤 Мой профиль</b> — ваша ссылка, ключ и срок действия\n"
        f"• <b>💰 Баланс и Партнёрка 50%</b> — пополнение счёта и бонусы за друзей\n"
        f"• <b>📖 Как подключить</b> — простая инструкция для Happ и других клиентов\n"
        f"• <b>🌉 Каскад (v2rayNG)</b> — обход жёстких блокировок через цепочку серверов\n"
        f"• <b>🆘 Поддержка</b> — быстрая помощь по любым вопросам\n\n"
        f"👇 <i>Выберите действие:</i>"
    )

def register_referral_if_new(tg_id: int, text: str):
    import sqlite3
    db_path = "/root/vpn-subscription/subscriptions.db"
    conn = _wal_connect(db_path, timeout=25.0)
    for col_sql in (
        "ALTER TABLE users ADD COLUMN referrer_id INTEGER DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN bonus_balance REAL DEFAULT 0.0",
        "ALTER TABLE users ADD COLUMN ref_welcome_given INTEGER DEFAULT 0"
    ):
        try: conn.execute(col_sql)
        except Exception: pass
    parts = (text or "").split()
    if len(parts) > 1 and parts[1].startswith("ref_"):
        ref_raw = parts[1].replace("ref_", "").strip()
        if ref_raw.isdigit():
            ref_id = int(ref_raw)
            if ref_id != tg_id:
                cur = conn.cursor()
                cur.execute("SELECT id, referrer_id, COALESCE(ref_welcome_given, 0) FROM users WHERE telegram_id = ?", (tg_id,))
                row = cur.fetchone()
                if not row:
                    conn.execute("INSERT INTO users (telegram_id, referrer_id) VALUES (?, ?)", (tg_id, ref_id))
                elif row[1] is None:
                    conn.execute("UPDATE users SET referrer_id = ? WHERE telegram_id = ?", (ref_id, tg_id))
    conn.commit()
    conn.close()

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    register_referral_if_new(message.from_user.id, message.text)
    is_adm = message.from_user.id == settings.ADMIN_ID
    await message.answer("⌨️ Меню обновлено.", reply_markup=get_reply_menu(is_adm))
    await send_with_banner(message, build_main_text(message.from_user.first_name), reply_markup=get_main_menu(is_adm), banner="main")

def get_random_promo_post(ref_link: str) -> str:
    import random
    posts = [
        (
            "⚡ ArsenKeys VPN — стабильный интернет в ТМ без сбоев!\n\n"
            "✅ Работает там, где другие отключаются\n"
            "🚀 Более 100 быстрых серверов и безлимитный трафик\n"
            "📱 Удобное подключение в 1 клик через приложение Happ\n\n"
            f"🎁 Забирай бесплатный тест на 24 часа по моей ссылке:\n{ref_link}"
        ),
        (
            "🔥 Устал от постоянных обрывов VPN? Попробуй ArsenKeys!\n\n"
            "• Высокая скорость для YouTube, Telegram и звонков\n"
            "• Автообновление рабочих серверов каждый час\n"
            "• Честная поддержка и доступные VIP-тарифы\n\n"
            f"👇 Переходи по ссылке и получи 24 часа теста бесплатно:\n{ref_link}"
        ),
        (
            "💎 Делюсь проверенным VPN — ArsenKeys (HAPP)\n\n"
            "🌐 Стабильно пробивает блокировки в ТМ\n"
            "⚡ Мгновенный запуск и никаких ограничений по скорости\n"
            "🛡 Надёжное шифрование и 100+ локаций\n\n"
            f"🎁 По моей пригласительной ссылке тебе доступен тест на 24 часа:\n{ref_link}"
        ),
        (
            "🚀 Быстрый интернет без тормозов с ArsenKeys VPN!\n\n"
            "✔ Работает стабильно 24/7\n"
            "✔ Подключается за 10 секунд через Happ\n"
            "✔ Безлимитный трафик на всех тарифах\n\n"
            f"🎁 Жми на ссылку и забирай 24 часа бесплатного доступа:\n{ref_link}"
        ),
        (
            "🛡 ArsenKeys VPN — твой надёжный доступ ко всем сайтам и мессенджерам!\n\n"
            "• Специально отобранные серверы для работы в ТМ\n"
            "• Высокая скорость и никакого лимита трафика\n"
            "• Свежие ключи обновляются автоматически\n\n"
            f"🎁 Активируй расширенный тест на 24 часа по моей ссылке:\n{ref_link}"
        ),
    ]
    return random.choice(posts)

@dp.inline_query()
async def inline_ref_share(query: types.InlineQuery):
    from aiogram.types import InlineQueryResultArticle, InputTextMessageContent
    import hashlib
    me = await bot.get_me()
    ref_link = f"https://t.me/{me.username}?start=ref_{query.from_user.id}"
    promo = query.query.strip() if query.query and ref_link in query.query else get_random_promo_post(ref_link)
    rid = hashlib.md5(promo.encode("utf-8")).hexdigest()
    item = InlineQueryResultArticle(
        id=rid,
        title="🎁 Отправить приглашение в ArsenKeys VPN",
        description="Красивый пост с вашей реферальной ссылкой и бонусом 24ч теста",
        input_message_content=InputTextMessageContent(message_text=promo)
    )
    await query.answer([item], cache_time=1, is_personal=True)

@dp.callback_query(F.data == "ref_get_post")
async def send_ref_forward_post(callback: types.CallbackQuery):
    me = await bot.get_me()
    ref_link = f"https://t.me/{me.username}?start=ref_{callback.from_user.id}"
    promo_post = get_random_promo_post(ref_link)
    await callback.message.answer(
        "👇 <b>Зажмите сообщение ниже → «Переслать» → выберите сразу всех друзей!</b>",
        parse_mode="HTML"
    )
    await callback.message.answer(promo_post, disable_web_page_preview=True)
    await callback.answer("Готово! Перешлите пост ниже друзьям")

@dp.callback_query(F.data.in_({"ref_menu", "ref_reroll", "ref_from_profile"}))
async def show_ref_menu(callback: types.CallbackQuery):
    import sqlite3
    from urllib.parse import quote
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    uid = callback.from_user.id
    conn = _wal_connect("/root/vpn-subscription/subscriptions.db", timeout=25.0)
    try:
        conn.execute("ALTER TABLE users ADD COLUMN referrer_id INTEGER DEFAULT NULL")
    except Exception:
        pass
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM users WHERE referrer_id = ?", (uid,))
    refs_count = cur.fetchone()[0] or 0
    cur.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE user_id = ? AND type LIKE 'Реферальный бонус%'", (uid,))
    earned = cur.fetchone()[0] or 0.0
    conn.close()

    me = await bot.get_me()
    ref_link = f"https://t.me/{me.username}?start=ref_{uid}"
    promo_post = get_random_promo_post(ref_link)
    promo_body = promo_post.replace(ref_link, "").strip()
    share_url = f"https://t.me/share/url?url={quote(ref_link)}&text={quote(chr(10) + promo_body)}"

    text = (
        f"🎁 <b>Партнёрская программа ArsenKeys</b>\n\n"
        f"• <b>Другу:</b> <b>+1.00$ сразу на баланс</b> + <b>24 ч теста</b>\n"
        f"• <b>Вам за друга:</b> <b>+0.20$ на баланс</b> + <b>+1 день VIP</b> за тест\n"
        f"• <b>Вам с покупок:</b> <b>50% на баланс</b> с каждой оплаты VIP\n\n"
        f"👥 Приглашено друзей: <b>{refs_count}</b>\n"
        f"💰 Заработано всего: <b>{earned:.2f} USDT</b>\n\n"
        f"🔗 <b>Ваша ссылка:</b>\n<code>{ref_link}</code>"
    )
    from app.bot.keyboards import _btn
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_btn("📩 Получить пост (переслать всем)", style="success", callback_data="ref_get_post")],
        [_btn("📤 Отправить 1 другу быстро", style="primary", url=share_url)],
        [_btn("⬅️ Назад в профиль" if callback.data == "ref_from_profile" else "⬅️ Назад в меню", callback_data="my_profile" if callback.data == "ref_from_profile" else "menu_main")]
    ])
    await safe_edit(callback.message, text, kb)
    await callback.answer()

def get_personal_drive_url(user, plan_name):
    from app.services.gdrive_helper import upload_subscription
    import base64
    try:
        with open("/root/vpn-subscription/working_keys.txt", "r") as f: keys_text = f.read().strip()
        expire_ts = int(user.expires_at.timestamp())
        srv_cnt = len([l for l in keys_text.splitlines() if l.strip() and not l.startswith("#")])
        cname = getattr(user, "client_name", None) or "Client"
        title_str = f"ArsenKeys⚡ | {cname} ({srv_cnt} серверов)"
        announce_str = (
            "👋 Добро пожаловать в ArsenKeys VPN!\n\n"
            "📢 Наш канал: @ArsenVipKeys\n🤖 Наш бот: @ArsenHappBot\n"
            "🆘 Поддержка: @ArsenSupportBot\n\n"
            "Нажмите на кнопки ниже, чтобы открыть ссылки."
        )
        title_b64 = base64.b64encode(title_str.encode("utf-8")).decode("utf-8")
        announce_b64 = base64.b64encode(announce_str.encode("utf-8")).decode("utf-8")
        meta = (
            f"#providerid eKcdssxi\n"
            f"#profile-title: base64:{title_b64}\n"
            f"#profile-update-interval: 1\n"
            f"#support-url: https://t.me/ArsenSupportBot\n"
            f"#profile-web-page-url: https://t.me/ArsenVipKeys\n"
            f"#announce: base64:{announce_b64}\n"
            f"#subscription-userinfo: upload=0; download=0; total=0; expire={expire_ts}\n\n"
        )
        full_text = meta + keys_text
        link = upload_subscription(user.telegram_id, plan_name, full_text)
        return link if link else "https://t.me/ArsenVipKeys"
    except Exception as e:
        logging.error(f"Drive Error: {e}")
        return "https://t.me/ArsenVipKeys"

def get_keys_status_line() -> str:
    import os
    kp = "/root/vpn-subscription/working_keys.txt"
    if not os.path.exists(kp):
        return "🟡 База серверов: обновляется..."
    lines = [x.strip() for x in open(kp, encoding="utf-8", errors="ignore") if "://" in x]
    from datetime import timezone, timedelta
    mtime = datetime.fromtimestamp(os.path.getmtime(kp), tz=timezone(timedelta(hours=5))).strftime("%d.%m %H:%M")
    return f"🟢 Серверов в ТМ: <b>{len(lines)}</b> (обновлено {mtime} по ТМ)"

def calc_vip_refund(user):
    now = datetime.utcnow()
    if not user or user.plan != "vip" or not user.expires_at or user.expires_at <= now:
        return 0.0, 0.0, 0
    rem_hours = (user.expires_at - now).total_seconds() / 3600.0
    rem_days = rem_hours / 24.0
    if rem_days > 30:
        rate_per_day = 8.0 / 90.0
    elif rem_days > 7:
        rate_per_day = 3.0 / 30.0
    else:
        rate_per_day = 1.0 / 7.0
    raw_left = round(rem_days * rate_per_day, 2)
    refund = round(raw_left * 0.80, 2)
    return raw_left, refund, int(rem_hours)

async def replace_user_link_msg(tg_id: int, new_msg_id: int = None):
    import sqlite3
    conn = _wal_connect("/root/vpn-subscription/subscriptions.db", timeout=25.0)
    row = conn.execute("SELECT last_msg_id FROM users WHERE telegram_id = ?", (tg_id,)).fetchone()
    old_id = row[0] if row else None
    if old_id and old_id != new_msg_id:
        try:
            await bot.delete_message(chat_id=tg_id, message_id=int(old_id))
        except Exception:
            pass
    conn.execute("UPDATE users SET last_msg_id = ? WHERE telegram_id = ?", (new_msg_id, tg_id))
    conn.commit()
    conn.close()

async def show_profile_logic(message: types.Message, user_id: int):
    status_line = get_keys_status_line()
    import sqlite3 as _sq
    _c = _sq.connect("/root/vpn-subscription/subscriptions.db", timeout=25.0)
    _r = _c.execute("SELECT balance FROM users WHERE telegram_id = ?", (user_id,)).fetchone()
    _c.close()
    bal = float(_r[0]) if (_r and _r[0] is not None) else 0.0
    async with async_session() as session:
        user = await get_user_by_tg_id(session, user_id)
        if not user or not user.expires_at or datetime.utcnow() > user.expires_at:
            text = (
                f"👤 <b>Ваш профиль</b>\n"
                f"Статус подписки: ❌ <b>Не активна</b>\n"
                f"💰 Баланс: <b>{bal:.2f} USDT</b>\n"
                f"{status_line}\n\n"
                f"Протестируйте скорость бесплатно или оформите VIP:"
            )
            await message.answer(text, reply_markup=get_empty_profile_menu(), parse_mode="HTML")
            return

        link = get_personal_drive_url(user, user.plan)
        safe_name = html.escape(user.client_name or "Клиент")
        exp = user.expires_at.strftime("%Y-%m-%d %H:%M")
        text = (
            f"👤 <b>{safe_name}</b>\n"
            f"Статус: ✅ <b>Активна</b> ({user.plan.upper()}) • до <code>{exp}</code>\n"
            f"💰 Баланс: <b>{bal:.2f} USDT</b>\n"
            f"{status_line}\n\n"
            f"🔗 <b>Ссылка подписки:</b>\n<code>{link}</code>\n\n"
            f"<blockquote>📱 <b>Клиенты:</b> Happ • Incy • Hiddify • v2rayNG • NekoBox • NekoRay\n"
            f"🔄 Для обновления серверов нажмите 🔄 в приложении.</blockquote>"
        )
        sent = await message.answer(text, reply_markup=get_profile_menu(), parse_mode="HTML")
        await replace_user_link_msg(user_id, sent.message_id)

@dp.callback_query(F.data == "menu_main")
async def back_to_main(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(callback.message, build_main_text(callback.from_user.first_name), get_main_menu(callback.from_user.id == settings.ADMIN_ID), banner="main")
    await callback.answer()

@dp.callback_query(F.data.in_({"menu_vip", "menu_vip_from_profile"}))
async def show_vip(callback: types.CallbackQuery):
    back_cb = "my_profile" if callback.data == "menu_vip_from_profile" else "menu_main"
    text, kb = build_vip_screen(callback.from_user.id, back_cb=back_cb)
    await safe_edit(callback.message, text, kb)
    await callback.answer()

@dp.callback_query(F.data == "my_profile")
async def show_profile(callback: types.CallbackQuery):
    await show_profile_logic(callback.message, callback.from_user.id)
    await callback.answer()

@dp.callback_query(F.data == "renew_token")
async def renew_token_cb(callback: types.CallbackQuery):
    async with async_session() as session: await regenerate_token(session, callback.from_user.id)
    await show_profile_logic(callback.message, callback.from_user.id)
    await callback.answer("✅ Ссылка обновлена! Вставьте её в ваше VPN-приложение заново.", show_alert=True)

@dp.callback_query(F.data == "delete_sub")
async def delete_sub_cb(callback: types.CallbackQuery):
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    async with async_session() as session:
        user = await get_user_by_tg_id(session, callback.from_user.id)
        if not user or not user.expires_at or datetime.utcnow() > user.expires_at:
            await callback.answer("У вас нет активной подписки.", show_alert=True)
            return
        raw_left, refund, rem_hours = calc_vip_refund(user)

    days_left = rem_hours // 24
    hrs_left = rem_hours % 24
    if user.plan == "vip" and refund > 0:
        text = (
            f"⚠️ <b>Подтверждение удаления подписки</b>\n\n"
            f"• Тариф: <b>VIP</b> (осталось {days_left} дн. {hrs_left} ч.)\n"
            f"• Остаток стоимости: <b>{raw_left:.2f} USDT</b>\n"
            f"• Удержание сервиса (20%): <b>-{round(raw_left - refund, 2):.2f} USDT</b>\n"
            f"💰 <b>Вернётся на баланс: {refund:.2f} USDT</b>\n\n"
            f"<i>После удаления текущая ссылка перестанет работать.</i>"
        )
        btn_text = f"✅ Подтвердить (+{refund:.2f} USDT)"
    else:
        text = (
            f"⚠️ <b>Подтверждение удаления подписки</b>\n\n"
            f"• Тариф: <b>{user.plan.upper()}</b>\n"
            f"💰 <b>Возврат на баланс: 0.00 USDT</b>\n\n"
            f"<i>Текущая ссылка будет деактивирована.</i>"
        )
        btn_text = "✅ Подтвердить удаление"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=btn_text, callback_data="confirm_delete_sub")],
        [InlineKeyboardButton(text="⬅️ Отмена (в профиль)", callback_data="my_profile")]
    ])
    await safe_edit(callback.message, text, kb)
    await callback.answer()

@dp.callback_query(F.data == "confirm_delete_sub")
async def confirm_delete_sub_cb(callback: types.CallbackQuery):
    import sqlite3
    refund = 0.0
    async with async_session() as session:
        user = await get_user_by_tg_id(session, callback.from_user.id)
        if not user or not user.expires_at or datetime.utcnow() > user.expires_at:
            await callback.answer("Подписка уже не активна.", show_alert=True)
            return
        _, refund, _ = calc_vip_refund(user)
        del_plan = user.plan
        await delete_subscription(session, callback.from_user.id)
        try:
            from app.services.gdrive_helper import delete_subscription_file
            await asyncio.to_thread(delete_subscription_file, callback.from_user.id, del_plan)
        except Exception:
            pass
        await replace_user_link_msg(callback.from_user.id, None)

    if refund > 0:
        conn = _wal_connect("/root/vpn-subscription/subscriptions.db", timeout=25.0)
        conn.execute("UPDATE users SET balance = COALESCE(balance, 0) + ? WHERE telegram_id = ?", (refund, callback.from_user.id))
        conn.execute("INSERT INTO transactions (user_id, amount, type) VALUES (?, ?, 'Возврат за удаление VIP (-20%)')", (callback.from_user.id, refund))
        conn.commit()
        conn.close()
        res_text = (
            f"🗑 <b>Подписка удалена.</b>\n\n"
            f"💰 На ваш баланс возвращено: <b>+{refund:.2f} USDT</b> <i>(с учётом комиссии 20%)</i>."
        )
    else:
        res_text = "🗑 <b>Подписка удалена.</b>"

    await safe_edit(callback.message, res_text, get_back_menu())
    await callback.answer("Удалено")

async def reward_referrer_on_trial(tg_id: int):
    import sqlite3
    conn = _wal_connect("/root/vpn-subscription/subscriptions.db", timeout=25.0)
    for col in ("ref_trial_rewarded", "ref_bonus_days", "ref_welcome_given"):
        try: conn.execute(f"ALTER TABLE users ADD COLUMN {col} INTEGER DEFAULT 0")
        except Exception: pass
    row = conn.execute("SELECT referrer_id, COALESCE(ref_trial_rewarded, 0), COALESCE(ref_welcome_given, 0) FROM users WHERE telegram_id = ?", (tg_id,)).fetchone()
    if not row or not row[0] or row[1] == 1:
        conn.close(); return
    ref_id = row[0]
    friend_bonus_given = False
    if row[2] == 0:
        conn.execute("UPDATE users SET balance = COALESCE(balance, 0) + 1.0, ref_welcome_given = 1 WHERE telegram_id = ?", (tg_id,))
        conn.execute("INSERT INTO transactions (user_id, amount, type) VALUES (?, 1.0, 'Бонус рефералу за активацию теста (+1.00$)')", (tg_id,))
        friend_bonus_given = True
    r_info = conn.execute("SELECT client_name, COALESCE(ref_bonus_days, 0) FROM users WHERE telegram_id = ?", (ref_id,)).fetchone()
    conn.execute("UPDATE users SET ref_trial_rewarded = 1 WHERE telegram_id = ?", (tg_id,))
    if not r_info or (r_info[1] or 0) >= 5:
        conn.commit(); conn.close(); return
    conn.execute("UPDATE users SET ref_bonus_days = COALESCE(ref_bonus_days, 0) + 1, balance = COALESCE(balance, 0) + 0.20 WHERE telegram_id = ?", (ref_id,))
    conn.execute("INSERT INTO transactions (user_id, amount, type) VALUES (?, 0.20, 'Реферальный бонус за тест (+0.20$)')", (ref_id,))
    conn.commit(); conn.close()
    async with async_session() as session:
        await create_or_extend_sub(session, ref_id, r_info[0] or "VIP Клиент", 1.0, "vip")
    if friend_bonus_given:
        try: await bot.send_message(tg_id, "🎁 <b>Вы активировали тест по приглашению!</b>\n💰 На ваш баланс начислено: <b>+1.00 USDT</b>!", parse_mode="HTML")
        except Exception: pass
    try: await bot.send_message(ref_id, "🎉 <b>Ваш друг активировал тест!</b>\n🎁 Вам начислено: <b>+0.20 USDT</b> на баланс и <b>+1 день VIP</b>!", parse_mode="HTML")
    except Exception: pass

def clean_tg_name(raw_name: str):
    import re
    if not raw_name:
        return None
    cleaned = re.sub(r"[^\w\s\-А-Яа-яЁё]", "", str(raw_name), flags=re.UNICODE).strip()
    return cleaned[:20] if len(cleaned) >= 2 else None

async def issue_sub_and_reply(target_msg: types.Message, tg_id: int, client_name: str, days: float, plan: str):
    async with async_session() as session:
        user = await create_or_extend_sub(session, tg_id, client_name, days, plan)
        if plan == "test":
            await reward_referrer_on_trial(tg_id)
        link = get_personal_drive_url(user, plan)
        exp = user.expires_at.strftime("%Y-%m-%d %H:%M")
        safe_name = html.escape(client_name)
        text = (
            f"🎉 <b>Тестовый доступ активирован!</b>\n"
            f"👤 Клиент: <b>{safe_name}</b>\n"
            f"⏳ Действует до: <code>{exp}</code>\n\n"
            f"🔗 <b>Ваша универсальная ссылка подписки (нажмите, чтобы скопировать):</b>\n<code>{link}</code>\n\n"
            f"💡 <i>Подходит для <b>Happ, Incy, Hiddify, v2rayNG, NekoBox</b> и любых других VPN-клиентов («+» → «Импорт из буфера»).</i>"
        )
        sent = await target_msg.answer(text, reply_markup=get_test_done_menu(), parse_mode="HTML")
        await replace_user_link_msg(tg_id, sent.message_id)

@dp.message(F.text, lambda m: "поддержка" in (m.text or "").lower() and len(m.text or "") < 45 and "://" not in (m.text or ""))
async def reply_support_handler(message: types.Message):
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Написать в поддержку", url="https://t.me/ArsenSupportBot")]
    ])
    await message.answer(
        "🆘 <b>Служба поддержки ArsenKeys</b>\n\n"
        "По любым вопросам подключения, оплаты или пополнения баланса напишите оператору: @ArsenSupportBot",
        reply_markup=kb,
        parse_mode="HTML"
    )

@dp.callback_query(F.data == "buy_test_1h")
async def process_buy(callback: types.CallbackQuery, state: FSMContext):
    # Проверка подписки на каналы спонсоров (ТОЛЬКО для тестового доступа)
    async with async_session() as session:
        sponsors = (await session.execute(select(Sponsor))).scalars().all()
    not_subscribed = []
    for sp in sponsors:
        ch = (sp.channel_id or "").strip()
        if not ch:
            continue
        try:
            member = await bot.get_chat_member(chat_id=ch, user_id=callback.from_user.id)
            if member.status in ("left", "kicked"):
                not_subscribed.append(sp)
        except Exception as e:
            logging.warning(f"Sponsor check skip {ch}: {e}")

    if not_subscribed:
        _c_sp = _wal_connect("/root/vpn-subscription/subscriptions.db", timeout=25.0)
        _r_fld = _c_sp.execute("SELECT value FROM settings WHERE key = 'sponsor_folder_url'").fetchone()
        folder_url = (_r_fld[0] if _r_fld else "").strip()
        try:
            vip_set = {r[0] for r in _c_sp.execute("SELECT channel_id FROM sponsors WHERE COALESCE(is_vip, 0) = 1").fetchall()}
        except Exception:
            vip_set = set()
        _c_sp.close()

        rows = []
        regular_unsub = [sp for sp in not_subscribed if (sp.channel_id or "").strip() not in vip_set]
        vip_unsub = [sp for sp in not_subscribed if (sp.channel_id or "").strip() in vip_set]

        if folder_url and regular_unsub:
            rows.append([InlineKeyboardButton(text="📁 Подписаться на все каналы сразу", url=folder_url)])
        else:
            for sp in regular_unsub:
                url = sp.channel_link if (sp.channel_link and sp.channel_link.startswith("http")) else f"https://t.me/{sp.channel_id.lstrip('@')}"
                title = sp.title or sp.channel_id
                rows.append([InlineKeyboardButton(text=f"📢 Подписаться: {title}", url=url)])

        for sp in vip_unsub:
            url = sp.channel_link if (sp.channel_link and sp.channel_link.startswith("http")) else f"https://t.me/{sp.channel_id.lstrip('@')}"
            title = sp.title or sp.channel_id
            rows.append([InlineKeyboardButton(text=f"⭐ VIP-спонсор: {title}", url=url)])

        rows.append([InlineKeyboardButton(text="✅ Я подписался — проверить", callback_data="buy_test_1h")])
        rows.append([InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="menu_main")])
        kb = InlineKeyboardMarkup(inline_keyboard=rows)
        unsub_names = ", ".join((sp.channel_id or sp.title or "").strip() for sp in not_subscribed if (sp.channel_id or sp.title))
        await safe_edit(
            callback.message,
            "🔒 <b>Для получения бесплатного теста подпишитесь на наши каналы:</b>\n\n"
            f"❌ <b>Не подписаны на:</b> <code>{unsub_names}</code>\n\n"
            "<i>Нажмите кнопку выше, добавьте папку / подпишитесь на все каналы и нажмите «✅ Я подписался — проверить».</i>",
            kb
        )
        alert_txt = f"❌ Вы не подписаны на:\n{unsub_names}"[:195]
        await callback.answer(alert_txt, show_alert=True)
        return

    if callback.from_user.id != settings.ADMIN_ID:
        async with async_session() as session:
            user = await get_user_by_tg_id(session, callback.from_user.id)
            if user:
                if user.expires_at and user.expires_at > datetime.utcnow() and user.plan == "vip":
                    await callback.answer("❌ У вас уже есть активная VIP подписка!", show_alert=True)
                    return
                if user.trial_used and user.last_trial_at and (datetime.utcnow() - user.last_trial_at).total_seconds() < 86400:
                    rem_sec = int(86400 - (datetime.utcnow() - user.last_trial_at).total_seconds())
                    rem_h = rem_sec // 3600
                    rem_m = (rem_sec % 3600) // 60
                    wait_str = f"{rem_h} ч {rem_m} мин" if rem_h > 0 else f"{max(1, rem_m)} мин"
                    await callback.answer(
                        f"❌ Вы уже брали бесплатный тест сегодня!\n\n"
                        f"⏳ Следующий тест будет доступен через: {wait_str}\n"
                        f"💎 Или оформите VIP без ожидания!",
                        show_alert=True
                    )
                    return

    days = 2 / 24
    import sqlite3 as _sq
    _c = _sq.connect("/root/vpn-subscription/subscriptions.db")
    _r = _c.execute("SELECT referrer_id, COALESCE(ref_trial_rewarded, 0) FROM users WHERE telegram_id = ?", (callback.from_user.id,)).fetchone()
    _c.close()
    if _r and _r[0] and _r[1] == 0:
        days = 1.0
    # тест строго 2 часа
    tg_name = clean_tg_name(callback.from_user.first_name)
    if tg_name:
        try: await callback.message.delete()
        except: pass
        await issue_sub_and_reply(callback.message, callback.from_user.id, tg_name, days, "test")
        await callback.answer("✅ Тест активирован!")
        return

    await state.update_data(days=days, plan="test")
    text = (
        "📝 <b>Введите ваше имя для подписки</b> <i>(2–20 букв или цифр)</i>:\n\n"
        "<i>Например: Павел или Arsen</i>"
    )
    await safe_edit(callback.message, text, get_back_menu())
    await state.update_data(prompt_msg_id=callback.message.message_id)
    await state.set_state(States.waiting_for_name)
    await callback.answer()

@dp.message(States.waiting_for_name)
async def process_name(message: types.Message, state: FSMContext):
    try: await message.delete()
    except: pass
    raw = (message.text or "").strip()
    if not re.match(r"^[a-zA-Zа-яА-ЯёЁ0-9\s\-]{2,20}$", raw):
        data = await state.get_data()
        pid = data.get("prompt_msg_id")
        err_text = "❌ <b>Недопустимое имя!</b>\nВведите 2–20 букв или цифр (без смайлов и спецсимволов):"
        if pid:
            try:
                await bot.edit_message_text(err_text, chat_id=message.chat.id, message_id=pid, reply_markup=get_back_menu(), parse_mode="HTML")
                return
            except: pass
        msg = await message.answer(err_text, reply_markup=get_back_menu(), parse_mode="HTML")
        await state.update_data(prompt_msg_id=msg.message_id)
        return

    data = await state.get_data()
    if data.get("prompt_msg_id"):
        try: await bot.delete_message(chat_id=message.chat.id, message_id=data.get("prompt_msg_id"))
        except: pass

    await issue_sub_and_reply(message, message.from_user.id, raw, data.get("days", 2 / 24), data.get("plan", "test"))
    await state.clear()

@dp.message(F.text == "🏠 Начать")
async def text_start(message: types.Message, state: FSMContext):
    await cmd_start(message, state)

dp.include_router(admin_router)
dp.include_router(balance_router)
dp.include_router(posts_router)
from app.bot.guides import guides_router
dp.include_router(guides_router)
dp.include_router(file_router)




def _format_proto_stats(uris: list[str]) -> tuple[int, str]:
    from collections import Counter
    cnt = Counter()
    for u in uris:
        scheme = u.split("://", 1)[0].lower().strip() if "://" in u else "other"
        if scheme == "shadowsocks":
            scheme = "ss"
        cnt[scheme] += 1
    parts = [f"{k}: {v}" for k, v in cnt.most_common()]
    return len(uris), (" · ".join(parts) if parts else "нет")



def _register_forwarded_donor(message: types.Message) -> str:
    import sqlite3
    chat = None
    fo = getattr(message, "forward_origin", None)
    if fo is not None:
        ftype = getattr(fo, "type", "")
        if ftype == "channel":
            chat = getattr(fo, "chat", None)
        elif ftype == "hidden_user":
            sname = getattr(fo, "sender_user_name", "") or "скрытый источник"
            return f"⚠️ Источник <code>{sname}</code> скрыт настройками пересылки (нет @username для автодобавления)."
    if chat is None:
        chat = getattr(message, "forward_from_chat", None)
    if chat is None or getattr(chat, "type", "") != "channel":
        return ""

    uname = getattr(chat, "username", None)
    ch_key = f"@{uname}" if uname else str(getattr(chat, "id", ""))
    if not ch_key:
        return ""

    db_path = "/root/vpn-subscription/subscriptions.db"
    try:
        conn = sqlite3.connect(db_path, timeout=25.0)
        cur = conn.cursor()
        rows = [r[0] for r in cur.execute("SELECT channel_id FROM source_channels").fetchall() if r[0]]
        norm_existing = {r.strip().lower().lstrip("@") for r in rows}
        norm_new = ch_key.strip().lower().lstrip("@")
        if norm_new in norm_existing or str(getattr(chat, "id", "")) in {r.strip() for r in rows}:
            conn.close()
            return f"ℹ️ Канал <code>{ch_key}</code> уже есть в списке доноров."
        ch_title = getattr(chat, "title", None) or ch_key
        cur.execute("INSERT INTO source_channels (channel_id, title, status) VALUES (?, ?, 'ok')", (ch_key, ch_title))
        conn.commit()
        conn.close()
        return f"➕ Новый канал-донор добавлен в базу: <code>{ch_key}</code>"
    except Exception as e:
        print(f"[DonorAutoAdd] err: {e}")
        return ""

def _queue_keys_for_parser(uris: list[str]) -> None:
    import os, base64, json
    from urllib.parse import urlparse, parse_qs, unquote

    def _sig(s: str) -> str:
        s = (s or "").strip()
        if not s or "://" not in s:
            return s
        sc = s.split("://", 1)[0].lower()
        if sc == "vmess":
            try:
                b64 = s[8:].split("#", 1)[0].strip()
                b64 += "=" * (-len(b64) % 4)
                d = json.loads(base64.b64decode(b64).decode("utf-8", errors="ignore"))
                if d.get("add") and d.get("port") and d.get("id"):
                    return f"vmess|{str(d['add']).lower()}|{d['port']}|{str(d['id']).lower()}|{d.get('sni') or d.get('host') or ''}|{d.get('path') or ''}"
            except Exception:
                pass
        try:
            p = urlparse(s.split("#", 1)[0].strip())
            qs = parse_qs(p.query)
            sni = (qs.get("sni") or qs.get("peer") or qs.get("host") or [""])[0].lower()
            path = (qs.get("path") or qs.get("serviceName") or [""])[0]
            pbk = (qs.get("pbk") or [""])[0]
            if p.hostname and p.port:
                return f"{sc}|{p.hostname.lower()}|{p.port}|{unquote(p.username or '')}:{unquote(p.password or '')}|{sni}|{path}|{pbk}"
        except Exception:
            pass
        return s.split("#", 1)[0].strip()

    q_path = "/root/vpn-subscription/bot_extracted_keys.txt"
    existing_sigs = set()
    if os.path.exists(q_path):
        try:
            with open(q_path, "r", encoding="utf-8", errors="ignore") as f:
                existing_sigs = {_sig(line) for line in f if line.strip()}
        except Exception:
            pass
    try:
        with open(q_path, "a", encoding="utf-8") as f:
            for u in uris or []:
                u = (u or "").strip()
                if u and "://" in u:
                    sg = _sig(u)
                    if sg not in existing_sigs:
                        existing_sigs.add(sg)
                        f.write(u + "\n")
    except Exception:
        pass

def _extract_from_text_or_sub(raw_text: str) -> tuple[list[str], str]:
    import re, subprocess, urllib.request
    import v2ray_file_extractor as vfe

    found: list[str] = []
    seen: set[str] = set()
    diag_msg = ""
    _extract_from_text_or_sub.sub_urls = []

    def _add(items):
        for it in items or []:
            s = (it or "").strip()
            if not s or "://" not in s or s.lower().startswith(("happ://", "incy://")):
                continue
            if s not in seen:
                seen.add(s)
                found.append(s)

    # 0.5. Ищем incy://crypt1/ ссылки
    for incy_url, _incy_name in extract_and_decode_incy(raw_text):
        if incy_url.startswith(("http://", "https://")):
            if incy_url not in _extract_from_text_or_sub.sub_urls:
                _extract_from_text_or_sub.sub_urls.append(incy_url)
            fetch_url = incy_url.split("#", 1)[0].strip()
            for hdrs in (
                {"User-Agent": "INCY/3.9.1"},
                {"User-Agent": "Happ/3.24.1"},
                {"User-Agent": "Mozilla/5.0"},
            ):
                try:
                    req = urllib.request.Request(fetch_url, headers=hdrs)
                    body = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", errors="ignore")
                    body_s = body.strip()
                    try:
                        padded = body_s.replace("\n", "").replace("\r", "")
                        padded += "=" * (-len(padded) % 4)
                        dec_body = base64.b64decode(padded).decode("utf-8", errors="ignore")
                    except Exception:
                        dec_body = body_s
                    for chunk in (body_s, dec_body):
                        for it in vfe.extract_v2ray_uris(chunk):
                            s = (it or "").strip()
                            if s and s not in seen:
                                seen.add(s)
                                found.append(s)
                    if found:
                        break
                except Exception:
                    pass
        else:
            for it in vfe.extract_v2ray_uris(incy_url):
                s = (it or "").strip()
                if s and s not in seen:
                    seen.add(s)
                    found.append(s)

    # 1. Ищем happ:// ссылки (включая разрыв строки после crypt5 и в цитатах, без захвата подписи поста)
    happ_matches = re.findall(r"(happ://(?:crypt\d*|add)\s*/\s*[A-Za-z0-9+/=_\-]+(?:\r?\n[A-Za-z0-9+/=_\-]+)*)", raw_text, re.IGNORECASE)
    for raw_h in happ_matches:
        body_part = re.sub(r"\s+", "", raw_h.split("://", 1)[1]).rstrip(".,;:!?")
        candidates = []
        for c in [
            body_part,
            re.sub(r"(={1,2}).*$", r"\1", body_part),
            body_part[:-2] if body_part.endswith("ff") and len(body_part) > 20 else "",
            re.sub(r"(={1,2}).*$", r"\1", body_part[:-2]) if body_part.endswith("ff") and len(body_part) > 20 else "",
        ]:
            if c and ("happ://" + c) not in candidates:
                candidates.append("happ://" + c)
        dec_res = ""
        last_err = ""
        for cand in candidates:
            print(f"[HappTry] len={len(cand)} head={cand[:35]} tail={cand[-10:]}")
            try:
                res = subprocess.run(["/root/.cargo/bin/hpwnr", cand], capture_output=True, text=True, timeout=25)
                print(f"[HappHpwnr] rc={res.returncode} out={res.stdout.strip()[:80]} err={res.stderr.strip()[:80]}")
                if res.returncode == 0 and res.stdout.strip():
                    dec_res = res.stdout.strip()
                    break
                last_err = (res.stderr or res.stdout or "").strip()
            except Exception as e:
                last_err = str(e)
                print(f"[HappHpwnr] exc={e}")

        if not dec_res:
            diag_msg = diag_msg or (f"Ошибка hpwnr: {last_err[:120]}" if last_err else "Локальный дешифратор hpwnr не смог распознать формат ключа")

        if dec_res:
            for line in dec_res.splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith(("http://", "https://")):
                    if line not in _extract_from_text_or_sub.sub_urls:
                        _extract_from_text_or_sub.sub_urls.append(line)
                    fetch_url = line.split("#", 1)[0].strip()
                    fetched_ok = False
                    last_fe = None
                    for hdrs in (
                        {"User-Agent": "Happ/3.24.1"},
                        {"User-Agent": "Mozilla/5.0"},
                        {"User-Agent": "Happ/3.24.1", "x-hwid": "abc123"},
                    ):
                        try:
                            req = urllib.request.Request(fetch_url, headers=hdrs)
                            body = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", errors="ignore")
                            if body.strip():
                                _add(vfe.extract_v2ray_uris(body))
                                fetched_ok = True
                                break
                        except Exception as fe:
                            last_fe = fe
                    if not fetched_ok and last_fe is not None:
                        diag_msg = f"Ссылка расшифрована, но сервер подписки недоступен: {last_fe}"
                        print(f"[HappFetch] err={last_fe}")
                else:
                    _add(vfe.extract_v2ray_uris(line))

    # 2. Обычные ключи из текста
    _add(vfe.extract_v2ray_uris(raw_text))

    # 3. Прямые HTTP(S)-ссылки подписок
    if not found and not happ_matches:
        for url in re.findall(r"https?://[^\s<>\"\']+", raw_text):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Happ/3.24.1"})
                body = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", errors="ignore")
                if body.strip():
                    _add(vfe.extract_v2ray_uris(body))
            except Exception:
                pass

    if happ_matches and not found and not diag_msg:
        diag_msg = "Не удалось расшифровать ссылку Happ (неподдерживаемая версия crypt или пустая подписка)."

    return found, diag_msg

@dp.message(F.document, F.document.file_name == "tm_valid.txt")
async def handle_tm_valid_doc(message: types.Message):
    if message.from_user.id != settings.ADMIN_ID:
        return
    doc = message.document
    try:
        file_info = await bot.get_file(doc.file_id)
        buf = await bot.download_file(file_info.file_path)
        raw_text = buf.read().decode("utf-8", errors="ignore")
        keys = [k.strip() for k in raw_text.splitlines() if k.strip() and "://" in k]
        
        if not keys:
            await message.answer("⚠️ В tm_valid.txt не найдено ключей.")
            return
            
        from app.services.gdrive_helper import upload_subscription
        gdrive_url = upload_subscription("working", "all", "\n".join(keys))
        await message.answer(
            f"✅ <b>Подписка обновлена реальными ключами ТМ!</b>\n"
            f"🔑 Рабочих ключей: <b>{len(keys)}</b>\n"
            f"☁️ Google Drive: <code>{gdrive_url}</code>",
            parse_mode="HTML"
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка обновления подписки: {e}")
    return


# --- 2. УНИВЕРСАЛЬНЫЙ ХЕНДЛЕР ДЛЯ ОСТАЛЬНЫХ ФАЙЛОВ (.dark, .hc, .nm и т.д.) ---
@dp.message(F.document)
async def handle_general_file(message: types.Message):
    if message.chat.type != "private":
        return
    doc = message.document
    if doc.file_name == "tm_valid.txt":
        return # Это обрабатывает верхний хендлер

    import os, tempfile
    from aiogram.types import BufferedInputFile
    import v2ray_file_extractor as vfe

    tmp_path = None
    try:
        file_info = await bot.get_file(doc.file_id)
        buf = await bot.download_file(file_info.file_path)
        raw_bytes = buf.read()
        
        suffix = os.path.splitext(doc.file_name or "file")[1] or ".bin"
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        with os.fdopen(fd, "wb") as tf:
            tf.write(raw_bytes)

        file_uris = vfe.extract_v2ray_uris(tmp_path)
        if not file_uris:
            file_uris = vfe.extract_v2ray_uris(raw_bytes.decode("utf-8", errors="ignore"))

        cap_uris = []
        sub_urls = []
        cap_txt = (message.caption or "").strip()
        if cap_txt:
            cap_uris, _ = _extract_from_text_or_sub(cap_txt)
            sub_urls = getattr(_extract_from_text_or_sub, "sub_urls", []) or []

        uris = list(dict.fromkeys((file_uris or []) + (cap_uris or [])))
        donor_note = _register_forwarded_donor(message)
        admin_donor_block = f"\n{donor_note}" if (donor_note and message.from_user.id == settings.ADMIN_ID) else ""

        if not uris and not sub_urls:
            await message.answer(f"⚠️ Из файла <code>{doc.file_name}</code> не удалось извлечь ключи.{admin_donor_block}", parse_mode="HTML")
            return

        import html as _html
        sub_blk = ""
        if sub_urls:
            links_str = "\n".join(f"<code>{_html.escape(u)}</code>" for u in sub_urls)
            sub_blk = f"🔗 <b>Ссылка на подписку:</b>\n{links_str}\n\n"

        if not uris and sub_urls:
            await message.answer(f"{sub_blk}⚠️ Ключи по подписке не извлечены.{admin_donor_block}", parse_mode="HTML")
            return

        total_cnt = len(uris)
        stats_line = ""
        try:
            total_cnt, stats_line = _format_proto_stats(uris)
        except Exception:
            pass

        _queue_keys_for_parser(uris)
        out_name = f"{doc.file_name}.txt"
        out_bytes = ("\n".join(uris) + "\n").encode("utf-8")
        out_file = BufferedInputFile(out_bytes, filename=out_name)

        caption = (
            f"{sub_blk}"
            f"✅ <b>Успешно расшифровано</b>\n"
            f"📄 Файл: <code>{doc.file_name}</code>\n"
            f"🔑 Найдено ключей: <b>{total_cnt}</b> ({stats_line})\n"
        )
        if admin_donor_block:
            caption += admin_donor_block
        await message.answer_document(document=out_file, caption=caption, parse_mode="HTML")
    except Exception as e:
        await message.answer(f"❌ Ошибка при расшифровке файла <code>{doc.file_name}</code>: {e}", parse_mode="HTML")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


# === ЗАПУСК БОТА ===

@dp.message(StateFilter(None), F.text | F.caption)
async def handle_any_text_keys(message: types.Message, state: FSMContext):
    logging.warning(f"[MAIN_TEXT] uid={message.from_user.id} state={await state.get_state()} text_head={(message.text or "")[:30]!r}")
    if message.chat.type != "private":
        return
    if await state.get_state() is not None:
        return
    import html
    txt = (message.text or message.caption or "").strip()
    if not txt or txt.startswith("/"):
        return
    donor_note = _register_forwarded_donor(message)
    is_adm = (message.from_user.id == settings.ADMIN_ID)
    admin_donor_block = f"\n{donor_note}" if (donor_note and is_adm) else ""
    uris, diag_msg = _extract_from_text_or_sub(txt)
    sub_urls = getattr(_extract_from_text_or_sub, "sub_urls", [])
    if not uris and not sub_urls:
        if diag_msg:
            await message.answer(f"⚠️ {html.escape(diag_msg)}")
        return
    sub_block = ""
    if sub_urls:
        links_str = "\n".join(f"<code>{html.escape(u)}</code>" for u in sub_urls)
        sub_block = f"🔗 <b>Ссылка на подписку:</b>\n{links_str}\n\n"
    if not uris:
        await message.answer(f"{sub_block}⚠️ Ключи по подписке не извлечены: {html.escape(diag_msg)}{admin_donor_block}", parse_mode="HTML")
        return
    _queue_keys_for_parser(uris)
    total, breakdown = _format_proto_stats(uris)
    out_text = "\n".join(uris)
    from aiogram.types import BufferedInputFile
    doc = BufferedInputFile(out_text.encode("utf-8"), filename=f"decrypted_{total}_keys.txt")
    caption = f"{sub_block}✅ Извлечено ключей: <b>{total}</b>\n📊 Протоколы: {breakdown}{admin_donor_block}"
    if len(caption) <= 1024:
        await message.answer_document(doc, caption=caption, parse_mode="HTML")
    else:
        await message.answer(sub_block.strip(), parse_mode="HTML")
        await message.answer_document(
            doc,
            caption=f"✅ Извлечено ключей: <b>{total}</b>\n📊 Протоколы: {breakdown}{admin_donor_block}",
            parse_mode="HTML"
        )

async def subscription_notifier():
    import sqlite3, time
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    from app.services.gdrive_helper import delete_subscription_file
    from app.bot.posts import is_autopost_enabled, publish_test_to_channels, get_autopost_hours
    db_path = "/root/vpn-subscription/subscriptions.db"
    conn = _wal_connect(db_path, timeout=30.0)
    for col in ("test_notified", "vip_warned"):
        try:
            conn.execute(f"ALTER TABLE users ADD COLUMN {col} INTEGER DEFAULT 0")
        except Exception:
            pass
    conn.execute("""
        CREATE TABLE IF NOT EXISTS gdrive_temp_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prefix TEXT,
            user_id INTEGER,
            expires_at INTEGER,
            chat_id TEXT,
            message_id INTEGER
        )
    """)
    for col, ctype in (("chat_id", "TEXT"), ("message_id", "INTEGER")):
        try:
            conn.execute(f"ALTER TABLE gdrive_temp_files ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()

    while True:
        try:
            now_dt = datetime.utcnow()
            now_ts = int(time.time())
            conn = _wal_connect(db_path, timeout=30.0)
            cur = conn.cursor()

            # 1. Удаляем с Google Drive истёкшие файлы, помечаем истёкший пост, а в каждом канале оставляем только 2 последних автопоста
            try: conn.execute("ALTER TABLE gdrive_temp_files ADD COLUMN gdrive_cleaned INTEGER DEFAULT 0")
            except Exception: pass
            cur.execute("SELECT id, prefix, user_id, chat_id, message_id, COALESCE(gdrive_cleaned, 0) FROM gdrive_temp_files WHERE expires_at <= ?", (now_ts,))
            expired_posts = cur.fetchall()
            handled_prefixes = set()
            for row_id, pref, uid_f, ch_id, msg_id, gd_clean in expired_posts:
                if gd_clean == 0:
                    if pref not in handled_prefixes:
                        try:
                            await asyncio.to_thread(delete_subscription_file, uid_f, pref)
                        except Exception as e:
                            logging.error(f"GDrive temp cleanup error: {e}")
                        handled_prefixes.add(pref)
                    if ch_id and msg_id:
                        closed_text = (
                            "⛔️ <b>Раздача этого тестового ключа завершена!</b>\n\n"
                            "🔥 Свежий бесплатный ключ на 2 часа уже опубликован ниже 👇\n"
                            "Или заберите персональный ключ без ожидания в боте: 👉 @ArsenHappBot"
                        )
                        try:
                            await bot.edit_message_text(chat_id=ch_id, message_id=int(msg_id), text=closed_text, parse_mode="HTML", disable_web_page_preview=True)
                        except Exception:
                            pass
                    conn.execute("UPDATE gdrive_temp_files SET gdrive_cleaned = 1 WHERE id = ?", (row_id,))

            # Оставляем в каждом канале только 2 последних автопоста (последний и предпоследний), остальные удаляем
            cur.execute("SELECT DISTINCT chat_id FROM gdrive_temp_files WHERE chat_id IS NOT NULL AND message_id IS NOT NULL")
            for (ch_id,) in cur.fetchall():
                cur.execute("SELECT id, message_id FROM gdrive_temp_files WHERE chat_id = ? AND message_id IS NOT NULL ORDER BY id DESC", (ch_id,))
                ch_msgs = cur.fetchall()
                for old_id, old_msg_id in ch_msgs[2:]:
                    try:
                        await bot.delete_message(chat_id=ch_id, message_id=int(old_msg_id))
                    except Exception as e:
                        logging.warning(f"Post delete skip {ch_id}/{old_msg_id}: {e}")
                    conn.execute("DELETE FROM gdrive_temp_files WHERE id = ?", (old_id,))
            conn.execute("DELETE FROM gdrive_temp_files WHERE (chat_id IS NULL OR message_id IS NULL) AND expires_at <= ?", (now_ts,))
            conn.commit()

            # 2. Авто-публикация нового тест-поста ровно в :00 минут каждые 2 часа, если включено в админке
            if is_autopost_enabled():
                row_last = cur.execute("SELECT value FROM settings WHERE key = 'last_auto_post_ts'").fetchone()
                last_ts = int(row_last[0]) if (row_last and str(row_last[0]).isdigit()) else 0
                ap_h = get_autopost_hours()
                is_exact_mark = (now_dt.minute == 0 and (now_dt.hour % ap_h == 0) and (now_ts - last_ts >= 3000))
                if is_exact_mark or (now_ts - last_ts >= ap_h * 3600 + 60):
                    conn.close()
                    try:
                        await publish_test_to_channels(bot)
                    except Exception as e:
                        logging.error(f"Auto-post 2h error: {e}")
                    conn = _wal_connect(db_path, timeout=30.0)
                    cur = conn.cursor()

            # 3. Проверяем истёкшие тесты юзеров (удаляем файл с Google Drive) и предупреждаем VIP
            cur.execute("SELECT telegram_id, plan, expires_at, COALESCE(test_notified, 0), COALESCE(vip_warned, 0) FROM users WHERE expires_at IS NOT NULL")
            rows = cur.fetchall()
            for tg_id, plan, exp_str, t_not, v_warn in rows:
                try:
                    exp_dt = datetime.fromisoformat(str(exp_str).replace("Z", ""))
                except Exception:
                    continue
                diff_sec = (exp_dt - now_dt).total_seconds()
                if plan == "test" and diff_sec <= 0 and t_not == 0:
                    try:
                        await asyncio.to_thread(delete_subscription_file, tg_id, "test")
                    except Exception as e:
                        logging.error(f"GDrive test delete error for {tg_id}: {e}")
                    await replace_user_link_msg(tg_id, None)
                    if diff_sec > -86400:
                        kb = InlineKeyboardMarkup(inline_keyboard=[
                            [InlineKeyboardButton(text="💎 Купить VIP", callback_data="menu_vip")],
                            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu_main")]
                        ])
                        try:
                            await bot.send_message(
                                tg_id,
                                "⏳ <b>Тестовый доступ (2 часа) завершён!</b>\n\nСсылка отключена. Оформите <b>VIP-подписку</b>, чтобы пользоваться интернетом без ограничений:",
                                reply_markup=kb,
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass
                    conn.execute("UPDATE users SET test_notified = 1 WHERE telegram_id = ?", (tg_id,))
                    conn.commit()
                elif plan == "vip" and 0 < diff_sec <= 86400 and v_warn == 0:
                    kb = InlineKeyboardMarkup(inline_keyboard=[
                        [InlineKeyboardButton(text="💎 Купить VIP", callback_data="menu_vip")],
                        [InlineKeyboardButton(text="👤 Мой профиль", callback_data="my_profile")]
                    ])
                    try:
                        await bot.send_message(
                            tg_id,
                            "⚠️ <b>До окончания VIP-подписки осталось меньше 24 часов!</b>\n\nПродлите подписку заранее, чтобы интернет не отключался:",
                            reply_markup=kb,
                            parse_mode="HTML"
                        )
                    except Exception:
                        pass
                    conn.execute("UPDATE users SET vip_warned = 1 WHERE telegram_id = ?", (tg_id,))
                    conn.commit()
            conn.close()
        except Exception as e:
            logging.error(f"Notifier error: {e}")
        await asyncio.sleep(60)

async def main():
    logging.basicConfig(level=logging.INFO)
    
    # Роутеры уже подключены выше на уровне модуля

    # Очищаем старые вебхуки и запускаем
    await bot.delete_webhook(drop_pending_updates=True)
    asyncio.create_task(subscription_notifier())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
