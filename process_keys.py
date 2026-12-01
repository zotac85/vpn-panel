import os
import re
import json
import base64
import socket
import asyncio
import requests
import shutil
from datetime import datetime, timezone, timedelta
import sys
sys.path.insert(0, "/root")
try:
    from config_decryptor import decrypt_dark_content, decrypt_hc_content, encrypt_dark_locked
except ImportError:
    decrypt_dark_content = lambda b: []
    decrypt_hc_content = lambda b: []

from telethon.sync import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest

# --- ЧТЕНИЕ КОНФИГА ---
API_ID = None
API_HASH = None
CONF_FILE = "/etc/UDPCustom/parser.conf"

if os.path.exists(CONF_FILE):
    with open(CONF_FILE, 'r') as f:
        for line in f:
            if line.startswith('API_ID='): API_ID = int(line.split('=', 1)[1].strip())
            if line.startswith('API_HASH='): API_HASH = line.split('=', 1)[1].strip().strip('"').strip("'")

if not API_ID or not API_HASH or API_HASH == 'ВСТАВЬ_СЮДА_СВОЙ_API_HASH':
    print("❌ ОШИБКА: В файле /etc/UDPCustom/parser.conf не указаны реальные API_ID или API_HASH!")
    exit(1)

CHANNELS_FILE = "/etc/UDPCustom/donor_channels.txt"
CHANNELS = []
if os.path.exists(CHANNELS_FILE):
    with open(CHANNELS_FILE, 'r', encoding='utf-8') as f:
        CHANNELS = [line.strip() for line in f if line.strip()]

DONOR_DIR = "/root/donor_files"
MAX_AGE_DAYS = 15  # Собираем посты не старше 15 дней (диапазон 10-20 дней)

TARGET_TGS = ["1738878748", "5764353914"]  # Главный админ + @TMgala
BOT_CONF = "/etc/UDPCustom/bot.conf"

PROXY_HOST = "copilot.microsoft.com"
PROXY_PORT = 80
PAYLOAD = "CONNECT / HTTP/1.1[crlf]Host: ya.ru[crlf]User-Agent: Mozilla/5.0 (Linux; Android 13) Chrome/120[crlf][crlf]POST / HTTP/1.1[crlf]Host: [host][crlf]Connection: upgrade[crlf]Upgrade: websocket[crlf][crlf]"

RE_IPV4 = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}$')
_DNS_CACHE = {}

def clean_val(val):
    """Очищает значение от Markdown-кавычек (`), обычных кавычек и пробелов."""
    if not val:
        return ""
    return val.strip().strip('`"\'').strip()

def is_ipv4(val):
    v = clean_val(val)
    if not v or not RE_IPV4.match(v):
        return False
    parts = v.split('.')
    return all(0 <= int(p) <= 255 for p in parts)

def is_domain(val):
    v = clean_val(val)
    if not v:
        return False
    return not is_ipv4(v) and '.' in v and bool(re.match(r'^[a-zA-Z0-9\.\-]+$', v))

def resolve_to_ip(host_or_ip):
    """Возвращает чистый IPv4 (если передан домен — резолвит через DNS)."""
    val = clean_val(host_or_ip)
    if is_ipv4(val):
        return val
    if val in _DNS_CACHE:
        return _DNS_CACHE[val]
    try:
        ip = socket.gethostbyname(val)
        if is_ipv4(ip):
            _DNS_CACHE[val] = ip
            return ip
    except Exception:
        pass
    _DNS_CACHE[val] = None
    return None

def get_bot_token():
    try:
        with open(BOT_CONF, 'r') as f:
            for line in f:
                if line.startswith('BOT_TOKEN='):
                    return line.split('=', 1)[1].strip().strip('"').strip("'")
    except: pass
    return None

_GEO_CACHE = {}
_COUNTRY_RU = {
    "DE": ("Германия", "🇩🇪"), "NL": ("Нидерланды", "🇳🇱"), "FI": ("Финляндия", "🇫🇮"),
    "US": ("США", "🇺🇸"), "GB": ("Англия", "🇬🇧"), "FR": ("Франция", "🇫🇷"),
    "PL": ("Польша", "🇵🇱"), "SE": ("Швеция", "🇸🇪"), "SG": ("Сингапур", "🇸🇬"),
    "BR": ("Бразилия", "🇧🇷"), "RU": ("Россия", "🇷🇺"), "TR": ("Турция", "🇹🇷"),
    "AE": ("ОАЭ", "🇦🇪"), "IN": ("Индия", "🇮🇳"), "JP": ("Япония", "🇯🇵"),
    "CA": ("Канада", "🇨🇦"), "CH": ("Швейцария", "🇨🇭"), "AT": ("Австрия", "🇦🇹"),
}

def get_server_geo(host):
    """Возвращает (название_страны, флаг), например ('Англия', '🇬🇧')."""
    ip = resolve_to_ip(host)
    if not ip:
        return ("Европа", "🌍")
    if ip in _GEO_CACHE:
        return _GEO_CACHE[ip]
    try:
        r = requests.get(f"http://ip-api.com/json/{ip}?fields=countryCode,country&lang=ru", timeout=4).json()
        cc = (r.get("countryCode") or "").upper()
        if cc in _COUNTRY_RU:
            geo = _COUNTRY_RU[cc]
        elif r.get("country"):
            geo = (r["country"], "🌍")
        else:
            geo = ("Европа", "🌍")
    except Exception:
        geo = ("Европа", "🌍")
    _GEO_CACHE[ip] = geo
    return geo

def build_dark_config_message(country_name="США", flag_emoji="🇺🇸"):
    return (
        f'<b><font color="#FFE600">🎁 TEST ключ &nbsp;•&nbsp; Локация: {country_name} {flag_emoji}</font></b><br><br>'
        f'<font color="#FF3B3B"><b>❌ DDOS &nbsp;•&nbsp; Взлом &nbsp;•&nbsp; Торренты &nbsp;•&nbsp; Спам</b></font><br><br>'
        f'💬 <font color="#00FFB3"><b>Поддержка:</b></font> <a href="https://t.me/ArsenSupportBot"><font color="#00FFB3">@ArsenSupportBot</font></a><br><br>'
        f'🤖 <font color="#00FFB3"><b>VIP-ключи без обрывов:</b></font> <a href="https://t.me/ArsenVipKeysBot"><font color="#00FFB3">@ArsenVipKeysBot</font></a><br><br>'
        f'📢 <font color="#00FFB3"><b>Канал:</b></font> <a href="https://t.me/ArsenVipKeys"><font color="#00FFB3">@ArsenVipKeys</font></a>'
    )

def make_open_dark_link(host, port, user, password, profile_name):
    config = {
        "type": "SSH",
        "name": profile_name,
        "sshTunnelConfig": {
            "sshConfig": {
                "host": clean_val(host),
                "port": int(port),
                "username": clean_val(user),
                "password": clean_val(password)
            },
            "injectConfig": {
                "mode": "PROXY",
                "serverNameIndication": "",
                "proxyHost": PROXY_HOST,
                "proxyPort": PROXY_PORT,
                "payload": PAYLOAD
            }
        }
    }
    j = json.dumps(config, ensure_ascii=False, separators=(',', ':'))
    return "darktunnel://" + base64.urlsafe_b64encode(j.encode("utf-8")).decode("ascii").rstrip("=")

def make_dark_link(host, port, user, password, profile_name, country_name="США", flag_emoji="🇺🇸"):
    msg_html = (
        f'<b><font color="#FFD700">🎁 TEST ключ • Локация: {country_name} {flag_emoji}</font></b><br><br>\n'
        f'<font color="#FF4C4C"><b>❌ DDOS &nbsp;•&nbsp; Взлом &nbsp;•&nbsp; Торренты &nbsp;•&nbsp; Спам</b></font><br><br>\n'
        f'💬 <font color="#2EE59D"><b>Поддержка:</b></font> <a href="https://t.me/ArsenSupportBot"><font color="#2EE59D">@ArsenSupportBot</font></a><br><br>\n'
        f'🤖 <font color="#2EE59D"><b>VIP-ключи без обрывов:</b></font> <a href="https://t.me/ArsenVipKeysBot"><font color="#2EE59D">@ArsenVipKeysBot</font></a><br><br>\n'
        f'📢 <font color="#2EE59D"><b>Канал:</b></font> <a href="https://t.me/ArsenVipKeys"><font color="#2EE59D">@ArsenVipKeys</font></a>\n'
    )
    return encrypt_dark_locked(
        name=profile_name,
        host=clean_val(host),
        port=int(port),
        user=clean_val(user),
        password=clean_val(password),
        proxy_host=PROXY_HOST,
        proxy_port=int(PROXY_PORT),
        payload=PAYLOAD,
        message=msg_html,
        connected_message="",
    )

def build_test_post_caption(country_name, flag_emoji):
    import random
    titles = [
        "⚡ Свежий сервер уже готов к работе!",
        "🚀 Максимальная скорость без обрывов!",
        "🌍 Быстрый интернет без ограничений!",
        "🛡 Надёжное соединение в один клик!",
        "🔥 Рабочий конфиг для быстрого старта!",
        "✨ Стабильный доступ в сеть без лишних настроек!"
    ]
    return (
        f"<b>{random.choice(titles)}</b>\n\n"
        f"🌍 <b>Локация:</b> {flag_emoji} {country_name}\n"
        f"⏳ <b>Срок:</b> Тестовый\n"
        f"🔑 <b>Протокол:</b> SSH + WebSocket\n\n"
        f"📲 <b>Приложения:</b>\n"
        f"🤖 <a href=\"https://play.google.com/store/apps/details?id=net.darktunnel.app\">DarkTunnel</a> • "
        f"🍏 <a href=\"https://apps.apple.com/us/app/npv-tunnel/id1629465476\">NPV Tunnel</a> • "
        f"💻 <a href=\"https://github.com/zotac85/ArsenVpn\">ArsenVPN</a>\n\n"
        f"📶 <b>Сеть:</b> AGTS / Telecom • TMCELL 3G/4G ✅\n\n"
        f"🤖 <b>Бот:</b> @ArsenVipKeysBot\n"
        f"📢 <b>Канал:</b> @ArsenVipKeys\n"
        f"💬 <b>Поддержка:</b> @ArsenSupportBot\n\n"
        f"#darktunnel #freevpn #vpn #vpntm #tmcell #agts #arsenvipkeys"
    )

def send_message(token, text, parse_mode='HTML'):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for chat_id in TARGET_TGS:
        payload = {'chat_id': chat_id, 'text': text}
        if parse_mode: payload['parse_mode'] = parse_mode
        try: requests.post(url, data=payload, timeout=15)
        except: pass

def send_file(token, filepath, caption=""):
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    for chat_id in TARGET_TGS:
        try:
            with open(filepath, 'rb') as f:
                files = {'document': f}
                data = {'chat_id': chat_id}
                if caption:
                    data['caption'] = caption
                    data['parse_mode'] = 'HTML'
                requests.post(url, data=data, files=files, timeout=30)
        except: pass

PARSER_STATE_FILE = "/etc/UDPCustom/parser_state.json"
SAVED_ACCOUNTS_FILE = "/etc/UDPCustom/saved_accounts.json"

async def download_files():
    if os.path.exists(DONOR_DIR):
        shutil.rmtree(DONOR_DIR)
    os.makedirs(DONOR_DIR, exist_ok=True)
    os.makedirs("/etc/UDPCustom", exist_ok=True)

    state = {}
    if os.path.exists(PARSER_STATE_FILE):
        try:
            with open(PARSER_STATE_FILE, "r", encoding="utf-8") as sf:
                state = json.load(sf)
        except Exception:
            state = {}

    cutoff_date = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    print(f"⏳ Подключаюсь к Telegram (сканирую только новые посты)...")

    async with TelegramClient('/root/session_donor', API_ID, API_HASH) as client:
        for idx, channel in enumerate(CHANNELS):
            print(f"📥 Проверяю {channel}...")
            try:
                if 't.me/+' in channel or 't.me/joinchat' in channel:
                    try:
                        await client(JoinChannelRequest(channel))
                    except Exception:
                        pass

                entity = await client.get_entity(channel)
                ch_key = str(getattr(entity, 'id', channel))
                last_id = int(state.get(ch_key, 0))
                max_seen_id = last_id
                new_count = 0

                iter_kwargs = {"limit": 200}
                if last_id > 0:
                    iter_kwargs["min_id"] = last_id

                async for message in client.iter_messages(entity, **iter_kwargs):
                    if last_id == 0 and message.date and message.date < cutoff_date:
                        break
                    if message.id and message.id > max_seen_id:
                        max_seen_id = message.id
                    new_count += 1

                    if message.document and message.file and message.file.name and message.file.name.lower().endswith(('.txt', '.dark', '.hc')):
                        if message.file.name.lower().endswith('.dark') and getattr(message.file, 'size', 0) > 6144:
                            continue
                        path = os.path.join(DONOR_DIR, f"ch{idx}_{message.id}_{message.file.name}")
                        await client.download_media(message, file=path)

                    msg_body = getattr(message, 'raw_text', None) or message.text
                    if msg_body and len(msg_body.strip()) > 15:
                        txt_path = os.path.join(DONOR_DIR, f"ch{idx}_{message.id}_post.txt")
                        with open(txt_path, 'w', encoding='utf-8') as tf:
                            tf.write(msg_body)

                if max_seen_id > last_id:
                    state[ch_key] = max_seen_id
                print(f"   ↳ Новых постов: {new_count} (last_id: {last_id} -> {max_seen_id})")
            except Exception as e:
                print(f"❌ Ошибка канала {channel}: {e}")

    with open(PARSER_STATE_FILE, "w", encoding="utf-8") as sf:
        json.dump(state, sf, ensure_ascii=False, indent=2)
    print("✅ Скачивание новых постов завершено!")

def extract_card_accounts(content):
    """
    Извлекает аккаунты из текстовых карточек:
    - DarkTunnel: только домен + WS порт (80/8080)
    - UDP Custom: только чистый IP + приоритет порта 1-65535
    """
    dark_items = []
    udp_items = []

    user_m = re.search(r'(?:Username|User|Usuario|Nome de usuario|Имя пользователя)\s*:\s*([^\s\n`]+)', content, re.IGNORECASE)
    pass_m = re.search(r'(?:Password|Pass|Contraseña|Contrasinal|Пароль)\s*:\s*([^\s\n`]+)', content, re.IGNORECASE)
    if not (user_m and pass_m):
        return dark_items, udp_items

    user = clean_val(user_m.group(1))
    password = clean_val(pass_m.group(1))
    if not user or not password:
        return dark_items, udp_items

    host_m = re.search(r'(?:^|\n)\s*(?:Host|Servidor|Хост)\s*:\s*([`a-zA-Z0-9\.\-]+)', content, re.IGNORECASE)
    ip_m = re.search(r'(?:IP(?:\s*Address|\s*адрес|-адрес)?|Endereço IP)\s*:\s*[`"\']?(\d{1,3}(?:\.\d{1,3}){3})[`"\']?', content, re.IGNORECASE)

    raw_host = clean_val(host_m.group(1)) if host_m else ""
    domain_val = raw_host if is_domain(raw_host) else None
    ip_val = clean_val(ip_m.group(1)) if (ip_m and is_ipv4(ip_m.group(1))) else None

    if not ip_val and is_ipv4(raw_host):
        ip_val = raw_host
    if not ip_val and domain_val:
        ip_val = resolve_to_ip(domain_val)

    # 1. DarkTunnel — строго при наличии домена
    if domain_val:
        ws_m = re.search(r'(?:SSH\s*WS|WS\s*Port|Порт\s*SSH\s*WS)\s*:\s*([^\n]+)', content, re.IGNORECASE)
        ws_ports = re.findall(r'\b(80|8080)\b', ws_m.group(1)) if ws_m else []
        ws_port = ws_ports[0] if ws_ports else "80"
        dark_items.append((domain_val, ws_port, user, password))

    # 2. UDP Custom — строго чистый IP и приоритет порта 1-65535
    if ip_val:
        has_range_port = bool(re.search(r'(?:UdpSSH|UDP\s*Custom|UDP\s*Port|Порт\s*UdpSSH|пользовательские\s*настройки)[^\n]*\b1-65535\b', content, re.IGNORECASE)) or ('1-65535' in content)
        if has_range_port:
            udp_port = "1-65535"
        else:
            ssh_m = re.search(r'(?:OpenSSH|SSH\s*Port|Порт\s*OpenSSH)\s*:\s*([^\n]+)', content, re.IGNORECASE)
            ssh_ports = re.findall(r'\b(22|2222|\d{2,5})\b', ssh_m.group(1)) if ssh_m else []
            udp_port = ssh_ports[0] if ssh_ports else "22"
        udp_items.append((ip_val, udp_port, user, password))

    return dark_items, udp_items

from concurrent.futures import ThreadPoolExecutor
import logging
try:
    import paramiko
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
except ImportError:
    paramiko = None

_CHECK_CACHE = {}

def check_ssh_direct(host, port, user, password, timeout=5):
    """Проверка реального SSH-логина (для 1-65535 пробует порты 22 и 2222)."""
    if paramiko is None:
        return True
    ports_to_try = [22, 2222] if str(port) == "1-65535" else [int(port)]
    for p in ports_to_try:
        cache_key = ("ssh", host, p, user, password)
        if cache_key in _CHECK_CACHE:
            if _CHECK_CACHE[cache_key]:
                return True
            continue
        ok = False
        try:
            sock = socket.create_connection((host, p), timeout=timeout)
            sock.close()
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(
                hostname=host, port=p, username=user, password=password,
                timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
                look_for_keys=False, allow_agent=False
            )
            client.close()
            ok = True
        except Exception:
            ok = False
        _CHECK_CACHE[cache_key] = ok
        if ok:
            return True
    return False

def check_darktunnel_ws(host, port, user, password, fallback_ip=None, timeout=7):
    """Реальная 2-этапная проверка DarkTunnel:
    1) Проверка целевого SSH-WS сервера (host:port) на 101 Switching Protocols + SSH-2.0 баннер.
    2) Полный проход через PROXY_HOST:PROXY_PORT с эталонным PAYLOAD + SSH auth.
    """
    if paramiko is None:
        return True
    cache_key = ("dt_v2", host, int(port), user, password)
    if cache_key in _CHECK_CACHE:
        return _CHECK_CACHE[cache_key]

    # Этап 1: Прямая проверка WS -> SSH на целевом хосте (отсекает мёртвые домены/порты)
    try:
        s_direct = socket.create_connection((host, int(port)), timeout=4)
        s_direct.settimeout(4)
        ws_probe = (
            f"GET / HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            f"Connection: upgrade\r\n"
            f"Upgrade: websocket\r\n\r\n"
        ).encode("utf-8")
        s_direct.sendall(ws_probe)
        head = b""
        while b"\r\n\r\n" not in head and len(head) < 2048:
            ch = s_direct.recv(256)
            if not ch:
                break
            head += ch
        if b"101" not in head.split(b"\r\n", 1)[0]:
            s_direct.close()
            _CHECK_CACHE[cache_key] = False
            return False
        # Проверяем, что за 101 реально стоит SSH-сервер (присылает SSH-2.0-...)
        banner = s_direct.recv(64)
        s_direct.close()
        if b"SSH-" not in banner:
            _CHECK_CACHE[cache_key] = False
            return False
    except Exception:
        _CHECK_CACHE[cache_key] = False
        return False

    # Этап 2: Полный проход через PROXY_HOST (copilot.microsoft.com:80) с эталонным PAYLOAD
    raw_http = (
        PAYLOAD
        .replace("[host]", host)
        .replace("[port]", str(port))
        .replace("[crlf]", "\r\n")
        .replace("[lf]", "\n")
        .replace("[cr]", "\r")
    )
    blocks = [b + "\r\n\r\n" for b in raw_http.split("\r\n\r\n") if b.strip()]

    ok = False
    sock = None
    try:
        sock = socket.create_connection((PROXY_HOST, PROXY_PORT), timeout=timeout)
        sock.settimeout(timeout)
        last_status = ""
        for idx, blk in enumerate(blocks):
            sock.sendall(blk.encode("utf-8"))
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 4096:
                chunk = sock.recv(512)
                if not chunk:
                    break
                resp += chunk
            if not resp and idx < len(blocks) - 1:
                sock.close()
                sock = socket.create_connection((PROXY_HOST, PROXY_PORT), timeout=timeout)
                sock.settimeout(timeout)
                continue
            last_status = resp.split(b"\r\n", 1)[0].decode("latin1", errors="ignore")

        if "101" in last_status or "200" in last_status:
            transport = paramiko.Transport(sock)
            transport.banner_timeout = timeout
            transport.auth_timeout = timeout
            try:
                transport.connect(username=user, password=password)
                if transport.is_authenticated():
                    # Пробный открытие-закрытие сессии, чтобы убедиться, что туннель не рвётся сразу
                    ch = transport.open_session(timeout=4)
                    ch.close()
                    ok = True
            finally:
                transport.close()
    except Exception:
        ok = False
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass

    _CHECK_CACHE[cache_key] = ok
    return ok

def parse_and_send():
    print("🔍 Ищу SSH-аккаунты за последние 15 дней...")

    raw_general = []
    card_dark = []
    card_udp = []

    re_sshfield = re.compile(r'"sshField"\s*:\s*"([^@]+)@([^:]+):([^"]+)"')
    re_general = re.compile(r'([a-zA-Z0-9\.\-]+):(1-65535|\d+)@([`a-zA-Z0-9_\-]+):([^\s"\n`]+)')
    re_host = re.compile(r'"EncryptedHost"\s*:\s*"([^"]+)"')
    re_port = re.compile(r'"EncryptedPort"\s*:\s*"([^"]+)"')
    re_user = re.compile(r'"EncryptedUsername"\s*:\s*"([^"]+)"')
    re_pass = re.compile(r'"EncryptedPassword"\s*:\s*"([^"]+)"')

    for root, dirs, files in os.walk(DONOR_DIR):
        for file in files:
            low = file.lower()
            if low.endswith(('.dark', '.hc')):
                path = os.path.join(root, file)
                try:
                    with open(path, 'rb') as bf:
                        raw_b = bf.read()
                    if low.endswith('.dark'):
                        if len(raw_b) > 6144:
                            continue
                        try:
                            import base64 as _b64, json as _js
                            _t = raw_b.decode('utf-8', errors='ignore').strip()
                            if _t.lower().startswith('darktunnel://'):
                                _body = _t.split('://', 1)[1]
                                _body += '=' * (-len(_body) % 4)
                                _outer = _js.loads(_b64.urlsafe_b64decode(_body).decode('utf-8', errors='ignore'))
                                _tt = str(_outer.get('tunnelType') or _outer.get('TunnelType') or '').upper()
                                if _tt and _tt != 'SSH':
                                    continue
                        except Exception:
                            pass
                    items = decrypt_dark_content(raw_b) if low.endswith('.dark') else decrypt_hc_content(raw_b)
                    for it in items:
                        h = clean_val(it.get('host'))
                        p = clean_val(str(it.get('port') or '80'))
                        u = clean_val(it.get('user'))
                        pw = clean_val(it.get('password'))
                        if not (h and u and pw):
                            continue
                        raw_general.append((h, p, u, pw))
                        # Если в донорском конфиге указан 443/8880, пробуем также 80 под твой ТМ-прокси
                        if is_domain(h) and p not in ('80', '8080'):
                            raw_general.append((h, '80', u, pw))
                except Exception:
                    pass
            elif low.endswith('.txt'):
                path = os.path.join(root, file)
                try:
                    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()

                        if 'darktunnel://' in content:
                            for it in decrypt_dark_content(content.encode('utf-8')):
                                h = clean_val(it.get('host'))
                                p = clean_val(str(it.get('port') or '80'))
                                u = clean_val(it.get('user'))
                                pw = clean_val(it.get('password'))
                                if h and u and pw:
                                    raw_general.append((h, p, u, pw))
                                    if is_domain(h) and p not in ('80', '8080'):
                                        raw_general.append((h, '80', u, pw))

                        d_items, u_items = extract_card_accounts(content)
                        card_dark.extend(d_items)
                        card_udp.extend(u_items)

                        for m in re_sshfield.finditer(content):
                            hp = m.group(1).split(':')
                            raw_general.append((clean_val(hp[0]), hp[1] if len(hp) > 1 else "22", clean_val(m.group(2)), clean_val(m.group(3))))

                        h_match = re_host.search(content)
                        p_match = re_port.search(content)
                        u_match = re_user.search(content)
                        pw_match = re_pass.search(content)
                        if h_match and p_match and u_match and pw_match:
                            raw_general.append((clean_val(h_match.group(1)), clean_val(p_match.group(1)), clean_val(u_match.group(1)), clean_val(pw_match.group(1))))

                        for m in re_general.finditer(content):
                            raw_general.append((clean_val(m.group(1)), m.group(2), clean_val(m.group(3)), clean_val(m.group(4))))

                        # Извлечение из открытых JSON-дампов расшифровщиков (DecryptFiles и др.)
                        for _jb in re.findall(r'\{[^{}]{20,4000}\}', content):
                            try:
                                import json as _json_mod
                                _obj = _json_mod.loads(_jb)
                                _jh = clean_val(str(_obj.get('host') or _obj.get('sshHost') or _obj.get('server') or ''))
                                _jp = clean_val(str(_obj.get('port') or _obj.get('sshPort') or '80'))
                                _ju = clean_val(str(_obj.get('user') or _obj.get('username') or _obj.get('sshUser') or ''))
                                _jpw = clean_val(str(_obj.get('password') or _obj.get('pass') or _obj.get('sshPassword') or ''))
                                if _jh and _ju and _jpw:
                                    raw_general.append((_jh, _jp, _ju, _jpw))
                                    if is_domain(_jh) and _jp not in ('80', '8080'):
                                        raw_general.append((_jh, '80', _ju, _jpw))
                            except Exception:
                                pass
                except: pass

    dark_accounts = set()
    udp_by_cred = {}

    def register_udp(ip_addr, port_val, u, pw):
        ip_addr = clean_val(ip_addr)
        u = clean_val(u)
        pw = clean_val(pw)
        if not is_ipv4(ip_addr) or not u or not pw:
            return
        key_id = (ip_addr, u, pw)
        if port_val == "1-65535" or key_id not in udp_by_cred:
            udp_by_cred[key_id] = port_val

    for dom, port, u, pw in card_dark:
        dom, u, pw = clean_val(dom), clean_val(u), clean_val(pw)
        if is_domain(dom) and port in ['80', '8080'] and u and pw:
            dark_accounts.add((dom, port, u, pw))

    for ip_addr, port, u, pw in card_udp:
        register_udp(ip_addr, port, u, pw)

    for host, port, u, pw in raw_general:
        host, u, pw = clean_val(host), clean_val(u), clean_val(pw)
        if not u or not pw:
            continue
        if port in ['80', '8080']:
            if is_domain(host):
                dark_accounts.add((host, port, u, pw))
        elif port == '1-65535' or (port.isdigit() and port != '443'):
            clean_ip = host if is_ipv4(host) else resolve_to_ip(host)
            if clean_ip:
                register_udp(clean_ip, port, u, pw)

    print(f"🔌 Проверяю аккаунты перед отправкой (Dark={len(dark_accounts)}, UDP={len(udp_by_cred)})...")

    cred_to_ip = {(u, pw): ip_addr for (ip_addr, u, pw) in udp_by_cred.keys()}

    # Подмешиваем сохранённые рабочие аккаунты с прошлых прогонов для повторной проверки
    if os.path.exists(SAVED_ACCOUNTS_FILE):
        try:
            with open(SAVED_ACCOUNTS_FILE, "r", encoding="utf-8") as af:
                saved_data = json.load(af)
            for item in saved_data.get("dark", []):
                if len(item) == 4:
                    dark_accounts.add((item[0], str(item[1]), item[2], item[3]))
            for item in saved_data.get("udp", []):
                if len(item) == 4:
                    key_u = (item[0], item[2], item[3])
                    if key_u not in udp_by_cred:
                        udp_by_cred[key_u] = str(item[1])
            print(f"♻️ Добавлено из кэша прошлых проверок: Dark={len(saved_data.get('dark', []))}, UDP={len(saved_data.get('udp', []))}")
        except Exception as e:
            print(f"⚠️ Ошибка чтения кэша аккаунтов: {e}")

    def verify_dark(item):
        dom, port, u, pw = item
        fb_ip = cred_to_ip.get((u, pw)) or resolve_to_ip(dom)
        return item if check_darktunnel_ws(dom, port, u, pw, fallback_ip=fb_ip) else None

    def verify_udp(item):
        (ip_addr, u, pw), port = item
        return item if check_ssh_direct(ip_addr, port, u, pw) else None

    with ThreadPoolExecutor(max_workers=15) as pool:
        valid_dark = [x for x in pool.map(verify_dark, sorted(dark_accounts)) if x is not None]
        valid_udp = [x for x in pool.map(verify_udp, sorted(udp_by_cred.items())) if x is not None]

    print(f"✅ Прошли проверку: DarkTunnel={len(valid_dark)}/{len(dark_accounts)}, UDP Custom={len(valid_udp)}/{len(udp_by_cred)}")
    # Сохраняем только живые аккаунты для перепроверки в следующий раз (мёртвые автоматически удаляются)
    try:
        with open(SAVED_ACCOUNTS_FILE, "w", encoding="utf-8") as af:
            json.dump({
                "dark": [list(x) for x in valid_dark],
                "udp": [[ip_addr, port, u, pw] for (ip_addr, u, pw), port in valid_udp]
            }, af, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ Ошибка сохранения кэша аккаунтов: {e}")


    out_dark_dir = "/root/generated_dark"
    if os.path.exists(out_dark_dir):
        shutil.rmtree(out_dark_dir)
    os.makedirs(out_dark_dir, exist_ok=True)

    today_ddmm = datetime.now().strftime("%d.%m")
    dark_posts = []
    flag_counts = {}
    for idx, (dom, port, u, pw) in enumerate(valid_dark, start=1):
        country_name, flag_emoji = get_server_geo(dom)
        profile_name = f"🎁 TEST {country_name} {flag_emoji} {today_ddmm}"
        dark_uri = make_dark_link(dom, port, u, pw, profile_name, country_name, flag_emoji)
        flag_counts[country_name] = flag_counts.get(country_name, 0) + 1
        suffix = f" ({flag_counts[country_name]})" if flag_counts[country_name] > 1 else ""
        fname = f"TEST {country_name} {today_ddmm}{suffix}.dark"
        fpath = os.path.join(out_dark_dir, fname)
        open_uri = make_open_dark_link(dom, port, u, pw, profile_name)
        with open(fpath, "w", encoding="utf-8") as df:
            df.write(open_uri)
        caption = build_test_post_caption(country_name, flag_emoji)
        dark_posts.append({
            "file": fpath,
            "filename": fname,
            "location": f"{flag_emoji} {country_name}",
            "profile_name": profile_name,
            "host": dom,
            "port": port,
            "user": u,
            "password": pw,
            "caption": caption,
            "link": dark_uri,
            "open_link": make_open_dark_link(dom, port, u, pw, profile_name)
        })

    os.makedirs("/etc/UDPCustom", exist_ok=True)
    with open("/etc/UDPCustom/sponsor_dark_queue.json", "w", encoding="utf-8") as qf:
        json.dump(dark_posts, qf, ensure_ascii=False, indent=2)

    udp_keys = []
    for (ip_addr, u, pw), port in valid_udp:
        udp_keys.append(f"{ip_addr}:{port}@{u}:{pw}")

    print(f"Найдено (за {MAX_AGE_DAYS} дн.): DarkTunnel={len(dark_posts)}, UDP Custom={len(udp_keys)}")

    if "--silent" in sys.argv:
        print("🔇 Тихий режим (--silent): очередь обновлена, отчёт в личку пропущен.")
        return

    token = get_bot_token()
    if not dark_posts and not udp_keys:
        if token:
            send_message(token, f"🤷‍♂️ За последние {MAX_AGE_DAYS} дней ключей в каналах не найдено.")
        return

    if not token:
        return

    if udp_keys:
        with open("/root/udp_keys.txt", "w") as f:
            f.write("\n".join(udp_keys))
        send_file(token, "/root/udp_keys.txt", "")

    if dark_posts:
        open_dir = "/root/open_dark_keys"
        if os.path.exists(open_dir):
            shutil.rmtree(open_dir)
        os.makedirs(open_dir, exist_ok=True)
        with open("/root/dark_keys.txt", "w") as f:
            f.write("\n".join([p["open_link"] for p in dark_posts]))
        for post in dark_posts:
            open_path = os.path.join(open_dir, post["filename"])
            with open(open_path, "w", encoding="utf-8") as of:
                of.write(post["open_link"])
            send_file(token, open_path, "")

    print(f"✅ Успешно отправлено: DarkTunnel={len(dark_posts)}, UDP={len(udp_keys)}")

if __name__ == '__main__':
    asyncio.run(download_files())
    parse_and_send()
