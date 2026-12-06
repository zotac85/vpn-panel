import os
import sys
import json
import time
import sqlite3
import urllib.request
from datetime import datetime, timezone

BASE_DIR = "/root/vpn-subscription"
DB_PATH = os.path.join(BASE_DIR, "guides_history.db")
TARGET_CHANNEL = "@ArsenGaid"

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

env = load_env(os.path.join(BASE_DIR, ".env"))
BOT_TOKEN = env["BOT_TOKEN"]
GEMINI_API_KEY = env["GEMINI_API_KEY"]

TOPICS = [
    ("happ_start", "Happ (iOS и Android): пошаговая инструкция по добавлению ключа (vless:// / happ://) и первому запуску"),
    ("v2rayng_start", "v2rayNG (Android): как импортировать ключ из буфера обмена, проверить задержку и подключиться"),
    ("streisand_start", "Streisand (iPhone / iPad): полная настройка с нуля, добавление подписки и включение VPN"),
    ("hiddify_start", "Hiddify Next (Android, iOS, Windows, macOS): универсальный клиент — как добавить конфиг и выбрать режим работы"),
    ("nekobox_android", "NekoBox для Android: быстрый старт, импорт VLESS/Trojan ключей и проверка скорости"),
    ("nekoray_pc", "Nekoray / Nekobox для Windows: как запустить VPN на компьютере в режиме TUN (системный прокси)"),
    ("happ_subscription", "Подписки в Happ: как добавить ссылку-подписку и настроить автообновление серверов при запуске"),
    ("ping_check", "Как правильно проверять пинг серверов в v2rayNG и Happ (Real Delay vs TCPing) и выбирать самый быстрый ключ"),
    ("split_tunneling_android", "Раздельное туннелирование (Per-App Proxy) на Android: как пустить через VPN только YouTube и Instagram, а банки оставить напрямую"),
    ("routing_ru_bypass", "Маршрутизация (Routing) в VPN-клиентах: как настроить обход локальных сайтов и приложений без постоянного отключения VPN"),
    ("v2rayng_autoupdate", "Автообновление подписок в v2rayNG: как сделать, чтобы список рабочих серверов обновлялся сам"),
    ("foxray_ios", "FoXray для iOS: альтернативный клиент для VLESS/Reality — пошаговая настройка и импорт ключей"),
    ("karing_guide", "Karing (iOS, Android, Windows): удобный клиент на ядре sing-box — настройка в 4 шага"),
    ("not_working_fix", "Ключ подключился, но интернет не грузит: 5 быстрых шагов диагностики и исправления проблемы"),
    ("dns_leak_setup", "Настройка DNS в v2rayNG и Happ: зачем менять DNS и как избавиться от подвисаний при открытии сайтов"),
    ("fragmentation_dpi", "Что такое фрагментация пакетов (Fragment) в v2rayNG/Happ и как включить её для обхода жёсткого DPI"),
    ("battery_optimization", "Почему VPN отключается при блокировке экрана на Android и как убрать приложение из энергосбережения"),
    ("qrcode_share", "Как быстро перенести рабочий VPN-ключ с телефона на другой телефон или ПК через QR-код"),
    ("vless_reality_explained", "Что такое VLESS + Reality простыми словами и почему этот протокол работает стабильнее обычного WireGuard и OpenVPN"),
    ("amnezia_vpn_guide", "AmneziaVPN: как подключиться по готовому ключу или файлу конфигурации на телефоне и ПК"),
    ("v2box_ios", "V2Box для iPhone: пошаговая инструкция по импорту VLESS-конфигов и проверке скорости соединения"),
    ("subscription_vs_key", "В чём разница между одиночным ключом (vless://) и ссылкой-подпиской — что удобнее использовать каждый день"),
    ("windows_tun_vs_proxy", "Режим системного прокси против TUN-режима на Windows (Hiddify / Nekoray): что выбрать для игр, браузера и Telegram"),
    ("security_hygiene", "Безопасность при использовании бесплатных VPN-ключей: чего не стоит делать при включённом публичном конфиге")
]

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS posted_guides (
            slug TEXT PRIMARY KEY,
            topic TEXT,
            created_at TEXT
        )
    """)
    conn.commit()
    return conn

def get_next_topic(conn):
    cur = conn.execute("SELECT slug FROM posted_guides")
    done = {row[0] for row in cur.fetchall()}
    for slug, topic in TOPICS:
        if slug not in done:
            return slug, topic
    return None, None

def mark_posted(conn, slug, topic):
    conn.execute(
        "INSERT OR IGNORE INTO posted_guides (slug, topic, created_at) VALUES (?, ?, ?)",
        (slug, topic, datetime.now(timezone.utc).isoformat())
    )
    conn.commit()

def generate_guide(topic):
    prompt = f"""Ты технический автор и редактор Telegram-канала @ArsenGaid — канала с понятными инструкциями по настройке VPN-приложений и обходу блокировок.

Напиши подробную, но компактную и практичную инструкцию на тему:
«{topic}»

Строгие правила оформления и содержания:
1. Пиши простым, дружелюбным и чётким русским языком, чтобы разобрался даже новичок.
2. Структура поста:
   • Цепляющий заголовок с 1–2 уместными эмодзи в теге <b>...</b>
   • Короткое вступление (1–2 предложения: зачем это нужно и для каких устройств подходит).
   • Пошаговая инструкция (4–6 нумерованных шагов: 1., 2., 3. ... с точными названиями кнопок и пунктов меню).
   • Блок «💡 Полезный совет:» с 1 практической фишкой по настройке.
   • В самом конце — аккуратная нативная строка: например, «🔑 Свежие и проверенные ключи для этого приложения забирайте в нашем основном канале @ArsenVipKeys».
3. Форматирование: используй ТОЛЬКО HTML-теги <b>, <i>, <code> (для названий параметров/ссылок) и символ • для списков. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО использовать Markdown (*, **, #, ```).
4. Длина текста: 750–1250 символов (чтобы легко читалось с экрана смартфона без простыни).
5. Не добавляй никаких вступлений от себя вроде «Вот ваш пост» — верни только готовый текст публикации."""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.65, "maxOutputTokens": 1200}
    }
    models = ["gemini-flash-latest", "gemini-2.5-flash"]
    last_err = None
    for model in models:
        url = "https:" + f"//generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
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
                print(f"[WARN] {model} (попытка {attempt+1}): {e}")
                last_err = f"{model}: {e}"
                time.sleep(3)
    raise RuntimeError(last_err)

def send_telegram_post(text):
    url = "https:" + f"//api.telegram.org/bot{BOT_TOKEN}/sendMessage"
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

def main():
    dry_run = "--dry-run" in sys.argv
    conn = init_db()
    slug, topic = get_next_topic(conn)
    if not slug:
        print("Все темы из списка TOPICS уже опубликованы!")
        return

    print(f"Генерируем инструкцию [{slug}]: {topic}")
    post_text = generate_guide(topic)

    print("\n--- ГОТОВАЯ ИНСТРУКЦИЯ ---")
    print(post_text)
    print("--------------------------\n")

    if not dry_run:
        res = send_telegram_post(post_text)
        if res.get("ok"):
            mark_posted(conn, slug, topic)
            print(f"[OK] Опубликовано в {TARGET_CHANNEL}!")
        else:
            print(f"[ERR] Telegram API: {res}")

if __name__ == "__main__":
    main()
