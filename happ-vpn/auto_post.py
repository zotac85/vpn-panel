import os
import requests
import sqlite3
import time
import base64
import random
from datetime import datetime
from dotenv import load_dotenv
from app.services.gdrive_helper import upload_subscription

load_dotenv("/root/vpn-subscription/.env")
TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = "/root/vpn-subscription/subscriptions.db"
SUPPORT_BOT = "ArsenSupportBot"

TITLES = ["🚀 Тестовый доступ открыт!", "⚡️ Ловите свежие ключи!", "🎁 Бесплатный VPN на 24 часа!"]

def log(msg):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)

def get_happ_link(url):
    for attempt in range(1, 4):
        try:
            resp = requests.post(
                "https://crypto.happ.su/api-v2.php",
                json={"url": url},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=20
            )
            data = resp.json()
            enc = data.get("encrypted_link")
            if enc:
                return enc
            log(f"⚠️ Попытка {attempt}: crypto.happ.su вернул пустой ответ: {data}")
        except Exception as e:
            log(f"⚠️ Попытка {attempt} ошибки crypto.happ.su: {e}")
        time.sleep(5)
    return None

def publish():
    try:
        with open("/root/vpn-subscription/working_keys.txt", "r") as f:
            keys = [k.strip() for k in f.read().strip().split('\n') if k.strip()][:20]
            if not keys:
                log("❌ working_keys.txt пуст, отмена публикации.")
                return
            keys_text = "\n".join(keys)
            print(f"[AUTO POST] Отправляем {len(keys)} ключей в пост.")

        file_prefix = f"test_pub_{int(time.time())}"
        expire_ts = int(time.time()) + 86400

        title_b64 = base64.b64encode(b"@ArsenVipKeys Test").decode('utf-8')
        meta = f"#providerid eKcdssxi\n#profile-title: base64:{title_b64}\n#subscription-userinfo: upload=0; download=0; total=0; expire={expire_ts}\n\n"

        link = None
        for attempt in range(1, 4):
            link = upload_subscription(0, file_prefix, meta + keys_text)
            if link:
                break
            log(f"⚠️ Попытка {attempt} загрузки на Google Drive не удалась")
            time.sleep(5)

        if not link:
            log("❌ Не удалось загрузить подписку на Google Drive после 3 попыток.")
            return

        happ_link = get_happ_link(link)
        if not happ_link:
            log("❌ Не удалось зашифровать ссылку через crypto.happ.su после 3 попыток.")
            return

        text = f"""🚀 <b>{random.choice(TITLES)}</b>

<pre><code>{happ_link}</code></pre>

📱 Скопируйте ключ в Happ
🌐 Безлимит на 24 часа
🤖 Купить VIP: @ArsenHappBot
🆘 Поддержка: @{SUPPORT_BOT}"""

        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT channel_id FROM sponsors")
        channels = [row[0] for row in cur.fetchall()]
        conn.close()

        url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
        for ch in channels:
            r = requests.post(url, json={"chat_id": ch, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15).json()
            if r.get("ok"):
                log(f"✅ Успешно отправлено в {ch}")
            else:
                log(f"❌ Ошибка отправки в {ch}: {r}")

    except Exception as e:
        log(f"❌ Критическая ошибка: {e}")

if __name__ == "__main__":
    publish()
