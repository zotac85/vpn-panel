import os
import json
import asyncio
from telethon import TelegramClient
import HttpCustom as hc

BASE_DIR = "/root/vpn-subscription"
OUT_DIR = os.path.join(BASE_DIR, "hc_samples")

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

env = load_env(os.path.join(BASE_DIR, ".env.parser"))
API_ID = int(env["API_ID"])
API_HASH = env["API_HASH"]
CHANNELS = ["@TowshanVpn"]

async def main():
    client = TelegramClient(os.path.join(BASE_DIR, "news_session"), API_ID, API_HASH)
    await client.start()

    downloaded = []
    for ch in CHANNELS:
        if len(downloaded) >= 5:
            break
        try:
            async for msg in client.iter_messages(ch, limit=100):
                if msg.file and msg.file.name and msg.file.name.lower().endswith(".hc"):
                    fname = f"{ch.lstrip('@')}_{msg.id}_{msg.file.name}"
                    fpath = os.path.join(OUT_DIR, fname)
                    await msg.download_media(file=fpath)
                    downloaded.append((ch, fpath))
                    print(f"[OK] Скачан: {fname} ({os.path.getsize(fpath)} байт)")
                    if len(downloaded) >= 5:
                        break
        except Exception as e:
            print(f"[WARN] {ch}: {e}")

    await client.disconnect()

    if not downloaded:
        print("Файлы .hc в последних 40 постах каналов не найдены.")
        return

    print("\n=== ПРОВЕРКА ДЕКРИПТОРА ===")
    for ch, fpath in downloaded:
        print(f"\nФайл: {os.path.basename(fpath)} (из {ch})")
        raw = open(fpath, "rb").read()
        res = hc.decrypt_any_hc(raw)
        if not res:
            print("  -> Не удалось расшифровать (возможно, закрыт паролем/HWID или не V2Ray).")
            continue
        for idx, prof in enumerate(res.get("config", [])):
            print(f"  Профиль #{idx+1}: protocol={prof.get('protocol')!r}, mode={prof.get('mode')!r}, host={prof.get('host')!r}:{prof.get('port')}")
            for k in prof.keys():
                if k in ("protocol", "mode", "host", "port"): continue
                val = prof.get(k)
                if val:
                    preview = str(val)[:350].replace("\n", " ")
                    print(f"    {k}: {preview}")

if __name__ == "__main__":
    asyncio.run(main())
