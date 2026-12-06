import time
import random
import base64
import logging
import sqlite3

def _wal_connect(db_path, timeout=15.0):
    c = sqlite3.connect(db_path, timeout=timeout)
    try:
        c.execute("PRAGMA journal_mode=WAL;")
        c.execute("PRAGMA busy_timeout=15000;")
    except Exception:
        pass
    return c

import requests
from datetime import datetime, timezone, timedelta
from aiogram import Router, F, types
from app.core.config import settings
from app.bot.keyboards import _btn
from app.services.gdrive_helper import upload_subscription

router = Router()
DB_PATH = "/root/vpn-subscription/subscriptions.db"

POST_TEXT = """{random_title}

<pre><code>{happ_link}</code></pre>

📥 <b>Клиенты:</b> <a href='https://www.happ.su/main/ru'>Happ</a> | <a href='https://incy.cc/'>Incy</a> | <a href='https://github.com/hiddify/hiddify-app/releases/latest'>Hiddify</a> | <a href='https://github.com/2dust/v2rayNG/releases'>v2rayNG</a> | <a href='https://github.com/eleutherifer/NekoBoxPlus/releases'>NekoBox+</a> | <a href='https://github.com/throneproj/ThroneForAndroid'>Throne</a>
🌉 <b>Не коннектит напрямую?</b> <a href='https://t.me/ArsenGaids/430'>Инструкция по настройке каскада</a>
⏰ <b>Действует:</b> с <code>{start_tm}</code> до <code>{end_tm}</code> (ТМ)

🎁 <b>Партнёрка 50%:</b> зови друзей в @ArsenHappBot — получай <b>50% дохода</b> с покупок рефералов + <b>1$ на счёт</b> (хватит на <b>тест на 7 дней</b>)!

<tg-spoiler>🔓 <b>Секретная фишка:</b> @ArsenHappBot умеет расшифровывать закрытые подписки <b>Happ</b> и <b>Incy</b> — просто перешлите в бот сообщение с подпиской!</tg-spoiler>

🔑 <b>Ключи:</b> @ArsenVipKeys
📖 <b>Гайды:</b> @ArsenGaids
💬 <b>Поддержка:</b> @ArsenSupportBot

#happ #vpn #vpntm #vless #trojan #freevpn #tmcell #agts #arsenvipkeys"""

def fmt_hours(h: int) -> str:
    if h % 10 == 1 and h % 100 != 11:
        return f"{h} час"
    elif 2 <= h % 10 <= 4 and not (12 <= h % 100 <= 14):
        return f"{h} часа"
    return f"{h} часов"

def get_autopost_hours() -> int:
    conn = _wal_connect(DB_PATH, timeout=30.0)
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    row = conn.execute("SELECT value FROM settings WHERE key = 'autopost_hours'").fetchone()
    conn.close()
    if row and str(row[0]).isdigit() and 1 <= int(row[0]) <= 24:
        return int(row[0])
    return 2

def get_happ_link(url: str):
    try:
        resp = requests.post("https://crypto.happ.su/api-v2.php", json={"url": url}, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        resp.raise_for_status()
        return resp.json().get("encrypted_link")
    except Exception as e:
        logging.error(f"API Happ: {e}")
        return None

def is_autopost_enabled() -> bool:
    conn = _wal_connect(DB_PATH, timeout=30.0)
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    row = conn.execute("SELECT value FROM settings WHERE key = 'auto_post_2h'").fetchone()
    if row is None:
        conn.execute("INSERT INTO settings (key, value) VALUES ('auto_post_2h', '1')")
        conn.commit()
        conn.close()
        return True
    conn.close()
    return str(row[0]) == "1"

async def publish_test_to_channels(bot_inst):
    try:
        with open("/root/vpn-subscription/working_keys.txt", "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
    except Exception:
        lines = []
    if not lines:
        return False, "Нет рабочих ключей в working_keys.txt"

    lines = lines[:15]
    keys_text = "\n".join(lines)
    hours = get_autopost_hours()
    h_str = fmt_hours(hours)

    now_ts = int(time.time())
    expire_ts = now_ts + (hours * 3600)
    file_prefix = f"post_{now_ts}"
    srv_cnt = len(lines)

    title_b64 = base64.b64encode(f"ArsenKeys⚡ | Тест {hours}ч ({srv_cnt} серверов)".encode("utf-8")).decode("utf-8")
    announce_b64 = base64.b64encode(f"🎁 Бесплатный тест на {h_str}!\n🤖 Бот: @ArsenHappBot".encode("utf-8")).decode("utf-8")
    meta = (
        f"#providerid eKcdssxi\n"
        f"#profile-title: base64:{title_b64}\n"
        f"#profile-update-interval: 1\n"
        f"#support-url: https://t.me/ArsenSupportBot\n"
        f"#profile-web-page-url: https://t.me/ArsenVipKeys\n"
        f"#announce: base64:{announce_b64}\n"
        f"#subscription-userinfo: upload=0; download=0; total=0; expire={expire_ts}\n\n"
    )
    link = upload_subscription(0, file_prefix, meta + keys_text)
    if not link:
        return False, "Ошибка Google Drive"
    happ_link = get_happ_link(link)
    if not happ_link:
        return False, "Ошибка API Happ"

    titles = [
        f"🚀 Тестовый доступ на {h_str} открыт!",
        f"⚡️ Ловите свежие ключи на {h_str}!",
        f"🎁 Пробуйте наш VPN бесплатно {h_str}!",
        f"🔥 Новые серверы на {h_str} уже ждут вас!",
        f"💎 Тестовый доступ на {h_str}!"
    ]
    tz_tm = timezone(timedelta(hours=5))
    dt_start = datetime.fromtimestamp(now_ts, tz=tz_tm).strftime("%H:%M")
    dt_end = datetime.fromtimestamp(expire_ts, tz=tz_tm).strftime("%H:%M")
    final_text = POST_TEXT.format(
        random_title=random.choice(titles),
        happ_link=happ_link,
        support_bot=settings.SUPPORT_BOT,
        start_tm=dt_start,
        end_tm=dt_end
    )

    conn = _wal_connect(DB_PATH, timeout=30.0)
    conn.execute("CREATE TABLE IF NOT EXISTS gdrive_temp_files (id INTEGER PRIMARY KEY AUTOINCREMENT, prefix TEXT, user_id INTEGER, expires_at INTEGER, chat_id TEXT, message_id INTEGER)")
    channels = [row[0] for row in conn.execute("SELECT channel_id FROM sponsors").fetchall()]
    success = 0
    for ch in channels:
        try:
            post_kb = types.InlineKeyboardMarkup(inline_keyboard=[[_btn("💎 Получить VIP-подписку", style="success", url="https://t.me/ArsenHappBot?start=from_channel")]])
            sent = await bot_inst.send_message(chat_id=ch, text=final_text, reply_markup=post_kb, parse_mode="HTML", disable_web_page_preview=True)
            conn.execute("INSERT INTO gdrive_temp_files (prefix, user_id, expires_at, chat_id, message_id) VALUES (?, ?, ?, ?, ?)", (file_prefix, 0, expire_ts, str(ch), sent.message_id))
            success += 1
        except Exception as e:
            logging.error(f"Ошибка постинга в {ch}: {e}")
    if success == 0:
        conn.execute("INSERT INTO gdrive_temp_files (prefix, user_id, expires_at, chat_id, message_id) VALUES (?, ?, ?, NULL, NULL)", (file_prefix, 0, expire_ts))
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    for ch in channels:
        old_rows = conn.execute("SELECT id, message_id FROM gdrive_temp_files WHERE chat_id = ? AND message_id IS NOT NULL ORDER BY id DESC", (str(ch),)).fetchall()
        for old_id, old_msg_id in old_rows[2:]:
            try:
                await bot_inst.delete_message(chat_id=ch, message_id=int(old_msg_id))
            except Exception:
                pass
            conn.execute("DELETE FROM gdrive_temp_files WHERE id = ?", (old_id,))
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('last_auto_post_ts', ?)", (str(now_ts),))
    conn.commit()
    conn.close()
    return True, f"✅ Отправлено в {success} каналов (ключ действует {h_str})!"
