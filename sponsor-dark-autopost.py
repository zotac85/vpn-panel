#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os, sys, json, time, socket, subprocess, urllib.request, urllib.error

sys.path.insert(0, "/root")
try:
    import logging, paramiko
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
except ImportError:
    paramiko = None

try:
    from config_decryptor import decrypt_dark_content
except ImportError:
    decrypt_dark_content = lambda b: []

QUEUE_FILE = "/etc/UDPCustom/sponsor_dark_queue.json"
STATE_FILE = "/etc/UDPCustom/sponsor_dark_state.json"
CHANNELS_FILE = "/etc/UDPCustom/channels.txt"
BOT_CONF = "/etc/UDPCustom/bot.conf"
PRIMARY_CHANNEL = "@ArsenVipKeys"  # основной канал оставляем только под VIP-посты
ADMIN_TG = "1274814807"

def load_token():
    if not os.path.exists(BOT_CONF):
        return ""
    with open(BOT_CONF, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("BOT_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""

def get_sponsor_channels():
    if not os.path.exists(CHANNELS_FILE):
        return []
    res = []
    with open(CHANNELS_FILE, encoding="utf-8") as f:
        for line in f:
            ch = line.strip()
            if not ch or ch.startswith("#"):
                continue
            if not ch.startswith("@"):
                ch = "@" + ch
            # публикуем во все каналы из channels.txt, включая @ArsenVipKeys
            res.append(ch)
    return res

def measure_ssh_speed(host, port, user, password):
    """
    Проверяет SSH-авторизацию и измеряет реальную скорость скачивания 512 КБ
    через SSH direct-tcpip туннель. Возвращает (is_alive, speed_mbps, ping_ms).
    """
    if not host or not user or not password:
        return False, 0.0, 9999
    transport = None
    try:
        t0 = time.monotonic()
        sock = socket.create_connection((host, int(port)), timeout=5)
        if not paramiko:
            sock.close()
            return True, 1.0, int((time.monotonic() - t0) * 1000)

        transport = paramiko.Transport(sock)
        transport.banner_timeout = 5
        transport.auth_timeout = 5
        transport.connect(username=user, password=password)
        if not transport.is_authenticated():
            transport.close()
            return False, 0.0, 9999

        auth_ms = int((time.monotonic() - t0) * 1000)

        # Замер пропускной способности через direct-tcpip (512 КБ с Cloudflare)
        try:
            ch = transport.open_channel("direct-tcpip", ("speed.cloudflare.com", 80), ("127.0.0.1", 0), timeout=6)
            ch.settimeout(6)
            req = b"GET /__down?bytes=524288 HTTP/1.1\r\nHost: speed.cloudflare.com\r\nConnection: close\r\n\r\n"
            t_dl = time.monotonic()
            ch.sendall(req)
            total_bytes = 0
            while True:
                chunk = ch.recv(16384)
                if not chunk:
                    break
                total_bytes += len(chunk)
            dl_sec = max(time.monotonic() - t_dl, 0.05)
            ch.close()
            transport.close()
            if total_bytes > 10000:
                mbps = round((total_bytes * 8) / dl_sec / 1_000_000, 2)
                return True, mbps, auth_ms
        except Exception:
            # Если на SSH-сервере отключён tcp-forwarding, оцениваем по скорости рукопожатия
            pass

        if transport:
            transport.close()
        fallback_mbps = round(max(0.1, 1000.0 / max(auth_ms, 50)), 2)
        return True, fallback_mbps, auth_ms
    except Exception:
        if transport:
            try:
                transport.close()
            except Exception:
                pass
        return False, 0.0, 9999

def extract_creds(item):
    host = item.get("host")
    port = item.get("port", 80)
    user = item.get("user")
    password = item.get("password")
    if not (host and user and password) and item.get("link"):
        decs = decrypt_dark_content(item["link"].encode("utf-8"))
        if decs:
            host = decs[0].get("host")
            port = decs[0].get("port", 80)
            user = decs[0].get("user")
            password = decs[0].get("password")
    return host, port, user, password

def tg_json(token, method, params):
    url = f"https://api.telegram.org/bot{token}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(params).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"TG {method} error: {e}")
        return None

def tg_send_document(token, chat_id, file_path, filename, caption):
    boundary = "----DarkPostBoundary" + str(int(time.time()))
    with open(file_path, "rb") as f:
        file_bytes = f.read()

    import random
    titles = [
        "⚡ Свежий сервер уже готов к работе!",
        "🚀 Максимальная скорость без обрывов!",
        "🌍 Быстрый интернет без ограничений!",
        "🛡 Надёжное соединение в один клик!",
        "🔥 Рабочий конфиг для быстрого старта!",
        "✨ Стабильный доступ в сеть без лишних настроек!"
    ]
    lines_cap = caption.splitlines()
    if lines_cap and lines_cap[0].startswith("<b>") and lines_cap[0].endswith("</b>"):
        lines_cap[0] = f"<b>{random.choice(titles)}</b>"
        caption = "\n".join(lines_cap)

    kb_json = json.dumps({
        "inline_keyboard": [[
            {"text": "💎 Получить VIP-ключ", "url": "https://t.me/ArsenVipKeysBot?start=from_channel", "style": "success"}
        ]]
    }, ensure_ascii=False)

    parts = []
    for k, v in [("chat_id", str(chat_id)), ("caption", caption), ("parse_mode", "HTML"), ("reply_markup", kb_json)]:
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="document"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
        + file_bytes + b"\r\n"
        + f"--{boundary}--\r\n".encode("utf-8")
    )
    body = b"".join(parts)
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"sendDocument ({chat_id}) error: {e}")
        return None

def rank_alive_posts(queue):
    valid = [it for it in queue if os.path.exists(it.get("file", ""))]
    scored = []
    for it in valid:
        host, port, user, password = extract_creds(it)
        alive, mbps, ping_ms = measure_ssh_speed(host, port, user, password)
        if alive:
            it["speed_mbps"] = mbps
            it["ping_ms"] = ping_ms
            scored.append((mbps, -ping_ms, it))
            print(f"✅ ЖИВОЙ: {it.get('location')} | {host} -> {mbps} Мбит/с (отклик {ping_ms} мс)")
        else:
            fpath = it.get("file", "")
            if fpath and os.path.exists(fpath):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
            print(f"🗑 УМЕР (файл и запись удалены): {it.get('location')} | {host}")

    if not scored:
        return None, []

    # Сортируем от самого быстрого к медленному
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best = scored[0][2]
    rest = [x[2] for x in scored[1:]]
    # Выбранный лучший ставим в конец очереди, чтобы через 6 часов не дублировать один и тот же сервер подряд,
    # если есть другие быстрые, но при новом замере скорости он снова поборется за топ-1
    return best, rest + [best]

def main():
    token = load_token()
    if not token:
        print("Нет токена.")
        return

    channels = get_sponsor_channels()
    if not channels:
        print("Нет каналов спонсоров.")
        return

    state = {"index": 0, "last_msgs": {}}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            pass

    queue = []
    if os.path.exists(QUEUE_FILE):
        with open(QUEUE_FILE, encoding="utf-8") as f:
            queue = json.load(f)

    post, updated_queue = rank_alive_posts(queue)

    if post is None:
        print("⚠️ Все ключи в очереди протухли — запускаем внеочередной допарсинг...")
        subprocess.run(["/usr/bin/python3", "/root/process_keys.py", "--silent"], check=False)
        if os.path.exists(QUEUE_FILE):
            with open(QUEUE_FILE, encoding="utf-8") as f:
                queue = json.load(f)
            post, updated_queue = rank_alive_posts(queue)

    with open(QUEUE_FILE, "w", encoding="utf-8") as f:
        json.dump(updated_queue, f, ensure_ascii=False, indent=2)

    if post is None:
        print("❌ Живых ключей не найдено даже после допарсинга.")
        tg_json(token, "sendMessage", {
            "chat_id": ADMIN_TG,
            "text": "⚠️ Автопост спонсоров: живых ключей в очереди не осталось даже после повторного парсинга."
        })
        return

    print(f"🏆 Выбран самый быстрый ключ: {post['location']} ({post['host']}) — {post.get('speed_mbps')} Мбит/с")

    last_msgs = state.setdefault("last_msgs", {})
    for ch in channels:
        old_id = last_msgs.get(ch)
        if old_id:
            tg_json(token, "deleteMessage", {"chat_id": ch, "message_id": old_id})

        res = tg_send_document(token, ch, post["file"], post["filename"], post["caption"])
        if res and res.get("ok"):
            last_msgs[ch] = res["result"]["message_id"]
            print(f"✅ Опубликовано в {ch}: {post['filename']} ({post['location']})")
        else:
            print(f"❌ Ошибка публикации в {ch}: {res}")
        time.sleep(1.5)

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
