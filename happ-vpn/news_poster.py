import os
import re
import sys
import json
import sqlite3
import hashlib
import asyncio
import urllib.request
from datetime import datetime, timezone, timedelta
from telethon import TelegramClient

BASE_DIR = "/root/vpn-subscription"
DB_PATH = os.path.join(BASE_DIR, "news_history.db")
TARGET_CHANNEL = "@ArsenVipKeys"

def load_env(path):
    env = {}
    if not os.path.exists(path):
        return env
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env

env = {}
env.update(load_env(os.path.join(BASE_DIR, ".env")))
env.update(load_env(os.path.join(BASE_DIR, ".env.parser")))

API_ID = int(env["API_ID"])
API_HASH = env["API_HASH"]
BOT_TOKEN = env["BOT_TOKEN"]
GEMINI_API_KEY = env["GEMINI_API_KEY"]

raw_channels = env.get("NEWS_CHANNELS") or env.get("CHANNELS", "")
SOURCE_CHANNELS = [c.strip() for c in raw_channels.split(",") if c.strip()]

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS posted_news (
            hash TEXT PRIMARY KEY,
            source TEXT,
            msg_id INTEGER,
            created_at TEXT
        )
    """)
    conn.commit()
    return conn

def is_posted(conn, text_hash):
    cur = conn.execute("SELECT 1 FROM posted_news WHERE hash = ?", (text_hash,))
    return cur.fetchone() is not None

def mark_posted(conn, text_hash, source, msg_id):
    conn.execute(
        "INSERT OR IGNORE INTO posted_news (hash, source, msg_id, created_at) VALUES (?, ?, ?, ?)",
        (text_hash, source, msg_id, datetime.now(timezone.utc).isoformat())
    )
    conn.commit()

def looks_like_news(text):
    if not text or len(text) < 160 or len(text) > 3500:
        return False
    # Отсекаем раздачи ключей, файлов-конфигов и реферальный спам
    bad_patterns = [
        r"vless://", r"vmess://", r"trojan://", r"ss://", r"happ://", r"npvt-ssh://",
        r"\.npvt\b", r"\.dark\b", r"\.hc\b", r"\.ehi\b", r"\.ovpn\b", r"\.hat\b",
        r"npv\s*tunnel", r"dark\s*tunnel", r"http\s*custom", r"napsternet",
        r"(свеж|нов|рабоч|бесплатн|быстр)[а-яё]{1,4}\s+конфиг",
        r"конфиг[а-яё]{0,3}\s+для\s+",
        r"импортир[а-яё]+\s+файл",
        r"купить\s+vpn", r"промокод", r"розыгрыш", r"подпишись\s+на", r"erid:"
    ]
    low = text.lower()
    for p in bad_patterns:
        if re.search(p, low):
            return False
    # Ищем тематические маркеры именно новостей и обновлений
    keywords = [
        "блокиров", "dpi", "тспу", "ркн", "роскомнадзор", "цензур", "ограничен",
        "reality", "xray", "sing-box", "wireguard", "amnezia",
        "обход", "замедлен", "youtube", "ютуб", "telegram", "телеграм",
        "протокол", "обновлен", "релиз", "верси", "уязвим", "закон", "штраф",
        "интернет", "провайдер", "трафик", "безопасност", "приватн"
    ]
    return any(k in low for k in keywords)

def rewrite_with_gemini(raw_text):
    prompt = f"""Ты редактор Telegram-канала @ArsenVipKeys (канал с бесплатными и быстрыми VPN-конфигами, новостями обхода блокировок и обзорами клиентов).

Перепиши исходную новость ниже в авторский пост для @ArsenVipKeys.
Правила:
1. Пиши живым, понятным, экспертным русским языком, без канцелярита и воды.
2. Полностью удали упоминания чужих каналов, @юзернеймы, чужие ссылки и призывы подписываться на кого-то другого.
3. Если исходный текст НЕ является реальной новостью, аналитикой, обзором функции или важным обновлением клиента (например: раздача ключа/файла/конфига для подключения вроде Npv Tunnel, Dark Tunnel, HTTP Custom, анонс новой локации/сервера, реклама, набор в команду, бессмысленный флуд) — верни строго одно слово: SKIP
4. Оформление: цепляющий заголовок с 1–2 уместными эмодзи, 2–3 коротких абзаца или буллита по сути, используй ТОЛЬКО HTML-теги <b> и <i> и символ • для списков (НЕ используй Markdown-символы *, **, #). Длина: 450–900 символов.
5. В конце добавь аккуратную нативную строку в стиле канала: например, что свежие рабочие ключи уже лежат в ленте @ArsenVipKeys выше.

Исходный текст:
{raw_text}"""

    import time
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 900}
    }
    models = ["gemini-flash-latest", "gemini-2.5-flash", "gemini-3.1-flash-lite"]
    last_err = None
    for model in models:
        ver = "v1" if model == "gemini-3.1-flash-lite" else "v1beta"
        url = f"https://generativelanguage.googleapis.com/{ver}/models/{model}:generateContent"
        for attempt in range(2):
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-goog-api-key": GEMINI_API_KEY}
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return data["candidates"][0]["content"]["parts"][0]["text"].strip()
            except Exception as e:
                last_err = f"{model}: {e}"
                time.sleep(3)
    raise RuntimeError(last_err)

def send_telegram_post(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TARGET_CHANNEL,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))

async def main():
    dry_run = "--dry-run" in sys.argv
    conn = init_db()
    client = TelegramClient(os.path.join(BASE_DIR, "news_session"), API_ID, API_HASH)
    await client.start()

    cutoff = datetime.now(timezone.utc) - timedelta(hours=36)
    candidates = []

    for ch in SOURCE_CHANNELS:
        try:
            async for msg in client.iter_messages(ch, limit=25):
                if not msg.message or msg.document or msg.date < cutoff:
                    continue
                if not looks_like_news(msg.message):
                    continue
                norm = re.sub(r"\s+", " ", msg.message.strip())
                h = hashlib.sha256(norm[:300].encode("utf-8")).hexdigest()
                if is_posted(conn, h):
                    continue
                candidates.append((msg.date, ch, msg.id, h, msg.message.strip()))
        except Exception as e:
            print(f"[WARN] Ошибка чтения {ch}: {e}")

    await client.disconnect()

    candidates.sort(key=lambda x: x[0], reverse=True)
    print(f"Найдено кандидатов: {len(candidates)}")

    for dt, ch, msg_id, h, raw_text in candidates:
        print(f"Пробуем кандидата из {ch} (msg_id={msg_id})...")
        try:
            rewritten = rewrite_with_gemini(raw_text)
        except Exception as e:
            print(f"[ERR] Gemini: {e}")
            continue

        if not rewritten or rewritten.strip().upper().startswith("SKIP"):
            mark_posted(conn, h, ch, msg_id)
            print("-> Gemini отклонил (SKIP), помечено как обработанное.")
            continue

        print("\n--- ГОТОВЫЙ ПОСТ ---")
        print(rewritten)
        print("--------------------\n")

        if not dry_run:
            res = send_telegram_post(rewritten)
            if res.get("ok"):
                mark_posted(conn, h, ch, msg_id)
                print(f"[OK] Опубликовано в {TARGET_CHANNEL}!")
            else:
                print(f"[ERR] Telegram API: {res}")
        break

if __name__ == "__main__":
    asyncio.run(main())
