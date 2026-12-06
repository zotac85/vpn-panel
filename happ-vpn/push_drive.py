import os
import base64
import datetime
from app.services.drive_service import get_drive_service, update_shared_file

BASE = os.path.dirname(os.path.abspath(__file__))
PROFILE_NAME = "@ArsenVipKeys ⚡"
UPDATE_INTERVAL = 1
PROVIDER_ID = "eKcdssxi"
SUPPORT_BOT = "ArsenSupportBot"

ANNOUNCE_TEXT = """📢 Канал: @ArsenVipKeys
💎 VIP: 100+ локаций и ключей
★ Купить/продлить: @ArsenHappBot
🆘 Поддержка: @ArsenSupportBot"""

PLANS = {
    "test": 1,
    "vip7": 7,
    "vip30": 30,
    "vip90": 90
}

def push_all():
    with open(os.path.join(BASE, "working_keys.txt"), "r") as f:
        keys = f.read().strip()

    title_b64 = base64.b64encode(PROFILE_NAME.encode('utf-8')).decode('utf-8')
    announce_b64 = base64.b64encode(ANNOUNCE_TEXT.encode('utf-8')).decode('utf-8')
    
    drive = get_drive_service()
    now = datetime.datetime.now()

    # Читаем все ключи
    with open(os.path.join(BASE, "working_keys.txt"), "r") as f:
        all_keys = f.read().strip().split('\n')

    for plan_key, days in PLANS.items():
        expire_ts = int((now + datetime.timedelta(days=days)).timestamp())
        
        # Для теста берем только первые 20 ключей (самые быстрые сверху)
        if plan_key == "test":
            keys_to_write = "\n".join(all_keys[:20])
        else:
            keys_to_write = "\n".join(all_keys)
        
        meta = (
            f"#providerid {PROVIDER_ID}\n"
            f"#profile-title: base64:{title_b64}\n"
            f"#profile-update-interval: {UPDATE_INTERVAL}\n"
            f"#support-url: https://t.me/{SUPPORT_BOT}\n"
            f"#profile-web-page-url: https://t.me/{SUPPORT_BOT}\n"
            f"#announce: base64:{announce_b64}\n"
            f"#subscription-userinfo: upload=0; download=0; total=0; expire={expire_ts}\n\n"
        )
        
        temp_path = os.path.join(BASE, f"tmp_{plan_key}.txt")
        with open(temp_path, "w", encoding='utf-8') as f:
            f.write(meta + keys_to_write)
            
        try:
            update_shared_file(drive, plan_key, temp_path)
            print(f"Обновлен файл: {plan_key}.txt (на {days} дней)")
        except Exception as e:
            print(f"Ошибка {plan_key}: {e}")
        finally:
            os.remove(temp_path)
            
    print("OK: Все 4 файла обновлены!")

if __name__ == "__main__":
    push_all()
