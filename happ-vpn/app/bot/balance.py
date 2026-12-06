from aiogram import types, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest
from app.core.config import settings
from app.core.database import async_session
from app.services.subscription import create_or_extend_sub
import sqlite3
import re

router = Router()
DB_PATH = "/root/vpn-subscription/subscriptions.db"

class TopUpStates(StatesGroup):
    waiting_receipt = State()
    waiting_amount = State()
    waiting_name_vip = State()
    admin_custom_amount = State()

# Вспомогательная функция для безопасного редактирования
async def safe_edit_msg(message: types.Message, text: str, markup=None, banner: str = None):
    import os
    from aiogram.types import FSInputFile, InputMediaPhoto
    path = f"/root/vpn-subscription/assets/banners/{banner}.jpg" if banner else ""
    has_banner = bool(path and os.path.exists(path))
    has_photo = bool(getattr(message, "photo", None))
    try:
        if has_banner and has_photo:
            await message.edit_media(
                media=InputMediaPhoto(media=FSInputFile(path), caption=text[:1024], parse_mode="HTML"),
                reply_markup=markup
            )
            return
        elif not has_banner and not has_photo:
            await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            return
    except Exception as e:
        if "message is not modified" in str(e).lower():
            return
    try:
        await message.delete()
    except Exception:
        pass
    if has_banner:
        await message.answer_photo(photo=FSInputFile(path), caption=text[:1024], reply_markup=markup, parse_mode="HTML")
    else:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")

# Функция для отправки нового сообщения с удалением старого (для нижней кнопки)
async def send_clean_msg(message: types.Message, text: str, markup=None):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT last_msg_id FROM users WHERE telegram_id = ?", (message.chat.id,))
    row = cur.fetchone()
    if row and row[0]:
        try: await message.bot.delete_message(chat_id=message.chat.id, message_id=row[0])
        except: pass
    
    sent = await message.answer(text, reply_markup=markup, parse_mode="HTML")
    conn.execute("UPDATE users SET last_msg_id = ? WHERE telegram_id = ?", (sent.message_id, message.chat.id))
    conn.commit()
    conn.close()

def get_balance_text_and_kb(user_id, from_profile: bool = False):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT balance FROM users WHERE telegram_id = ?", (user_id,))
    row = cur.fetchone()
    balance = row[0] if row and row[0] else 0.0
    
    cur.execute("SELECT amount, type, created_at FROM transactions WHERE user_id = ? ORDER BY id DESC LIMIT 5", (user_id,))
    trans = cur.fetchall()
    conn.close()
    
    text = f"💳 <b>Ваш личный баланс</b>\n\n💰 Текущий баланс: <b>{balance:.2f} USDT</b>\n\n"
    if trans:
        text += "📊 <b>Последние операции:</b>\n"
        for t in trans:
            sign = "+" if t[0] > 0 else ""
            text += f"{sign}{t[0]:.2f} USDT - {t[1]} ({t[2][:10]})\n"
    else:
        text += "📊 <i>У вас пока нет операций.</i>"
        
    from app.bot.keyboards import _btn
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_btn("💵 Пополнить баланс", style="success", callback_data="top_up_from_profile" if from_profile else "top_up_menu")],
        [_btn("📜 Вся история операций", style="primary", callback_data="full_history")],
        [_btn("🆘 Поддержка", url="https://t.me/ArsenSupportBot")],
        [_btn("⬅️ Назад в профиль" if from_profile else "⬅️ Назад в меню", callback_data="my_profile" if from_profile else "menu_main")]
    ])
    return text, kb

def get_topup_kb(back_cb: str = "back_to_balance"):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💵 Ручное (TMCELL)", callback_data="top_up_manual")],
        [InlineKeyboardButton(text="⭐️ Telegram Stars (Скоро)", callback_data="soon")],
        [InlineKeyboardButton(text="🪙 Crypto USDT (Скоро)", callback_data="soon")],
        [InlineKeyboardButton(text="🆘 Поддержка", url="https://t.me/ArsenSupportBot")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=back_cb)]
    ])

@router.message(F.text.contains("Баланс"))
async def show_balance_msg(message: types.Message):
    text, kb = get_balance_text_and_kb(message.from_user.id)
    await send_clean_msg(message, text, kb)

@router.callback_query(F.data.in_({"back_to_balance", "balance_from_profile"}))
async def back_to_balance_cb(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    from_prof = callback.data == "balance_from_profile"
    text, kb = get_balance_text_and_kb(callback.from_user.id, from_profile=from_prof)
    await safe_edit_msg(callback.message, text, kb)
    await callback.answer()

@router.callback_query(F.data.in_({"top_up_menu", "top_up_from_profile"}))
async def top_up_menu(callback: types.CallbackQuery):
    import sqlite3 as _sq
    _c = _sq.connect("/root/vpn-subscription/subscriptions.db", timeout=30.0)
    _r = _c.execute("SELECT balance FROM users WHERE telegram_id = ?", (callback.from_user.id,)).fetchone()
    _c.close()
    bal = float(_r[0]) if (_r and _r[0] is not None) else 0.0
    back_cb = "balance_from_profile" if callback.data == "top_up_from_profile" else "back_to_balance"
    text = (
        f"💰 <b>Пополнение баланса</b>\n"
        f"💵 Текущий баланс: <b>{bal:.2f} USDT</b>\n\n"
        f"Выберите удобный способ. Средства зачисляются моментально (кроме ручного метода)."
    )
    await safe_edit_msg(callback.message, text, get_topup_kb(back_cb))
    await callback.answer()

@router.callback_query(F.data == "full_history")
async def full_history(callback: types.CallbackQuery):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT amount, type, created_at FROM transactions WHERE user_id = ? ORDER BY id DESC LIMIT 20", (callback.from_user.id,))
    trans = cur.fetchall()
    conn.close()
    
    if not trans:
        text = "📜 <b>История операций пуста</b>\n\nВы еще не совершали покупок или пополнений."
    else:
        text = "📜 <b>История операций (последние 20):</b>\n\n"
        for t in trans:
            sign = "+" if t[0] > 0 else ""
            text += f"{sign}{t[0]:.2f} USDT | {t[1]} | {t[2][:16]}\n"
            
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_balance")]])
    await safe_edit_msg(callback.message, text, kb)
    await callback.answer()

@router.callback_query(F.data == "soon")
async def soon_cb(callback: types.CallbackQuery):
    await callback.answer("Скоро будет!", show_alert=True)

@router.callback_query(F.data == "top_up_manual")
async def top_up_manual(callback: types.CallbackQuery, state: FSMContext):
    text = (
        "💵 <b>Пополнение через TMCELL</b>\n\n"
        "📋 <b>Инструкция:</b>\n"
        f"1️⃣ Напишите админу @{settings.SUPPORT_BOT} и уточните <b>актуальный номер</b> TMCELL (он может меняться).\n"
        "2️⃣ Переведите нужную сумму на этот номер.\n"
        "3️⃣ Вернитесь сюда и нажмите кнопку «Отправить чек» ниже.\n\n"
        "💱 <b>Курс:</b> 1 USDT ≈ 20 манат\n\n"
        "⚠️ <i>Важно: уточни номер у админа ПЕРЕД переводом!</i>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📸 Отправить чек", callback_data="send_receipt")],
        [InlineKeyboardButton(text="🆘 Написать в поддержку", url="https://t.me/ArsenSupportBot")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="top_up_menu")]
    ])
    await safe_edit_msg(callback.message, text, kb)
    await callback.answer()

@router.callback_query(F.data == "send_receipt")
async def send_receipt(callback: types.CallbackQuery, state: FSMContext):
    text = "📸 Отправь скриншот перевода следующим сообщением.\n\n<i>Для отмены нажми кнопку ниже.</i>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="back_to_balance")]])
    await safe_edit_msg(callback.message, text, kb)
    await state.set_state(TopUpStates.waiting_receipt)
    await callback.answer()

@router.message(TopUpStates.waiting_receipt, F.photo | F.document)
async def process_receipt(message: types.Message, state: FSMContext):
    if message.photo:
        await state.update_data(receipt_type="photo", receipt_id=message.photo[-1].file_id)
    else:
        await state.update_data(receipt_type="document", receipt_id=message.document.file_id)
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="back_to_balance")]])
    text = "✅ <b>Чек получен!</b>\n\n🔢 Введите сумму в USDT, которую перевели (например: <code>5</code>):"
    await message.answer(text, reply_markup=cancel_kb, parse_mode="HTML")
    await state.set_state(TopUpStates.waiting_amount)

@router.message(TopUpStates.waiting_receipt)
async def process_receipt_invalid(message: types.Message):
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="back_to_balance")]])
    await message.answer("⚠️ Пожалуйста, отправьте <b>скриншот (фото) или файл чека</b>.", reply_markup=cancel_kb, parse_mode="HTML")

@router.message(TopUpStates.waiting_amount)
async def process_amount(message: types.Message, state: FSMContext):
    import html
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="back_to_balance")]])
    try:
        amt = round(float((message.text or "").replace(",", ".")), 2)
        if amt <= 0:
            raise ValueError
    except Exception:
        await message.answer("❌ Неверный ввод. Введите число в USDT (например: <code>5.5</code>):", reply_markup=cancel_kb, parse_mode="HTML")
        return

    data = await state.get_data()
    r_type = data.get("receipt_type")
    r_id = data.get("receipt_id")
    u_name = html.escape(message.from_user.full_name or "Без имени")
    u_tag = f" (@{message.from_user.username})" if message.from_user.username else ""
    tmt_est = round(amt * 20, 2)

    caption = (
        f"🔔 <b>Новая заявка на пополнение!</b>\n\n"
        f"👤 Клиент: <b>{u_name}</b>{u_tag}\n"
        f"🆔 ID: <code>{message.from_user.id}</code>\n"
        f"💵 Заявлено: <b>{amt} USDT</b> <i>(~{tmt_est} TMT)</i>\n\n"
        f"Проверьте чек и выберите действие:"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Начислить {amt} USDT", callback_data=f"approve_{message.from_user.id}_{amt}")],
        [InlineKeyboardButton(text="✏️ Ввести свою сумму", callback_data=f"customamt_{message.from_user.id}"), InlineKeyboardButton(text="❌ Отклонить", callback_data=f"rejecttopup_{message.from_user.id}")]
    ])
    if r_type == "photo" and r_id:
        await message.bot.send_photo(chat_id=settings.ADMIN_ID, photo=r_id, caption=caption, reply_markup=kb, parse_mode="HTML")
    elif r_type == "document" and r_id:
        await message.bot.send_document(chat_id=settings.ADMIN_ID, document=r_id, caption=caption, reply_markup=kb, parse_mode="HTML")
    else:
        await message.bot.send_message(chat_id=settings.ADMIN_ID, text=caption, reply_markup=kb, parse_mode="HTML")

    back_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ В баланс", callback_data="back_to_balance")]])
    await message.answer("✅ <b>Чек и заявка отправлены админу!</b>\nОжидайте проверки и зачисления.", reply_markup=back_kb, parse_mode="HTML")
    await state.clear()

async def _edit_admin_ticket(msg: types.Message, status_line: str):
    if msg.caption is not None:
        base = msg.caption.split("\n\nПроверьте чек")[0]
        await msg.edit_caption(caption=f"{base}\n\n{status_line}", parse_mode="HTML")
    else:
        await msg.edit_text(status_line, parse_mode="HTML")

@router.callback_query(F.data.startswith("approve_"))
async def admin_approve(callback: types.CallbackQuery):
    if callback.from_user.id != settings.ADMIN_ID:
        return
    parts = callback.data.split("_")
    user_id = int(parts[1])
    amt = round(float(parts[2]), 2)

    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE users SET balance = COALESCE(balance, 0) + ? WHERE telegram_id = ?", (amt, user_id))
    conn.execute("INSERT INTO transactions (user_id, amount, type) VALUES (?, ?, 'Пополнение от админа')", (user_id, amt))
    conn.commit()
    conn.close()

    await _edit_admin_ticket(callback.message, f"✅ <b>Начислено {amt} USDT</b> для <code>{user_id}</code>")
    try:
        await callback.bot.send_message(user_id, f"💰 <b>Ваш баланс пополнен на {amt} USDT!</b>\n\nМожете купить VIP в главном меню.", parse_mode="HTML")
    except Exception:
        pass
    await callback.answer("Начислено!")

@router.callback_query(F.data.startswith("customamt_"))
async def admin_custom_amt_start(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != settings.ADMIN_ID:
        return
    user_id = int(callback.data.split("_")[1])
    await state.update_data(target_user_id=user_id, ticket_msg_id=callback.message.message_id, is_caption=(callback.message.caption is not None), orig_caption=(callback.message.caption or ""))
    await state.set_state(TopUpStates.admin_custom_amount)
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена ввода", callback_data="cancel_admin_amt")]])
    await callback.message.answer(
        f"✏️ <b>Введите фактическую сумму в USDT</b> для клиента <code>{user_id}</code>\n"
        f"<i>(Курс: 1 USDT ≈ 20 манат. Например: <code>0.75</code> или <code>2.5</code>)</i>:",
        reply_markup=cancel_kb,
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "cancel_admin_amt")
async def cancel_admin_amt_cb(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.answer("Ввод отменён")

@router.message(TopUpStates.admin_custom_amount)
async def admin_custom_amt_save(message: types.Message, state: FSMContext):
    if message.from_user.id != settings.ADMIN_ID:
        return
    try:
        amt = round(float((message.text or "").replace(",", ".")), 2)
        if amt <= 0:
            raise ValueError
    except Exception:
        await message.answer("❌ Введите корректное число в USDT (например: <code>1.5</code>):", parse_mode="HTML")
        return

    data = await state.get_data()
    user_id = data["target_user_id"]
    ticket_msg_id = data.get("ticket_msg_id")
    is_caption = data.get("is_caption", False)
    orig_caption = data.get("orig_caption", "")

    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE users SET balance = COALESCE(balance, 0) + ? WHERE telegram_id = ?", (amt, user_id))
    conn.execute("INSERT INTO transactions (user_id, amount, type) VALUES (?, ?, 'Пополнение (пересчёт админа)')", (user_id, amt))
    conn.commit()
    conn.close()

    status_line = f"✅ <b>Начислено после проверки чека: {amt} USDT</b> для <code>{user_id}</code>"
    if ticket_msg_id:
        try:
            if is_caption:
                base = orig_caption.split("\n\nПроверьте чек")[0]
                await message.bot.edit_message_caption(chat_id=settings.ADMIN_ID, message_id=ticket_msg_id, caption=f"{base}\n\n{status_line}", parse_mode="HTML")
            else:
                await message.bot.edit_message_text(chat_id=settings.ADMIN_ID, message_id=ticket_msg_id, text=status_line, parse_mode="HTML")
        except Exception:
            pass

    await message.answer(status_line, parse_mode="HTML")
    try:
        await message.bot.send_message(
            user_id,
            f"💰 <b>Чек проверен! Ваш баланс пополнен на {amt} USDT.</b>\n\nМожете оформить VIP в главном меню.",
            parse_mode="HTML"
        )
    except Exception:
        pass
    await state.clear()

@router.callback_query(F.data.startswith("rejecttopup_"))
async def admin_reject_topup(callback: types.CallbackQuery):
    if callback.from_user.id != settings.ADMIN_ID:
        return
    user_id = int(callback.data.split("_")[1])
    await _edit_admin_ticket(callback.message, f"❌ <b>Заявка отклонена</b> для <code>{user_id}</code>")
    supp_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🆘 Написать в поддержку", url="https://t.me/ArsenSupportBot")]])
    try:
        await callback.bot.send_message(
            user_id,
            "❌ <b>Заявка на пополнение отклонена.</b>\n\nЕсли произошла ошибка, напишите в поддержку с повторным скриншотом чека.",
            reply_markup=supp_kb,
            parse_mode="HTML"
        )
    except Exception:
        pass
    await callback.answer("Заявка отклонена")

def clean_vip_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Zа-яА-ЯёЁ0-9\s\-]", "", raw or "").strip()
    return cleaned[:20].strip() if re.match(r"^[a-zA-Zа-яА-ЯёЁ0-9\s\-]{2,20}$", cleaned[:20].strip()) else ""

async def complete_vip_order(target_msg: types.Message, tg_id: int, client_name: str, days: int, price: float):
    import base64, html
    from app.services.gdrive_helper import upload_subscription
    async with async_session() as session:
        user = await create_or_extend_sub(session, tg_id, client_name, days, "vip")
        conn = sqlite3.connect(DB_PATH)
        conn.execute("UPDATE users SET balance = balance - ? WHERE telegram_id = ?", (price, tg_id))
        conn.execute("INSERT INTO transactions (user_id, amount, type) VALUES (?, ?, 'Покупка VIP')", (tg_id, -price))
        cur = conn.cursor()
        cur.execute("SELECT referrer_id FROM users WHERE telegram_id = ?", (tg_id,))
        r_row = cur.fetchone()
        if r_row and r_row[0]:
            ref_id = r_row[0]
            bonus = round(price * 0.50, 2)
            if bonus > 0:
                conn.execute("UPDATE users SET balance = COALESCE(balance, 0) + ? WHERE telegram_id = ?", (bonus, ref_id))
                conn.execute("INSERT INTO transactions (user_id, amount, type) VALUES (?, ?, 'Реферальный бонус (50%)')", (ref_id, bonus))
                try:
                    await target_msg.bot.send_message(
                        ref_id,
                        f"🎁 <b>Ваш друг оплатил VIP-подписку!</b>\n💰 На ваш баланс начислено: <b>+{bonus:.2f} USDT</b> (50%)",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
        conn.commit()
        conn.close()

        with open("/root/vpn-subscription/working_keys.txt", "r") as f:
            keys_text = f.read().strip()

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
        link = upload_subscription(user.telegram_id, "vip", meta + keys_text) or "Ошибка Google Drive. Обратитесь в поддержку."

        exp = user.expires_at.strftime("%Y-%m-%d %H:%M")
        text = (
            f"🎉 <b>VIP-подписка оформлена!</b>\n"
            f"👤 Клиент: <b>{html.escape(client_name)}</b>\n"
            f"⏳ Действует до: <code>{exp}</code>\n"
            f"💳 Списано с баланса: <b>{price:.2f} USDT</b>\n\n"
            f"🔗 <b>Ваша универсальная ссылка VIP-подписки:</b>\n<code>{link}</code>\n\n"
            f"💡 <i>Скопируйте ссылку и импортируйте её в приложение <b>Happ</b>.</i>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📖 Как подключить", callback_data="how_to_connect"), InlineKeyboardButton(text="👤 В профиль", callback_data="my_profile")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu_main")]
        ])
        sent = await target_msg.answer(text, reply_markup=kb, parse_mode="HTML")
        try:
            from app.bot.main import replace_user_link_msg
            await replace_user_link_msg(tg_id, sent.message_id)
        except Exception:
            pass

@router.callback_query(F.data.startswith("buy_vip_"))
async def process_vip_purchase(callback: types.CallbackQuery, state: FSMContext):
    days = int(callback.data.split("_")[2].replace("d", ""))
    prices = {7: 1.0, 30: 3.0, 90: 8.0}
    price = prices.get(days, 0)

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT balance FROM users WHERE telegram_id = ?", (callback.from_user.id,))
    row = cur.fetchone()
    balance = row[0] if row and row[0] else 0.0
    conn.close()

    if balance < price:
        need = price - balance
        text = (
            f"❌ <b>Недостаточно средств на балансе</b>\n\n"
            f"💰 Ваш баланс: <b>{balance:.2f} USDT</b>\n"
            f"💎 Тариф ({days} дн.): <b>{price:.2f} USDT</b>\n"
            f"➕ Не хватает: <b>{need:.2f} USDT</b>\n\n"
            f"Пополните баланс и повторите покупку:"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💵 Пополнить баланс", callback_data="top_up_menu")],
            [InlineKeyboardButton(text="⬅️ Назад к тарифам", callback_data="menu_vip")]
        ])
        await safe_edit_msg(callback.message, text, kb)
        await callback.answer()
        return

    tg_name = clean_vip_name(callback.from_user.first_name)
    if tg_name:
        try: await callback.message.delete()
        except: pass
        await complete_vip_order(callback.message, callback.from_user.id, tg_name, days, price)
        await callback.answer("✅ VIP оформлен!")
        return

    await state.update_data(days=days, plan="vip", price=price)
    back_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к тарифам", callback_data="menu_vip")]])
    await safe_edit_msg(callback.message, "📝 <b>Введите ваше имя для подписки</b> <i>(2–20 букв или цифр)</i>:\n\n<i>Например: Павел или Arsen</i>", back_kb)
    await state.set_state(TopUpStates.waiting_name_vip)
    await callback.answer()

@router.message(TopUpStates.waiting_name_vip)
async def process_vip_name(message: types.Message, state: FSMContext):
    try: await message.delete()
    except: pass
    raw = (message.text or "").strip()
    if not re.match(r"^[a-zA-Zа-яА-ЯёЁ0-9\s\-]{2,20}$", raw):
        back_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к тарифам", callback_data="menu_vip")]])
        await message.answer("❌ <b>Недопустимое имя!</b> Введите 2–20 букв или цифр:", reply_markup=back_kb, parse_mode="HTML")
        return
    data = await state.get_data()
    await complete_vip_order(message, message.from_user.id, raw, data.get("days", 7), data.get("price", 1.0))
    await state.clear()
