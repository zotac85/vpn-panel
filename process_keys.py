import os
import re
import json
import base64
import socket
import asyncio
import requests
import shutil
from datetime import datetime, timezone, timedelta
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

TARGET_TG = "1738878748"
BOT_CONF = "/etc/UDPCustom/bot.conf"

PROXY_HOST = "copilot.microsoft.com"
PROXY_PORT = 80
PAYLOAD = "CONNECT http://ya.ru HTTP/1.1[crlf]Host: ya.ru[crlf]User-Agent: Mozilla/5.0 [crlf][crlf]GET / HTTP/1.1[crlf]Host: [host][crlf]Connection: Upgrade[crlf]Upgrade: websocket[crlf][crlf]"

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

def make_dark_link(host, port, user, password, channel_name):
    host = clean_val(host)
    user = clean_val(user)
    password = clean_val(password)
    config = {
        "type": "SSH",
        "name": f"🎁 {channel_name} | {host}:{port}",
        "sshTunnelConfig": {
            "sshConfig": {"host": host, "port": int(port), "username": user, "password": password},
            "injectConfig": {
                "mode": "PROXY", "serverNameIndication": "",
                "proxyHost": PROXY_HOST, "proxyPort": PROXY_PORT, "payload": PAYLOAD
            }
        }
    }
    j = json.dumps(config, ensure_ascii=False, separators=(',', ':'))
    return "darktunnel://" + base64.urlsafe_b64encode(j.encode("utf-8")).decode("ascii").rstrip("=")

def send_message(token, text, parse_mode='HTML'):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {'chat_id': TARGET_TG, 'text': text}
    if parse_mode: payload['parse_mode'] = parse_mode
    try: requests.post(url, data=payload, timeout=15)
    except: pass

def send_file(token, filepath, caption):
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    try:
        with open(filepath, 'rb') as f:
            files = {'document': f}
            data = {'chat_id': TARGET_TG, 'caption': caption, 'parse_mode': 'HTML'}
            requests.post(url, data=data, files=files, timeout=30)
    except: pass

async def download_files():
    if os.path.exists(DONOR_DIR): shutil.rmtree(DONOR_DIR)
    os.makedirs(DONOR_DIR, exist_ok=True)

    cutoff_date = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    print(f"⏳ Подключаюсь к Telegram (беру посты новее {cutoff_date.strftime('%Y-%m-%d')})...")

    async with TelegramClient('session_donor', API_ID, API_HASH) as client:
        for idx, channel in enumerate(CHANNELS):
            print(f"📥 Скачиваю из {channel}...")
            try:
                if 't.me/+' in channel or 't.me/joinchat' in channel:
                    try: await client(JoinChannelRequest(channel))
                    except: pass

                entity = await client.get_entity(channel)
                async for message in client.iter_messages(entity, limit=200):
                    # Останавливаемся, как только дошли до постов старше 15 дней
                    if message.date and message.date < cutoff_date:
                        break

                    if message.document and message.file and message.file.name and message.file.name.lower().endswith('.txt'):
                        path = os.path.join(DONOR_DIR, f"ch{idx}_{message.id}_{message.file.name}")
                        await client.download_media(message, file=path)

                    # Используем raw_text (чистый текст без Markdown-кавычек) с фолбэком на text
                    msg_body = getattr(message, 'raw_text', None) or message.text
                    if msg_body and len(msg_body.strip()) > 15:
                        txt_path = os.path.join(DONOR_DIR, f"ch{idx}_{message.id}_post.txt")
                        with open(txt_path, 'w', encoding='utf-8') as tf:
                            tf.write(msg_body)
            except Exception as e:
                print(f"❌ Ошибка канала {channel}: {e}")
    print("✅ Скачивание завершено!")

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
            if file.endswith('.txt'):
                path = os.path.join(root, file)
                try:
                    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()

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

    dark_keys = []
    for dom, port, u, pw in sorted(dark_accounts):
        dark_keys.append((make_dark_link(dom, port, u, pw, "AutoDaily"), f"{dom}:{port}"))

    udp_keys = []
    for (ip_addr, u, pw), port in sorted(udp_by_cred.items()):
        udp_keys.append(f"{ip_addr}:{port}@{u}:{pw}")

    print(f"Найдено (за {MAX_AGE_DAYS} дн.): DarkTunnel={len(dark_keys)}, UDP Custom={len(udp_keys)}")

    token = get_bot_token()
    if not dark_keys and not udp_keys:
        if token: send_message(token, f"🤷‍♂️ За последние {MAX_AGE_DAYS} дней ключей в каналах не найдено.")
        return

    if not token: return

    if udp_keys:
        with open("/root/udp_keys.txt", "w") as f: f.write("\n".join(udp_keys))
        send_file(token, "/root/udp_keys.txt", f"📁 UDP Custom ключи за {MAX_AGE_DAYS} дн. ({len(udp_keys)} шт.)")

    if dark_keys:
        with open("/root/dark_keys.txt", "w") as f:
            f.write("\n".join([k[0] for k in dark_keys]))
        send_file(token, "/root/dark_keys.txt", f"📁 DarkTunnel ключи за {MAX_AGE_DAYS} дн. ({len(dark_keys)} шт.)")

        send_message(token, "📋 <b>DarkTunnel (нажми на ключ для копирования):</b>")
        for i in range(0, len(dark_keys), 3):
            chunk = dark_keys[i:i+3]
            text_lines = []
            for link, title in chunk:
                text_lines.append(f"📍 <b>{title}</b>\n<code>{link}</code>")
            send_message(token, "\n\n".join(text_lines))

    print(f"✅ Успешно отправлено: DarkTunnel={len(dark_keys)}, UDP={len(udp_keys)}")

if __name__ == '__main__':
    asyncio.run(download_files())
    parse_and_send()
