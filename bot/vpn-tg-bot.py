#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VPN Panel Telegram Bot — с переносами строк и отправкой .dark файла
"""

import os, sys, json, time, logging, subprocess, secrets, string, urllib.request, urllib.parse, mimetypes, uuid
from datetime import datetime

# Подключаем модуль администраторов
sys.path.insert(0, '/usr/local/bin')
from bot_modules.admin import get_admins, is_admin, handle_addadmin, handle_deladmin, handle_admins
from bot_modules.autopost import handle_autopost, start_autopost_thread, load_autopost_config
from bot_modules.cabinet import show_cabinet, handle_cabinet_callback
from bot_modules import nodes_client as nc

CONFIG_FILE = "/etc/UDPCustom/bot.conf"
ISSUED_DB = "/etc/UDPCustom/bot_issued.db"
BLACKLIST = "/etc/UDPCustom/bot_blacklist"
LOG_FILE = "/var/log/vpn-tg-bot.log"

logging.basicConfig(filename=LOG_FILE, level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
log = logging.getLogger()

def load_config():
    cfg = {
        'BOT_TOKEN':'', 'ADMIN_ID':'', 'CHANNEL_ID':'', 'CHANNEL_ID_2':'', 'CHANNEL_NAME_2':'',
        'REQUIRE_SUBSCRIPTION':'0', 'COOLDOWN_HOURS':'8', 'TEST_DAYS':'1',
        'TEST_DEVICES':'1', 'TEST_TRAFFIC_GB':'50',
        'WELCOME_TEXT':'🎁 Привет! Нажми /test чтобы получить тестовый доступ.',
        'SUCCESS_TEMPLATE':'🎉 Логин: {USERNAME}\n🔑 Пароль: {PASSWORD}',
        'CONFIG_NAME':'ArsenVipKeys', 'CONNECTED_MSG':'Подключено!',
        'PAYLOAD':'CONNECT http://co.nr HTTP/1.1[crlf]Host: www.icloud.com[crlf]User-Agent: microsoft.com[crlf][crlf]AN / HTTP/1.1[lf]Host: [host][lf]Connection: Upgrade[lf]Upgrade: websocket[crlf][crlf]'
    }
    if not os.path.exists(CONFIG_FILE): return cfg
    with open(CONFIG_FILE) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line: continue
            k, v = line.split('=', 1)
            k = k.strip(); v = v.strip()
            if len(v) >= 2 and v[0] == '"' and v[-1] == '"': v = v[1:-1]
            # Преобразуем \n в реальные переносы
            v = v.replace('\\n', '\n')
            cfg[k] = v
    return cfg

def tg_request(token, method, params=None, timeout=35):
    # ГЛУШИЛКА: Блокируем установку команд, чтобы они не лезли в группы
    if method == 'setMyCommands':
        return {'ok': True, 'result': True}
    url = f"https://api.telegram.org/bot{token}/{method}"
    try:
        if params:
            data = json.dumps(params).encode('utf-8')
            req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
        else:
            req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except Exception as e:
        log.error(f"TG API error ({method}): {e}")
        return None

def tg_send_document(token, chat_id, file_path, caption=None):
    """Отправка файла через multipart/form-data"""
    boundary = '----WebKitFormBoundary' + uuid.uuid4().hex
    with open(file_path, 'rb') as f: file_data = f.read()
    filename = os.path.basename(file_path)
    body = b''
    def add_field(name, value):
        nonlocal body
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode('utf-8')
    add_field('chat_id', str(chat_id))
    if caption: add_field('caption', caption)
    body += f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode('utf-8')
    body += file_data + b'\r\n'
    body += f'--{boundary}--\r\n'.encode('utf-8')
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendDocument",
        data=body,
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'}
    )
    try:
        with urllib.request.urlopen(req, timeout=35) as r:
            return json.loads(r.read().decode('utf-8'))
    except Exception as e:
        log.error(f"sendDocument error: {e}")
        return None

SMART_DIR = "/etc/UDPCustom/smart_chat"

SMART_FILES_DIR = "/etc/UDPCustom/smart_files"

def smart_files_save(chat_id, msg_id):
    """Сохраняет ID отправленного файла в список."""
    try:
        os.makedirs(SMART_FILES_DIR, exist_ok=True)
        path = f"{SMART_FILES_DIR}/{chat_id}"
        with open(path, 'a') as f:
            f.write(f"{msg_id}\n")
    except Exception as e:
        log.error(f"smart_files_save: {e}")

def smart_files_clear(token, chat_id):
    """Удаляет все ранее отправленные файлы бота в этом чате."""
    path = f"{SMART_FILES_DIR}/{chat_id}"
    if not os.path.exists(path):
        return
    try:
        with open(path) as f:
            ids = [int(x.strip()) for x in f if x.strip().isdigit()]
        for mid in ids:
            try:
                tg_request(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': mid})
            except Exception:
                pass
        os.remove(path)
    except Exception as e:
        log.error(f"smart_files_clear: {e}")

def smart_send(token, chat_id, text, reply_markup=None, parse_mode='HTML'):
    """Отправляет сообщение, удаляя предыдущие 10 сообщений бота в этом чате."""
    try:
        os.makedirs(SMART_DIR, exist_ok=True)
        path = f"{SMART_DIR}/{chat_id}"
        import json
        old_ids = []
        # Загружаем ID сообщения с клавиатурой, чтобы не удалить его
        kb_path = f"{SMART_DIR}/{chat_id}_kb"
        kb_id = None
        if os.path.exists(kb_path):
            try:
                kb_id = int(open(kb_path).read().strip())
            except: pass

        if os.path.exists(path):
            try:
                old_ids = json.load(open(path))
                if not isinstance(old_ids, list):
                    old_ids = [int(old_ids)]
            except: pass
            for old_id in old_ids:
                if old_id == kb_id:
                    continue # Пропускаем удаление клавиатуры
                try:
                    tg_request(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': old_id})
                except: pass
            try: os.remove(path)
            except: pass

        params = {'chat_id': chat_id, 'text': text, 'disable_web_page_preview': True}
        if parse_mode: params['parse_mode'] = parse_mode
        if reply_markup: params['reply_markup'] = reply_markup
        result = tg_request(token, 'sendMessage', params)
        if result and result.get('ok'):
            try:
                old_ids.append(result['result']['message_id'])
                old_ids = old_ids[-10:]
                with open(path, 'w') as f:
                    json.dump(old_ids, f)
            except: pass
        return result
    except Exception as e:
        log.error(f"smart_send error: {e}")
        return None

def gen_random(length=8):
    return ''.join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(length))

def get_server_ip():
    try:
        r = subprocess.run(['curl','-s4','--max-time','5','ifconfig.me'], capture_output=True, text=True, timeout=8)
        ip = r.stdout.strip()
        if ip: return ip
    except: pass
    try:
        r = subprocess.run(['hostname','-I'], capture_output=True, text=True, timeout=3)
        return r.stdout.split()[0]
    except: return ""

def get_domain():
    if os.path.exists('/etc/vpn-domain'):
        with open('/etc/vpn-domain') as f:
            d = f.read().strip()
            if d: return d
    if os.path.exists('/etc/.domain'):
        with open('/etc/.domain') as f:
            d = f.read().strip()
            if d: return d
    return get_server_ip()

def get_ws_port():
    try:
        with open('/usr/local/bin/ws-proxy.py') as f:
            for line in f:
                if 'listen_port' in line:
                    digits = ''.join(ch for ch in line if ch.isdigit())
                    if digits: return digits
    except: pass
    return "80"

def get_random_proxy():
    p = '/etc/UDPCustom/proxies.txt'
    if not os.path.exists(p): return None
    try:
        with open(p) as f:
            proxies = [l.strip() for l in f if l.strip() and not l.startswith('#')]
        if proxies: return secrets.choice(proxies)
    except: pass
    return None


def _track_and_delete_posts(token, chat_id, new_msg_id, max_posts=2):
    """Удаляет старые посты бота в канале, оставляя только последние max_posts."""
    import json, os
    path = '/etc/UDPCustom/last_posts.json'
    data = {}
    if os.path.exists(path):
        try:
            with open(path) as f: data = json.load(f)
        except: pass
    chat_key = str(chat_id)
    if chat_key not in data: data[chat_key] = []
    data[chat_key].append(new_msg_id)
    
    # Удаляем старые
    while len(data[chat_key]) > max_posts:
        old_id = data[chat_key].pop(0)
        try:
            tg_request(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': old_id})
        except: pass
        
    with open(path, 'w') as f: json.dump(data, f)

def get_start_text():
    """Текст /start из /etc/UDPCustom/start.txt"""
    p = '/etc/UDPCustom/start.txt'
    if os.path.exists(p):
        try:
            with open(p) as f:
                t = f.read().strip()
                if t: return t.replace('{support}', get_support())
        except: pass
    return None


def get_channels():
    """Список каналов из /etc/UDPCustom/channels.txt"""
    p = '/etc/UDPCustom/channels.txt'
    if not os.path.exists(p): return []
    try:
        with open(p) as f:
            return [l.strip() for l in f if l.strip() and not l.startswith('#')]
    except: return []


def get_welcome_text():
    """Текст приветствия из /etc/UDPCustom/welcome.txt (fallback: bot.conf)"""
    p = '/etc/UDPCustom/welcome.txt'
    if os.path.exists(p):
        try:
            with open(p) as f:
                t = f.read().strip()
                if t: return t.replace('{support}', get_support())
        except: pass
    return None


def get_test_ready_text():
    """Текст 'тестовый ключ доступен' из /etc/UDPCustom/test_ready.txt"""
    p = '/etc/UDPCustom/test_ready.txt'
    if os.path.exists(p):
        try:
            with open(p) as f:
                t = f.read().strip()
                if t: return t.replace('{support}', get_support())
        except: pass
    return None




def get_support():
    """Контакты поддержки из /etc/UDPCustom/support.txt"""
    p = '/etc/UDPCustom/support.txt'
    if os.path.exists(p):
        try:
            with open(p) as f:
                t = f.read().strip()
                if t: return t
        except: pass
    return '@ArsenGuro'


def get_payload():
    """Payload из базы данных"""
    try:
        import sqlite3
        db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
        mode_row = db.execute("SELECT value FROM settings WHERE key='MODE'").fetchone()
        mode = mode_row[0] if mode_row else 'WS'
        key = 'TLS_PAYLOAD' if mode == 'TLS' else 'WS_PAYLOAD'
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row: return row[0]
    except: pass
    return None


def create_test_user(cfg, tg_id=0, hwid=None):
    for _ in range(20):
        username = "test" + gen_random(6)
        r = subprocess.run(['id', username], capture_output=True)
        if r.returncode != 0: break
    else:
        return None, None
    password = gen_random(12)
    hours = int(cfg.get('TEST_HOURS', '8')); devices = int(cfg.get('TEST_DEVICES','1')); traffic_gb = int(cfg.get('TEST_TRAFFIC_GB','50'))
    bash_script = f'''
set -e
username="{username}"; password="{password}"; hours={cfg.get('TEST_HOURS','8')}; devices={devices}; traffic_gb={traffic_gb}
if ! id -u "$username" >/dev/null 2>&1; then
    useradd -M -s /bin/false "$username"
fi
echo "$username:$password" | chpasswd
usermod -s /bin/false "$username" 2>/dev/null || true
echo "$username" >> /etc/UDPCustom/users.db
sort -u -o /etc/UDPCustom/users.db /etc/UDPCustom/users.db
echo "$devices" > "/etc/UDPCustom/limits/$username"
mkdir -p /etc/UDPCustom/traffic_limits /etc/UDPCustom/traffic
bytes=$((traffic_gb * 1073741824)); echo "$bytes" > "/etc/UDPCustom/traffic_limits/$username"; echo "0" > "/etc/UDPCustom/traffic/$username"
uid=$(id -u "$username")
if iptables -L VPN_TRAFFIC -n >/dev/null 2>&1; then
    iptables -C VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || iptables -A VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || true
else
    echo "WARN: chain VPN_TRAFFIC missing" >&2
fi
exp_date=$(date -d "+$hours hours +2 days" +%Y-%m-%d)
chage -E "$exp_date" "$username"
mkdir -p /etc/UDPCustom/expire_ts
echo $(( $(date +%s) + hours * 3600 )) > "/etc/UDPCustom/expire_ts/$username"
# Сохраняем пароль для функции "Мой ключ"
mkdir -p /etc/UDPCustom/passwords
echo "$password" > "/etc/UDPCustom/passwords/$username"
chmod 600 "/etc/UDPCustom/passwords/$username"
echo "OK"
'''
    try:
        r = subprocess.run(['bash','-c',bash_script], capture_output=True, text=True, timeout=30)
        if 'OK' in r.stdout:
            log.info(f"Создан тестовый: {username}")
            try:
                from bot_modules import db
                exp_ts = int(time.time()) + hours * 3600
                traffic_bytes = traffic_gb * 1073741824
                db.create_test_key(username, tg_id, password, exp_ts,
                                   devices=devices, traffic_limit=traffic_bytes,
                                   hwid=hwid)
                log.info(f"Test key saved to DB: {username} (tg_id={tg_id})")
            except Exception as e:
                log.error(f"DB save failed: {e}")
            # Синхронизация на ноды
            try:
                sync_res = nc.sync_user_to_all_nodes(username, password, action="add", device_limit=devices, exp_ts=exp_ts)
                for node_name, (ok, msg) in sync_res.items():
                    log.info(f"sync test {username} -> {node_name}: {'OK' if ok else 'FAIL'} {msg}")
            except Exception as e:
                log.error(f"Node sync failed for test {username}: {e}")
            return username, password
        log.error(f"Ошибка создания: {r.stderr}")
        return None, None
    except Exception as e:
        log.error(f"Exception: {e}")
        return None, None

def _validate_vip_name(name):
    """Проверяет что имя валидно: a-z, 0-9, _ (5-15 символов). Возвращает (ok, msg_or_name)."""
    import re as _re
    name = name.strip().lower()
    if len(name) < 5:
        return False, "Минимум 5 символов"
    if len(name) > 15:
        return False, "Максимум 15 символов"
    if not _re.match(r'^[a-z0-9_]+$', name):
        return False, "Только латиница (a-z), цифры и _ (подчёркивание)"
    return True, name


def _make_vip_login(name):
    """Создаёт уникальный логин vip_<name> или vip_<name>_N."""
    login = f"vip_{name}"
    import subprocess as _sp
    def _exists(l):
        r = _sp.run(['id', l], capture_output=True)
        return r.returncode == 0
    if not _exists(login):
        return login
    for i in range(2, 100):
        candidate = f"{login}_{i}"
        if len(candidate) <= 24 and not _exists(candidate):
            return candidate
    import secrets as _sec
    return f"vip_{name}_{''.join(_sec.choice('0123456789') for _ in range(4))}"


def create_vip_user(cfg, tg_id, days, price, traffic_gb, devices, custom_login=None, hwid=None):
    """Создаёт VIP-юзера: Linux-юзер vip_<tg_id>_<rnd> + запись в vip_keys."""
    import secrets as _sec, string as _str
    if custom_login:
        username = custom_login
        r = subprocess.run(['id', username], capture_output=True)
        if r.returncode == 0:
            log.error(f"create_vip_user: логин {username} уже занят")
            return None, None
    else:
        suffix = ''.join(_sec.choice(_str.ascii_lowercase + _str.digits) for _ in range(4))
        username = f"vip_{tg_id}_{suffix}"
        r = subprocess.run(['id', username], capture_output=True)
        if r.returncode == 0:
            return None, None
    alphabet = _str.ascii_letters + _str.digits
    password = ''.join(_sec.choice(alphabet) for _ in range(12))

    days = int(days)
    traffic_gb = int(traffic_gb)
    devices = int(devices)
    exp_ts = int(time.time()) + days * 86400
    traffic_bytes = traffic_gb * 1073741824

    bash_script = f'''
set -e
username="{username}"
password="{password}"
days={days}
devices={devices}
traffic_bytes={traffic_bytes}
useradd -M -s /bin/false "$username"
echo "$username:$password" | chpasswd
echo "$username" >> /etc/UDPCustom/users.db
sort -u -o /etc/UDPCustom/users.db /etc/UDPCustom/users.db
mkdir -p /etc/UDPCustom/limits /etc/UDPCustom/traffic /etc/UDPCustom/traffic_limits /etc/UDPCustom/expire_ts /etc/UDPCustom/passwords
echo "$devices" > "/etc/UDPCustom/limits/$username"
echo "$traffic_bytes" > "/etc/UDPCustom/traffic_limits/$username"
echo "0" > "/etc/UDPCustom/traffic/$username"
uid=$(id -u "$username")
if iptables -L VPN_TRAFFIC -n >/dev/null 2>&1; then
    iptables -C VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || iptables -A VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || true
fi
exp_date=$(date -d "+$days days +2 days" +%Y-%m-%d)
chage -E "$exp_date" "$username"
echo {exp_ts} > "/etc/UDPCustom/expire_ts/$username"
echo "$password" > "/etc/UDPCustom/passwords/$username"
chmod 600 "/etc/UDPCustom/passwords/$username"
echo "OK"
'''
    try:
        r = subprocess.run(['bash','-c',bash_script], capture_output=True, text=True, timeout=30)
        if 'OK' not in r.stdout:
            log.error(f"VIP create error: {r.stderr}")
            return None, None
        # Запись в БД
        try:
            from bot_modules import db as _db
            _db.create_vip_key(username, tg_id, password, exp_ts,
                               devices=devices, traffic_limit=traffic_bytes,
                               tariff=f"vip_{days}d", price_paid=price, paid_via='balance',
                               hwid=hwid)
        except Exception as e:
            log.error(f"VIP DB save error: {e}")
        log.info(f"VIP создан: {username} (tg_id={tg_id}, {days}д, ${price})")
        # Синхронизация на ноды
        try:
            sync_res = nc.sync_user_to_all_nodes(username, password, action="add", device_limit=devices, exp_ts=exp_ts)
            for node_name, (ok, msg) in sync_res.items():
                log.info(f"sync vip {username} -> {node_name}: {'OK' if ok else 'FAIL'} {msg}")
        except Exception as e:
            log.error(f"Node sync failed for vip {username}: {e}")
        return username, password
    except Exception as e:
        log.error(f"VIP exception: {e}")
        return None, None


def is_blacklisted(user_id):
    if not os.path.exists(BLACKLIST): return False
    with open(BLACKLIST) as f: return str(user_id) in f.read().split()

def check_cooldown(user_id, hours):
    if not os.path.exists(ISSUED_DB): return True, 0
    now = int(time.time()); cooldown = hours * 3600
    try:
        with open(ISSUED_DB) as f:
            for line in f:
                parts = line.strip().split('|')
                if len(parts) < 2: continue
                if parts[0] == str(user_id):
                    ts = int(parts[1]); delta = now - ts
                    if delta < cooldown: return False, cooldown - delta
    except: pass
    return True, 0

def record_issue(user_id, username):
    with open(ISSUED_DB,'a') as f: f.write(f"{user_id}|{int(time.time())}|{username}\n")

def check_subscription(token, user_id, channel):
    """Проверка подписки с корректной обработкой каналов, где бот не админ."""
    if not channel:
        return True
    ch = str(channel).strip()
    if "t.me/" in ch:
        ch = "@" + ch.split("t.me/", 1)[1].strip("/")
    elif not ch.startswith("@") and not ch.lstrip("-").isdigit():
        ch = "@" + ch

    r = tg_request(token, 'getChatMember', {'chat_id': ch, 'user_id': user_id})
    if not r or not r.get('ok'):
        err = (r.get('description', 'unknown') if r else 'no response').lower()
        log.warning(f"getChatMember warning for {ch}: {err}")
        if any(x in err for x in ('inaccessible', 'not a member', 'chat not found', 'no response', 'timed out', 'forbidden')):
            return True
        return False

    res = r.get('result', {})
    st = res.get('status', '')
    if st == 'restricted':
        return bool(res.get('is_member', True))
    return st in ('member', 'administrator', 'creator')

def notify_log(cfg, text, parse_mode='HTML'):
    """Отправляет неважное уведомление через LOG-бота (support)."""
    try:
        _tok = cfg.get('LOG_BOT_TOKEN', '')
        _chat = cfg.get('LOG_CHAT_ID', '')
        if not _tok or not _chat:
            # fallback — в основной бот
            tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                'chat_id': cfg.get('ADMIN_ID', ''), 'text': text, 'parse_mode': parse_mode
            })
            return
        tg_request(_tok, 'sendMessage', {
            'chat_id': _chat, 'text': text, 'parse_mode': parse_mode
        })
    except Exception as e:
        log.error(f"notify_log: {e}")


def send_message(token, chat_id, text, reply_markup=None, parse_mode=None):
    params = {'chat_id': chat_id, 'text': text, 'disable_web_page_preview': True}
    if reply_markup: params['reply_markup'] = reply_markup
    if parse_mode: params['parse_mode'] = parse_mode
    return tg_request(token, 'sendMessage', params)


def send_message_ttl(token, chat_id, text, ttl=15, reply_markup=None, parse_mode=None):
    """Отправляет сообщение и удаляет через ttl секунд"""
    result = send_message(token, chat_id, text, reply_markup, parse_mode)
    if result and result.get('ok'):
        msg_id = result['result']['message_id']
        import threading
        def _delete():
            import time as _t
            _t.sleep(ttl)
            try:
                tg_request(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg_id})
            except: pass
        threading.Thread(target=_delete, daemon=True).start()
    return result

def format_time(seconds):
    h = seconds // 3600; m = (seconds % 3600) // 60
    return f"{h} ч {m} мин" if h > 0 else f"{m} мин"

def generate_darktunnel_url(username, password, domain, ws_port, proxy, cfg):
    # Унификация: используем единый генератор из cabinet.py
    from bot_modules import cabinet
    loc = cfg.get('SERVER_LOCATION', 'VPN')
    return cabinet.make_darktunnel_url(username, password, domain, ws_port, proxy, loc)

def handle_start(cfg, chat_id, user_id, first_name, force_verified=None):
    try:
        token = cfg['BOT_TOKEN']
        name = first_name or 'друг'
        channels = get_channels()
    
        if not channels:
            send_message(token, chat_id, f"❌  Каналы не настроены. Обратись: {get_support()}")
        
        primary = channels[0].lstrip('@')
        # verified=True только если пришёл по deep-link из канала (force_verified=True)
        # Обычный /start всегда показывает "Перейди в канал"
        verified = True if force_verified is True else False
        admin_id = cfg.get('ADMIN_ID', '')
        is_admin = str(user_id) == str(admin_id)
    
        # ПРОВЕРКА ПОДПИСКИ на все каналы (включая спонсоров)
        not_sub = []
        if cfg.get('REQUIRE_SUBSCRIPTION','0') == '1':
            for ch in channels:
                if not check_subscription(token, user_id, ch):
                    not_sub.append(ch.lstrip('@'))
    
        if not_sub:
            # Не подписан на какие-то каналы
            # Пытаемся прочитать welcome.txt (редактируемый админом)
            channels_list = chr(10).join([f"👉 @{ch}" for ch in not_sub])
            welcome_tpl = get_welcome_text()
            if welcome_tpl:
                text = (welcome_tpl
                        .replace('{name}', name)
                        .replace('{channels_list}', channels_list))
            else:
                # Fallback — если файла нет
                text = (
                    f"👋 Привет, {name}!\n\n"
                    f"⚠️ <b>Чтобы получить тестовый ключ:</b>\n\n"
                    f"1️⃣ Подпишись на все каналы ниже\n"
                    f"2️⃣ Зайди в каждый, посмотри посты\n"
                    f"3️⃣ Поставь лайк или реакцию 👍\n"
                    f"4️⃣ Вернись и нажми «Я подписался»\n\n"
                    f"<b>Ты не подписан на:</b>\n"
                    + "".join([f"👉 @{ch}\n" for ch in not_sub]) +
                    f"\n💎 Есть VIP-ключи. Нужен VIP-ключ? Пиши в поддержку: {get_support()}"
                )
            keyboard = {'inline_keyboard': []}
            folder_url = ""
            try:
                import sqlite3 as _sq_f
                _cf = _sq_f.connect("/opt/happ-vpn/subscriptions.db")
                _rf = _cf.execute("SELECT value FROM settings WHERE key='sponsor_folder_url'").fetchone()
                _cf.close()
                folder_url = (_rf[0] if _rf else "").strip()
            except Exception:
                folder_url = ""
            if folder_url and len(not_sub) > 1:
                keyboard['inline_keyboard'].append([{'text': '📁 Подписаться на все каналы сразу', 'url': folder_url}])
            for ch in not_sub[:6]:
                keyboard['inline_keyboard'].append([{'text': f'📢 Подписаться: @{ch}', 'url': f'https://t.me/{ch}'}])
            keyboard['inline_keyboard'].append([{'text': '✅ Я подписался → Проверить', 'callback_data': 'check_verified'}])
    
        elif verified:
            # Подписан на все + verified → кнопка получить тест
            # Читаем test_ready.txt (редактируемый админом)
            tpl_ready = get_test_ready_text()
            hours = cfg.get("TEST_HOURS", "8")
            gb = cfg.get("TEST_TRAFFIC_GB", "50")
            devices = cfg.get("TEST_DEVICES", "1")
            location = cfg.get("SERVER_LOCATION", "🌍 Сервер")
            try:
                import sqlite3 as _sq
                _con = _sq.connect("/etc/UDPCustom/vpn.db")
                _rows = _con.execute("SELECT name FROM nodes WHERE is_active=1 AND (is_master=1 OR status='online') ORDER BY is_master DESC, id").fetchall()
                _con.close()
                if _rows:
                    location = ' · '.join([r[0] for r in _rows])
            except: pass
            if tpl_ready:
                text = (tpl_ready
                        .replace("{name}", name)
                        .replace("{hours}", str(hours))
                        .replace("{gb}", str(gb))
                        .replace("{devices}", str(devices))
                        .replace("{location}", str(location)))
            else:
                text = (
                    f"👋 Привет, {name}!\n\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    "🎁 <b>ТЕСТОВЫЙ КЛЮЧ ДОСТУПЕН</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n\n"
                    "✅ Подписка подтверждена\n\n"
                    f"📱 {hours} часов   |   📊 {gb} ГБ   |   💻 {devices} устр.\n"
                    f"{location}\n\n"
                    "👇 Жми кнопку и получай 🔑"
                )
            keyboard = {"inline_keyboard": [
                [{"text": "🎁 ПОЛУЧИТЬ ТЕСТ", "callback_data": "get_test"}],
                [{"text": "👤 Личный кабинет", "callback_data": "cab_main"}],
            ]}
    
        else:
            # Подписан на все, но НЕ verified → надо зайти на канал
            channels_all = [c.lstrip("@") for c in channels]
            primary_clean = channels_all[0] if channels_all else primary
            sponsors_start = channels_all[1:] if len(channels_all) > 1 else []
            sponsors_list = chr(10).join([f"   📢 @{s}" for s in sponsors_start]) if sponsors_start else "(нет спонсоров)"
            # Пытаемся прочитать start.txt
            tpl_start = get_start_text()
            NL = chr(10)
            _hours = cfg.get("TEST_HOURS", "8")
            _gb = cfg.get("TEST_TRAFFIC_GB", "50")
            _dev = cfg.get("TEST_DEVICES", "1")
            if tpl_start:
                _loc = cfg.get("SERVER_LOCATION", "")
                try:
                    import sqlite3 as _sq
                    _con = _sq.connect("/etc/UDPCustom/vpn.db")
                    _rows = _con.execute("SELECT name FROM nodes WHERE is_active=1 AND (is_master=1 OR status='online') ORDER BY is_master DESC, id").fetchall()
                    _con.close()
                    if _rows:
                        _loc = ' · '.join([r[0] for r in _rows])
                except: pass
                text = (tpl_start
                        .replace("{name}", name)
                        .replace("{primary}", primary_clean)
                        .replace("{sponsors_list}", sponsors_list)
                        .replace("{hours}", str(_hours))
                        .replace("{gb}", str(_gb))
                        .replace("{devices}", str(_dev))
                        .replace("{location}", str(_loc)))
            else:
                text = NL.join([
                    f"👋 Привет, {name}!",
                    "",
                    "━━━━━━━━━━━━━━━━━━━━",
                    "🎁 <b>БЕСПЛАТНЫЙ ТЕСТ-КЛЮЧ</b>",
                    "━━━━━━━━━━━━━━━━━━━━",
                    "",
                    "🕒 <b>Выдается каждые 12 часов на 2 часа.</b>",
                    "",
                    "Как получить 👇",
                    "",
                    f"1️⃣ Перейди в наш канал: @{primary_clean}",
                    "",
                    "2️⃣ Подпишись на спонсоров:",
                    f"   {sponsors_list.replace(chr(10), chr(10) + '   ')}",
                    "",
                    "3️⃣ Найди в канале пост с кнопкой",
                    "   «💎 Получить VIP-ключ» — нажми её",
                    "",
                    "4️⃣ Прояви активность на постах",
                    "   (лайки, реакции — это важно!)",
                    "",
                    "5️⃣ После этого кнопка появится",
                    "   здесь, в боте — жми и получай 🔑",
                    "",
                    "━━━━━━━━━━━━━━━━━━━━",
                    f"🎁 Тест: {_hours} часов · {_gb} ГБ · {_dev} устр.",
                    "💎 Получить VIP: @ArsenSupportBot",
                    "",
                    "👉 <b>Для запуска нажми /start</b>",
                    "━━━━━━━━━━━━━━━━━━━━"
                ])
            kb_start = [
                [
                    {"text": "\U0001F4E3 Реклама", "callback_data": "cab_ad"},
                    {"text": "\U0001F464 Личный кабинет", "callback_data": "cab_main"}
                ]
            ]
            keyboard = {"inline_keyboard": kb_start}
    
        # Сохраняем message_id приветствия для авто-удаления
        # Убираем старую reply-клавиатуру (если была) + отправляем inline
        try:
            tg_request(token, 'sendMessage', {
                'chat_id': chat_id,
                'text': '\u2060',  # zero-width
                'reply_markup': {'remove_keyboard': True},
            })
        except: pass
        # Удаляем предыдущее welcome-сообщение (если было)
        _old_wf = f'/etc/UDPCustom/welcome_msgs/{user_id}'
        if os.path.exists(_old_wf):
            try:
                with open(_old_wf) as _f:
                    _old_id = int(_f.read().strip())
                tg_request(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': _old_id})
            except: pass
            try: os.remove(_old_wf)
            except: pass
        result = smart_send(token, chat_id, text, reply_markup=keyboard, parse_mode='HTML')
        if result and result.get('ok'):
            msg_id = result['result']['message_id']
            welcome_dir = '/etc/UDPCustom/welcome_msgs'
            try:
                os.makedirs(welcome_dir, exist_ok=True)
                with open(f'{welcome_dir}/{user_id}', 'w') as f:
                    f.write(str(msg_id))
            except: pass
            # Авто-удаление отключено (welcome удаляется при выдаче теста)


    finally:
        # Отправляем Reply-клавиатуру отдельным сообщением с красивым текстом
        from bot_modules.cabinet import get_main_reply_kb
        from bot_modules.admin import is_admin as _is_adm
        _rkb = get_main_reply_kb(_is_adm(cfg, user_id))
        
        # Удаляем предыдущее сообщение с клавиатурой, чтобы не спамить
        import os as _os
        _kb_file = f"{SMART_DIR}/{chat_id}_kb"
        if _os.path.exists(_kb_file):
            try:
                _old_kb_id = int(open(_kb_file).read().strip())
                tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': _old_kb_id})
            except Exception: pass

        _res = tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
            'chat_id': chat_id,
            'text': '⚡️ <b>Быстрые кнопки к разделам 👇</b>',
            'reply_markup': _rkb,
            'parse_mode': 'HTML',
            'disable_notification': True
        })
        if _res and _res.get('ok'):
            try:
                with open(f"{SMART_DIR}/{chat_id}_kb", 'w') as f:
                    f.write(str(_res['result']['message_id']))
            except: pass

def _has_username(token, user_id):
    """Проверяет есть ли @username у юзера."""
    try:
        r = tg_request(token, 'getChat', {'chat_id': user_id})
        _u = (r or {}).get('result', {}).get('username', '') or ''
        return bool(_u)
    except Exception:
        return False


def _send_username_required(cfg, chat_id):
    """Просит клиента создать @username в Telegram."""
    NL = chr(10)
    text = NL.join([
        '\U0001F4DB <b>У ТЕБЯ НЕТ @username В TELEGRAM</b>',
        '\u2501'*20,
        '',
        'Для получения ключа нужен <b>@username</b> —',
        'это твой ник в Telegram.',
        '',
        '<b>Он нужен чтобы:</b>',
        '  \u2022 Мы могли найти тебя в поддержке',
        '  \u2022 Отличать тебя от других клиентов',
        '',
        '\u2501'*20,
        '\U0001F4DD <b>КАК ДОБАВИТЬ:</b>',
        '',
        '1\uFE0F\u20E3 Открой Telegram \u2192 \u2699\uFE0F Настройки',
        '2\uFE0F\u20E3 Тапни «Имя пользователя»',
        '3\uFE0F\u20E3 Придумай ник (латиница a-z, цифры, _)',
        '   Например: <code>ivan_vpn</code>',
        '4\uFE0F\u20E3 Сохрани',
        '',
        '\u2501'*20,
        'После этого напиши /start снова \U0001F447',
    ])
    kb = {'inline_keyboard': [[{'text': '\U0001F504 Проверить снова', 'callback_data': 'check_username'}]]}
    if msg_id:
        try:
            tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'
            })
        except Exception as e:
            # Если текст не изменился, Telegram выдает ошибку 400, игнорируем её
            pass
    else:
        send_message(cfg['BOT_TOKEN'], chat_id, text, reply_markup=kb, parse_mode='HTML')


def handle_test(cfg, chat_id, user_id, first_name, cb_id=None, hwid=None):
    # Если юзер пришёл из канала — редирект на channel_test
    try:
        from bot_modules import db as _db_src
        if _db_src.get_user_source(user_id) == 'channel':
            return handle_channel_test(cfg, user_id, first_name, hwid=hwid)
    except Exception as _e:
        log.error(f"handle_test redirect: {_e}")
    token = cfg['BOT_TOKEN']
    if is_blacklisted(user_id):
        send_message(token, chat_id, f"🚫 Ты в чёрном списке. {get_support()}"); return
    if cfg.get('REQUIRE_SUBSCRIPTION','0') == '1':
        channels = get_channels()
        not_sub = []
        for ch in channels:
            if not check_subscription(token, user_id, ch):
                not_sub.append(ch.lstrip('@'))
        if not_sub:
            channels_list = ", ".join([f"@{ch}" for ch in not_sub])
            if cb_id:
                tg_request(token, 'answerCallbackQuery', {
                    'callback_query_id': cb_id,
                    'text': f'❌ Ты ещё не подписался на: {channels_list}\n\nПодпишись и нажми ещё раз.',
                    'show_alert': True
                })
            else:
                keyboard = {'inline_keyboard': []}
                for ch in not_sub:
                    keyboard['inline_keyboard'].append([{'text': f'📢 @{ch}', 'url': f'https://t.me/{ch}'}])
                keyboard['inline_keyboard'].append([{'text': '✅ Я подписался → Проверить', 'callback_data': 'get_test'}])
                text = '⚠️ Сначала подпишись на каналы: ' + channels_list
                send_message(token, chat_id, text, reply_markup=keyboard)
            return
    admin_id = cfg.get('ADMIN_ID', '')
    if not is_admin(cfg, user_id):
        cooldown_hours = int(cfg.get('COOLDOWN_HOURS','8'))
        ok, remaining = check_cooldown(user_id, cooldown_hours)
        if not ok:
            send_message_ttl(token, chat_id, f"⏰ Попробуй через {format_time(remaining)}.", ttl=15); return
    # Проверка @username (только для не-админов)
    if not is_admin(cfg, user_id):
        if not _has_username(token, user_id):
            _send_username_required(cfg, chat_id)
            return

    # --- FSM: спрашиваем HWID ---
    if hwid is None:
        _is_adm = is_admin(cfg, user_id)
        try:
            from bot_modules import db as _tdb
            _tdb.set_pending(user_id, 'test_hwid')
        except Exception as _e:
            log.error(f"set_pending test_hwid: {_e}")
        _hw_msg = (
            "\U0001F194 <b>Отправь свой HWID</b>\n"
            + "\u2501"*20 + "\n"
            "HWID \u2014 это ID устройства.\n"
            "Ключ будет работать только на этом устройстве.\n\n"
            "Как узнать:\n"
            "DarkTunnel \u2192 \u2699\uFE0F Settings \u2192 внизу <b>Hardware ID</b>\n\n"
            "\U0001F4CB Скопируй и отправь сюда:"
        )
        if _is_adm:
            _kb = {'inline_keyboard': [
                [{'text': '\u27A1\uFE0F Пропустить', 'callback_data': 'test_hwid_skip'}]
            ]}
            smart_send(token, chat_id, _hw_msg, reply_markup=_kb, parse_mode='HTML')
        else:
            smart_send(token, chat_id, _hw_msg, parse_mode='HTML')
        return
    username, password = create_test_user(cfg, user_id, hwid=hwid)
    if not username:
        send_message_ttl(token, chat_id, "❌ Ошибка. Попробуй позже.", ttl=15); return
    record_issue(user_id, username)
    domain = get_domain(); ws_port = get_ws_port(); proxy = get_random_proxy()
    connect_line = f"{domain}:{ws_port}@{username}:{password}"
    traffic = cfg.get('TEST_TRAFFIC_GB','50'); devices = cfg.get('TEST_DEVICES','1')
    # Единый формат карточки ключа (как в кабинете)
    try:
        from bot_modules.cabinet import format_key_card as _fkc
        text, kb_test = _fkc(cfg, username)
        if not text:
            text = f"🎁 <code>{username}</code>"
            kb_test = {'inline_keyboard': [[{'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]]}
    except Exception as _e:
        log.error(f'handle_test format_key_card: {_e}')
        text = f"🎁 <code>{username}</code>"
        kb_test = {'inline_keyboard': [[{'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]]}
    # Убираем кнопку "Получить тест" из welcome-сообщения
    # Генерим зашифрованный конфиг (если есть HWID)
    dt_url = None
    try:
        _real_hwid = hwid
        if not _real_hwid:
            # fallback — берём из БД
            try:
                from bot_modules import db as _dbt
                _k = _dbt.get_test_key(username)
                _real_hwid = _k['hwid'] if _k else None
            except Exception:
                _real_hwid = None
        if _real_hwid:
            from bot_modules import dark_gen
            _proxy_str = proxy or '162.159.228.0'
            _proxyhost = _proxy_str.split(':')[0] if ':' in _proxy_str else _proxy_str
            _loc = cfg.get("SERVER_LOCATION", "VPN")
            _cfg_name = (f"\U0001F381 TEST {_loc} {username[4:]}" if username.startswith('test') else username)
            dt_url = dark_gen.generate(
                hwid=_real_hwid, host=domain, port=str(ws_port),
                user=username, pw=password,
                proxyhost=_proxyhost, proxyport=str(ws_port),
                name=_cfg_name,
            )
            log.info(f"handle_test dark_gen ok for {username}")
    except Exception as _e:
        log.error(f"handle_test dark_gen error: {_e}")
        dt_url = None
    welcome_file = f"/etc/UDPCustom/welcome_msgs/{user_id}"
    if os.path.exists(welcome_file):
        try:
            with open(welcome_file) as f:
                w_id = int(f.read().strip())
            # Удаляем welcome-сообщение полностью
            tg_request(token, 'deleteMessage', {
                'chat_id': chat_id,
                'message_id': w_id
            })
            os.remove(welcome_file)
        except: pass
    
    smart_send(token, chat_id, text, reply_markup=kb_test, parse_mode="HTML")
    # Авто-отправка .dark файла (если конфиг зашифрован)
    try:
        if dt_url and dt_url.startswith('darktunnel://'):
            from bot_modules.cabinet import send_dark_files_all_nodes as _sdf
            _sdf(cfg, chat_id, user_id, username)
    except Exception as _e:
        log.error(f"handle_test send_dark_file: {_e}")
    if admin_id:
        from datetime import datetime
        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        # @username клиента
        try:
            _ch = tg_request(token, 'getChat', {'chat_id': user_id})
            _un = (_ch or {}).get('result', {}).get('username', '') or ''
            _un = ('@' + _un) if _un else '—'
        except Exception:
            _un = '—'
        admin_msg = (
            f"🎁 <b>ТЕСТ — НОВАЯ ВЫДАЧА</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Юзер: {first_name or '—'}\n"
            f"📧 TG: {_un}\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"🔑 Ключ: <code>{username}</code>\n"
            f"🌐 Сервер: {domain}\n"
            f"🔌 Порт: {ws_port}\n"
            f"⏰  {now_str}"
        )
        notify_log(cfg, admin_msg)
    log.info(f"Выдан тест: {username}")


def _ref_purchase_bonus(cfg, buyer_id, price):
    """Когда реферал купил VIP — начисляем пригласившему $1 + 5 дней к VIP (разово)."""
    try:
        from bot_modules import db as _db
    except Exception as e:
        log.error(f"_ref_purchase_bonus import: {e}")
        return
    inviter_id = _db.mark_first_purchase(buyer_id)
    if not inviter_id:
        return
    log.info(f"Ref purchase bonus: inviter={inviter_id}, buyer={buyer_id}")

    # 1. Начисляем $1 на баланс
    try:
        _db.add_balance(inviter_id, 1.0, method='referral_bonus', meta={'from_user': buyer_id})
        _db.mark_bonus_paid(buyer_id)
    except Exception as e:
        log.error(f"ref bonus balance error: {e}")

    # 2. Продлеваем VIP на 5 дней
    extended = 0
    try:
        extended = _db.extend_vip_keys(inviter_id, 5)
    except Exception as e:
        log.error(f"ref bonus extend error: {e}")

    # Уведомление
    NL = chr(10)
    if extended > 0:
        msg = NL.join([
            "💰 <b>РЕФЕРАЛЬНЫЙ БОНУС!</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "🎉 Твой реферал купил VIP-ключ!",
            "",
            "💵 <b>+1.00 USDT</b> на баланс",
            "⏰ <b>+5 дней</b> к твоему VIP-ключу",
        ])
    else:
        msg = NL.join([
            "💰 <b>РЕФЕРАЛЬНЫЙ БОНУС!</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "🎉 Твой реферал купил VIP-ключ!",
            "",
            "💵 <b>+1.00 USDT</b> на баланс",
            "",
            "⚠️ +5 дней к VIP не начислены —",
            "у тебя нет активного VIP-ключа.",
        ])
    try:
        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
            'chat_id': inviter_id,
            'text': msg,
            'parse_mode': 'HTML'
        })
    except: pass


def _ref_test_bonus(cfg, invited_id):
    """Когда реферал получил тест — начисляем пригласившему +3 дня к VIP."""
    try:
        from bot_modules import db as _db
    except Exception as e:
        log.error(f"_ref_test_bonus import: {e}")
        return
    inviter_id = _db.mark_test_bonus(invited_id)
    if not inviter_id:
        return
    log.info(f"Ref test bonus: inviter={inviter_id}, invited={invited_id}")
    # Продлеваем VIP-ключи пригласившего на 3 дня
    extended = _db.extend_vip_keys(inviter_id, 3)
    # Уведомление
    NL = chr(10)
    if extended > 0:
        msg = NL.join([
            "🎁 <b>РЕФЕРАЛЬНЫЙ БОНУС</b>",
            "",
            "Твой реферал получил тестовый ключ!",
            "",
            "🎁 <b>+3 дня</b> к твоему VIP-ключу",
        ])
    else:
        msg = NL.join([
            "🎁 <b>РЕФЕРАЛЬНЫЙ БОНУС</b>",
            "",
            "Твой реферал получил тестовый ключ!",
            "",
            "⚠️ У тебя нет активного VIP-ключа,",
            "поэтому +3 дня не начислены.",
            "Купи VIP — и бонус за следующего реферала зачтётся."
        ])
    try:
        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
            'chat_id': inviter_id,
            'text': msg,
            'parse_mode': 'HTML'
        })
    except: pass


def show_admin_vip_del_confirm(cfg, chat_id, user_id, key_login, msg_id=None):
    """Подтверждение удаления VIP-ключа из админки."""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, f"❌ DB err: {e}")
        return
    key = _db.get_vip_key(key_login)
    if not key:
        send_message(token, chat_id, "❌ Ключ не найден")
        return
    NL = chr(10)
    _tgid = key.get('tg_id') or 0
    _tgun = ""
    try:
        u = _db.get_user(_tgid) or {}
        if u.get('username'): _tgun = f"@{u['username']}"
        elif u.get('first_name'): _tgun = u['first_name']
    except Exception: pass
    txt = NL.join([
        "🗑 <b>УДАЛИТЬ VIP-КЛЮЧ?</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🔑 Логин: <code>{key_login}</code>",
        f"👤 Юзер: {_tgun or _tgid}",
        "",
        "⚠️ <b>Внимание!</b>",
        "• Ключ будет удалён с мастера и всех нод",
        "• Юзер потеряет доступ к серверу",
        "• Возврат баланса <b>НЕ производится</b>",
        "",
        "Это действие нельзя отменить.",
    ])
    kb = {'inline_keyboard': [
        [{'text': '✅ Удалить окончательно', 'callback_data': f"adm_vip_delok:{key_login}"}],
        [{'text': '⬅️ Отмена', 'callback_data': f"adm_vip_key:{key_login}"}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': txt, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        smart_send(token, chat_id, txt, reply_markup=kb, parse_mode='HTML')

def _do_admin_vip_delete(cfg, chat_id, user_id, key_login, msg_id=None):
    """Удаляет VIP-ключ полностью (мастер + ноды). Без возврата баланса."""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, f"❌ DB err: {e}")
        return
    key = _db.get_vip_key(key_login)
    if not key:
        send_message(token, chat_id, "❌ Ключ не найден")
        return
    _tgid = key.get('tg_id') or 0
    # Удаляем Linux-юзера на мастере
    import subprocess as _sp
    try:
        _sp.run(['userdel', '-f', key_login], capture_output=True, timeout=10)
    except Exception as e:
        log.error(f"admin userdel {key_login}: {e}")
    # Удаляем на нодах
    try:
        sync_res = nc.sync_user_to_all_nodes(key_login, "", action="del")
        for node_name, (ok, msg) in sync_res.items():
            log.info(f"admin del {key_login} -> {node_name}: {'OK' if ok else 'FAIL'} {msg}")
    except Exception as e:
        log.error(f"admin Node sync del failed {key_login}: {e}")
    # Чистим файлы
    for p in [f"/etc/UDPCustom/limits/{key_login}",
              f"/etc/UDPCustom/expire_ts/{key_login}",
              f"/etc/UDPCustom/traffic/{key_login}",
              f"/etc/UDPCustom/traffic_limits/{key_login}",
              f"/etc/UDPCustom/passwords/{key_login}"]:
        try:
            if os.path.exists(p): os.remove(p)
        except Exception: pass
    try:
        _sp.run(['sed', '-i', f'/^{key_login}$/d', '/etc/UDPCustom/users.db'], capture_output=True)
    except Exception: pass
    try:
        pass
    except Exception: pass
    # Удаляем из БД
    try:
        _db.execute("DELETE FROM vip_keys WHERE login=?", (key_login,))
    except Exception as e:
        log.error(f"admin DB delete {key_login}: {e}")
    # Уведомляем юзера
    if _tgid:
        try:
            _umsg = (f"🗑 <b>Твой ключ удалён администратором</b>{chr(10)}"
                     f"━━━━━━━━━━━━━━━━━━━━{chr(10)}"
                     f"🔑 Ключ: <code>{key_login}</code>{chr(10)}"
                     f"{chr(10)}"
                     f"Если это ошибка — обратись в поддержку.")
            tg_request(token, 'sendMessage', {'chat_id': _tgid, 'text': _umsg, 'parse_mode': 'HTML'})
        except Exception: pass
    # Показываем успех
    _txt = (f"✅ <b>КЛЮЧ УДАЛЁН</b>{chr(10)}"
            f"━━━━━━━━━━━━━━━━━━━━{chr(10)}"
            f"🔑 <code>{key_login}</code>")
    _kb = {'inline_keyboard': [[
        {'text': '⬅️ К VIP-ключам', 'callback_data': 'adm_users_vip:1'}
    ]]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': _txt, 'parse_mode': 'HTML', 'reply_markup': _kb})
    else:
        smart_send(token, chat_id, _txt, reply_markup=_kb, parse_mode='HTML')

def _do_key_delete(cfg, cb, tg_id, key_name):
    """Удаляет ключ: userdel + чистка файлов + возврат баланса для VIP."""
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    msg_id = cb['message']['message_id']
    cb_id = cb['id']

    try:
        from bot_modules import db as _db
    except Exception as e:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'Ошибка: {e}', 'show_alert': True})
        return

    # Ищем ключ
    key = _db.get_test_key(key_name)
    kind = 'test'
    if not key:
        key = _db.get_vip_key(key_name)
        kind = 'vip'
    if not key or int(key['tg_id']) != int(tg_id):
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Ключ не найден', 'show_alert': True})
        return

    now = int(time.time())
    exp = key['expires_at'] or 0
    created = key['created_at'] or now

    # Расчёт возврата для VIP (комиссия 20%)
    refund = 0.0
    if kind == 'vip':
        price = float(key.get('price_paid') or 0)
        total_secs = max(1, exp - created) if exp > 0 else 0
        left_secs = max(0, exp - now) if exp > 0 else 0
        if total_secs > 0 and price > 0:
            refund = round(price * (left_secs / total_secs) * 0.8, 2)

    # Удаляем Linux-юзера и файлы
    import subprocess as _sp
    try:
        _sp.run(['userdel', '-f', key_name], capture_output=True, timeout=10)
    except Exception as e:
        log.error(f"userdel {key_name}: {e}")

    # Синхронизация удаления на ноды
    try:
        sync_res = nc.sync_user_to_all_nodes(key_name, "", action="del")
        for node_name, (ok, msg) in sync_res.items():
            log.info(f"sync del {key_name} -> {node_name}: {'OK' if ok else 'FAIL'} {msg}")
    except Exception as e:
        log.error(f"Node sync del failed for {key_name}: {e}")
    # Чистим файлы
    for p in [f"/etc/UDPCustom/limits/{key_name}",
              f"/etc/UDPCustom/expire_ts/{key_name}",
              f"/etc/UDPCustom/traffic/{key_name}",
              f"/etc/UDPCustom/traffic_limits/{key_name}",
              f"/etc/UDPCustom/passwords/{key_name}"]:
        try:
            if os.path.exists(p): os.remove(p)
        except: pass

    # Убираем из users.db (текстовый файл)
    try:
        _sp.run(['sed', '-i', f'/^{key_name}$/d', '/etc/UDPCustom/users.db'], capture_output=True)
    except: pass

    try:
        pass
    except: pass

    # Убираем iptables-правило (по uid, но uid уже удалён — пробуем очистить)
    try:
        # Не можем получить uid удалённого юзера — просто пропускаем
        pass
    except: pass

    # Удаляем из БД
    if kind == 'vip':
        _db.execute("DELETE FROM vip_keys WHERE login=?", (key_name,))
    else:
        _db.execute("DELETE FROM test_keys WHERE login=?", (key_name,))

    # Возврат баланса для VIP
    if refund > 0:
        _db.add_balance(tg_id, refund, method='manual',
                        meta={'comment': f'Возврат за удаление {key_name}'})

    # Ответ юзеру
    new_balance = _db.get_balance(tg_id)
    NL = chr(10)
    lines = [
        "✅ <b>КЛЮЧ УДАЛЁН</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"📱 Логин: <code>{key_name}</code>",
    ]
    if refund > 0:
        lines.append("")
        lines.append(f"💵 Возврат: <b>+{refund:.2f} USDT</b>")
        lines.append(f"💰 Баланс: <b>{new_balance:.2f} USDT</b>")
    lines.append("")
    lines.append("━━━━━━━━━━━━━━━━━━━━")

    kb = {'inline_keyboard': [
        [{'text': '🔑 Мои ключи', 'callback_data': 'cab_keys'}, {'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]
    ]}
    tg_request(token, 'editMessageText', {
        'chat_id': chat_id,
        'message_id': msg_id,
        'text': NL.join(lines),
        'parse_mode': 'HTML',
        'reply_markup': kb
    })
    tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '✅ Удалено'})

    # Уведомление админу
    admin_id = cfg.get('ADMIN_ID', '')
    if admin_id:
        user = _db.get_user(tg_id) or {}
        NL2 = chr(10)
        a_msg = NL2.join([
            "🗑 <b>УДАЛЕНИЕ КЛЮЧА</b>",
            "",
            f"👤 {user.get('first_name') or '—'} (ID {tg_id})",
            f"📱 Ключ: <code>{key_name}</code> ({kind})",
            f"💵 Возврат: <b>{refund:.2f} USDT</b>"
        ])
        # Если был возврат денег — важно (в основной), иначе — в лог
        if refund and refund > 0:
            tg_request(token, 'sendMessage', {'chat_id': admin_id, 'text': a_msg, 'parse_mode': 'HTML'})
        else:
            notify_log(cfg, a_msg)

    log.info(f"Key deleted: {key_name} ({kind}) by tg={tg_id}, refund={refund}")


def _do_vip_purchase(cfg, cb, tg_id, idx):
    """Покупка VIP за баланс. cb — callback_query."""
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    msg_id = cb['message']['message_id']
    cb_id = cb['id']

    try:
        from bot_modules import db as _db
        from bot_modules.cabinet import _parse_vip_tariffs
    except Exception as e:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'Ошибка: {e}', 'show_alert': True})
        return

    # Проверка @username
    if not is_admin(cfg, tg_id):
        if not _has_username(token, tg_id):
            _send_username_required(cfg, chat_id)
            return

    # Читаем имя + HWID из pending
    custom_name = None
    custom_hwid = None
    try:
        pending = _db.get_pending(tg_id)
        if pending and pending.startswith('vip_ready:'):
            parts_p = pending.split(':', 3)
            if len(parts_p) >= 3:
                custom_name = parts_p[2]
            if len(parts_p) >= 4 and parts_p[3]:
                custom_hwid = parts_p[3]
            _db.clear_pending(tg_id)
    except: pass

    if not custom_name:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Сначала введи имя ключа', 'show_alert': True})
        return

    tariffs = _parse_vip_tariffs(cfg)
    if idx < 1 or idx > len(tariffs):
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Тариф не найден', 'show_alert': True})
        return
    t = tariffs[idx - 1]
    price = t['price']

    # Проверяем баланс ЕЩЁ РАЗ (на случай параллельной покупки)
    balance = _db.get_balance(tg_id)
    if balance < price:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Недостаточно средств', 'show_alert': True})
        return

    # Списываем баланс
    try:
        _db.add_balance(tg_id, -price, method='purchase', meta={'tariff': f"vip_{t['days']}d", 'days': t['days']})
    except Exception as e:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'Ошибка списания: {e}', 'show_alert': True})
        return

    # Создаём ключ
    # Формируем логин из имени
    full_login = _make_vip_login(custom_name)
    username, password = create_vip_user(cfg, tg_id, t['days'], t['price'], t['gb'], t['devices'], custom_login=full_login, hwid=custom_hwid)
    if not username:
        # Возвращаем деньги
        try:
            _db.add_balance(tg_id, price, method='manual', meta={'comment': 'Откат покупки VIP (ошибка создания)'})
        except: pass
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Ошибка создания ключа. Баланс возвращён.', 'show_alert': True})
        return

    # Показываем успех
    NL = chr(10)
    text = NL.join([
        "🎉 <b>VIP-КЛЮЧ СОЗДАН!</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "💎 <b>Теперь вам доступны ВСЕ разделы:</b>",
        "📱 Android | 🍏 iPhone | 💻 ПК | 🚀 Trojan | 🌐 WhiteDNS",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"💎 Логин: <code>{username}</code>",
        "",
        f"⏰ Срок: <b>{t['days']} дней</b>",
        f"📊 Трафик: <b>{t['gb']} ГБ</b>",
        f"📱 Устройств: <b>{t['devices']}</b>",
        "",
        f"💵 Списано: <b>{price:.2f} USDT</b>",
        f"💰 Баланс: <b>{_db.get_balance(tg_id):.2f} USDT</b>",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "📲 Конфиги — в <b>Личном кабинете</b> в разделе <b>Мои ключи</b>"
    ])
    kb = {'inline_keyboard': [
        [{'text': '🔑 Мои ключи', 'callback_data': 'cab_keys'}, {'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]
    ]}
    tg_request(token, 'editMessageText', {
        'chat_id': chat_id,
        'message_id': msg_id,
        'text': text,
        'parse_mode': 'HTML',
        'reply_markup': kb
    })
    tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '✅ Ключ создан!'})

    # Уведомление админу
    admin_id = cfg.get('ADMIN_ID', '')
    if admin_id:
        user = _db.get_user(tg_id) or {}
        NL2 = chr(10)
        a_msg = NL2.join([
            "💰 <b>ПОКУПКА VIP</b>",
            "",
            f"👤 Имя: {user.get('first_name') or '—'}",
            f"🆔 ID: <code>{tg_id}</code>",
            f"📱 @{user.get('username') or '—'}",
            "",
            f"📦 {t['days']}д / {t['gb']}ГБ",
            f"💵 {price:.2f} USDT",
            f"📱 Ключ: <code>{username}</code>"
        ])
        tg_request(token, 'sendMessage', {'chat_id': admin_id, 'text': a_msg, 'parse_mode': 'HTML'})

    log.info(f"VIP покупка: {username} | {t['days']}д | {price} USDT | tg={tg_id}")

    # Реферальный бонус пригласившему (разово)
    try:
        _ref_purchase_bonus(cfg, tg_id, price)
    except Exception as e:
        log.error(f"ref purchase call error: {e}")


def _get_broadcast_ids(target):
    from bot_modules import db as _db
    if target == 'vip':
        rows = _db.query("SELECT DISTINCT tg_id FROM vip_keys WHERE tg_id > 0")
    elif target == 'balance':
        rows = _db.query("SELECT tg_id FROM users WHERE tg_id > 0 AND balance > 0")
    else:
        rows = _db.query("SELECT tg_id FROM users WHERE tg_id > 0")
    return [r['tg_id'] for r in rows]

def _do_broadcast_preview(cfg, chat_id, text, target='all'):
    """Сохраняет текст и показывает превью"""
    token = cfg['BOT_TOKEN']
    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка db: {e}")
        return

    # Считаем юзеров
    total = len(_get_broadcast_ids(target))
    if total == 0:
        send_message(token, chat_id, "❌ Нет юзеров для рассылки")
        return

    # Сохраняем черновик
    bid = _db.create_broadcast(text)
    if not bid:
        send_message(token, chat_id, "❌ Не удалось создать черновик")
        return

    NL = chr(10)
    preview = NL.join([
        "📨 <b>ПРЕВЬЮ РАССЫЛКИ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        text,
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🎯 Аудитория: <b>{'Всем' if target == 'all' else 'VIP' if target == 'vip' else 'С балансом'}</b>",
        f"👥 Получателей: <b>{total}</b>",
        f"⏱ Отправка: пауза 1 мин между сообщениями",
        f"🕐 Время: ~{total} мин (~{total//60} ч)",
        "",
        "Подтверди отправку:"
    ])
    kb = {'inline_keyboard': [
        [{'text': '✅ Отправить', 'callback_data': f'broadcast_send:{bid}:{target}'}],
        [{'text': '✏️ Изменить', 'callback_data': 'adm_broadcast'},
         {'text': '❌ Отмена', 'callback_data': 'adm_main'}]
    ]}
    send_message(token, chat_id, preview, reply_markup=kb, parse_mode='HTML')


def _do_broadcast_send(cfg, cb, bid, target='all'):
    """Запускает рассылку в фоне"""
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    msg_id = cb['message']['message_id']
    cb_id = cb['id']

    try:
        from bot_modules import db as _db
    except Exception as e:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'Ошибка: {e}', 'show_alert': True})
        return

    bc = _db.get_broadcast(bid)
    if not bc:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Рассылка не найдена', 'show_alert': True})
        return
    if bc['status'] not in ('draft',):
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f"⚠️ Статус: {bc['status']}", 'show_alert': True})
        return

    user_ids = _get_broadcast_ids(target)
    total = len(user_ids)

    _db.update_broadcast(bid, status='running', total=total, started_at=int(time.time()))
    tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'🚀 Запущено! {total} юзеров', 'show_alert': False})

    NL = chr(10)
    text = bc['text']
    text_ok = NL.join([
        "📨 <b>РАССЫЛКА ЗАПУЩЕНА</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"👥 Получателей: <b>{total}</b>",
        f"⏱ Пауза: 1 мин",
        f"🕐 Примерно: ~{total} мин",
        "",
        "<i>Отчёт придёт по завершении</i>"
    ])
    tg_request(token, 'editMessageText', {
        'chat_id': chat_id,
        'message_id': msg_id,
        'text': text_ok,
        'parse_mode': 'HTML'
    })

    # Фоновый поток
    import threading
    def _worker():
        import time as _t
        ok = 0; fail = 0
        for i, uid in enumerate(user_ids):
            try:
                r = tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                    'chat_id': uid,
                    'text': text,
                    'parse_mode': 'HTML',
                    'disable_web_page_preview': True
                })
                if r and r.get('ok'):
                    ok += 1
                else:
                    fail += 1
            except Exception as e:
                fail += 1
                log.error(f"broadcast send {uid}: {e}")
            # Обновляем прогресс каждые 10
            if (i+1) % 10 == 0:
                try:
                    _db.update_broadcast(bid, sent_ok=ok, sent_fail=fail)
                except: pass
            # Пауза 1 мин между сообщениями (кроме последнего)
            if i < len(user_ids) - 1:
                _t.sleep(60)
        # Финал
        _db.update_broadcast(bid, status='done', sent_ok=ok, sent_fail=fail, finished_at=int(_t.time()))
        NL2 = chr(10)
        report = NL2.join([
            "✅ <b>РАССЫЛКА ЗАВЕРШЕНА</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            f"👥 Всего: <b>{total}</b>",
            f"✅ Доставлено: <b>{ok}</b>",
            f"❌ Ошибок: <b>{fail}</b>",
            "",
            "<i>Ошибки = юзеры заблокировали бота или удалили аккаунт</i>"
        ])
        try:
            tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                'chat_id': chat_id,
                'text': report,
                'parse_mode': 'HTML'
            })
        except: pass
        log.info(f"Broadcast #{bid} done: ok={ok}, fail={fail}")

    threading.Thread(target=_worker, daemon=True).start()
    log.info(f"Broadcast #{bid} started by admin, total={total}")


def _do_addbalance(cfg, chat_id, args):
    """Начисляет баланс: ID СУММА [КОММЕНТАРИЙ]"""
    token = cfg['BOT_TOKEN']
    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка db: {e}")
        return

    parts = args.strip().split(maxsplit=2)
    if len(parts) < 2:
        send_message(token, chat_id, "❌ Формат: <code>ID СУММА [КОММЕНТАРИЙ]</code>", parse_mode='HTML')
        return
    if not parts[0].isdigit():
        send_message(token, chat_id, "❌ ID должен быть числом")
        return
    target_id = int(parts[0])
    try:
        amount = float(parts[1].replace(',', '.'))
    except:
        send_message(token, chat_id, "❌ СУММА должна быть числом (можно с минусом)")
        return
    if amount == 0:
        send_message(token, chat_id, "❌ Сумма не может быть 0")
        return
    comment = parts[2] if len(parts) > 2 else ""

    # Проверяем что юзер есть
    user = _db.get_user(target_id)
    if not user:
        send_message(token, chat_id, f"❌ Юзер <code>{target_id}</code> не найден в БД", parse_mode='HTML')
        return

    # Начисляем
    new_balance = _db.add_balance(target_id, amount, method='manual',
                                  meta={'comment': comment, 'by_admin': chat_id})
    # Если это первая покупка через баланс - обработаем позже (см. mark_first_purchase)

    NL = chr(10)
    sign = "+" if amount >= 0 else ""
    lines = [
        "✅ <b>БАЛАНС ОБНОВЛЁН</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"👤 Юзер: <code>{target_id}</code>",
        f"💵 Изменение: <b>{sign}{amount:.2f} USDT</b>",
        f"💰 Новый баланс: <b>{new_balance:.2f} USDT</b>"
    ]
    if comment:
        lines.append(f"💬 Комментарий: {comment}")
    send_message(token, chat_id, NL.join(lines), parse_mode='HTML')

    # Уведомляем юзера
    if amount >= 0:
        u_msg = NL.join([
            "💰 <b>БАЛАНС ПОПОЛНЕН</b>",
            "",
            f"Зачислено: <b>+{amount:.2f} USDT</b>",
            f"Баланс: <b>{new_balance:.2f} USDT</b>"
        ])
    else:
        u_msg = NL.join([
            "⚠️ <b>СПИСАНИЕ С БАЛАНСА</b>",
            "",
            f"Списано: <b>{amount:.2f} USDT</b>",
            f"Баланс: <b>{new_balance:.2f} USDT</b>"
        ])
    try:
        tg_request(token, 'sendMessage', {
            'chat_id': target_id,
            'text': u_msg,
            'parse_mode': 'HTML'
        })
    except: pass


def _do_newpromo(cfg, chat_id, args):
    """Создаёт промокод. Формат: CODE [days|balance] N USES [DATE]
    Старый формат: CODE N USES [DATE] (по умолчанию days)"""
    token = cfg['BOT_TOKEN']
    from datetime import datetime as _dt
    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, 'Ошибка модуля db: ' + str(e))
        return
    parts = args.strip().split()
    if len(parts) < 3:
        send_message(token, chat_id, 'Формат: <code>CODE days|balance N АКТИВАЦИЙ [ДАТА]</code>', parse_mode='HTML')
        return
    code = parts[0].strip()
    if len(code) < 3 or not code.isalnum():
        send_message(token, chat_id, 'Код: только A-Z, a-z и 0-9, минимум 3 символа')
        return

    promo_type = 'days'
    if parts[1].lower() in ('days', 'balance'):
        promo_type = parts[1].lower()
        parts = [parts[0]] + parts[2:]
        if len(parts) < 3:
            send_message(token, chat_id, 'После типа нужно указать N и АКТИВАЦИЙ', parse_mode='HTML')
            return

    try:
        value = float(parts[1].replace(',', '.'))
        uses = int(parts[2])
    except:
        send_message(token, chat_id, 'N и АКТИВАЦИЙ должны быть числами')
        return

    if value <= 0 or uses < 1:
        send_message(token, chat_id, 'N и АКТИВАЦИЙ должны быть > 0')
        return

    if promo_type == 'days' and value != int(value):
        send_message(token, chat_id, 'Для типа days — целое число дней')
        return

    expires_at = 0
    if len(parts) >= 4:
        date_str = parts[3].replace('.', '-').replace('/', '-')
        try:
            dt = _dt.strptime(date_str, '%Y-%m-%d')
            expires_at = int(dt.timestamp())
        except:
            send_message(token, chat_id, 'Дата должна быть YYYY-MM-DD (можно с точками)')
            return

    if _db.get_promo(code):
        send_message(token, chat_id, '⚠️ Промокод <code>' + code + '</code> уже существует!', parse_mode='HTML')
        return

    try:
        _db.create_promo(code, promo_type, value, max_uses=uses, expires_at=expires_at)
    except Exception as e:
        send_message(token, chat_id, 'Ошибка: ' + str(e))
        return

    if promo_type == 'days':
        bonus_str = '⏰ Бонус: <b>+' + str(int(value)) + ' дней</b> к VIP-ключу'
    else:
        bonus_str = '💰 Бонус: <b>+' + f'{value:.2f}' + ' USDT</b> на баланс'

    NL = chr(10)
    lines = [
        '✅ <b>ПРОМОКОД СОЗДАН</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '🎫 Код: <code>' + code + '</code>',
        '📦 Тип: <b>' + promo_type + '</b>',
        bonus_str,
        '👥 Активаций: <b>' + str(uses) + '</b>'
    ]
    if expires_at:
        exp_str = _dt.fromtimestamp(expires_at).strftime('%d.%m.%Y')
        lines.append('📅 До: <b>' + exp_str + '</b>')
    else:
        lines.append('📅 Действует: <b>бессрочно</b>')
    kb = {'inline_keyboard': [
        [{'text': '📤 Опубликовать в канал', 'callback_data': 'promo_pub:' + code}],
        [{'text': '🎫 К промокодам', 'callback_data': 'adm_promo_list'}]
    ]}
    tg_request(token, 'sendMessage', {
        'chat_id': chat_id,
        'text': NL.join(lines),
        'parse_mode': 'HTML',
        'reply_markup': kb
    })
def _do_promo_post_start(cfg, cb, code):
    """Просит текст поста для промокода"""
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    admin_id = cb['from']['id']
    cb_id = cb['id']

    tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
    PENDING_ACTIONS[admin_id] = 'promo_post:' + code

    NL = chr(10)
    text = NL.join([
        '📢 <b>ПУБЛИКАЦИЯ ПРОМОКОДА</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '🎫 Промокод: <code>' + code + '</code>',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '✏️ <b>Отправь текст поста ответом</b> на это сообщение 👇',
        '',
        '<i>Поддерживается HTML:</i>',
        '<code>&lt;b&gt;жирный&lt;/b&gt;</code>',
        '<code>&lt;i&gt;курсив&lt;/i&gt;</code>',
        '<code>&lt;code&gt;моно&lt;/code&gt;</code>',
        '',
        '<i>Не забудь упомянуть промокод</i> <b>' + code + '</b> <i>в тексте.</i>'
    ])

    tg_request(token, 'sendMessage', {
        'chat_id': chat_id,
        'text': text,
        'parse_mode': 'HTML',
        'reply_markup': {'force_reply': True, 'selective': True}
    })


def _show_promo_preview(cfg, chat_id, code, post_text):
    """Показывает превью и предлагает каналы"""
    token = cfg['BOT_TOKEN']

    channels = []
    try:
        with open('/etc/UDPCustom/channels.txt') as f:
            channels = [l.strip().lstrip('@') for l in f if l.strip() and not l.startswith('#')]
    except: pass

    if not channels:
        send_message(token, chat_id, '❌ Нет каналов в channels.txt')
        return

    NL = chr(10)
    preview = NL.join([
        '📢 <b>ПРЕВЬЮ ПОСТА</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        post_text,
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '👇 Выбери канал для публикации:'
    ])

    kb_rows = []
    for i, ch in enumerate(channels, 1):
        kb_rows.append([{'text': f'📢 @{ch}', 'callback_data': f'promo_send:{code}:{i}'}])
    kb_rows.append([{'text': '📢 Во ВСЕ каналы', 'callback_data': f'promo_send:{code}:0'}])
    kb_rows.append([
        {'text': '✏️ Изменить', 'callback_data': f'promo_pub:{code}'},
        {'text': '❌ Отмена', 'callback_data': 'adm_promo_list'}
    ])
    kb = {'inline_keyboard': kb_rows}

    tg_request(token, 'sendMessage', {
        'chat_id': chat_id,
        'text': preview,
        'parse_mode': 'HTML',
        'reply_markup': kb
    })


def _do_promo_publish(cfg, cb, code, channel_idx):
    """Публикует пост в канал(ы)"""
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    cb_id = cb['id']

    try:
        from bot_modules import db as _db
    except:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': 'Ошибка db', 'show_alert': True})
        return

    # Достаём промокод
    p = _db.get_promo(code)
    if not p:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Промокод не найден', 'show_alert': True})
        return

    # Считываем сохранённый текст из callback (или из prefs)
    # Проще: текст уже в preview, но callback его не хранит.
    # Сохраняем через extra файл:
    text_file = f'/tmp/promo_post_{code}.txt'
    try:
        with open(text_file) as f:
            post_text = f.read()
    except:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Текст поста потерялся, отправь заново', 'show_alert': True})
        return

    # Каналы
    channels = []
    try:
        with open('/etc/UDPCustom/channels.txt') as f:
            channels = [l.strip().lstrip('@') for l in f if l.strip() and not l.startswith('#')]
    except: pass

    if not channels:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Нет каналов', 'show_alert': True})
        return

    # Целевые каналы
    if channel_idx == 0:
        targets = channels
    else:
        if channel_idx < 1 or channel_idx > len(channels):
            tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Неверный канал', 'show_alert': True})
            return
        targets = [channels[channel_idx - 1]]

    # Кнопки в посте
    me = tg_request(token, 'getMe')
    bot_u = me['result'].get('username', '') if me and me.get('ok') else ''
    kb = {'inline_keyboard': [
        [{'text': '💎 Получить VIP-ключ', 'url': f'https://t.me/{bot_u}?start=go'}],
        [{'text': '🎫 Активировать промокод', 'url': f'https://t.me/{bot_u}?start=promo'}]
    ]}

    # Публикуем
    ok = 0
    errors = []
    for ch in targets:
        target = '@' + ch if not ch.startswith('@') else ch
        r = tg_request(token, 'sendMessage', {
            'chat_id': target,
            'text': post_text,
            'parse_mode': 'HTML',
            'reply_markup': kb,
            'disable_web_page_preview': True
        })
        if r and r.get('ok'):
            ok += 1
        else:
            err = r.get('description', '?') if r else 'нет ответа'
            errors.append(f'@{ch}: {err}')

    # Ответ
    if ok == len(targets):
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'✅ Опубликовано в {ok} канал(ов)'})
        result_text = f'✅ ОПУБЛИКОВАНО{chr(10)}📢 Каналов: {ok}'
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': result_text, 'parse_mode': 'HTML'})
    else:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'⚠️ Опубликовано {ok}/{len(targets)}'})
        tg_request(token, 'sendMessage', {
            'chat_id': chat_id,
            'text': '⚠️ <b>Частичная публикация</b>' + chr(10) + chr(10) + chr(10).join(errors),
            'parse_mode': 'HTML'
        })

    # Удаляем временный файл
    try:
        import os as _os
        _os.remove(text_file)
    except: pass

    log.info(f'Promo {code} published to {ok}/{len(targets)} channels')


def show_promo_list(cfg, chat_id, user_id, msg_id=None):
    """Список промокодов для админа"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, '🚫 Только для админа.')
        return
    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, 'Ошибка db: ' + str(e))
        return

    import time as _t
    from datetime import datetime as _dt
    rows = _db.query('SELECT code, type, value, uses_left, max_uses, expires_at FROM promo_codes ORDER BY created_at DESC')
    NL = chr(10)
    if not rows:
        text = NL.join(['🎫 <b>ПРОМОКОДЫ</b>', '━━━━━━━━━━━━━━━━━━━━', '', '❌ Пока нет промокодов'])
        kb = {'inline_keyboard': [
            [{'text': '➕ Создать промокод', 'callback_data': 'adm_newpromo'}],
            [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
        ]}
    else:
        now = int(_t.time())
        lines = [f'🎫 <b>ПРОМОКОДЫ ({len(rows)})</b>', '━━━━━━━━━━━━━━━━━━━━', '']
        for r in rows:
            is_expired = r['expires_at'] and r['expires_at'] < now
            is_used = r['uses_left'] == 0
            if is_expired:
                status = '⏰ истёк'
            elif is_used:
                status = '🚫 исчерпан'
            else:
                status = '🟢 активен'
            lines.append(f'🎁 <code>{r["code"]}</code> — {status}')
            # Форматируем значение в зависимости от типа
            t_type = r.get('type') or 'days'
            if t_type == 'balance':
                bonus_str = f'+{float(r["value"]):.2f} USDT'
            else:
                bonus_str = f'+{int(r["value"])} дней'
            lines.append(f'   {bonus_str} · {r["uses_left"]}/{r["max_uses"]} активаций')
            if r['expires_at']:
                exp_str = _dt.fromtimestamp(r['expires_at']).strftime('%d.%m.%Y')
                lines.append(f'   📅 до {exp_str}')
            else:
                lines.append('   📅 бессрочно')
            lines.append('')
        text = NL.join(lines)

        kb_list = []
        for r in rows[:10]:
            kb_list.append([{'text': f'🗑 {r["code"]}', 'callback_data': f'adm_promo_del:{r["code"]}'}])
        kb_list.append([
            {'text': '➕ Создать промокод', 'callback_data': 'adm_newpromo'},
            {'text': '🔄 Обновить', 'callback_data': 'adm_promo_list'}
        ])
        kb_list.append([{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}])
        kb = {'inline_keyboard': kb_list}

    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


EDIT_FILES = {
    'welcome': {'file': 'welcome.txt', 'name': '👋 Приветствие', 'ph': '{name}, {channels_list}'},
    'start': {'file': 'start.txt', 'name': '📖 Как получить тест', 'ph': '{name}, {primary}, {sponsors_list}, {hours}, {gb}, {devices}, {location}, {support}'},
    'test_ready': {'file': 'test_ready.txt', 'name': '🎁 Тест доступен', 'ph': '{name}, {hours}, {gb}, {devices}, {location}'},
    'help_instruction': {'file': 'help_instruction.txt', 'name': '📲 Инструкция', 'ph': '{primary}, {support}, {hours}, {gb}, {devices}, {location}'},
    'help_faq': {'file': 'help_faq.txt', 'name': '❓  FAQ', 'ph': '{primary}, {support}, {hours}, {gb}, {devices}, {location}'},
    'vip_buy': {'file': 'vip_buy.txt', 'name': '💎 Купить VIP', 'ph': '{balance}, {tariffs}'},
    'post': {'file': 'post.txt', 'name': '📢 Пост', 'ph': '{primary}, {sponsors_list}, {hours}, {gb}, {devices}, {location}, {support}'},
    'ref_post': {'file': 'ref_post.txt', 'name': '📤 Реферальный пост', 'ph': '{bot_name}, {primary}, {sponsors_list}, {hours}, {gb}, {devices}, {location}, {support}'},
    'rate': {'file': 'rate.txt', 'name': '💰 Курс USDT', 'ph': '(число)'},
    'ssh_banner': {'file': 'ssh_banner.txt', 'name': '🖥️ SSH-баннер', 'ph': '(HTML: h5, h6, font)'},
    'my_keys_empty': {'file': 'my_keys_empty.txt', 'name': '🔑 Мои ключи (пустой)', 'ph': '{primary}, {sponsors_block}, {step}, {hours}, {gb}, {devices}, {support}'},
}


def show_edit_texts_menu(cfg, chat_id, user_id, msg_id=None):
    """Список файлов для редактирования"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, '🚫 Только для админа.')
        return
    NL = chr(10)
    text = NL.join([
        '📝 <b>РЕДАКТИРОВАНИЕ ТЕКСТОВ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        'Выбери текст для изменения:',
        '',
        '<i>Файлы хранятся в /etc/UDPCustom/</i>'
    ])
    kb_rows = []
    keys = list(EDIT_FILES.keys())
    for i in range(0, len(keys), 2):
        row = []
        k1 = keys[i]
        row.append({'text': EDIT_FILES[k1]['name'], 'callback_data': 'adm_edit_txt:' + k1})
        if i + 1 < len(keys):
            k2 = keys[i + 1]
            row.append({'text': EDIT_FILES[k2]['name'], 'callback_data': 'adm_edit_txt:' + k2})
        kb_rows.append(row)
    kb_rows.append([{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}])
    kb = {'inline_keyboard': kb_rows}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


def show_edit_text_file(cfg, chat_id, user_id, key, msg_id=None):
    """Показ файла для редактирования"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    if key not in EDIT_FILES:
        send_message(token, chat_id, '❌ Файл не найден')
        return
    info = EDIT_FILES[key]
    path = '/etc/UDPCustom/' + info['file']
    try:
        with open(path) as f:
            content = f.read()
            # Для SSH-баннера — экранируем HTML чтобы Telegram не падал
            if key == 'ssh_banner':
                content = content.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    except Exception as e:
        content = '❌ Не удалось прочитать: ' + str(e)
    NL = chr(10)
    text = NL.join([
        '📝 <b>' + info['name'] + '</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '📁 Файл: <code>' + info['file'] + '</code>',
        '💡 Плейсхолдеры: <code>' + info['ph'] + '</code>',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        '📄 <b>Текущее содержимое:</b>',
        '',
        content,
        '',
        '━━━━━━━━━━━━━━━━━━━━'
    ])
    kb = {'inline_keyboard': [
        [{'text': '✏️ Редактировать', 'callback_data': 'adm_edit_go:' + key}],
        [{'text': '🔄 Обновить', 'callback_data': 'adm_edit_txt:' + key}],
        [{'text': '⬅️ К списку', 'callback_data': 'adm_edit_texts'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


# ──────────────────────────────────────────────────────────────
# WHITEDNS — админка
# ──────────────────────────────────────────────────────────────
WD_SS = '/etc/UDPCustom/whitedns_servers.txt'
WD_RES = '/etc/UDPCustom/whitedns_resolvers.txt'
WD_S3 = '/etc/UDPCustom/whitedns_settings_3g.txt'
WD_SW = '/etc/UDPCustom/whitedns_settings_wifi.txt'
WD_SA = '/etc/UDPCustom/whitedns_settings_adsl.txt'
WD_LOG = '/etc/UDPCustom/whitedns_issued.log'

def _wd_count_lines(path):
    try:
        with open(path) as f:
            return len([l for l in f if l.strip()])
    except:
        return 0

def show_wd_stats(cfg, chat_id, user_id, msg_id=None):
    """Статистика WhiteDNS."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    issued = _wd_count_lines(WD_LOG)
    servers = _wd_count_lines(WD_SS)
    resolvers = _wd_count_lines(WD_RES)
    # Последние 5 выдач
    last5 = []
    try:
        with open(WD_LOG) as f:
            lines_all = [l.strip() for l in f if l.strip()]
            last5 = lines_all[-5:][::-1]
    except:
        pass
    txt = [
        '📊 <b>WHITEDNS СТАТИСТИКА</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '📤 Выдано конфигов: <b>' + str(issued) + '</b>',
        '🌐 Серверов: <b>' + str(servers) + '</b>',
        '🔢 Резолверов: <b>' + str(resolvers) + '</b>',
        '',
    ]
    if last5:
        txt.append('━━ Последние 5 ━━')
        for row in last5:
            txt.append('• ' + row)
    else:
        txt.append('Пока выдач не было.')
    text = NL.join(txt)
    kb = {'inline_keyboard': [
        [{'text': '🗑 Очистить лог', 'callback_data': 'wd_stats_clear'}],
        [{'text': '⬅️ Назад', 'callback_data': 'adm_whitedns'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})

def _wd_prof_path(idx):
    return [
        '/etc/UDPCustom/whitedns_settings_3g.txt',
        '/etc/UDPCustom/whitedns_settings_wifi.txt',
        '/etc/UDPCustom/whitedns_settings_adsl.txt'
    ][idx]

def _wd_read_profile(idx=None):
    path = '/etc/UDPCustom/whitedns_settings.txt'
    try:
        with open(path) as f:
            return f.read().rstrip(chr(10))
    except:
        return ''

def _wd_save_profile(idx, txt):
    import os as _os
    path = '/etc/UDPCustom/whitedns_settings.txt'
    with open(path, 'w') as f:
        f.write(txt + chr(10))
    try: _os.chmod(path, 0o600)
    except: pass

def show_wd_profile_edit(cfg, chat_id, user_id, idx, msg_id=None):
    """Экран редактирования одного профиля (0=3G, 1=WiFi, 2=ADSL)."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    names = ['📱 3G', '📶 WiFi', '🖥 ADSL']
    cur = _wd_read_profile(idx)
    cnt = len([l for l in cur.split(chr(10)) if l.strip()]) if cur else 0
    if cur:
        preview = cur[:500]
        if len(cur) > 500:
            preview += NL + '... (обрезано)'
        block = '<pre>' + preview + '</pre>'
    else:
        block = '❌ пока пусто'
    text = NL.join([
        '✏️ <b>ПРОФИЛЬ: ' + names[idx] + '</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        'Строк: <b>' + str(cnt) + '</b>',
        '',
        block,
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        'Отправь новое содержимое сообщением.',
        'Или отправь <code>-</code> чтобы очистить.',
    ])
    kb = {'inline_keyboard': [
        [{'text': '🗑 Очистить', 'callback_data': 'wd_prof_clear_' + str(idx)}],
        [{'text': '⬅️ Назад', 'callback_data': 'wd_profiles'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})

def show_wd_profiles(cfg, chat_id, user_id, msg_id=None):
    """Меню профилей WhiteDNS (3G/WiFi/ADSL)."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    def _cnt(path):
        try:
            with open(path) as f:
                return len([l for l in f if l.strip()])
        except:
            return 0
    c3 = _cnt(WD_S3)
    cw = _cnt(WD_SW)
    ca = _cnt(WD_SA)
    text = NL.join([
        '⚙️ <b>ПРОФИЛИ НАСТРОЕК</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '📱 3G   : ' + (str(c3) + ' стр. ✅' if c3 else '❌ пусто'),
        '📶 WiFi : ' + (str(cw) + ' стр. ✅' if cw else '❌ пусто'),
        '🖥 ADSL : ' + (str(ca) + ' стр. ✅' if ca else '❌ пусто'),
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        'Выбери профиль для редактирования:',
    ])
    kb = {'inline_keyboard': [
        [{'text': '📱 3G', 'callback_data': 'wd_prof_3g'},
         {'text': '📶 WiFi', 'callback_data': 'wd_prof_wifi'},
         {'text': '🖥 ADSL', 'callback_data': 'wd_prof_adsl'}],
        [{'text': '⬅️ Назад', 'callback_data': 'adm_whitedns'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})

def _wd_read_resolvers(idx=None):
    path = '/etc/UDPCustom/whitedns_resolvers.txt'
    try:
        with open(path) as f:
            return [l.strip() for l in f if l.strip()]
    except:
        return []

def _wd_res_path(idx):
    return [
        '/etc/UDPCustom/whitedns_resolvers_de.txt',
        '/etc/UDPCustom/whitedns_resolvers_fi.txt',
        '/etc/UDPCustom/whitedns_resolvers_se.txt',
        '/etc/UDPCustom/whitedns_resolvers_nl.txt'
    ][idx]

def show_wd_resolvers(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    resolvers = _wd_read_resolvers()
    count = len(resolvers)
    preview = chr(10).join(resolvers[:5]) + (chr(10) + '...' if count > 5 else '')
    if not preview: preview = '❌ Список пуст'
    
    NL = chr(10)
    text = NL.join([
        '🌐 <b>ОБЩИЕ РЕЗОЛВЕРЫ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        f'📊 Всего IP: <b>{count}</b>',
        '',
        '<pre>' + preview + '</pre>',
        '',
        '<i>Этот список применяется ко всем серверам.</i>'
    ])
    kb = {'inline_keyboard': [
        [{'text': '✏️ Редактировать', 'callback_data': 'wd_res_edit_all'}],
        [{'text': '⬅️ Назад', 'callback_data': 'adm_whitedns'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})

def show_wd_resolver_edit(cfg, chat_id, user_id, idx, msg_id=None):
    """Экран редактирования резолверов одного сервера."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    names = ['🇩🇪 Германия', '🇫🇮 Финляндия', '🇫🇷 Франция', '🇳🇱 Нидерланды']
    res = _wd_read_resolvers(idx)
    if res:
        preview = chr(10).join(res[:5])
        if len(res) > 5:
            preview += chr(10) + '... (ещё ' + str(len(res) - 5) + ')'
        preview_block = '<pre>' + preview + '</pre>'
    else:
        preview_block = '❌ пока пусто'
    text = NL.join([
        '✏️ <b>РЕЗОЛВЕРЫ: ' + names[idx] + '</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        'Всего IP: <b>' + str(len(res)) + '</b>',
        '',
        preview_block,
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        'Отправь список IP — по одному на строку.',
        'Или отправь <code>-</code> чтобы очистить.',
    ])
    kb = {'inline_keyboard': [
        [{'text': '🗑 Очистить', 'callback_data': 'wd_res_clear_' + str(idx)}],
        [{'text': '⬅️ Назад', 'callback_data': 'wd_resolvers'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})

def _wd_read_servers():
    import sqlite3
    try:
        db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
        rows = db.execute('SELECT name, conn FROM whitedns_servers ORDER BY id').fetchall()
        db.close()
        return [{'name': r[0], 'conn': r[1]} for r in rows]
    except Exception as e:
        return []

def _wd_save_servers(servers):
    import sqlite3
    db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
    db.execute('DELETE FROM whitedns_servers')
    for s in servers:
        db.execute('INSERT INTO whitedns_servers (name, conn) VALUES (?, ?)', (s['name'], s['conn']))
    db.commit()
    db.close()


def _set_domain(node_id, new_domain):
    """Устанавливает домен. node_id=0 для мастера."""
    if node_id == 0:
        with open(DOMAIN_FILE, 'w') as f:
            f.write(new_domain + "\n")
        return True
    else:
        import sqlite3 as _sq
        con = _sq.connect('/etc/UDPCustom/vpn.db')
        con.execute("UPDATE nodes SET host=? WHERE id=?", (new_domain, node_id))
        con.commit()
        con.close()
        return True


def _get_domain_name(node_id):
    """Возвращает читаемое имя сервера по node_id."""
    if node_id == 0:
        return '👑 Мастер'
    try:
        import sqlite3 as _sq
        con = _sq.connect('/etc/UDPCustom/vpn.db')
        r = con.execute("SELECT name FROM nodes WHERE id=?", (node_id,)).fetchone()
        con.close()
        return r[0] if r else f'Нода #{node_id}'
    except Exception:
        return f'Нода #{node_id}'


def _get_domain_host(node_id):
    """Возвращает текущий домен сервера по node_id."""
    if node_id == 0:
        try:
            return open(DOMAIN_FILE).read().strip() if os.path.exists(DOMAIN_FILE) else '—'
        except Exception:
            return '—'
    try:
        import sqlite3 as _sq
        con = _sq.connect('/etc/UDPCustom/vpn.db')
        r = con.execute("SELECT host FROM nodes WHERE id=?", (node_id,)).fetchone()
        con.close()
        return r[0] if r else '—'
    except Exception:
        return '—'


def _build_domain_notify_text(node_id):
    """Готовый шаблон уведомления."""
    name = _get_domain_name(node_id)
    host = _get_domain_host(node_id)
    NL = chr(10)
    return NL.join([
        '🌐 <b>Обновление доменов</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'📍 Локация: <b>{name}</b>',
        f'🌐 Новый домен: <code>{host}</code>',
        '',
        '⚠️ Если конфиг не подключается — пересоздай его:',
        '<code>/cabinet</code> → 🔄 на ключе',
        '',
        f'💬 {get_support()}',
    ])


def show_domain_notify_preview(cfg, chat_id, user_id, node_id, msg_id=None):
    """Превью уведомления о смене домена."""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    try:
        from bot_modules import db as _dbb
    except Exception as e:
        send_message(token, chat_id, f'❌ db error: {e}')
        return

    notify_text = _build_domain_notify_text(node_id)
    bid = _dbb.create_broadcast(notify_text)
    if not bid:
        send_message(token, chat_id, '❌ Не удалось создать черновик')
        return

    total = len(_dbb.get_all_user_ids())
    NL = chr(10)
    preview = NL.join([
        '📨 <b>УВЕДОМЛЕНИЕ О СМЕНЕ ДОМЕНА</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        notify_text,
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        f'👥 Получателей: <b>{total}</b>',
        f'⏱ Отправка: пауза между сообщениями',
        '',
        'Подтверди отправку:'
    ])
    kb = {'inline_keyboard': [
        [{'text': '✅  Отправить', 'callback_data': f'broadcast_send:{bid}'}],
        [{'text': '✏️ Изменить', 'callback_data': f'domain_notify_edit:{node_id}:{bid}'},
         {'text': '❌  Отмена', 'callback_data': 'adm_main'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {
            'chat_id': chat_id, 'message_id': msg_id,
            'text': preview, 'parse_mode': 'HTML', 'reply_markup': kb
        })
    else:
        smart_send(token, chat_id, preview, reply_markup=kb, parse_mode='HTML')


def show_manage_domains(cfg, chat_id, user_id, msg_id=None):
    """Список доменов: Мастер + все ноды."""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    domains = _get_all_domains()
    NL = chr(10)
    lines = [
        '🌐 <b>УПРАВЛЕНИЕ ДОМЕНАМИ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
    ]
    kb_rows = []
    for node_id, name, host, is_master in domains:
        lines.append(f'  {name}: <code>{host}</code>')
        cb = f'manage_domain_edit:{node_id}'
        kb_rows.append([{'text': f'✏️ {name}', 'callback_data': cb}])
    lines.append('')
    lines.append('<i>Тапни кнопку чтобы изменить домен</i>')
    text = NL.join(lines)
    kb_rows.append([{'text': '⬅️ Назад', 'callback_data': 'manage_services'}])
    kb = {'inline_keyboard': kb_rows}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


def show_domain_edit(cfg, chat_id, user_id, node_id, msg_id=None):
    """Экран редактирования одного домена."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    domains = _get_all_domains()
    cur = '—'
    name = '—'
    for nid, nname, host, is_m in domains:
        if nid == node_id:
            cur = host
            name = nname
            break
    text = NL.join([
        '✏️ <b>РЕДАКТИРОВАНИЕ ДОМЕНА: ' + name + '</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        'Текущее значение:',
        f'<code>{cur}</code>',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        'Отправь новый домен сообщением.',
        '',
        'Формат: <code>new.domain.com</code>',
    ])
    kb = {'inline_keyboard': [
        [{'text': '⬅️ Назад', 'callback_data': 'manage_domains'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


def handle_services(cfg, chat_id, user_id, msg_id=None):
    """SSH WS управление: статус + кнопки"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    
    import subprocess
    services = ['ws-proxy', 'masterdnsvpn', 'udp-custom', 'udpgw']
    text = "⚙️ <b>SSH WS УПРАВЛЕНИЕ</b>\n━━━━━━━━━━━━━━━━━━━━\n\n"
    text += "<b>Статус сервисов:</b>\n"
    for s in services:
        try:
            r = subprocess.run(['systemctl', 'is-active', s], capture_output=True, text=True, timeout=3)
            status = r.stdout.strip()
            icon = "🟢" if status == "active" else "🔴"
            text += f"  {icon} <code>{s}</code> — {status}\n"
        except:
            text += f"  ❓ <code>{s}</code> — unknown\n"
    
    try:
        d = open(DOMAIN_FILE).read().strip() if os.path.exists(DOMAIN_FILE) else "—"
    except: d = "—"
    try:
        ips = [l.strip() for l in open(PROXIES_FILE) if l.strip()] if os.path.exists(PROXIES_FILE) else []
        proxy_cnt = len(ips)
    except: proxy_cnt = 0
    try:
        import sqlite3
        _db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
        _mode_row = _db.execute("SELECT value FROM settings WHERE key='MODE'").fetchone()
        _mode = _mode_row[0] if _mode_row else 'WS'
        _pk = 'TLS_PAYLOAD' if _mode == 'TLS' else 'WS_PAYLOAD'
        _pl_row = _db.execute("SELECT value FROM settings WHERE key=?", (_pk,)).fetchone()
        pl_len = len(_pl_row[0]) if _pl_row else 0
        _db.close()
    except: 
        pl_len = 0
        _mode = 'WS'
    
    text += f"\n<b>🌐 Домены ({_mode}):</b>\n"
    try:
        import sqlite3
        _db_dom = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
        _col = 'tls_host' if _mode == 'TLS' else 'host'
        _dom_rows = _db_dom.execute(f"SELECT name, {_col} FROM nodes WHERE is_active=1 ORDER BY is_master DESC, id").fetchall()
        _db_dom.close()
        for _nname, _nhost in _dom_rows:
            text += f"  {_nname}: <code>{_nhost}</code>\n"
    except Exception as _e:
        text += f"  ⚠️ {_e}\n"
    text += f"\n<b>⚙️ Текущий режим:</b> <code>{_mode}</code>\n"
    text += f"\n<b>Текущие настройки:</b>\n"
    text += f"  🔒 Прокси: <b>{proxy_cnt}</b> шт.\n"
    text += f"  📦 Payload: <b>{pl_len}</b> симв.\n"
    
    keyboard = {'inline_keyboard': [
        [{'text': f'🔄 Сменить режим (сейчас {_mode})', 'callback_data': 'toggle_mode'}],
        [{'text': '🌐 Домен', 'callback_data': 'manage_domains'},
         {'text': '🔒 Прокси', 'callback_data': 'manage_proxies'},
         {'text': '📦 Payload', 'callback_data': 'manage_payload'}],
        [{'text': '🔄 Перезапустить WS', 'callback_data': 'restart_ws'}],
        [{'text': '🔄 Обновить', 'callback_data': 'manage_services'}],
        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
    ]}
    
    if msg_id:
        tg_request(token, 'editMessageText', {
            'chat_id': chat_id,
            'message_id': msg_id,
            'text': text,
            'parse_mode': 'HTML',
            'reply_markup': keyboard
        })
    else:
        tg_request(token, 'sendMessage', {
            'chat_id': chat_id,
            'text': text,
            'parse_mode': 'HTML',
            'reply_markup': keyboard
        })


def handle_restart(cfg, chat_id, user_id, args):
    """Перезапуск сервиса: /restart ws-proxy"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    s = args.strip()
    if not s:
        send_message(token, chat_id, "📖 Сервисы: <code>ws-proxy</code>, <code>masterdnsvpn</code>, <code>udp-custom</code>, <code>udpgw</code>", parse_mode='HTML'); return
    allowed = ['ws-proxy', 'masterdnsvpn', 'udp-custom', 'udpgw']
    if s not in allowed:
        send_message(token, chat_id, f"❌ Сервис <code>{s}</code> не разрешён", parse_mode='HTML'); return
    import subprocess
    try:
        subprocess.run(['systemctl', 'restart', s], capture_output=True, timeout=10)
        send_message(token, chat_id, f"✅ Перезапущен: <code>{s}</code>", parse_mode='HTML')
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка: {e}")


CHANNELS_FILE = "/etc/UDPCustom/channels.txt"


def handle_channels(cfg, chat_id, user_id, msg_id=None):
    """Список каналов с кнопками управления"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    channels = get_channels()
    NL = chr(10)
    if not channels:
        text = NL.join([
            "📢 <b>КАНАЛОВ НЕТ</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "Добавь первый канал — он станет основным."
        ])
    else:
        lines_txt = [
            f"📢 <b>УПРАВЛЕНИЕ КАНАЛАМИ ({len(channels)})</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            ""
        ]
        for i, ch in enumerate(channels, 1):
            ch_clean = ch.lstrip('@')
            if i == 1:
                lines_txt.append(f"<b>{i}.</b> <code>@{ch_clean}</code> — 🎯 <b>Основной</b>")
            else:
                lines_txt.append(f"<b>{i}.</b> <code>@{ch_clean}</code> — 📢 Спонсор")
        lines_txt.append("")
        lines_txt.append("━━━━━━━━━━━━━━━━━━━━")
        lines_txt.append("<i>Основной — первый канал. Остальные — обязательные спонсоры.</i>")
        text = NL.join(lines_txt)

    kb = {'inline_keyboard': [
        [{'text': '➕ Добавить канал', 'callback_data': 'adm_ch_add'}, {'text': '🗑 Удалить канал', 'callback_data': 'adm_ch_del'}],
        [{'text': '📁 Ссылка на папку', 'callback_data': 'adm_ch_folder'}],
        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


def show_delete_channels(cfg, chat_id, user_id, msg_id=None):
    """Экран удаления каналов"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    channels = get_channels()
    NL = chr(10)
    if not channels:
        text = "📢 Каналов нет"
        kb = {'inline_keyboard': [[{'text': '⬅️ Назад', 'callback_data': 'admin_channels'}]]}
    else:
        lines_txt = [
            "🗑 <b>УДАЛИТЬ КАНАЛ</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "Выбери канал для удаления:",
            ""
        ]
        if len(channels) > 1:
            lines_txt.append("<i>⚠️ Основной удалить нельзя.</i>")
            lines_txt.append("<i>Сначала сделай другой канал основным — удали текущий основной, после чего следующий станет первым.</i>")
        else:
            lines_txt.append("<i>⚠️ Это единственный канал — его нельзя удалить.</i>")
        text = NL.join(lines_txt)

        kb_rows = []
        for i, ch in enumerate(channels, 1):
            ch_clean = ch.lstrip('@')
            if i == 1:
                continue  # Основной пропускаем
            kb_rows.append([{'text': f"🗑 @{ch_clean}", 'callback_data': f'adm_ch_delok:{i}'}])
        kb_rows.append([{'text': '⬅️ Назад', 'callback_data': 'admin_channels'}])
        kb = {'inline_keyboard': kb_rows}

    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


def do_delete_channel(cfg, cb, idx):
    """Удаляет канал по номеру (1-based)"""
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    cb_id = cb['id']
    if idx == 1:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '🚫 Основной удалить нельзя', 'show_alert': True})
        return
    try:
        with open('/etc/UDPCustom/channels.txt') as f:
            channels = [l.strip() for l in f if l.strip() and not l.startswith('#')]
    except:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Ошибка чтения', 'show_alert': True})
        return
    if idx < 1 or idx > len(channels):
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Канал не найден', 'show_alert': True})
        return
    removed = channels.pop(idx - 1)
    try:
        with open('/etc/UDPCustom/channels.txt', 'w') as f:
            for ch in channels:
                f.write(ch + chr(10))
    except Exception as e:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'❌ {e}', 'show_alert': True})
        return
    tg_request(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'✅ {removed} удалён'})
    # Показываем обновлённый список
    show_delete_channels(cfg, chat_id, cb['from']['id'], cb['message']['message_id'])
    log.info(f'Channel deleted: {removed}')


def show_add_channel(cfg, chat_id, user_id):
    """Инструкция добавления канала"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    PENDING_ACTIONS[user_id] = 'addchannel_new'
    NL = chr(10)
    text = NL.join([
        "➕ <b>ДОБАВИТЬ КАНАЛ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        "Отправь username канала ответом на это сообщение.",
        "",
        "📌 Форматы:",
        "• <code>@MyChannel</code>",
        "• <code>MyChannel</code>",
        "• <code>https://t.me/MyChannel</code>",
        "",
        "⚠️ Бот должен быть админом канала!",
        "",
        "👇 Отправь ответом:"
    ])
    tg_request(token, 'sendMessage', {
        'chat_id': chat_id,
        'text': text,
        'parse_mode': 'HTML',
        'reply_markup': {'force_reply': True, 'selective': True}
    })



PENDING_ACTIONS = {}


def handle_addchannel(cfg, chat_id, user_id, args):
    """Добавить канал: /addchannel @name ИЛИ через ForceReply"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    
    args = args.strip()
    
    # Если аргумент НЕ передан — просим через ForceReply
    if not args:
        PENDING_ACTIONS[user_id] = 'addchannel'
        tg_request(token, 'sendMessage', {
            'chat_id': chat_id,
            'text': "📢 <b>Отправь username канала</b>\n\nПример: <code>@MyChannel</code>\n\n<i>Ответь на это сообщение (свайп влево)</i>",
            'parse_mode': 'HTML',
            'reply_markup': {'force_reply': True, 'selective': True}
        })
        return
    
    # Есть аргумент — обрабатываем сразу
    _do_addchannel(token, chat_id, args)


def _do_addchannel_new(token, chat_id, raw_args):
    """Добавляет канал с разными форматами (кнопка из админки)"""
    NL = chr(10)
    raw = (raw_args or '').strip()
    if not raw:
        send_message(token, chat_id, '❌ Пустой ввод')
        return

    # Обрабатываем форматы
    ch = raw
    if ch.startswith('https://t.me/'):
        ch = ch[len('https://t.me/'):]
    elif ch.startswith('t.me/'):
        ch = ch[len('t.me/'):]
    elif ch.startswith('http://t.me/'):
        ch = ch[len('http://t.me/'):]
    # Убираем @ в начале
    ch = ch.lstrip('@').split('/')[0].split('?')[0].strip()
    if not ch:
        send_message(token, chat_id, '❌ Неверный формат')
        return

    ch = '@' + ch

    # Проверяем через Telegram API
    test = tg_request(token, 'getChat', {'chat_id': ch})
    if not test or not test.get('ok'):
        err = test.get('description', 'unknown') if test else 'нет ответа'
        send_message(token, chat_id, f"❌ Не удалось получить канал: {err}" + NL + NL + "Проверь что:" + NL + "• Username правильный" + NL + "• Бот добавлен в канал как админ")
        return

    # Читаем каналы
    try:
        with open('/etc/UDPCustom/channels.txt') as f:
            channels = [l.strip() for l in f if l.strip() and not l.startswith('#')]
    except:
        channels = []

    if ch in channels:
        send_message(token, chat_id, f"⚠️ Канал <code>{ch}</code> уже в списке", parse_mode='HTML')
        return

    channels.append(ch)
    try:
        with open('/etc/UDPCustom/channels.txt', 'w') as f:
            for c in channels:
                f.write(c + NL)
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка сохранения: {e}")
        return

    # Определяем роль
    if len(channels) == 1:
        role = '🎯 Основной'
    else:
        role = f'📢 Спонсор #{len(channels) - 1}'

    # Результат
    result = NL.join([
        '✅ <b>КАНАЛ ДОБАВЛЕН</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'📢 <code>{ch}</code>',
        f'📍 Роль: {role}',
        '',
        f'📊 Всего каналов: <b>{len(channels)}</b>'
    ])
    kb = {'inline_keyboard': [
        [{'text': '📢 К каналам', 'callback_data': 'admin_channels'},
         {'text': '➕ Добавить ещё', 'callback_data': 'adm_ch_add'}],
        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
    ]}
    tg_request(token, 'sendMessage', {
        'chat_id': chat_id,
        'text': result,
        'parse_mode': 'HTML',
        'reply_markup': kb
    })
    log.info(f'Channel added: {ch}')



def _do_addchannel(token, chat_id, args):
    """Внутренняя: добавляет канал"""
    ch = args.strip().split()[0]
    if not ch.startswith('@'):
        ch = '@' + ch
    
    # Проверяем через Telegram API
    test = tg_request(token, 'getChat', {'chat_id': ch})
    if not test or not test.get('ok'):
        err = test.get('description', 'unknown') if test else 'no response'
        send_message(token, chat_id, f"❌ Не удалось получить канал: {err}\n\nУбедись что:\n• Username правильный\n• Бот добавлен в канал")
        return
    
    try:
        channels = get_channels()
        if ch in channels:
            send_message(token, chat_id, f"⚠️ Канал {ch} уже в списке"); return
        
        with open(CHANNELS_FILE, 'a') as f:
            f.write(ch + "\n")
        channels.append(ch)
        send_message(token, chat_id, f"✅ Добавлен канал: <code>{ch}</code>\nВсего: <b>{len(channels)}</b>\n\n⚠️ Не забудь сделать бота админом!", parse_mode='HTML')
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка: {e}")


def handle_delchannel(cfg, chat_id, user_id, args):
    """Удалить канал: /delchannel N ИЛИ через ForceReply"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    
    args = args.strip()
    
    if not args:
        PENDING_ACTIONS[user_id] = 'delchannel'
        tg_request(token, 'sendMessage', {
            'chat_id': chat_id,
            'text': "🗑️ <b>Отправь номер канала для удаления</b>\n\nПосмотреть: /channels\n\n<i>Ответь на это сообщение</i>",
            'parse_mode': 'HTML',
            'reply_markup': {'force_reply': True, 'selective': True}
        })
        return
    
    _do_delchannel(token, chat_id, args)


def _do_delchannel(token, chat_id, args):
    """Внутренняя: удаляет канал"""
    if not args.isdigit():
        send_message(token, chat_id, "❌ Номер должен быть числом"); return
    
    n = int(args)
    try:
        channels = get_channels()
        if n < 1 or n > len(channels):
            send_message(token, chat_id, f"❌ Нет канала №{n}"); return
        
        removed = channels.pop(n-1)
        with open(CHANNELS_FILE, 'w') as f:
            for ch in channels:
                f.write(ch + "\n")
        send_message(token, chat_id, f"✅ Удалён: <code>{removed}</code>\nОсталось: <b>{len(channels)}</b>", parse_mode='HTML')
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка: {e}")


def handle_mykey(cfg, chat_id, user_id):
    """Показать последний активный ключ юзера"""
    token = cfg['BOT_TOKEN']
    
    # Ищем последний ключ в bot_issued.db
    if not os.path.exists(ISSUED_DB):
        send_message_ttl(token, chat_id, "🔑 У тебя нет активных ключей.\n\nПолучи тест через /start", ttl=30)
        return
    
    last_username = None
    last_ts = 0
    try:
        with open(ISSUED_DB) as f:
            for line in f:
                parts = line.strip().split('|')
                if len(parts) < 3: continue
                if parts[0] == str(user_id):
                    try:
                        ts = int(parts[1])
                        if ts > last_ts:
                            last_ts = ts
                            last_username = parts[2]
                    except: pass
    except: pass
    
    if not last_username:
        send_message_ttl(token, chat_id, "🔑 У тебя нет активных ключей.\n\nПолучи тест через /start", ttl=30)
        return
    
    # Проверяем что не истёк
    ts_file = f"/etc/UDPCustom/expire_ts/{last_username}"
    if os.path.exists(ts_file):
        try:
            exp_ts = int(open(ts_file).read().strip())
            if exp_ts < int(time.time()):
                send_message_ttl(token, chat_id, f"⏰ Твой ключ <code>{last_username}</code> истёк.\n\nПолучи новый тест через /start", ttl=30, parse_mode='HTML')
                return
        except: pass
    
    # Читаем пароль
    pwd_file = f"/etc/UDPCustom/passwords/{last_username}"
    if not os.path.exists(pwd_file):
        send_message_ttl(token, chat_id,
            f"⚠️ <b>Информация о пароле недоступна</b>\n\n"
            f"Логин: <code>{last_username}</code>\n\n"
            f"Это старый ключ (до обновления).\n"
            f"Получи новый тест через /start 👇",
            ttl=30, parse_mode='HTML')
        return
    
    try:
        password = open(pwd_file).read().strip()
    except:
        send_message_ttl(token, chat_id, "❌ Ошибка чтения пароля", ttl=30)
        return
    
    # Формируем данные
    domain = get_domain()
    ws_port = get_ws_port()
    proxy = get_random_proxy()
    dt_url = generate_darktunnel_url(last_username, password, domain, ws_port, proxy, cfg)
    
    # Остаток времени
    if os.path.exists(ts_file):
        try:
            exp_ts = int(open(ts_file).read().strip())
            left = exp_ts - int(time.time())
            if left > 0:
                h = left // 3600
                m = (left % 3600) // 60
                time_left = f"{h}ч {m}мин"
            else:
                time_left = "истёк"
        except:
            time_left = "?"
    else:
        time_left = "?"
    
    text = (
        f"🔑 <b>Твой последний ключ</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📱 Логин: <code>{last_username}</code>\n"
        f"🌐 Сервер: {domain}\n"
        f"🔌 Порт: {ws_port}\n"
    )
    if proxy:
        text += f"🛡️ Прокси: {proxy}:80\n"
    text += f"⏰ Осталось: {time_left}\n"
    if dt_url:
        text += f"\n🔗 <b>Ссылка-конфиг:</b>\n<code>{dt_url}</code>"
    
    smart_send(token, chat_id, text, parse_mode='HTML')



def handle_reactions_menu(cfg, chat_id, user_id, msg_id=None):
    if not is_admin(cfg, user_id): return
    enabled = "1"
    emoji = "🔥"
    try:
        with open('/etc/UDPCustom/reactions.conf') as f:
            for line in f:
                if line.startswith('ENABLED='): enabled = line.split('=')[1].strip()
                if line.startswith('EMOJI='): emoji = line.split('=')[1].strip()
    except: pass
    
    status = "Включены ✅" if enabled == "1" else "Выключены ❌"
    NL = chr(10)
    text = f"👍 <b>Управление реакциями на посты</b>{NL}{NL}Статус: <b>{status}</b>{NL}Эмодзи: <b>{emoji}</b>{NL}{NL}Боты будут ставить эту реакцию на все новые посты в канале @ArsenVipKeys."
    
    mode = "FIXED"
    try:
        with open('/etc/UDPCustom/reactions.conf') as f:
            for line in f:
                if line.startswith('MODE='): mode = line.split('=')[1].strip()
    except: pass
    
    mode_str = "🎲 Рандом" if mode == "RANDOM" else "🎯 Фикс"
    
    kb = {'inline_keyboard': [
        [{'text': 'Выключить' if enabled == '1' else 'Включить', 'callback_data': 'adm_react_toggle'},
         {'text': f'Режим: {mode_str}', 'callback_data': 'adm_react_mode'}],
        [{'text': '🔥', 'callback_data': 'adm_react_emoji:🔥'}, 
         {'text': '❤️', 'callback_data': 'adm_react_emoji:❤️'}, 
         {'text': '👍', 'callback_data': 'adm_react_emoji:👍'}, 
         {'text': '🎉', 'callback_data': 'adm_react_emoji:🎉'}],
        [{'text': '⬅️ Назад', 'callback_data': 'admin_stats'}]
    ]}
    if msg_id:
        try:
            tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'
            })
        except Exception as e:
            # Если текст не изменился, Telegram выдает ошибку 400, игнорируем её
            pass
    else:
        send_message(cfg['BOT_TOKEN'], chat_id, text, reply_markup=kb, parse_mode='HTML')

def process_channel_post(cfg, msg):
    # Функция для реакции на пост в канале
    chat_username = msg.get('chat', {}).get('username', '').lower()
    if chat_username != 'arsenvipkeys': return
    
    enabled = "0"
    emoji = "🔥"
    try:
        with open('/etc/UDPCustom/reactions.conf') as f:
            for line in f:
                if line.startswith('ENABLED='): enabled = line.split('=')[1].strip()
                if line.startswith('EMOJI='): emoji = line.split('=')[1].strip()
    except: pass
    
    if enabled == "1":
        mode = "FIXED"
        try:
            with open('/etc/UDPCustom/reactions.conf') as f:
                for line in f:
                    if line.startswith('MODE='): mode = line.split('=')[1].strip()
        except: pass
        
        if mode == "RANDOM":
            import random
            emoji = random.choice(['🔥', '❤️', '👍', '🎉', '⚡', '🚀', '🏆', '💯'])
            
        import threading, random, time
        def _delayed_react(tok, cid, mid, emj):
            delay = random.randint(10, 60)
            time.sleep(delay)
            try:
                tg_request(tok, 'setMessageReaction', {
                    'chat_id': cid,
                    'message_id': mid,
                    'reaction': [{'type': 'emoji', 'emoji': emj}]
                })
            except Exception as _e:
                log.error(f"React error: {_e}")
        threading.Thread(target=_delayed_react, args=(cfg['BOT_TOKEN'], msg['chat']['id'], msg['message_id'], emoji), daemon=True).start()



def show_admin_panel(cfg, chat_id, user_id, msg_id=None):
    """Админ-панель"""
    token = cfg['BOT_TOKEN']
    admin_id = cfg.get('ADMIN_ID', '')
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, '🚫 Только для админа.')
        return
    total_users = 0
    try:
        import sqlite3 as _sq
        _c = _sq.connect('/etc/UDPCustom/vpn.db')
        total_users = _c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        _c.close()
    except: pass
    NLx = chr(10)
    lines = ['⚙️ <b>АДМИН-ПАНЕЛЬ</b>', '━━━━━━━━━━━━━━━━━━━━', '', '👤 ID: <code>' + str(user_id) + '</code>', '📊 Юзеров: <b>' + str(total_users) + '</b>', '', '━━━━━━━━━━━━━━━━━━━━', 'Выбери раздел 👇']
    text = NLx.join(lines)
    keyboard = {'inline_keyboard': [
        [{'text': '📊 Статистика', 'callback_data': 'admin_stats'},
         {'text': '👥 Пользователи', 'callback_data': 'admin_users_1'},
         {'text': '👑 Админы', 'callback_data': 'adm_admins'}],
        [{'text': '💰 Баланс', 'callback_data': 'admin_addbalance'},
         {'text': '🎫 Промокоды', 'callback_data': 'adm_promo_list'},
         {'text': '📨 Рассылка', 'callback_data': 'adm_broadcast'}],
        [{'text': '📢 Пост', 'callback_data': 'admin_post'},
         {'text': '📢 Каналы', 'callback_data': 'admin_channels'},
         {'text': '📝 Тексты', 'callback_data': 'adm_edit_texts'}],
        [{'text': '⚙️ SSH WS', 'callback_data': 'manage_services'},
         {'text': '⚙️ UDP Custom', 'callback_data': 'adm_udp_soon'},
         {'text': '⚙️ WhiteDNS', 'callback_data': 'adm_whitedns'}],
        [{'text': '🕷 Парсер ключей', 'callback_data': 'adm_parser'}, {'text': '🔀 Каскад', 'callback_data': 'adm_cascade'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': keyboard})
    else:
        smart_send(token, chat_id, text, reply_markup=keyboard, parse_mode='HTML')






def show_wd_settings(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    settings_text = _wd_read_profile()
    lines = settings_text.split(chr(10)) if settings_text else []
    count = len(lines)
    preview = chr(10).join(lines[:5]) + (chr(10) + '...' if count > 5 else '')
    if not preview: preview = '❌ Файл пуст'
    
    NL = chr(10)
    text = NL.join([
        '⚙️ <b>ОБЩИЕ НАСТРОЙКИ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        f'📊 Всего строк: <b>{count}</b>',
        '',
        '<pre>' + preview + '</pre>',
        '',
        '<i>Эти настройки применяются ко всем серверам.</i>'
    ])
    kb = {'inline_keyboard': [
        [{'text': '✏️ Редактировать', 'callback_data': 'wd_prof_edit_all'}],
        [{'text': '⬅️ Назад', 'callback_data': 'adm_whitedns'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})

def show_adm_whitedns(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    issued = _wd_count_lines(WD_LOG)
    servers = _wd_read_servers()
    
    res_count = len(_wd_read_resolvers())
    set_count = len(_wd_read_profile().split(chr(10))) if _wd_read_profile() else 0

    lines = [
        '📡 <b>WHITEDNS УПРАВЛЕНИЕ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        f'📊 Выдано конфигов: <b>{issued}</b>',
        '',
        '━━ ⚙️ Общие файлы ━━',
        f'🔢 Резолверы — {"✅ (" + str(res_count) + " IP)" if res_count else "❌ пусто"}',
        f'⚙️ Настройки — {"✅ (" + str(set_count) + " стр.)" if set_count else "❌ пусто"}',
        '',
        '━━ 🌐 Серверы (' + str(len(servers)) + ') ━━'
    ]
    for s in servers:
        icon = '✅' if s.get('conn') else '⏳'
        lines.append(f"{s['name']} — {icon}")
        
    lines.append('')
    lines.append('━━━━━━━━━━━━━━━━━━━━')
    text = NL.join(lines)
    
    kb = {'inline_keyboard': [
        [{'text': '🔢 Ред. Резолверы', 'callback_data': 'wd_resolvers'}, 
         {'text': '⚙️ Ред. Настройки', 'callback_data': 'wd_settings'}],
        [{'text': '🌐 Управление серверами', 'callback_data': 'wd_manage_servers'}],
        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})


def show_wd_manage_servers(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    servers = _wd_read_servers()
    txt = ['🌐 <b>УПРАВЛЕНИЕ СЕРВЕРАМИ</b>', '━━━━━━━━━━━━━━━━━━━━', '']
    kb = []
    if not servers:
        txt.append('❌ Список пуст.')
    else:
        for s in servers:
            icon = '✅' if s.get('conn') else '⏳'
            txt.append(f"{s['name']} — {icon}")
            kb.append([
                {'text': f"✏️ {s['name']}", 'callback_data': f"wd_edit_srv:{s['name']}"},
                {'text': f"🗑 Удалить", 'callback_data': f"wd_del_srv:{s['name']}"}
            ])
    txt.append('')
    kb.append([{'text': '➕ Добавить сервер', 'callback_data': 'wd_add_srv'}])
    kb.append([{'text': '⬅️ Назад', 'callback_data': 'adm_whitedns'}])
    text = NL.join(txt)
    kb = {'inline_keyboard': kb}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})





def mark_verified(user_id, hours=8):
    """Помечает юзера verified на N часов"""
    try:
        now = int(time.time())
        until = int(now + (hours * 3600))
        
        # Убираем старые записи этого юзера
        lines = []
        if os.path.exists(VERIFIED_DB):
            with open(VERIFIED_DB) as f:
                lines = [l for l in f.readlines() if not l.startswith(f"{user_id}|")]
        
        # Добавляем новую
        lines.append(f"{user_id}|{until}\n")
        
        with open(VERIFIED_DB, 'w') as f:
            f.writelines(lines)
    except Exception as e:
        log.error(f"mark_verified error: {e}")


USERS_DB = "/etc/UDPCustom/users.db"
EXPIRE_DIR = "/etc/UDPCustom/expire_ts"
LIMITS_DIR = "/etc/UDPCustom/limits"



def is_verified(user_id):
    """Проверяет, verified ли юзер СЕЙЧАС (с учётом таймаута 8ч)"""
    if not os.path.exists(VERIFIED_DB): return False
    try:
        now = int(time.time())
        with open(VERIFIED_DB) as f:
            for line in f:
                parts = line.strip().split('|')
                if len(parts) < 2: continue
                if parts[0] == str(user_id):
                    try:
                        return now < int(parts[1])
                    except: return False
    except: pass
    return False




def show_proxies_edit(cfg, chat_id, user_id, msg_id=None):
    """Экран редактирования прокси."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    text = NL.join([
        '✏️ <b>РЕДАКТИРОВАНИЕ ПРОКСИ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        'Отправь новый список прокси.',
        '',
        'Формат: один IP на строку:',
        '<code>1.2.3.4</code>',
        '<code>5.6.7.8</code>',
        '',
        'Или отправь <code>-</code> чтобы очистить.'
    ])
    kb = {'inline_keyboard': [
        [{'text': '⬅️ Назад', 'callback_data': 'manage_proxies'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})




def show_users_vip(cfg, chat_id, user_id, page=1, msg_id=None):
    """Список VIP-ключей"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    try:
        from bot_modules import db as _db
    except: return

    per_page = 5
    total = _db.query_one("SELECT COUNT(*) as n FROM vip_keys")['n']
    total_pages = max(1, (total + per_page - 1) // per_page)
    if page < 1: page = 1
    if page > total_pages: page = total_pages
    offset = (page - 1) * per_page

    keys = _db.query("SELECT * FROM vip_keys ORDER BY created_at DESC LIMIT ? OFFSET ?", (per_page, offset))

    NL = chr(10)
    lines_txt = [
        "💎 <b>VIP-КЛЮЧИ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"<i>Стр. {page}/{total_pages} · всего {total}</i>",
        ""
    ]
    if not keys:
        lines_txt.append("<i>Пусто</i>")
    else:
        for k in keys:
            head, sub = _fmt_key_row(k, 'vip')
            lines_txt.append(head)
            lines_txt.append(sub)
            if k.get('tariff'):
                lines_txt.append(f"   📦 {k['tariff']} · {k.get('price_paid', 0):.2f} USDT")
            lines_txt.append("")
    text = NL.join(lines_txt)

    nav = []
    if page > 1:
        nav.append({'text': '◀', 'callback_data': f'adm_users_vip:{page-1}'})
    nav.append({'text': f'{page}/{total_pages}', 'callback_data': 'noop'})
    if page < total_pages:
        nav.append({'text': '▶', 'callback_data': f'adm_users_vip:{page+1}'})

    kb = {'inline_keyboard': []}
    key_btns = []
    for k in keys:
        try:
            _locked = k.get('hwid_locked')
            _locked = True if _locked is None else bool(int(_locked))
            _icon = '\U0001F512' if _locked else '\U0001F513'
        except Exception:
            _icon = '\U0001F512'
        short = k['login'][:18]
        key_btns.append({'text': f'\U0001F48E {short} {_icon}', 'callback_data': f"adm_vip_key:{k['login']}"})
    for i in range(0, len(key_btns), 2):
        kb['inline_keyboard'].append(key_btns[i:i+2])
    if nav: kb['inline_keyboard'].append(nav)
    kb['inline_keyboard'].append([
        {'text': '🎁 Тестовые', 'callback_data': 'adm_users_test:1'}
    ])
    kb['inline_keyboard'].append([
        {'text': '⬅️ К разделам', 'callback_data': 'adm_users_menu'}
    ])

    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})





def show_users_tg(cfg, chat_id, user_id, page=1, msg_id=None):
    """Список TG-юзеров"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    try:
        from bot_modules import db as _db
    except: return

    per_page = 5
    total = _db.query_one("SELECT COUNT(*) as n FROM users")['n']
    total_pages = max(1, (total + per_page - 1) // per_page)
    if page < 1: page = 1
    if page > total_pages: page = total_pages
    offset = (page - 1) * per_page

    users_list = _db.query("SELECT * FROM users ORDER BY registered_at DESC LIMIT ? OFFSET ?", (per_page, offset))

    NL = chr(10)
    lines_txt = [
        "👤 <b>TG-ЮЗЕРЫ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"<i>Стр. {page}/{total_pages} · всего {total}</i>",
        ""
    ]
    if not users_list:
        lines_txt.append("<i>Пусто</i>")
    else:
        from datetime import datetime as _dt
        for u in users_list:
            name = u.get('first_name') or '—'
            uname = u.get('username') or ''
            handle = f"@{uname}" if uname else f"id{u['tg_id']}"
            balance = float(u.get('balance') or 0)
            # Считаем ключи: активные/всего
            _now = int(time.time())
            test_all = _db.query_one("SELECT COUNT(*) as n FROM test_keys WHERE tg_id=?", (u['tg_id'],))['n']
            test_act = _db.query_one("SELECT COUNT(*) as n FROM test_keys WHERE tg_id=? AND (expires_at=0 OR expires_at > ?)", (u['tg_id'], _now))['n']
            vip_all = _db.query_one("SELECT COUNT(*) as n FROM vip_keys WHERE tg_id=?", (u['tg_id'],))['n']
            vip_act = _db.query_one("SELECT COUNT(*) as n FROM vip_keys WHERE tg_id=? AND (expires_at=0 OR expires_at > ?)", (u['tg_id'], _now))['n']
            dt = ''
            if u.get('registered_at'):
                dt = _dt.fromtimestamp(u['registered_at']).strftime('%d.%m.%y')
            lines_txt.append(f"👤 <b>{name}</b> · {handle}")
            lines_txt.append(f"   🆔 <code>{u['tg_id']}</code>")
            lines_txt.append(f"   💰 {balance:.2f} USDT")
            lines_txt.append(f"   🎁 {test_act}/{test_all}   💎 {vip_act}/{vip_all}")
            if dt:
                lines_txt.append(f"   📅 {dt}")
            lines_txt.append("")
    text = NL.join(lines_txt)

    nav = []
    if page > 1:
        nav.append({'text': '◀', 'callback_data': f'adm_users_tg:{page-1}'})
    nav.append({'text': f'{page}/{total_pages}', 'callback_data': 'noop'})
    if page < total_pages:
        nav.append({'text': '▶', 'callback_data': f'adm_users_tg:{page+1}'})

    kb = {'inline_keyboard': []}
    if nav: kb['inline_keyboard'].append(nav)
    kb['inline_keyboard'].append([
        {'text': '⬅️ К разделам', 'callback_data': 'adm_users_menu'}
    ])

    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})




def handle_stats(cfg, chat_id, user_id, mode='main', msg_id=None):
    """Статистика на БД: main | traffic"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Команда только для админа.")
        return

    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, f"Ошибка db: {e}")
        return

    now = int(time.time())
    week_ago = now - 7 * 86400
    month_ago = now - 30 * 86400
    NL = chr(10)

    if mode == 'traffic':
        # Топ-5 по трафику (test + vip)
        _now_ts = int(time.time())
        tests = _db.query("SELECT login, tg_id, traffic_used, traffic_limit, expires_at FROM test_keys WHERE traffic_used > 0 AND (expires_at = 0 OR expires_at > ?) ORDER BY traffic_used DESC LIMIT 5", (_now_ts,))
        vips  = _db.query("SELECT login, tg_id, traffic_used, traffic_limit, expires_at FROM vip_keys WHERE traffic_used > 0 AND (expires_at = 0 OR expires_at > ?) ORDER BY traffic_used DESC LIMIT 5", (_now_ts,))
        all_keys = []
        for k in tests: k['kind'] = '🎁'; all_keys.append(k)
        for k in vips:  k['kind'] = '💎'; all_keys.append(k)
        all_keys.sort(key=lambda x: x.get('traffic_used') or 0, reverse=True)
        top = all_keys[:5]

        lines_txt = [
            "📈 <b>ТОП-5 ПО ТРАФИКУ</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            ""
        ]
        if not top:
            lines_txt.append("<i>Пока нет данных о трафике</i>")
        else:
            medals = ["🥇", "🥈", "🥉", "4.", "5."]
            for i, k in enumerate(top):
                m = medals[i]
                tg_id = k.get('tg_id') or 0
                user = _db.get_user(tg_id) if tg_id else None
                uname = ''
                if user and user.get('username'):
                    uname = f"@{user['username']}"
                elif user and user.get('first_name'):
                    uname = user['first_name']
                else:
                    uname = f"id{tg_id}" if tg_id else "—"
                used = _stats_human_bytes(k.get('traffic_used') or 0)
                limit = k.get('traffic_limit') or 0
                limit_str = f" / {_stats_human_bytes(limit)}" if limit > 0 else ""
                exp = k.get('expires_at') or 0
                t_left = _stats_human_time(exp - now) if exp > 0 else "♾"

                lines_txt.append(f"{m} {k['kind']} <code>{k['login']}</code>")
                lines_txt.append(f"   👤 {uname}")
                lines_txt.append(f"   📊 {used}{limit_str} · ⏰ {t_left}")
                lines_txt.append("")
        lines_txt.append("━━━━━━━━━━━━━━━━━━━━")
        text = NL.join(lines_txt)

        kb = {'inline_keyboard': [
            [{'text': '📊 Общая', 'callback_data': 'admin_stats'},
             {'text': '✅ 📈 Трафик', 'callback_data': 'noop'}],
            [{'text': '🔄 Обновить', 'callback_data': 'admin_stats_traffic'},
             {'text': '👍 Реакции', 'callback_data': 'adm_reactions_menu'}],
            [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
        ]}
    else:
        # Основные цифры
        total_users = _db.query_one("SELECT COUNT(*) as n FROM users")['n']
        new_7d = _db.query_one("SELECT COUNT(*) as n FROM users WHERE registered_at >= ?", (week_ago,))['n']

        # Активные = есть хотя бы 1 активный ключ (test или vip)
        active_users = _db.query_one("""
            SELECT COUNT(DISTINCT tg_id) as n FROM (
                SELECT tg_id FROM test_keys WHERE expires_at = 0 OR expires_at > ?
                UNION
                SELECT tg_id FROM vip_keys WHERE expires_at = 0 OR expires_at > ?
            )""", (now, now))['n']

        # Ключи
        test_total  = _db.query_one("SELECT COUNT(*) as n FROM test_keys")['n']
        test_active = _db.query_one("SELECT COUNT(*) as n FROM test_keys WHERE expires_at = 0 OR expires_at > ?", (now,))['n']
        vip_total   = _db.query_one("SELECT COUNT(*) as n FROM vip_keys")['n']
        vip_active  = _db.query_one("SELECT COUNT(*) as n FROM vip_keys WHERE expires_at = 0 OR expires_at > ?", (now,))['n']

        # Финансы
        balances_sum = _db.query_one("SELECT COALESCE(SUM(balance),0) as s FROM users")['s'] or 0
        income_30d = _db.query_one("SELECT COALESCE(SUM(amount),0) as s FROM payments WHERE method='purchase' AND amount > 0 AND created_at >= ?", (month_ago,))['s'] or 0
        income_all = _db.query_one("SELECT COALESCE(SUM(amount),0) as s FROM payments WHERE method='purchase' AND amount > 0")['s'] or 0

        # Рефералы
        refs_total = _db.query_one("SELECT COUNT(*) as n FROM referrals")['n']
        ref_paid = _db.query_one("SELECT COALESCE(SUM(amount),0) as s FROM payments WHERE method='referral_bonus'")['s'] or 0
        promo_used = _db.query_one("SELECT COUNT(*) as n FROM promo_used")['n']

        # Топ-5 по балансу
        top_balance = _db.query("""
            SELECT tg_id, first_name, username, balance
            FROM users WHERE balance > 0
            ORDER BY balance DESC LIMIT 5
        """)

        # Ноды и WS-онлайн
        try:
            _nodes_rows = _db.query("SELECT name, status FROM nodes WHERE is_active=1 ORDER BY is_master DESC, id")
        except Exception:
            _nodes_rows = []
        import subprocess as _sp_st
        try:
            _r_ws = _sp_st.run(['bash', '-c', "ss -Htnp state established '( sport = :2052 )' 2>/dev/null | wc -l"], capture_output=True, text=True, timeout=3)
            _ws_online = int(_r_ws.stdout.strip() or 0)
        except Exception:
            _ws_online = 0
        _srv_lines = ["🌐 <b>СЕРВЕРЫ И СВЯЗЬ</b>"]
        # Получаем трафик по нодам
        try:
            _nodes_full = _db.query("SELECT name, host, ip, ssh_port, is_master, status FROM nodes WHERE is_active=1 ORDER BY is_master DESC, id")
        except Exception:
            _nodes_full = []
        for _nr in _nodes_full:
            _ic = '🟢' if _nr.get('status') == 'online' else '🔴'
            _name = _nr.get('name') or '?'
            _tbytes = 0
            if _nr.get('is_master'):
                # Мастер — сумма файлов /etc/UDPCustom/traffic/
                try:
                    _tdir = '/etc/UDPCustom/traffic'
                    if os.path.isdir(_tdir):
                        for _f in os.listdir(_tdir):
                            try:
                                _tbytes += int(open(os.path.join(_tdir, _f)).read().strip() or 0)
                            except Exception:
                                pass
                except Exception:
                    pass
            else:
                # Нода — live SSH, суммируем файлы traffic/*
                try:
                    _sp = subprocess.run(
                        ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4', '-o', 'StrictHostKeyChecking=no',
                         '-p', str(_nr.get('ssh_port') or 22), f"root@{_nr.get('ip')}",
                         "cat /sys/class/net/[!l]*/statistics/tx_bytes 2>/dev/null | awk '{s+=$1} END {print s+0}'"],
                        capture_output=True, text=True, timeout=8
                    )
                    _tbytes = int(_sp.stdout.strip() or 0)
                except Exception:
                    _tbytes = 0
            # Форматируем
            if _tbytes >= 1073741824:
                _ts = f"{_tbytes/1073741824:.2f} GB"
            elif _tbytes >= 1048576:
                _ts = f"{_tbytes/1048576:.1f} MB"
            elif _tbytes >= 1024:
                _ts = f"{_tbytes/1024:.0f} KB"
            else:
                _ts = f"{_tbytes} B"
            _srv_lines.append(f"   {_ic} {_name} · <b>{_ts}</b>")
        # _srv_lines.append(f"   📡 SSH WS онлайн: <b>{_ws_online}</b>")
        _srv_lines.append("")

        lines_txt = [
            "📊 <b>СТАТИСТИКА</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "👥 <b>ЮЗЕРЫ</b>",
            f"   Всего: <b>{total_users}</b>",
            f"   📅 Новых за 7д: <b>{new_7d}</b>",
            f"   🟢 Активных: <b>{active_users}</b>",
            "",
            "🔑 <b>КЛЮЧИ</b>",
            f"   🎁 Тестовых: <b>{test_total}</b> (🟢 {test_active})",
            f"   💎 VIP: <b>{vip_total}</b> (🟢 {vip_active})",
            "",
            *_srv_lines,
            "💵 <b>ФИНАНСЫ</b>",
            f"   На балансах: <b>{float(balances_sum):.2f} USDT</b>",
            f"   💰 Всего дохода: <b>{float(income_all):.2f} USDT</b>",
            "",
            "👥 <b>РЕФЕРАЛЫ</b>",
            f"   Всего: <b>{refs_total}</b>",
            f"   💵 Выплачено: <b>{float(ref_paid):.2f} USDT</b>",
            f"   🎫 Промо активаций: <b>{promo_used}</b>",
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            "🏆 <b>ТОП-5 ПО БАЛАНСУ</b>",
            ""
        ]
        if not top_balance:
            lines_txt.append("<i>Пока ни у кого нет баланса</i>")
        else:
            medals = ["🥇", "🥈", "🥉", "4.", "5."]
            for i, u in enumerate(top_balance):
                m = medals[i]
                name = u.get('first_name') or ''
                uname = u.get('username') or ''
                handle = f"@{uname}" if uname else (name or f"id{u['tg_id']}")
                bal = float(u.get('balance') or 0)
                lines_txt.append(f"{m} {handle} · <b>{bal:.2f} USDT</b>")
        lines_txt.append("")
        lines_txt.append("━━━━━━━━━━━━━━━━━━━━")
        text = NL.join(lines_txt)

        kb = {'inline_keyboard': [
            [{'text': '✅ 📊 Общая', 'callback_data': 'noop'},
             {'text': '📈 Трафик', 'callback_data': 'admin_stats_traffic'}],
            [{'text': '🔄 Обновить', 'callback_data': 'admin_stats'}],
            [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
        ]}

    if msg_id:
        tg_request(token, 'editMessageText', {
            'chat_id': chat_id,
            'message_id': msg_id,
            'text': text,
            'parse_mode': 'HTML',
            'reply_markup': kb
        })
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})





def post_to_channel(cfg, chat_id, user_id):
    """Публикует пост с кнопкой в канал"""
    token = cfg['BOT_TOKEN']
    admin_id = cfg.get('ADMIN_ID', '')
    
    # Только админ
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Команда только для админа.")
        return
    
    # Читаем текст поста
    post_file = '/etc/UDPCustom/post.txt'
    if not os.path.exists(post_file):
        send_message(token, chat_id, "❌ Файл post.txt не найден")
        return
    
    with open(post_file) as f:
        post_text = f.read().strip().replace('{support}', get_support())
    
    # Убираем визуальный маркер кнопки из текста
    post_text = post_text.replace('[💎 Получить VIP-ключ]', '').strip()
    
    # Канал для публикации — первый из channels.txt
    channels = get_channels()
    if not channels:
        send_message(token, chat_id, "❌ Нет каналов в channels.txt")
        return
    
    # Кнопка — deep link
    bot_me = tg_request(token, 'getMe')
    bot_username = bot_me.get('result', {}).get('username', '') if bot_me else ''
    keyboard = {
        'inline_keyboard': [
            [{'text': '💎 Получить VIP-ключ', 'url': f'https://t.me/{bot_username}?start=from_channel', 'style': 'success'}]
        ]
    }
    
    # Публикуем ВО ВСЕ каналы
    success_count = 0
    errors = []
    for ch in channels:
        target_channel = ch if ch.startswith('@') else '@' + ch
        primary_clean = target_channel.lstrip('@')
        
        # Спонсоры = все КРОМЕ текущего канала
        sponsors = [c2.lstrip('@') for c2 in channels if c2.lstrip('@') != primary_clean]
        sponsors_list = ", ".join([f"@{s}" for s in sponsors]) if sponsors else "—"
        # Уникальный deep-link для этого канала: ?start=ch_<channel>
        _ch_deeplink = f'https://t.me/{bot_username}?start=ch_{primary_clean}'
        _keyboard_ch = {
            'inline_keyboard': [
                [{'text': '💎 Получить VIP-ключ', 'url': _ch_deeplink, 'style': 'success'}]
            ]
        }
        
        # Подстановка переменных
        _hours = cfg.get('TEST_HOURS', '')
        _gb = cfg.get('TEST_TRAFFIC_GB', '')
        _devices = cfg.get('TEST_DEVICES', '')
        _location = cfg.get('SERVER_LOCATION', '')
        try:
            import sqlite3 as _sq
            _con = _sq.connect("/etc/UDPCustom/vpn.db")
            _rows = _con.execute("SELECT name FROM nodes WHERE is_active=1 AND (is_master=1 OR status='online') ORDER BY is_master DESC, id").fetchall()
            _con.close()
            if _rows:
                _flags = []
                for r in _rows:
                    _em = ''.join([c for c in r[0] if ord(c) > 0x1F000])
                    _flags.append(_em if _em else r[0])
                _location = ' '.join(_flags)
        except: pass
        
        import random
        _titles = [
            "🚀 Разгоняем скорость!", "🔥 Твой быстрый VPN ждет!",
            "💎 Забирай свой тест-ключ!", "⚡️ Максимальная скорость и свобода!",
            "🌍 Открой свободный интернет!", "🎁 Подарок для тебя — бесплатный VPN!",
            "🛡 Твой надежный щит в сети!", "✨ Подключайся без ограничений!"
        ]
        _random_title = random.choice(_titles)
        try:
            import sqlite3 as _sq
            _con = _sq.connect("/etc/UDPCustom/vpn.db")
            _rows = _con.execute("SELECT name FROM nodes WHERE is_active=1 AND (is_master=1 OR status='online') ORDER BY is_master DESC, id").fetchall()
            _con.close()
            if _rows:
                _flags = []
                for r in _rows:
                    _em = ''.join([c for c in r[0] if ord(c) > 0x1F000])
                    _flags.append(_em if _em else r[0])
                _location = ' '.join(_flags)
        except: pass
        # Случайный заголовок для разнообразия
        import random
        _titles = [
            "🚀 Разгоняем скорость!",
            "🔥 Твой быстрый VPN ждет!",
            "💎 Забирай свой тест-ключ!",
            "⚡️ Максимальная скорость и свобода!",
            "🌍 Открой свободный интернет!",
            "🎁 Подарок для тебя — бесплатный VPN!",
            "🛡 Твой надежный щит в сети!",
            "✨ Подключайся без ограничений!"
        ]
        _random_title = random.choice(_titles)
        
        personalized = post_text.replace('{sponsors_list}', sponsors_list)
        personalized = personalized.replace('{primary}', primary_clean)
        personalized = personalized.replace('{hours}', _hours)
        personalized = personalized.replace('{gb}', _gb)
        personalized = personalized.replace('{devices}', _devices)
        personalized = personalized.replace('{location}', _location)
        personalized = personalized.replace('{random_title}', _random_title)
        
        result = tg_request(token, 'sendMessage', {
            'chat_id': target_channel,
            'text': personalized,
            'reply_markup': _keyboard_ch,
            'parse_mode': 'HTML',
            'disable_web_page_preview': True
        })
        if result and result.get('ok'):
            _track_and_delete_posts(token, target_channel, result['result']['message_id'], max_posts=2)
            success_count += 1
            log.info(f"Пост опубликован в {target_channel}")
        else:
            error = result.get('description', 'unknown') if result else 'no response'
            errors.append(f"{target_channel}: {error}")
            log.error(f"Ошибка публикации в {target_channel}: {error}")
    
    if success_count == len(channels):
        send_message(token, chat_id, f"✅ Пост опубликован во все каналы ({success_count}/{len(channels)})")
    elif success_count > 0:
        err_text = "\n".join(errors)
        send_message(token, chat_id, f"⚠️ Опубликовано в {success_count}/{len(channels)}\n\nОшибки:\n{err_text}")
    else:
        err_text = "\n".join(errors)
        send_message(token, chat_id, f"❌ Не удалось опубликовать ни в один канал\n\n{err_text}")




def handle_setdomain(cfg, chat_id, user_id, args):
    """Изменить домен: /setdomain de.example.com"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    d = args.strip().replace('https://', '').replace('http://', '').split('/')[0].split(':')[0]
    if not d or '.' not in d:
        send_message(token, chat_id, "📖 Формат: <code>/setdomain de.example.com</code>", parse_mode='HTML'); return
    try:
        with open(DOMAIN_FILE, 'w') as f:
            f.write(d + "\n")
        send_message(token, chat_id, f"✅ Домен изменён: <code>{d}</code>", parse_mode='HTML')
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка: {e}")




def handle_payload(cfg, chat_id, user_id, msg_id=None):
    """Показать payload + кнопка редактирования"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    try:
        import sqlite3
        _db = sqlite3.connect('/etc/UDPCustom/vpn.db')
        _mode = _db.execute("SELECT value FROM settings WHERE key='MODE'").fetchone()
        _mode = _mode[0] if _mode else 'WS'
        _pk = 'TLS_PAYLOAD' if _mode == 'TLS' else 'WS_PAYLOAD'
        _pl = _db.execute("SELECT value FROM settings WHERE key=?", (_pk,)).fetchone()
        pl = _pl[0] if _pl else ''
        _db.close()
    except Exception:
        pl = ''
        _mode = 'WS'
    NL = chr(10)
    if pl:
        _prev = pl[:500] + ('...' if len(pl) > 500 else '')
        lines = [f'📦 <b>PAYLOAD {_mode} (' + str(len(pl)) + ' символов)</b>', '━━━━━━━━━━━━━━━━━━━━', '', '<pre>' + _prev + '</pre>']
    else:
        lines = ['📦 <b>PAYLOAD</b>', '━━━━━━━━━━━━━━━━━━━━', '', '❌ Не задан']
    lines += ['', '━━━━━━━━━━━━━━━━━━━━', '<i>Отправка полностью заменяет payload</i>']
    text = NL.join(lines)
    kb = {'inline_keyboard': [
        [{'text': '✏️ Редактировать', 'callback_data': 'manage_payload_edit'}],
        [{'text': '⬅️ Назад', 'callback_data': 'manage_services'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})




def handle_cleanup(cfg, chat_id, user_id):
    """Удалить всех истёкших (из системы И из БД)"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа.")
        return
        
    import sqlite3
    import time
    now = int(time.time())
    
    db = sqlite3.connect('/etc/UDPCustom/vpn.db')
    vip_exp = db.execute("SELECT login FROM vip_keys WHERE expires_at > 0 AND expires_at < ?", (now,)).fetchall()
    test_exp = db.execute("SELECT login FROM test_keys WHERE expires_at > 0 AND expires_at < ?", (now,)).fetchall()
    db.close()
    
    all_expired = [r[0] for r in vip_exp] + [r[0] for r in test_exp]
    
    if not all_expired:
        send_message(token, chat_id, "✅  Нет истёкших для удаления.")
        return
        
    removed = 0
    failed = 0
    for name in all_expired:
        try:
            # 1. Удаляем системного юзера
            subprocess.run(['userdel', '-f', name], capture_output=True, timeout=10)
            
            # 2. Удаляем файлы
            for p in [f"/etc/UDPCustom/limits/{name}", f"/etc/UDPCustom/expire_ts/{name}",
                      f"/etc/UDPCustom/traffic/{name}", f"/etc/UDPCustom/traffic_limits/{name}",
                      f"/etc/UDPCustom/passwords/{name}"]:
                try: os.remove(p)
                except: pass
                
            # 3. Убираем из текстового файла users.db
            subprocess.run(['sed', '-i', f'/^{name}$/d', USERS_DB], capture_output=True)
            
            # 4. Удаляем из БД SQLite
            db2 = sqlite3.connect('/etc/UDPCustom/vpn.db')
            db2.execute("DELETE FROM vip_keys WHERE login=?", (name,))
            db2.execute("DELETE FROM test_keys WHERE login=?", (name,))
            db2.commit()
            db2.close()
            
            removed += 1
        except Exception as e:
            log.error(f"cleanup {name}: {e}")
            failed += 1
            
    send_message(token, chat_id, f"✅  <b>Очистка завершена!</b>\n\n🗑 Удалено ключей (и из базы): <b>{removed}</b>\n" + (f"⚠️ Ошибок: {failed}" if failed else ""), parse_mode='HTML')
    log.info(f"CLEANUP via bot: removed={removed}, failed={failed}")


PROXIES_FILE = "/etc/UDPCustom/proxies.txt"
DOMAIN_FILE = "/etc/vpn-domain"
PAYLOAD_FILE = "/etc/UDPCustom/payload.txt"






def handle_setpayload(cfg, chat_id, user_id, args):
    """Изменить payload"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    pl = args.strip()
    if not pl:
        send_message(token, chat_id, "📖 Формат: <code>/setpayload CONNECT http://...</code>", parse_mode='HTML'); return
    try:
        with open(PAYLOAD_FILE, 'w') as f:
            f.write(pl + "\n")
        send_message(token, chat_id, f"✅ Payload изменён ({len(pl)} символов)")
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка: {e}")




def handle_delproxy(cfg, chat_id, user_id, args):
    """Удалить прокси: /delproxy 2"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    args = args.strip()
    if not args or not args.isdigit():
        send_message(token, chat_id, "📖 Формат: <code>/delproxy 2</code>", parse_mode='HTML'); return
    n = int(args)
    try:
        ips = [l.strip() for l in open(PROXIES_FILE) if l.strip()]
        if n < 1 or n > len(ips):
            send_message(token, chat_id, f"❌ Нет прокси №{n}"); return
        removed = ips.pop(n-1)
        with open(PROXIES_FILE, 'w') as f:
            f.write("\n".join(ips) + "\n" if ips else "")
            _sync_proxies_to_db()
            import subprocess
            subprocess.Popen(['/usr/bin/python3', '/usr/local/bin/bot_modules/gdrive_update_all.py'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        send_message(token, chat_id, f"✅ Удалён: <code>{removed}</code>\nОсталось: <b>{len(ips)}</b>", parse_mode='HTML')
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка: {e}")




def _stats_human_bytes(b):
    try: b = int(b)
    except: return "0 B"
    if b >= 1073741824: return f"{b/1073741824:.1f} GB"
    if b >= 1048576: return f"{b/1048576:.0f} MB"
    if b >= 1024: return f"{b/1024:.0f} KB"
    return f"{b} B"




def _stats_human_time(sec):
    try: sec = int(sec)
    except: return "—"
    if sec <= 0: return "истёк"
    h = sec // 3600
    if h >= 24:
        d = h // 24
        h = h % 24
        return f"{d}д {h}ч"
    return f"{h}ч"




def show_wd_server_edit(cfg, chat_id, user_id, idx, msg_id=None):
    """Экран редактирования одного сервера."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    servers = _wd_read_servers()
    names = ['🇩🇪 Германия', '🇫🇮 Финляндия', '🇫🇷 Франция', '🇳🇱 Нидерланды']
    cur = servers[idx] if idx < len(servers) else ''
    if cur:
        _prev = cur[:500]
        if len(cur) > 500:
            _prev += NL + '... (обрезано)'
        preview = '<pre>' + _prev + '</pre>'
    else:
        preview = '❌ пока пусто'
    text = NL.join([
        '✏️ <b>РЕДАКТИРОВАНИЕ: ' + names[idx] + '</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        'Текущее значение:',
        preview,
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        'Отправь новое значение сообщением.',
        '',
        'Или отправь <code>-</code> чтобы очистить.',
    ])
    kb = {'inline_keyboard': [
        [{'text': '🗑 Очистить', 'callback_data': 'wd_srv_clear_' + str(idx)}],
        [{'text': '⬅️ Назад', 'callback_data': 'wd_servers'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})



def _fmt_key_row(key, kind):
    """Форматирует одну строку ключа."""
    now = int(time.time())
    exp = key.get('expires_at') or 0
    if exp == 0:
        t = "♾ бессрочно"
    elif exp > now:
        left = exp - now
        h = left // 3600
        if h < 24:
            t = f"{h}ч"
        else:
            t = f"{h//24}д"
    else:
        t = "❌ истёк"
    used = key.get('traffic_used') or 0
    limit = key.get('traffic_limit') or 0
    def human(b):
        try: b = int(b)
        except: return "0"
        if b >= 1073741824: return f"{b/1073741824:.1f}G"
        if b >= 1048576: return f"{b/1048576:.0f}M"
        if b >= 1024: return f"{b/1024:.0f}K"
        return f"{b}B"
    traffic = f"{human(used)}/{human(limit)}" if limit > 0 else f"{human(used)}/∞"
    icon = "💎" if kind == 'vip' else "🎁"
    tg_id = key.get('tg_id') or 0
    tg_name = ""
    try:
        from bot_modules import db as _db2
        u = _db2.get_user(tg_id) or {}
        un = (u.get('username') or '').strip()
        fn = (u.get('first_name') or '').strip()
        if un and fn: tg_name = f"{fn} (@{un})"
        elif un: tg_name = f"@{un}"
        elif fn: tg_name = fn
    except Exception: pass
    user_str = f"👤 {tg_name}" if tg_name else f"👤 <code>{tg_id}</code>"
    lock_icon = ""
    if kind == 'vip':
        try:
            _locked = key.get('hwid_locked')
            _locked = True if _locked is None else bool(int(_locked))
            lock_icon = " 🔒" if _locked else " 🔓"
        except Exception: lock_icon = " 🔒"
    head = f"{icon} <code>{key['login']}</code>{lock_icon}"
    sub = f"⏰  {t} · 📊 {traffic} · {user_str}"
    return head, sub




def handle_banlist(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    admin_id = cfg.get('ADMIN_ID', '')
    if not is_admin(cfg, user_id):
        return
    if not os.path.exists(BLACKLIST) or os.path.getsize(BLACKLIST) == 0:
        kb = {'inline_keyboard': [[{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]]}
        if msg_id:
            tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': "📋 Чёрный список пуст", 'reply_markup': kb})
        else:
            send_message(token, chat_id, "📋 Чёрный список пуст", reply_markup=kb)
        return
    with open(BLACKLIST) as f:
        banned = [l.strip() for l in f if l.strip()]
    text = f"🚫 <b>Чёрный список ({len(banned)}):</b>\n\n"
    for b in banned[-30:]:
        text += f"  • <code>{b}</code>\n"
    kb = {'inline_keyboard': [
        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        send_message(token, chat_id, text, reply_markup=kb, parse_mode='HTML')


VERIFIED_DB = "/etc/UDPCustom/verified_users.db"




def show_admin_vip_key(cfg, chat_id, user_id, key_login, msg_id=None):
    """Карточка VIP-ключа с управлением."""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    try:
        from bot_modules import db as _db
    except Exception as e:
        tg_request(token, 'answerCallbackQuery', {'callback_query_id': msg_id, 'text': f'DB err: {e}', 'show_alert': True})
        return
    key = _db.get_vip_key(key_login)
    if not key:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': '❌ Ключ не найден'})
        return
    now = int(time.time())
    exp = key.get('expires_at') or 0
    if exp == 0:
        t_left = "♾ бессрочно"
    elif exp > now:
        left = exp - now
        h = left // 3600
        t_left = f"{h//24}д" if h >= 24 else f"{h}ч"
    else:
        t_left = "❌ истёк"
    used = key.get('traffic_used') or 0
    limit = key.get('traffic_limit') or 0
    def human(b):
        try: b = int(b)
        except: return "0"
        if b >= 1073741824: return f"{b/1073741824:.1f}G"
        if b >= 1048576: return f"{b/1048576:.0f}M"
        if b >= 1024: return f"{b/1024:.0f}K"
        return f"{b}B"
    traffic = f"{human(used)}/{human(limit)}" if limit else f"{human(used)}/∞"
    # Имя ТГ
    tg_id = key.get('tg_id') or 0
    tg_name = ""
    tg_un = ""
    try:
        u = _db.get_user(tg_id) or {}
        tg_un = (u.get('username') or '').strip()
        fn = (u.get('first_name') or '').strip()
        if tg_un: tg_name = f"@{tg_un}"
        elif fn: tg_name = fn
    except Exception: pass
    # Статус HWID
    _hwid = key.get('hwid') or ''
    _locked = key.get('hwid_locked')
    _locked = True if _locked is None else bool(int(_locked))
    if _locked:
        lock_str = "🔒 закрытый (1 устройство)"
    else:
        lock_str = f"🔓 открытый ({key.get('devices',1)} устр.)"
    hwid_display = (_hwid[:16] + '...') if _hwid else "❌ нет"
    NL = chr(10)
    txt = NL.join([
        f"💎 <b>VIP-КЛЮЧ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🔑 Логин: <code>{key['login']}</code>",
        f"🔐 Пароль: <code>{key.get('password','?')}</code>",
        "",
        f"⏰  Срок: {t_left}",
        f"📊 Трафик: {traffic}",
        f"📱 Устройств: {key.get('devices',1)}",
        "",
        f"👤 Юзер: {tg_name or tg_id}",
        f"🆔 TG ID: <code>{tg_id}</code>",
        "",
        f"🖥  HWID: <code>{hwid_display}</code>",
        f"🔧 Конфиг: {lock_str}",
        "",
        f"📦 Тариф: {key.get('tariff','?')}",
    ])
    # Кнопки
    kb = {'inline_keyboard': []}
    if _locked:
        kb['inline_keyboard'].append([
            {'text': '🔓 Открыть конфиг', 'callback_data': f"adm_vip_unlock:{key_login}"}
        ])
    else:
        kb['inline_keyboard'].append([
            {'text': '🔒 Закрыть конфиг', 'callback_data': f"adm_vip_lock:{key_login}"}
        ])
    kb['inline_keyboard'].append([
        {'text': '🗑 Удалить ключ', 'callback_data': f"adm_vip_del:{key_login}"}
    ])
    kb['inline_keyboard'].append([
        {'text': '⬅️ К VIP-ключам', 'callback_data': 'adm_users_vip:1'}
    ])
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': txt, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        smart_send(token, chat_id, txt, reply_markup=kb, parse_mode='HTML')



def show_admin_client_profile(cfg, chat_id, user_id, tg_id, msg_id=None):
    """Карточка клиента (с балансом и списком ключей)"""
    try:
        from bot_modules import db as _db
    except: return
    token = cfg['BOT_TOKEN']
    u = _db.get_user(tg_id) or {}
    name = u.get('first_name', 'Без имени')
    un = f"@{u.get('username')}" if u.get('username') else "нет"
    bal = _db.get_balance(tg_id)
    
    vips = _db.get_vip_keys(tg_id) or []
    tests = _db.get_test_keys(tg_id) or []
    
    NL = chr(10)
    lines = [
        f"👤 <b>КЛИЕНТ: {name}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🆔 TG ID: <code>{tg_id}</code>",
        f"🔗 Юзернейм: {un}",
        f"💰 Баланс: <b>{bal:.2f} USDT</b>",
        "",
        f"💎 <b>VIP-ключи ({len(vips)}):</b>"
    ]
    if not vips:
        lines.append("  <i>нет</i>")
    for v in vips:
        lines.append(f"  • <code>{v['login']}</code>")
        
    lines.append("")
    lines.append(f"🎁 <b>Тестовые ({len(tests)}):</b>")
    if not tests:
        lines.append("  <i>нет</i>")
    for t in tests:
        lines.append(f"  • <code>{t['login']}</code>")
        
    text = NL.join(lines)
    
    kb = {'inline_keyboard': [
        [{'text': '💰 Пополнить баланс', 'callback_data': f'adm_client_topup:{tg_id}'}],
        [{'text': '⬅️ К клиентам', 'callback_data': 'adm_users_clients:1'}]
    ]}
    
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})



def handle_addproxy(cfg, chat_id, user_id, args):
    """Добавить прокси: /addproxy 1.2.3.4"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    args = args.strip()
    if not args:
        send_message(token, chat_id, "📖 Формат: <code>/addproxy 1.2.3.4</code>", parse_mode='HTML'); return
    ip = args.split()[0]
    if not ip.replace('.', '').isdigit() or ip.count('.') != 3:
        send_message(token, chat_id, f"❌  Неверный IP: {ip}"); return
    try:
        with open(PROXIES_FILE, 'a') as f:
            f.write(ip + chr(10))
        ips = sorted(set(l.strip() for l in open(PROXIES_FILE) if l.strip()))
        with open(PROXIES_FILE, 'w') as f:
            f.write(chr(10).join(ips) + chr(10))
            _sync_proxies_to_db()
        send_message(token, chat_id, f"✅  Прокси добавлен: <code>{ip}</code>" + chr(10) + f"Всего: <b>{len(ips)}</b>", parse_mode='HTML')
    except Exception as e:
        send_message(token, chat_id, f"❌  Ошибка: {e}")




def handle_users(cfg, chat_id, user_id, page=1, msg_id=None):
    """Алиас для совместимости — ведёт на меню юзеров"""
    show_users_menu(cfg, chat_id, user_id, msg_id)




def show_users_menu(cfg, chat_id, user_id, msg_id=None):
    """Главный экран управления юзерами"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа.")
        return
    try:
        from bot_modules import db as _db
    except Exception as e:
        send_message(token, chat_id, f"Ошибка db: {e}")
        return

    now = int(time.time())
    # TG-юзеры
    tg_total = _db.query_one("SELECT COUNT(*) as n FROM users")['n']
    # Тестовые
    test_total = _db.query_one("SELECT COUNT(*) as n FROM test_keys")['n']
    test_active = _db.query_one("SELECT COUNT(*) as n FROM test_keys WHERE expires_at=0 OR expires_at > ?", (now,))['n']
    # VIP
    vip_total = _db.query_one("SELECT COUNT(*) as n FROM vip_keys")['n']
    vip_active = _db.query_one("SELECT COUNT(*) as n FROM vip_keys WHERE expires_at=0 OR expires_at > ?", (now,))['n']

    NL = chr(10)
    lines_txt = [
        "👥 <b>УПРАВЛЕНИЕ ПОЛЬЗОВАТЕЛЯМИ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"👤 TG-юзеров: <b>{tg_total}</b>",
        "",
        f"🎁 Тестовые ключи: <b>{test_total}</b>",
        f"     🟢 активных: <b>{test_active}</b>",
        "",
        f"💎 VIP-ключи: <b>{vip_total}</b>",
        f"     🟢 активных: <b>{vip_active}</b>",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "Выбери раздел 👇"
    ]
    text = NL.join(lines_txt)

    kb = {'inline_keyboard': [
        [{'text': f'🎁 Тестовые ({test_total})', 'callback_data': 'adm_users_test:1'},
         {'text': f'💎 VIP ({vip_total})', 'callback_data': 'adm_users_vip:1'}],
        [{'text': f'👥 Клиенты', 'callback_data': 'adm_users_clients:1'}],
        [{'text': '🗑️ Удалить истёкших', 'callback_data': 'admin_cleanup'}],
        [{'text': '🚫 Бан-лист', 'callback_data': 'admin_banlist'}],
        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
    ]}

    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})




def _sync_proxies_to_db():
    """Синхронизирует ВСЕ прокси из файла в БД (TLS_PROXY и WS_PROXY)"""
    import sqlite3
    try:
        if not os.path.exists(PROXIES_FILE):
            return
        with open(PROXIES_FILE, 'r') as f:
            ips = [l.strip() for l in f if l.strip() and not l.startswith('#')]
        if not ips:
            return

        # Форматируем списки с портами (каждый с новой строки)
        tls_list = "\n".join([f"{ip.split(':')[0]}:443" for ip in ips])
        ws_list = "\n".join([f"{ip.split(':')[0]}:80" for ip in ips])

        db_path = '/etc/UDPCustom/vpn.db'
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", ('TLS_PROXY', tls_list))
        cursor.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", ('WS_PROXY', ws_list))
        conn.commit()
        conn.close()
        log.info(f"Synced {len(ips)} proxies to DB")
        try:
            subprocess.Popen(
                ['/usr/bin/python3', '/usr/local/bin/bot_modules/gdrive_update_all.py'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            log.info("Triggered background gdrive_update_all.py after proxy sync")
        except Exception as _ge:
            log.error(f"Failed to trigger gdrive_update_all.py: {_ge}")
    except Exception as e:
        log.error(f"Failed to sync proxies to DB: {e}")



def show_users_test(cfg, chat_id, user_id, page=1, msg_id=None, show_all=False):
    """Список тестовых ключей"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        return
    try:
        from bot_modules import db as _db
    except: return

    per_page = 5
    now = int(time.time())
    if show_all:
        total = _db.query_one("SELECT COUNT(*) as n FROM test_keys")['n']
    else:
        total = _db.query_one("SELECT COUNT(*) as n FROM test_keys WHERE expires_at = 0 OR expires_at > ?", (now,))['n']
    total_pages = max(1, (total + per_page - 1) // per_page)
    if page < 1: page = 1
    if page > total_pages: page = total_pages
    offset = (page - 1) * per_page

    if show_all:
        keys = _db.query("SELECT * FROM test_keys ORDER BY created_at DESC LIMIT ? OFFSET ?", (per_page, offset))
    else:
        keys = _db.query("SELECT * FROM test_keys WHERE expires_at = 0 OR expires_at > ? ORDER BY created_at DESC LIMIT ? OFFSET ?", (now, per_page, offset))

    NL = chr(10)
    lines_txt = [
        "🎁 <b>ТЕСТОВЫЕ КЛЮЧИ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"<i>Стр. {page}/{total_pages} · всего {total}</i>",
        ""
    ]
    if not keys:
        lines_txt.append("<i>Пусто</i>")
    else:
        for k in keys:
            head, sub = _fmt_key_row(k, 'test')
            lines_txt.append(head)
            lines_txt.append(sub)
            lines_txt.append("")
    text = NL.join(lines_txt)

    nav = []
    suffix = ':all' if show_all else ''
    if page > 1:
        nav.append({'text': '◀', 'callback_data': f'adm_users_test:{page-1}{suffix}'})
    nav.append({'text': f'{page}/{total_pages}', 'callback_data': 'noop'})
    if page < total_pages:
        nav.append({'text': '▶', 'callback_data': f'adm_users_test:{page+1}{suffix}'})
    kb = {'inline_keyboard': []}
    if nav: kb['inline_keyboard'].append(nav)
    # Кнопка переключения режима
    toggle_text = '📋 Только активные' if show_all else '📚 Показать все'
    toggle_cb = f'adm_users_test:{page}' if show_all else f'adm_users_test:{page}:all'
    kb['inline_keyboard'].append([{'text': toggle_text, 'callback_data': toggle_cb}])
    kb['inline_keyboard'].append([
        {'text': '🎁 Тестовые', 'callback_data': 'adm_users_test:1'}
    ])
    kb['inline_keyboard'].append([
        {'text': '⬅️ К разделам', 'callback_data': 'adm_users_menu'}
    ])
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})




def show_adm_users_clients(cfg, chat_id, user_id, page=1, msg_id=None):
    """Список клиентов (стабильный)"""
    try:
        from bot_modules import db as _db
    except: return
    per_page = 8
    
    vips = _db.query("SELECT DISTINCT tg_id FROM vip_keys WHERE tg_id > 0")
    tests = _db.query("SELECT DISTINCT tg_id FROM test_keys WHERE tg_id > 0")
    
    vip_ids = {r['tg_id'] for r in vips}
    test_ids = {r['tg_id'] for r in tests}
    all_ids = list(vip_ids.union(test_ids))
    
    clients = []
    for tg_id in all_ids:
        u = _db.get_user(tg_id) or {}
        name = u.get('first_name') or u.get('username') or f"ID: {tg_id}"
        has_vip = tg_id in vip_ids
        bal = _db.get_balance(tg_id)
        clients.append({'tg_id': tg_id, 'name': name, 'has_vip': has_vip, 'bal': bal})
        
    clients.sort(key=lambda x: (not x['has_vip'], str(x['name']).lower()))
    
    total = len(clients)
    total_pages = max(1, (total + per_page - 1) // per_page)
    if page < 1: page = 1
    if page > total_pages: page = total_pages
    offset = (page - 1) * per_page
    paginated = clients[offset:offset+per_page]
    
    NL = chr(10)
    lines_txt = [
        "👥 <b>КЛИЕНТЫ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"<i>Стр. {page}/{total_pages} · всего {total}</i>",
        ""
    ]
    kb = {'inline_keyboard': []}
    btn_row = []
    if not paginated:
        lines_txt.append("<i>Пусто</i>")
    else:
        for cl in paginated:
            icon = "💎" if cl['has_vip'] else "🎁"
            lines_txt.append(f"{icon} <b>{cl['name']}</b>")
            lines_txt.append(f"🆔 <code>{cl['tg_id']}</code> | 💰 {cl['bal']:.2f} USDT")
            lines_txt.append("")
            btn_text = f"{icon} {cl['name'][:12]} ({cl['bal']:.1f}$)"
            btn_row.append({'text': btn_text, 'callback_data': f"adm_client_view:{cl['tg_id']}"})
    
    for i in range(0, len(btn_row), 2):
        kb['inline_keyboard'].append(btn_row[i:i+2])
        
    text = NL.join(lines_txt)
    nav = []
    if page > 1:
        nav.append({'text': '◀', 'callback_data': f'adm_users_clients:{page-1}'})
    nav.append({'text': f'{page}/{total_pages}', 'callback_data': 'noop'})
    if page < total_pages:
        nav.append({'text': '▶', 'callback_data': f'adm_users_clients:{page+1}'})
        
    if nav: kb['inline_keyboard'].append(nav)
    
    kb['inline_keyboard'].append([
        {'text': '⬅️ К разделам', 'callback_data': 'adm_users_menu'}
    ])
    token = cfg['BOT_TOKEN']
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})



def handle_ban(cfg, chat_id, user_id, args):
    token = cfg['BOT_TOKEN']
    admin_id = cfg.get('ADMIN_ID', '')
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа.")
        return
    if not args:
        send_message(token, chat_id, "❌ Формат: /ban 1234567890")
        return
    target = args.strip().split()[0]
    if not target.isdigit():
        send_message(token, chat_id, "❌ ID должен быть числом")
        return
    if is_blacklisted(target):
        send_message(token, chat_id, f"⚠️ {target} уже в бане")
        return
    with open(BLACKLIST, 'a') as f:
        f.write(target + "\n")
    send_message(token, chat_id, f"✅ Забанен: <code>{target}</code>", parse_mode='HTML')
    log.info(f"BAN: {target} by admin")




def handle_proxies(cfg, chat_id, user_id, msg_id=None):
    """Список прокси + кнопка редактирования"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    try:
        ips = [l.strip() for l in open(PROXIES_FILE) if l.strip()] if os.path.exists(PROXIES_FILE) else []
    except Exception:
        ips = []
    NL = chr(10)
    if ips:
        lines = ['🔒 <b>ПРОКСИ (' + str(len(ips)) + ')</b>', '━━━━━━━━━━━━━━━━━━━━', '']
        for i, ip in enumerate(ips, 1):
            lines.append('<b>' + str(i) + '.</b> <code>' + ip + '</code>')
    else:
        lines = ['🔒 <b>ПРОКСИ</b>', '━━━━━━━━━━━━━━━━━━━━', '', '❌ Список пуст']
    lines += ['', '━━━━━━━━━━━━━━━━━━━━', '<i>Выберите действие:</i>']
    text = NL.join(lines)
    rows = [
        [{'text': '➕ Добавить прокси', 'callback_data': 'manage_proxies_add'}],
    ]
    if ips:
        rows.append([{'text': '🗑 Удалить прокси', 'callback_data': 'manage_proxies_del'}])
    rows.append([{'text': '✏️ Заменить весь список', 'callback_data': 'manage_proxies_edit'}])
    rows.append([{'text': '⬅️ Назад', 'callback_data': 'manage_services'}])
    kb = {'inline_keyboard': rows}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})




def handle_domain(cfg, chat_id, user_id):
    """Показать текущий домен"""
    token = cfg['BOT_TOKEN']
    if not is_admin(cfg, user_id):
        send_message(token, chat_id, "🚫 Только для админа."); return
    try:
        d = open(DOMAIN_FILE).read().strip() if os.path.exists(DOMAIN_FILE) else "не задан"
        send_message(token, chat_id, f"🌐 <b>Домен:</b> <code>{d}</code>\n\n<i>Изменить: /setdomain new.domain.com</i>", parse_mode='HTML')
    except Exception as e:
        send_message(token, chat_id, f"❌ Ошибка: {e}")




def handle_channel_test(cfg, user_id, first_name, hwid=None):
    """Обработка кнопки из КАНАЛА — проверка спонсора + выдача в личку"""
    token = cfg['BOT_TOKEN']
    
    # Проверяем чёрный список
    if is_blacklisted(user_id):
        tg_request(token, 'sendMessage', {
            'chat_id': user_id,
            'text': f"🚫 Ты в чёрном списке. Обратись: {get_support()}"
        })
        return
    
    # Проверяем кулдаун
    admin_id = cfg.get('ADMIN_ID', '')
    if not is_admin(cfg, user_id):
        cooldown_hours = int(cfg.get('COOLDOWN_HOURS', '8'))
        ok, remaining = check_cooldown(user_id, cooldown_hours)
        if not ok:
            send_message_ttl(token, user_id, f"⏰ Ты уже получал тест. Попробуй через {format_time(remaining)}.", ttl=15)
            return
    
    # Проверяем подписку на канал СПОНСОРА (@vpnbalkan)
    channels = get_channels()
    not_sub = []
    for ch in channels:
        # Первый канал (основной) пропускаем — юзер уже там
        if ch.strip('@') in [c.strip('@') for c in channels[:1]]:
            continue
        if not check_subscription(token, user_id, ch):
            not_sub.append(ch.lstrip('@'))
    
    if not_sub:
        # Отправляем в личку — надо подписаться
        keyboard = {'inline_keyboard': []}
        for ch in not_sub:
            keyboard['inline_keyboard'].append([{'text': f'📢 {ch}', 'url': f'https://t.me/{ch}'}])
        keyboard['inline_keyboard'].append([{'text': '✅ Я подписался → Получить тест', 'callback_data': 'get_test'}])
        
        text = (
            "⚠️ Осталось подписаться на канал спонсора!\n\n"
            "👇 Подпишись и нажми кнопку ниже"
        )
        tg_request(token, 'sendMessage', {
            'chat_id': user_id,
            'text': text,
            'reply_markup': keyboard
        })
        return
    
    # Всё ОК — создаём аккаунт
    # Проверка @username (только для не-админов)
    if not is_admin(cfg, user_id):
        if not _has_username(token, user_id):
            _send_username_required(cfg, user_id)
            return

    # --- FSM: спрашиваем HWID ---
    if hwid is None:
        _is_adm = is_admin(cfg, user_id)
        try:
            from bot_modules import db as _tdb
            _tdb.set_pending(user_id, 'test_hwid_ch')
        except Exception as _e:
            log.error(f"set_pending test_hwid: {_e}")
        _hw_msg = (
            "\U0001F194 <b>Отправь свой HWID</b>\n"
            + "\u2501"*20 + "\n"
            "HWID \u2014 это ID устройства.\n"
            "Ключ будет работать только на этом устройстве.\n\n"
            "Как узнать:\n"
            "DarkTunnel \u2192 \u2699\uFE0F Settings \u2192 внизу <b>Hardware ID</b>\n\n"
            "\U0001F4CB Скопируй и отправь сюда:"
        )
        if _is_adm:
            _kb = {'inline_keyboard': [
                [{'text': '\u27A1\uFE0F Пропустить', 'callback_data': 'test_hwid_skip'}]
            ]}
            smart_send(token, user_id, _hw_msg, reply_markup=_kb, parse_mode='HTML')
        else:
            smart_send(token, user_id, _hw_msg, parse_mode='HTML')
        return
    username, password = create_test_user(cfg, user_id, hwid=hwid)
    if not username:
        send_message_ttl(token, user_id, "❌ Ошибка создания. Попробуй позже.", ttl=15)
        return
    
    record_issue(user_id, username)
    
    
    domain = get_domain()
    ws_port = get_ws_port()
    proxy = get_random_proxy()
    if hwid:
        try:
            from bot_modules import dark_gen
            _proxy_str = proxy or '162.159.228.0'
            _proxyhost = _proxy_str.split(':')[0] if ':' in _proxy_str else _proxy_str
            _loc = cfg.get("SERVER_LOCATION", "VPN")
            _cfg_name = (f"\U0001F381 TEST {_loc} {username[4:]}" if username.startswith('test') else username)
            dt_url = dark_gen.generate(
                hwid=hwid, host=domain, port=str(ws_port),
                user=username, pw=password,
                proxyhost=_proxyhost, proxyport=str(ws_port),
                name=_cfg_name,
            )
            log.info(f"channel_test dark_gen ok for {username}")
        except Exception as _e:
            log.error(f"channel_test dark_gen error: {_e}")
            dt_url = generate_darktunnel_url(username, password, domain, ws_port, proxy, cfg)
    else:
        dt_url = generate_darktunnel_url(username, password, domain, ws_port, proxy, cfg)
    # Единый формат карточки ключа
    try:
        from bot_modules.cabinet import format_key_card as _fkc2
        text, kb_ch_test = _fkc2(cfg, username)
        if not text:
            text = f"🎁 <code>{username}</code>"
            kb_ch_test = {'inline_keyboard': [[{'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]]}
    except Exception as _e:
        log.error(f'channel_test format_key_card: {_e}')
        text = f"🎁 <code>{username}</code>"
        kb_ch_test = {'inline_keyboard': [[{'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]]}
    # Инфа о канале — только для админа
    _is_adm_local = str(user_id) == str(admin_id)
    if _is_adm_local:
        try:
            channels = get_channels()
            ch_name = channels[0].lstrip('@') if channels else 'ArsenVipKeys'
            from datetime import datetime
            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            text += f"\n\n✅ Ключ получен с канала @{ch_name}\n🕐 {now_str}"
        except Exception: pass
    
    # Убираем кнопку "Получить тест" из welcome-сообщения
    welcome_file = f"/etc/UDPCustom/welcome_msgs/{user_id}"
    if os.path.exists(welcome_file):
        try:
            with open(welcome_file) as f:
                w_id = int(f.read().strip())
            # Удаляем welcome-сообщение полностью
            tg_request(token, 'deleteMessage', {
                'chat_id': user_id,
                'message_id': w_id
            })
            os.remove(welcome_file)
        except: pass
    smart_send(token, user_id, text, reply_markup=kb_ch_test, parse_mode='HTML')
    # Авто-отправка .dark файла (если конфиг зашифрован)
    try:
        if dt_url and dt_url.startswith('darktunnel://'):
            from bot_modules.cabinet import send_dark_files_all_nodes as _sdf
            _sdf(cfg, user_id, user_id, username)
    except Exception as _e:
        log.error(f"channel_test send_dark_file: {_e}")
    
    # Уведомляем админа — только если это НЕ админ
    if admin_id:
        from datetime import datetime
        # Реальный канал-источник (из ?start=ch_<channel>)
        try:
            from bot_modules import db as _dbsrc2
            _real_ch = _dbsrc2.get_user_source_channel(user_id)
        except Exception:
            _real_ch = None
        if not _real_ch:
            _chs_fb = get_channels()
            _real_ch = _chs_fb[0].lstrip('@') if _chs_fb else 'ArsenVipKeys'
        ch_name = _real_ch
        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        try:
            _ch2 = tg_request(token, 'getChat', {'chat_id': user_id})
            _un2 = (_ch2 or {}).get('result', {}).get('username', '') or ''
            _un2 = ('@' + _un2) if _un2 else '—'
        except Exception:
            _un2 = '—'
        admin_msg = (
            f"🎁 <b>ТЕСТ из канала @{ch_name} — НОВАЯ ВЫДАЧА</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Юзер: {first_name or '—'}\n"
            f"📧 TG: {_un2}\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"🔑 Ключ: <code>{username}</code>\n"
            f"⏰  {now_str}"
        )
        notify_log(cfg, admin_msg)
    
    log.info(f"Выдан тест из канала: {username} (user_id={user_id})")




def handle_help(cfg, chat_id):
    """Открывает раздел Помощи (тот же, что из кабинета)."""
    try:
        from bot_modules.cabinet import show_help_back
        show_help_back(cfg, chat_id, 0)
    except Exception as e:
        log.error(f"handle_help: {e}")
        send_message(cfg['BOT_TOKEN'], chat_id, "❌ Ошибка открытия помощи")





def handle_unban(cfg, chat_id, user_id, args):
    token = cfg['BOT_TOKEN']
    admin_id = cfg.get('ADMIN_ID', '')
    if not is_admin(cfg, user_id):
        return
    if not args:
        send_message(token, chat_id, "❌ Формат: /unban 1234567890")
        return
    target = args.strip().split()[0]
    if not os.path.exists(BLACKLIST):
        send_message(token, chat_id, "Список пуст")
        return
    with open(BLACKLIST) as f:
        lines = f.readlines()
    new_lines = [l for l in lines if l.strip() != target]
    if len(new_lines) == len(lines):
        send_message(token, chat_id, f"⚠️ {target} не в бане")
        return
    with open(BLACKLIST, 'w') as f:
        f.writelines(new_lines)
    send_message(token, chat_id, f"✅ Разбанен: <code>{target}</code>", parse_mode='HTML')
    log.info(f"UNBAN: {target} by admin")




def _get_all_domains():
    """Возвращает список (node_id, name, host, is_master). node_id=0 для мастера."""
    result = []
    try:
        d = open(DOMAIN_FILE).read().strip() if os.path.exists(DOMAIN_FILE) else '—'
    except Exception:
        d = '—'
    result.append((0, '👑 Мастер', d, 1))
    try:
        import sqlite3 as _sq
        con = _sq.connect('/etc/UDPCustom/vpn.db')
        rows = con.execute(
            "SELECT id, name, host, is_master FROM nodes WHERE is_active=1 AND is_master=0 ORDER BY id"
        ).fetchall()
        con.close()
        for r in rows:
            result.append((r[0], r[1], r[2] or '—', 0))
    except Exception as e:
        log.error(f"_get_all_domains: {e}")
    return result




def get_users_stats():
    """Возвращает список юзеров с инфой: (username, exp_ts, is_expired)"""
    users = []
    if not os.path.exists(USERS_DB): return users
    now = int(time.time())
    try:
        with open(USERS_DB) as f:
            for line in f:
                u = line.strip()
                if not u: continue
                ts_file = f"{EXPIRE_DIR}/{u}"
                exp_ts = 0
                if os.path.exists(ts_file):
                    try:
                        exp_ts = int(open(ts_file).read().strip())
                    except: pass
                is_expired = exp_ts > 0 and exp_ts < now
                users.append({'name': u, 'exp_ts': exp_ts, 'expired': is_expired})
    except: pass
    return users




def show_wd_servers(cfg, chat_id, user_id, msg_id=None):
    """Список 3 серверов WhiteDNS."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    servers = _wd_read_servers()
    names = ['🇩🇪 Германия', '🇫🇮 Финляндия', '🇫🇷 Франция', '🇳🇱 Нидерланды']
    txt = ['🌐 <b>СЕРВЕРЫ WHITEDNS</b>', '━━━━━━━━━━━━━━━━━━━━', '']
    for i, name in enumerate(names):
        if servers[i]:
            txt.append(name + ' — ✅  настроено')
        else:
            txt.append(name + ' — ❌  пусто')
        txt.append('')
    txt.append('━━━━━━━━━━━━━━━━━━━━')
    txt.append('Нажми на сервер, чтобы отредактировать.')
    text = NL.join(txt)
    kb = {'inline_keyboard': [
        [{'text': '🇩🇪 Германия', 'callback_data': 'wd_srv_edit_0'},
         {'text': '🇫🇮 Финляндия', 'callback_data': 'wd_srv_edit_1'}],
        [{'text': '🇫🇷 Франция', 'callback_data': 'wd_srv_edit_2'},
         {'text': '🇳🇱 Нидерланды', 'callback_data': 'wd_srv_edit_3'}],
        [{'text': '⬅️ Назад', 'callback_data': 'adm_whitedns'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})



def show_payload_edit(cfg, chat_id, user_id, msg_id=None):
    """Экран редактирования payload."""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    text = NL.join([
        '✏️ <b>РЕДАКТИРОВАНИЕ PAYLOAD</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        'Отправь новый payload сообщением.',
        '',
        'Или отправь <code>-</code> чтобы очистить.'
    ])
    kb = {'inline_keyboard': [
        [{'text': '⬅️ Назад', 'callback_data': 'manage_payload'}]
    ]}
    if msg_id:
        tg_request(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        tg_request(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML'})




def main():
    cfg = load_config()
    if not cfg.get('BOT_TOKEN'):
        log.error("BOT_TOKEN не задан"); sys.exit(1)
    # Команды для ВСЕХ юзеров
    # setMyCommands отключен, чтобы убрать синюю кнопку Меню
    pass
    
    # Команды ТОЛЬКО для админа (scope: chat)
    admin_id = cfg.get('ADMIN_ID', '')
    # setMyCommands для админа также отключен, чтобы убрать кнопку Меню
    pass
    
    # Запускаем автопостинг
    start_autopost_thread(cfg['BOT_TOKEN'], {})
    log.info("Autopost поток запущен")
    
    log.info("━━━ VPN Telegram Bot запущен ━━━")
    log.info(f"Token: ...{cfg['BOT_TOKEN'][-8:]}")
    tg_request(cfg['BOT_TOKEN'], 'deleteWebhook')
    offset = 0
    while True:
        try:
            updates = tg_request(cfg['BOT_TOKEN'], 'getUpdates', {'offset': offset, 'timeout': 30, 'allowed_updates': ['message', 'callback_query', 'channel_post']})
            if not updates or not updates.get('ok'): __import__('time').sleep(3); continue
            for upd in updates.get('result', []):
                offset = upd['update_id'] + 1
                
                # Обработка постов в канале
                if 'channel_post' in upd:
                    process_channel_post(cfg, upd['channel_post'])
                    continue
                
                # Команда /reactions
                if 'message' in upd and upd['message'].get('text') == '/reactions':
                    handle_reactions_menu(cfg, upd['message']['chat']['id'], upd['message']['from']['id'])
                    continue
                
                # === ЗАЩИТА ОТ ГРУПП И КАНАЛОВ ===
                _chat_type = None
                if 'message' in upd and 'chat' in upd['message']:
                    _chat_type = upd['message']['chat'].get('type')
                elif 'callback_query' in upd and 'message' in upd['callback_query'] and 'chat' in upd['callback_query']['message']:
                    _chat_type = upd['callback_query']['message']['chat'].get('type')
                
                if _chat_type and _chat_type != 'private':
                    continue
                # =================================

                # === Telegram Stars: pre_checkout ===
                if 'pre_checkout_query' in upd:
                    _pcq = upd['pre_checkout_query']
                    tg_request(cfg['BOT_TOKEN'], 'answerPreCheckoutQuery', {
                        'pre_checkout_query_id': _pcq['id'],
                        'ok': True
                    })
                    log.info(f'Pre-checkout OK for {_pcq["from"]["id"]}')
                    continue

                # === Telegram Stars: successful_payment ===
                if 'message' in upd and 'successful_payment' in upd['message']:
                    _sp = upd['message']['successful_payment']
                    _sp_user = upd['message']['from']['id']
                    _sp_stars = _sp['total_amount']
                    _sp_payload = _sp.get('invoice_payload', '')
                    try:
                        from bot_modules import db as _dbs
                        # Читаем pending stars_invoice
                        _pend = _dbs.get_pending(_sp_user) or ''
                        _amt = 0.0
                        if _pend.startswith('stars_invoice:'):
                            _p = _pend.split(':')
                            _amt = float(_p[1])
                        _dbs.clear_pending(_sp_user)
                        if _amt > 0:
                            # Проверяем бонус к пополнению
                            _bonus = _dbs.get_topup_bonus(_sp_user)
                            _bonus_add = 0.0
                            if _bonus:
                                try:
                                    _bonus_add = _amt * float(_bonus.get('percent') or 0) / 100.0
                                except Exception:
                                    _bonus_add = 0.0
                            _total_add = _amt + _bonus_add
                            _new_bal = _dbs.add_balance(_sp_user, _total_add, method='stars', meta={'stars': _sp_stars, 'payload': _sp_payload, 'bonus': _bonus_add})
                            if _bonus:
                                try:
                                    _dbs.mark_bonus_used(_sp_user)
                                except Exception:
                                    pass
                            NLsp = chr(10)
                            _ok_lines = [
                                '✅  <b>ПЛАТЁЖ ПОЛУЧЕН</b>',
                                '━━━━━━━━━━━━━━━━━━━━',
                                '',
                                f'💵 Зачислено: <b>{_amt:.2f} USDT</b>'
                            ]
                            if _bonus_add > 0:
                                _ok_lines.append(f'🎁 Бонус +50%: <b>+{_bonus_add:.2f} USDT</b>')
                                _ok_lines.append(f'💰 Итого: <b>{_total_add:.2f} USDT</b>')
                            _ok_lines.append(f'💼 Баланс: <b>{_new_bal:.2f} USDT</b>')
                            _ok = NLsp.join(_ok_lines)
                            send_message(cfg['BOT_TOKEN'], _sp_user, _ok)
                            # Уведомляем админа
                            _adm = cfg.get('ADMIN_ID', '')
                            if _adm:
                                try:
                                    _u = _dbs.get_user(_sp_user) or {}
                                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                                        'chat_id': _adm,
                                        'text': f'⭐ <b>STARS ОПЛАТА</b>' + chr(10) + chr(10) + f'👤 {_u.get("first_name") or "—"}' + chr(10) + f'🆔 <code>{_sp_user}</code>' + chr(10) + f'⭐ {_sp_stars} Stars' + chr(10) + f'💵 +{_amt:.2f} USDT',
                                        'parse_mode': 'HTML'
                                    })
                                except: pass
                                log.info(f'Stars topup: user={_sp_user} amt={_amt} stars={_sp_stars}')
                        else:
                            log.warning(f'Stars payment без pending: user={_sp_user} stars={_sp_stars}')
                    except Exception as _e:
                        log.error(f'Stars payment error: {_e}')
                    continue

                if 'callback_query' in upd:
                    cb = upd['callback_query']
                    cb_data = cb.get('data', '')
                    cb_user_id = cb['from']['id']
                    cb_first_name = cb['from'].get('first_name', '')
                    cb_chat_type = cb['message']['chat']['type']

                    # Кнопка из КАНАЛА → popup + выдача в личку
                    if cb_data == 'channel_test':
                        bot_me = tg_request(cfg['BOT_TOKEN'], 'getMe')
                        bot_username = bot_me.get('result', {}).get('username', 'ArsenDarkBot') if bot_me else 'ArsenDarkBot'
                        popup_text = '✅ Запрос принят!\n\n📱 Открой @' + bot_username + ' — там твой ключ или кнопка «Подписаться»'
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                            'callback_query_id': cb['id'],
                            'text': popup_text,
                            'show_alert': True,
                            'cache_time': 3
                        })
                        handle_channel_test(cfg, cb_user_id, cb_first_name)
                    # Админ-кнопки
                    elif cb_data == 'adm_main':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_admin_panel(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'adm_newpromo':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        PENDING_ACTIONS[cb_user_id] = 'newpromo'
                        NLx = chr(10)
                        instr = NLx.join([
                            '🎫 <b>СОЗДАНИЕ ПРОМОКОДА</b>',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '',
                            '📦 <b>Формат:</b>',
                            '<code>CODE ТИП N АКТИВАЦИЙ [ДАТА]</code>',
                            '',
                            'CODE — буквы/цифры, от 3 символов',
                            'ТИП — <b>days</b> или <b>balance</b>',
                            'N — сколько даёт',
                            'АКТИВАЦИЙ — сколько юзеров',
                            'ДАТА — необязательно (YYYY-MM-DD)',
                            '',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '📋 <b>Примеры:</b>',
                            '',
                            '🎁 <b>Промокод на дни:</b>',
                            '<code>WINTER days 3 100</code>',
                            '   → +3 дня к VIP, 100 активаций',
                            '',
                            '💰 <b>Промокод на USDT:</b>',
                            '<code>BONUS balance 1 50</code>',
                            '   → +1 USDT на баланс, 50 активаций',
                            '',
                            '📅 <b>С датой окончания:</b>',
                            '<code>SUMMER days 7 50 2026-12-31</code>',
                            '',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '⚠️ Регистр букв важен!',
                            '',
                            'Отправь ответ на это сообщение 👇'
                        ])
                        smart_send(cfg['BOT_TOKEN'], cb['message']['chat']['id'], instr, reply_markup={'force_reply': True, 'selective': True}, parse_mode='HTML')
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': '<i>Передумал? Жми кнопку ниже</i>',
                            'parse_mode': 'HTML',
                            'reply_markup': {'inline_keyboard': [
                                [{'text': '⬅️ Отмена', 'callback_data': 'adm_main'}]
                            ]}
                        })
                    elif cb_data.startswith('promo_pub:'):
                        _code = cb_data.split(':', 1)[1]
                        _do_promo_post_start(cfg, cb, _code)
                        continue
                    elif cb_data.startswith('promo_send:'):
                        _parts = cb_data.split(':')
                        _code = _parts[1]
                        _idx = int(_parts[2]) if len(_parts) > 2 else 0
                        _do_promo_publish(cfg, cb, _code, _idx)
                        continue
                    elif cb_data == 'adm_promo_list':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_promo_list(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data.startswith('adm_promo_del:'):
                        code = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        NLx = chr(10)
                        text = NLx.join([
                            '🗑 <b>УДАЛИТЬ ПРОМОКОД ' + code + '?</b>',
                            '',
                            'Действие необратимо.'
                        ])
                        kb = {'inline_keyboard': [
                            [{'text': '✅ Да, удалить', 'callback_data': 'adm_promo_delok:' + code}],
                            [{'text': '⬅️ Отмена', 'callback_data': 'adm_promo_list'}]
                        ]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                            'chat_id': cb['message']['chat']['id'],
                            'message_id': cb['message']['message_id'],
                            'text': text,
                            'parse_mode': 'HTML',
                            'reply_markup': kb
                        })
                    elif cb_data.startswith('adm_promo_delok:'):
                        code = cb_data.split(':', 1)[1]
                        try:
                            from bot_modules import db as _db
                            _db.execute('DELETE FROM promo_codes WHERE code=?', (code,))
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '✅ ' + code + ' удалён'
                            })
                        except Exception as e:
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '❌ Ошибка: ' + str(e)
                            })
                        show_promo_list(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data.startswith('broadcast_send:'):
                        try:
                            _parts = cb_data.split(':')
                            bid = int(_parts[1])
                            _tgt = _parts[2] if len(_parts) > 2 else 'all'
                        except:
                            bid = 0
                            _tgt = 'all'
                        _do_broadcast_send(cfg, cb, bid, _tgt)
                    elif cb_data == 'adm_reactions_menu':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_reactions_menu(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data.startswith('adm_react_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        if cb_data == 'adm_react_toggle':
                            enabled = "1"
                            try:
                                with open('/etc/UDPCustom/reactions.conf') as f:
                                    for l in f:
                                        if l.startswith('ENABLED='): enabled = l.split('=')[1].strip()
                            except: pass
                            new_st = "0" if enabled == "1" else "1"
                            import subprocess
                            subprocess.run(['sed', '-i', f's/^ENABLED=.*/ENABLED={new_st}/', '/etc/UDPCustom/reactions.conf'])
                            handle_reactions_menu(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        elif cb_data == 'adm_react_mode':
                            mode = "FIXED"
                            try:
                                with open('/etc/UDPCustom/reactions.conf') as f:
                                    for l in f:
                                        if l.startswith('MODE='): mode = l.split('=')[1].strip()
                            except: pass
                            new_mode = "RANDOM" if mode == "FIXED" else "FIXED"
                            import subprocess
                            subprocess.run(['sed', '-i', f's/^MODE=.*/MODE={new_mode}/', '/etc/UDPCustom/reactions.conf'])
                            subprocess.run(['bash', '-c', f"grep -q '^MODE=' /etc/UDPCustom/reactions.conf || echo 'MODE={new_mode}' >> /etc/UDPCustom/reactions.conf"])
                            handle_reactions_menu(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        elif cb_data.startswith('adm_react_emoji:'):
                            emj = cb_data.split(':')[1]
                            import subprocess
                            subprocess.run(['sed', '-i', f's/^EMOJI=.*/EMOJI={emj}/', '/etc/UDPCustom/reactions.conf'])
                            handle_reactions_menu(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'adm_cascade':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        import sys as _sys
                        if '/usr/local/sbin' not in _sys.path: _sys.path.insert(0, '/usr/local/sbin')
                        import cascade_manager as _cm
                        c_cfg, c_rows = _cm.status_all()
                        sub_u = c_cfg.get('sub_url') or 'не задана'
                        short_u = (sub_u[:34] + '...') if len(sub_u) > 37 else sub_u
                        lines = [
                            "🔀 <b>УПРАВЛЕНИЕ КАСКАДОМ (VLESS leastLoad)</b>",
                            "━━━━━━━━━━━━━━━━━━━━",
                            f"🔗 <b>Подписка:</b> <code>{short_u}</code>",
                            f"⚡ <b>Режим:</b> SSH WS + Trojan WS → Топ-{c_cfg.get('top_n', 12)}",
                            "",
                            "<b>Статус нод:</b>"
                        ]
                        kb_rows = []
                        _cc_flags = {
                            "DE": "🇩🇪 DE", "FI": "🇫🇮 FI", "NL": "🇳🇱 NL",
                            "PL": "🇵🇱 PL", "GB": "🇬🇧 GB", "US": "🇺🇸 US",
                            "FR": "🇫🇷 FR", "SE": "🇸🇪 SE", "LV": "🇱🇻 LV", "EE": "🇪🇪 EE"
                        }
                        for r in c_rows:
                            clean_name = r['name'].replace('_', ' ').strip()
                            if r['cascade']:
                                raw_loc = str(r.get('active_out') or 'auto').upper()
                                loc_badge = _cc_flags.get(raw_loc, raw_loc)
                                lines.append(f"🟢 <b>{clean_name}</b> — пул: <b>{r['pool']}</b>, локация: <b>{loc_badge}</b>")
                                kb_rows.append([{'text': f"🔴 Выключить: {clean_name}", 'callback_data': f"adm_casc_off:{r['ip']}"}])
                            else:
                                st_ico = "⚪" if r['online'] else "🔸"
                                lines.append(f"{st_ico} <b>{clean_name}</b> — прямой выход")
                                kb_rows.append([{'text': f"🚀 Включить: {clean_name}", 'callback_data': f"adm_casc_on:{r['ip']}"}])
                        kb_rows.append([
                            {'text': '🔗 Ссылка подписки', 'callback_data': 'adm_casc_url'},
                            {'text': '🔄 Обновить пул', 'callback_data': 'adm_casc_sync'}
                        ])
                        kb_rows.append([{'text': '⬅️ Назад', 'callback_data': 'adm_main'}])
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                            'chat_id': cb['message']['chat']['id'],
                            'message_id': cb['message']['message_id'],
                            'text': "\n".join(lines),
                            'parse_mode': 'HTML',
                            'reply_markup': {'inline_keyboard': kb_rows}
                        })
                        continue

                    elif cb_data.startswith('adm_casc_on:'):
                        _tip = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Настраиваю {_tip}...'})
                        send_message(cfg['BOT_TOKEN'], cb['message']['chat']['id'], f"⏳ <b>Настраиваю каскад на {_tip}...</b>\nПроверка ключей и запуск балансировщика займёт 10–20 секунд.", parse_mode='HTML')
                        import threading as _th, sys as _sys
                        def _w_on(_chat, _ip):
                            try:
                                if '/usr/local/sbin' not in _sys.path: _sys.path.insert(0, '/usr/local/sbin')
                                import cascade_manager as _cm
                                _, msg = _cm.enable_node(_ip)
                                send_message(cfg['BOT_TOKEN'], _chat, msg, parse_mode='HTML')
                            except Exception as _e:
                                send_message(cfg['BOT_TOKEN'], _chat, f"❌ Сбой задачи для {_ip}: {_e}")
                        _th.Thread(target=_w_on, args=(cb['message']['chat']['id'], _tip), daemon=True).start()
                        continue

                    elif cb_data.startswith('adm_casc_off:'):
                        _tip = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Отключаю {_tip}...'})
                        import sys as _sys
                        if '/usr/local/sbin' not in _sys.path: _sys.path.insert(0, '/usr/local/sbin')
                        import cascade_manager as _cm
                        _, msg = _cm.disable_node(_tip)
                        send_message(cfg['BOT_TOKEN'], cb['message']['chat']['id'], msg, parse_mode='HTML')
                        continue

                    elif cb_data == 'adm_casc_sync':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': 'Обновляю пул...'})
                        send_message(cfg['BOT_TOKEN'], cb['message']['chat']['id'], "🔄 <b>Обновляю пул VLESS-серверов на всех активных нодах...</b>", parse_mode='HTML')
                        import threading as _th, sys as _sys
                        def _w_sync(_chat):
                            try:
                                if '/usr/local/sbin' not in _sys.path: _sys.path.insert(0, '/usr/local/sbin')
                                import cascade_manager as _cm
                                res = _cm.sync_all()
                                send_message(cfg['BOT_TOKEN'], _chat, f"📊 <b>Результат обновления каскада:</b>\n\n{res}", parse_mode='HTML')
                            except Exception as _e:
                                send_message(cfg['BOT_TOKEN'], _chat, f"❌ Сбой обновления пула: {_e}")
                        _th.Thread(target=_w_sync, args=(cb['message']['chat']['id'],), daemon=True).start()
                        continue

                    elif cb_data == 'adm_casc_url':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        from bot_modules import db as _db
                        _db.set_pending(cb_user_id, 'cascade_set_url')
                        kb = {'inline_keyboard': [[{'text': '⬅️ Отмена', 'callback_data': 'adm_cascade'}]]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                            'chat_id': cb['message']['chat']['id'],
                            'message_id': cb['message']['message_id'],
                            'text': "🔗 <b>Отправь новую ссылку на подписку с VLESS-ключами</b> (Google Drive или обычный URL подписки):",
                            'parse_mode': 'HTML',
                            'reply_markup': kb
                        })
                        continue

                    elif cb_data == 'adm_parser':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        NL = chr(10)
                        text = NL.join([
                            "🕷 <b>УПРАВЛЕНИЕ ПАРСЕРОМ</b>",
                            "━━━━━━━━━━━━━━━━━━━━",
                            "",
                            "Здесь ты можешь запустить сбор ключей",
                            "или добавить новый канал-донор.",
                        ])
                        kb = {'inline_keyboard': [
                            [{'text': '🚀 Запустить парсер сейчас', 'callback_data': 'adm_run_parser'}],
                            [{'text': '📢 Добавить канал', 'callback_data': 'adm_add_channel'}, {'text': '📋 Каналы', 'callback_data': 'adm_list_channels'}],
                            [{'text': '➕ Добавить получателя', 'callback_data': 'adm_add_recipient'}, {'text': '👥 Получатели', 'callback_data': 'adm_list_recipients'}],
                            [{'text': '⬅️ Назад', 'callback_data': 'adm_main'}]
                        ]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {'chat_id': cb['message']['chat']['id'], 'message_id': cb['message']['message_id'], 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
                        continue

                    elif cb_data == 'adm_run_parser':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': 'Запускаю парсер...'})
                        import subprocess
                        subprocess.Popen(["/usr/bin/python3", "-u", "/root/process_keys.py"], cwd="/root", stdin=subprocess.DEVNULL, stdout=open("/var/log/vpn-parser.log", "a"), stderr=subprocess.STDOUT, start_new_session=True)
                        send_message(cfg['BOT_TOKEN'], cb['message']['chat']['id'], "🚀 <b>Парсер запущен в фоновом режиме!</b>\nКлючи придут тебе в личку в течение пары минут.")
                        continue

                    elif cb_data == 'adm_list_channels' or cb_data.startswith('adm_del_ch:'):
                        cf = '/etc/UDPCustom/donor_channels.txt'
                        chs = [l.strip() for l in open(cf, encoding='utf-8') if l.strip()] if os.path.exists(cf) else []
                        if cb_data.startswith('adm_del_ch:'):
                            idx = int(cb_data.split(':', 1)[1])
                            rem = chs.pop(idx) if 0 <= idx < len(chs) else ''
                            open(cf, 'w', encoding='utf-8').write(chr(10).join(chs) + (chr(10) if chs else ''))
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Удалён: {rem}'})
                        else:
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        NL = chr(10)
                        txt = f'📋 <b>Каналы-доноры ({len(chs)}):</b>' + NL + NL + ('Список пуст.' if not chs else ''.join(f'{i+1}. <code>{c}</code>' + NL for i, c in enumerate(chs)))
                        rows = [[{'text': f'❌ {c[:24]}', 'callback_data': f'adm_del_ch:{i}'}] for i, c in enumerate(chs)]
                        rows += [[{'text': '📢 Добавить канал', 'callback_data': 'adm_add_channel'}], [{'text': '⬅️ Назад', 'callback_data': 'adm_parser'}]]
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {'chat_id': cb['message']['chat']['id'], 'message_id': cb['message']['message_id'], 'text': txt, 'parse_mode': 'HTML', 'reply_markup': {'inline_keyboard': rows}})
                        continue

                    elif cb_data == 'adm_add_channel':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        from bot_modules import db as _db
                        _db.set_pending(cb_user_id, 'add_channel_parser')
                        kb = {'inline_keyboard': [[{'text': '⬅️ Отмена', 'callback_data': 'adm_parser'}]]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {'chat_id': cb['message']['chat']['id'], 'message_id': cb['message']['message_id'], 'text': 'Отправь мне ссылку на канал (например, <code>@channel_name</code> или <code>https://t.me/+invite</code>):', 'parse_mode': 'HTML', 'reply_markup': kb})
                        continue

                    elif cb_data == 'adm_list_recipients':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        rec_file = "/etc/UDPCustom/parser_recipients.txt"
                        recs = []
                        if os.path.exists(rec_file):
                            with open(rec_file, 'r') as f:
                                recs = [line.strip() for line in f if line.strip()]
                        text = "👥 <b>Получатели ключей парсера:</b>\n\n"
                        rows = []
                        if not recs:
                            text += "Список пуст."
                        else:
                            for r_id in recs:
                                text += f"• <code>{r_id}</code>\n"
                                rows.append([{'text': f'❌ Удалить {r_id}', 'callback_data': f'adm_del_recipient:{r_id}'}])
                        rows.append([{'text': '➕ Добавить получателя', 'callback_data': 'adm_add_recipient'}])
                        rows.append([{'text': '⬅️ Назад', 'callback_data': 'adm_parser'}])
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {'chat_id': cb['message']['chat']['id'], 'message_id': cb['message']['message_id'], 'text': text, 'parse_mode': 'HTML', 'reply_markup': {'inline_keyboard': rows}})
                        continue

                    elif cb_data.startswith('adm_del_recipient:'):
                        del_id = cb_data.split(':', 1)[1].strip()
                        rec_file = "/etc/UDPCustom/parser_recipients.txt"
                        if os.path.exists(rec_file):
                            with open(rec_file, 'r') as f:
                                recs = [l.strip() for l in f if l.strip() and l.strip() != del_id]
                            with open(rec_file, 'w') as f:
                                f.write('\n'.join(recs) + ('\n' if recs else ''))
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Удалён: {del_id}'})
                        recs = []
                        if os.path.exists(rec_file):
                            with open(rec_file, 'r') as f:
                                recs = [line.strip() for line in f if line.strip()]
                        text = "👥 <b>Получатели ключей парсера:</b>\n\n"
                        rows = []
                        for r_id in recs:
                            text += f"• <code>{r_id}</code>\n"
                            rows.append([{'text': f'❌ Удалить {r_id}', 'callback_data': f'adm_del_recipient:{r_id}'}])
                        rows.append([{'text': '➕ Добавить получателя', 'callback_data': 'adm_add_recipient'}])
                        rows.append([{'text': '⬅️ Назад', 'callback_data': 'adm_parser'}])
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {'chat_id': cb['message']['chat']['id'], 'message_id': cb['message']['message_id'], 'text': text, 'parse_mode': 'HTML', 'reply_markup': {'inline_keyboard': rows}})
                        continue

                    elif cb_data == 'adm_add_recipient':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        from bot_modules import db as _db
                        _db.set_pending(cb_user_id, 'add_recipient_parser')
                        kb = {'inline_keyboard': [[{'text': '⬅️ Отмена', 'callback_data': 'adm_parser'}]]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {'chat_id': cb['message']['chat']['id'], 'message_id': cb['message']['message_id'], 'text': 'Отправь числовой <b>Telegram ID</b> нового получателя (например, <code>123456789</code>):\n\n<i>Важно: получатель должен хотя бы раз нажать /start в этом боте, иначе Telegram не даст отправить ему файлы.</i>', 'parse_mode': 'HTML', 'reply_markup': kb})
                        continue

                    elif cb_data == 'admin_stats':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_stats(cfg, cb['message']['chat']['id'], cb_user_id, 'main', cb['message']['message_id'])
                    elif cb_data == 'adm_admins':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        # Показываем список админов + инструкция
                        try:
                            from bot_modules.admin import get_admins
                            admins = get_admins()
                        except:
                            admins = [str(cfg.get('ADMIN_ID', ''))]
                        NLx = chr(10)
                        lines = [
                            "👑 <b>АДМИНЫ</b>",
                            "━━━━━━━━━━━━━━━━━━━━",
                            ""
                        ]
                        for i, a in enumerate(admins, 1):
                            marker = " ⭐ (вы)" if str(a) == str(cb_user_id) else ""
                            # Получаем имя через getChat
                            name_info = ""
                            try:
                                r = tg_request(cfg['BOT_TOKEN'], 'getChat', {'chat_id': int(a)})
                                if r and r.get('ok'):
                                    res = r.get('result', {})
                                    fname = res.get('first_name', '') or ''
                                    lname = res.get('last_name', '') or ''
                                    uname = res.get('username', '') or ''
                                    full_name = (fname + ' ' + lname).strip()
                                    if uname:
                                        name_info = f" · @{uname}"
                                    elif full_name:
                                        name_info = f" · {full_name}"
                            except: pass
                            lines.append(f"<b>{i}.</b> <code>{a}</code>{name_info}{marker}")
                        lines.append("")
                        lines.append("━━━━━━━━━━━━━━━━━━━━")
                        lines.append("➕ <b>Добавить:</b>")
                        lines.append("<code>/addadmin 123456789</code>")
                        lines.append("")
                        lines.append("➖ <b>Удалить:</b>")
                        lines.append("<code>/deladmin 123456789</code>")
                        lines.append("")
                        lines.append("📌 <b>Как узнать ID:</b>")
                        lines.append("• Перешли сообщение юзера в @idbot")
                        lines.append("• Или пусть откроет @userinfobot")
                        kb = {'inline_keyboard': [
                            [{'text': '🔄 Обновить', 'callback_data': 'adm_admins'}],
                            [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                        ]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                            'chat_id': cb['message']['chat']['id'],
                            'message_id': cb['message']['message_id'],
                            'text': NLx.join(lines),
                            'parse_mode': 'HTML',
                            'reply_markup': kb
                        })
                    elif cb_data == 'adm_edit_texts':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_edit_texts_menu(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_edit_txt:'):
                        _key = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_edit_text_file(cfg, cb['message']['chat']['id'], cb_user_id, _key, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_edit_go:'):
                        _key = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        if _key in EDIT_FILES:
                            _info = EDIT_FILES[_key]
                            PENDING_ACTIONS[cb_user_id] = 'edit_text:' + _key
                            NLx = chr(10)
                            _instr = NLx.join([
                                '📝 <b>РЕДАКТИРОВАНИЕ: ' + _info['name'] + '</b>',
                                '━━━━━━━━━━━━━━━━━━━━',
                                '',
                                '📁 Файл: <code>' + _info['file'] + '</code>',
                                '💡 Плейсхолдеры: <code>' + _info['ph'] + '</code>',
                                '',
                                '⚠️ Текущее содержимое будет <b>полностью заменено</b>.',
                                '',
                                '✏️ Отправь новый текст ответом на это сообщение 👇'
                            ])
                            tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                                'chat_id': cb['message']['chat']['id'],
                                'text': _instr,
                                'parse_mode': 'HTML',
                                'reply_markup': {'force_reply': True, 'selective': True}
                            })
                        continue
                    elif cb_data == 'adm_broadcast':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        kb = {'inline_keyboard': [
                            [{'text': '👥 Всем', 'callback_data': 'broadcast_target_all'}],
                            [{'text': '💎 Только VIP', 'callback_data': 'broadcast_target_vip'}],
                            [{'text': '💰 Только с балансом', 'callback_data': 'broadcast_target_balance'}],
                            [{'text': '⬅️ Отмена', 'callback_data': 'adm_main'}]
                        ]}
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': '📨 <b>РАССЫЛКА</b>\n\n<b>Кому отправить?</b>',
                            'parse_mode': 'HTML',
                            'reply_markup': kb
                        })
                        continue
                    elif cb_data.startswith('broadcast_target_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        _tgt = cb_data.replace('broadcast_target_', '')
                        PENDING_ACTIONS[cb_user_id] = f'broadcast_text:{_tgt}'
                        NLx = chr(10)
                        _tn = "Всем" if _tgt == 'all' else "VIP" if _tgt == 'vip' else "С балансом"
                        instr = NLx.join([
                            f'📨 <b>РАССЫЛКА ({_tn})</b>',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '',
                            'Отправь текст:',
                            '',
                            '📝 <b>Поддерживается HTML:</b>',
                            '• <b>жирный</b>',
                            '• <i>курсив</i>',
                            '• <code>моноширинный</code>',
                            '• <a href="url">ссылка</a>',
                            '',
                            '⚠️ Перед отправкой покажу превью.',
                            '',
                            'Отправь ответ на это сообщение 👇'
                        ])
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': instr,
                            'parse_mode': 'HTML',
                            'reply_markup': {'force_reply': True, 'selective': True}
                        })
                        continue
                    elif cb_data == 'admin_addbalance':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        PENDING_ACTIONS[cb_user_id] = 'addbalance'
                        NLx = chr(10)
                        instr = NLx.join([
                            '💰 <b>НАЧИСЛЕНИЕ БАЛАНСА</b>',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '',
                            'Формат:',
                            '<code>ID СУММА [КОММЕНТАРИЙ]</code>',
                            '',
                            'ID — Telegram ID юзера',
                            'СУММА — USDT (можно с минусом для списания)',
                            'КОММЕНТАРИЙ — необязательно',
                            '',
                            'Примеры:',
                            '<code>1738878748 5</code>',
                            '<code>1738878748 -3 штраф</code>',
                            '<code>1738878748 10 бонус за активность</code>',
                            '',
                            'Отправь ответ на это сообщение 👇'
                        ])
                        smart_send(cfg['BOT_TOKEN'], cb['message']['chat']['id'], instr,
                                   reply_markup={'force_reply': True, 'selective': True},
                                   parse_mode='HTML')
                    elif cb_data.startswith('adm_react_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        if not is_admin(cfg, cb['from']['id']): return
                        if cb_data == 'adm_react_toggle':
                            enabled = "1"
                            try:
                                with open('/etc/UDPCustom/reactions.conf') as f:
                                    for line in f:
                                        if line.startswith('ENABLED='): enabled = line.split('=')[1].strip()
                            except: pass
                            new_st = "0" if enabled == "1" else "1"
                            import subprocess
                            subprocess.run(['sed', '-i', f's/^ENABLED=.*/ENABLED={new_st}/', '/etc/UDPCustom/reactions.conf'])
                            handle_reactions_menu(cfg, cb['message']['chat']['id'], cb['from']['id'], cb['message']['message_id'])
                        elif cb_data == 'adm_react_mode':
                            mode = "FIXED"
                            try:
                                with open('/etc/UDPCustom/reactions.conf') as f:
                                    for line in f:
                                        if line.startswith('MODE='): mode = line.split('=')[1].strip()
                            except: pass
                            new_mode = "RANDOM" if mode == "FIXED" else "FIXED"
                            import subprocess
                            subprocess.run(['sed', '-i', f's/^MODE=.*/MODE={new_mode}/', '/etc/UDPCustom/reactions.conf'])
                            subprocess.run(['bash', '-c', f"grep -q '^MODE=' /etc/UDPCustom/reactions.conf || echo 'MODE={new_mode}' >> /etc/UDPCustom/reactions.conf"])
                            handle_reactions_menu(cfg, cb['message']['chat']['id'], cb['from']['id'], cb['message']['message_id'])
                        elif cb_data.startswith('adm_react_emoji:'):
                            emj = cb_data.split(':')[1]
                            import subprocess
                            subprocess.run(['sed', '-i', f's/^EMOJI=.*/EMOJI={emj}/', '/etc/UDPCustom/reactions.conf'])
                            handle_reactions_menu(cfg, cb['message']['chat']['id'], cb['from']['id'], cb['message']['message_id'])
                        return

                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_stats(cfg, cb['message']['chat']['id'], cb_user_id, 'main', cb['message']['message_id'])
                    elif cb_data == 'admin_stats_keys':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_stats(cfg, cb['message']['chat']['id'], cb_user_id, 'main', cb['message']['message_id'])
                    elif cb_data == 'admin_stats_traffic':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_stats(cfg, cb['message']['chat']['id'], cb_user_id, 'traffic', cb['message']['message_id'])
                    elif cb_data == 'adm_udp_soon':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        _ut = ('🛡 <b>UDP Custom — скоро будет!</b>' + chr(10) + chr(10) +
                               '🚧 Раздел в разработке.')
                        _uk = {'inline_keyboard': [
                            [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                        ]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                            'chat_id': cb['message']['chat']['id'],
                            'message_id': cb['message']['message_id'],
                            'text': _ut, 'parse_mode': 'HTML', 'reply_markup': _uk
                        })
                    elif cb_data == 'adm_whitedns':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_adm_whitedns(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'wd_servers':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_wd_servers(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'wd_resolvers':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_wd_resolvers(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'wd_settings':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_wd_settings(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'wd_res_edit_all':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try: _db.set_pending(cb_user_id, 'wd_res_edit:0')
                        except: pass
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'], 
                            'text': '🌐 <b>ОТПРАВЬ НОВЫЙ СПИСОК IP</b>\n(каждый с новой строки. Старый список будет автоматически заменен)', 
                            'parse_mode': 'HTML', 
                            'reply_markup': {'force_reply': True, 'selective': True}
                        })
                    elif cb_data == 'wd_prof_edit_all':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try: _db.set_pending(cb_user_id, 'wd_prof_edit:0')
                        except: pass
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'], 
                            'text': '⚙️ <b>ОТПРАВЬ НОВЫЙ ТЕКСТ НАСТРОЕК</b>\n(Старые настройки будут автоматически заменены)', 
                            'parse_mode': 'HTML', 
                            'reply_markup': {'force_reply': True, 'selective': True}
                        })
                    elif cb_data == 'wd_profiles':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_wd_profiles(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'wd_stats':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_wd_stats(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'wd_manage_servers':
                        show_wd_manage_servers(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        continue
                    elif cb_data == 'wd_add_srv':
                        PENDING_ACTIONS[cb_user_id] = 'wd_add_name'
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': cb['message']['chat']['id'], 'text': 'Введи название нового сервера (например, 🇰🇿 Казахстан):', 'reply_markup': {'force_reply': True, 'selective': True}})
                        continue
                    elif cb_data.startswith('wd_edit_srv:'):
                        srv_name = cb_data.split(':', 1)[1]
                        PENDING_ACTIONS[cb_user_id] = f'wd_edit_name:{srv_name}'
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': cb['message']['chat']['id'], 'text': 'Введи новое название сервера:', 'reply_markup': {'force_reply': True, 'selective': True}})
                        continue
                    elif cb_data.startswith('wd_del_srv:'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🗑 Удалено'})
                        srv_name = cb_data.split(':', 1)[1]
                        servers = _wd_read_servers()
                        for i, s in enumerate(servers):
                            if s['name'] == srv_name:
                                servers.pop(i)
                                break
                        import sqlite3, time
                        for _attempt in range(5):
                            try:
                                db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=30.0)
                                db.execute('PRAGMA busy_timeout=30000')
                                db.execute('DELETE FROM whitedns_servers WHERE name=?', (srv_name,))
                                db.commit()
                                db.close()
                                break
                            except sqlite3.OperationalError as _e:
                                try:
                                    db.close()
                                except Exception:
                                    pass
                                if _attempt == 4:
                                    raise
                                time.sleep(0.5)
                        show_wd_manage_servers(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('wd_srv_edit_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            _idx = int(cb_data.rsplit('_', 1)[1])
                        except:
                            _idx = 0
                        try:
                            from bot_modules import db as _wddb
                            _db.set_pending(cb_user_id, 'wd_srv_edit:' + str(_idx))
                        except: pass
                        show_wd_server_edit(cfg, cb['message']['chat']['id'], cb_user_id, _idx, cb['message']['message_id'])
                    elif cb_data.startswith('wd_srv_clear_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🗑 Очищено'})
                        try:
                            _idx = int(cb_data.rsplit('_', 1)[1])
                        except:
                            _idx = 0
                        _servers = _wd_read_servers()
                        _servers[_idx] = ''
                        _wd_save_servers(_servers)
                        show_wd_server_edit(cfg, cb['message']['chat']['id'], cb_user_id, _idx, cb['message']['message_id'])
                    elif cb_data.startswith('wd_res_edit_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            _idx = int(cb_data.rsplit('_', 1)[1])
                        except:
                            _idx = 0
                        try:
                            from bot_modules import db as _wddb
                            _db.set_pending(cb_user_id, 'wd_res_edit:' + str(_idx))
                        except: pass
                        show_wd_resolver_edit(cfg, cb['message']['chat']['id'], cb_user_id, _idx, cb['message']['message_id'])
                    elif cb_data.startswith('wd_res_clear_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🗑 Очищено'})
                        try:
                            _idx = int(cb_data.rsplit('_', 1)[1])
                        except:
                            _idx = 0
                        try:
                            open(_wd_res_path(_idx), 'w').close()
                        except:
                            pass
                        show_wd_resolver_edit(cfg, cb['message']['chat']['id'], cb_user_id, _idx, cb['message']['message_id'])
                    elif cb_data in ('wd_prof_3g', 'wd_prof_wifi', 'wd_prof_adsl'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        _pidx = {'wd_prof_3g': 0, 'wd_prof_wifi': 1, 'wd_prof_adsl': 2}[cb_data]
                        try:
                            from bot_modules import db as _wddb
                            _db.set_pending(cb_user_id, 'wd_prof_edit:' + str(_pidx))
                        except: pass
                        show_wd_profile_edit(cfg, cb['message']['chat']['id'], cb_user_id, _pidx, cb['message']['message_id'])
                    elif cb_data.startswith('wd_prof_clear_'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🗑 Очищено'})
                        try:
                            _pidx = int(cb_data.rsplit('_', 1)[1])
                        except:
                            _pidx = 0
                        _wd_save_profile(_pidx, '')
                        show_wd_profile_edit(cfg, cb['message']['chat']['id'], cb_user_id, _pidx, cb['message']['message_id'])
                    elif cb_data == 'admin_banlist':
                        handle_banlist(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'admin_post':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        # Подменю управления постом
                        ap = load_autopost_config()
                        status = "🟢 Вкл" if ap.get('ENABLED') == '1' else "🔴 Выкл"
                        mode = ap.get('MODE', 'interval')
                        if mode == 'time':
                            mode_str = f"📅 {ap.get('TIMES', '—')}"
                        else:
                            mode_str = f"⏰ Каждые {ap.get('INTERVAL_HOURS', '12')}ч"
                        
                        # Вычисляем время следующего поста
                        import time
                        import datetime as _dt
                        _next_str = "—"
                        _now = time.time()
                        if ap.get('ENABLED') == '1':
                            if mode == 'interval':
                                _last = int(ap.get('LAST_POST', '0'))
                                _int_h = int(ap.get('INTERVAL_HOURS', '12'))
                                _next = _last + (_int_h * 3600)
                                if _next < _now: _next = _now # Если просрочен, выйдет сейчас
                                _next_str = _dt.datetime.fromtimestamp(_next).strftime('%d.%m в %H:%M')
                            elif mode == 'time':
                                _times = ap.get('TIMES', '')
                                if _times:
                                    _next_str = f"в {_times} (МСК)" # Просто показываем заданные слоты
                        
                        text = (
                            f"📢 <b>УПРАВЛЕНИЕ ПОСТОМ</b>\n"
                            f"━━━━━━━━━━━━━━━━━━━━\n\n"
                            f"Автопостинг: <b>{status}</b>\n"
                            f"Режим: <b>{mode_str}</b>\n"
                            f"⏳ Следующий пост: <b>{_next_str}</b>\n\n"
                            f"Выбери действие 👇"
                        )
                        keyboard = {'inline_keyboard': [
                            [{'text': '💎 Опубликовать VIP-пост', 'callback_data': 'post_now'}],
                            [{'text': '⚡ Опубликовать тест-пост', 'callback_data': 'post_test_now'}],
                            [{'text': '🔍 Запустить парсер', 'callback_data': 'run_parser_now'}],
                            [
                                {'text': '▶️ Включить', 'callback_data': 'autopost_on'},
                                {'text': '⏸️ Выключить', 'callback_data': 'autopost_off'}
                            ],
                            [
                                {'text': '⏰ Каждые 6ч', 'callback_data': 'autopost_6'},
                                {'text': '⏰ Каждые 12ч', 'callback_data': 'autopost_12'}
                            ],
                            [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                        ]}
                        smart_send(cfg['BOT_TOKEN'], cb['message']['chat']['id'], text, reply_markup=keyboard, parse_mode='HTML')
                    elif cb_data == 'post_now':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '💎 Публикую VIP-пост...'})
                        post_to_channel(cfg, cb['message']['chat']['id'], cb_user_id)
                    elif cb_data == 'post_test_now':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '⚡ Запускаю тест-пост...'})
                        _chat_id = cb['message']['chat']['id']
                        def _bg_test_post(_cid=_chat_id, _tok=cfg['BOT_TOKEN']):
                            import subprocess as _sp
                            smart_send(_tok, _cid, "⏳ Проверяю скорость ключей из очереди и публикую тест-пост в каналы...", parse_mode='HTML')
                            res = _sp.run(["/usr/bin/python3", "/usr/local/bin/sponsor-dark-autopost.py"], capture_output=True, text=True)
                            out = (res.stdout or res.stderr or "Готово").strip()[-1500:]
                            smart_send(_tok, _cid, f"✅ <b>Тест-пост завершён:</b>\n<pre>{out}</pre>", parse_mode='HTML')
                        import threading as _th; _th.Thread(target=_bg_test_post, daemon=True).start()
                    elif cb_data == 'run_parser_now':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🔍 Запускаю парсер...'})
                        _chat_id = cb['message']['chat']['id']
                        def _bg_parser(_cid=_chat_id, _tok=cfg['BOT_TOKEN']):
                            import subprocess as _sp
                            smart_send(_tok, _cid, "⏳ Запущен парсер доноров. Свежие файлы придут в личку по завершении...", parse_mode='HTML')
                            res = _sp.run(["/usr/bin/python3", "/root/process_keys.py"], capture_output=True, text=True)
                            out = (res.stdout or res.stderr or "Готово").strip()[-1500:]
                            smart_send(_tok, _cid, f"✅ <b>Парсер завершил работу:</b>\n<pre>{out}</pre>", parse_mode='HTML')
                        import threading as _th; _th.Thread(target=_bg_parser, daemon=True).start()
                    elif cb_data == 'autopost_on':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '✅ Включено'})
                        handle_autopost(cfg, cb['message']['chat']['id'], cb_user_id, 'on')
                    elif cb_data == 'autopost_off':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '⏸️ Выключено'})
                        handle_autopost(cfg, cb['message']['chat']['id'], cb_user_id, 'off')
                    elif cb_data == 'autopost_6':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '⏰ 6 часов'})
                        handle_autopost(cfg, cb['message']['chat']['id'], cb_user_id, 'every 6')
                    elif cb_data == 'autopost_12':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '⏰ 12 часов'})
                        handle_autopost(cfg, cb['message']['chat']['id'], cb_user_id, 'every 12')
                    elif cb_data == 'autopost_time':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': "📅 <b>Отправь время через запятую:</b>\n\nПример: <code>/autopost time 10:00,22:00</code>",
                            'parse_mode': 'HTML'
                        })
                    elif cb_data == 'manage_services':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_services(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'manage_domains':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_manage_domains(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('manage_domain_edit:'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            _nid = int(cb_data.split(':', 1)[1])
                        except Exception:
                            _nid = 0
                        # Записываем pending для ввода нового домена
                        try:
                            from bot_modules import db as _dbpd
                            _dbpd.set_pending(cb_user_id, 'manage_domain_edit:' + str(_nid))
                        except Exception:
                            pass
                        show_domain_edit(cfg, cb['message']['chat']['id'], cb_user_id, _nid, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('domain_notify:'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            _nid = int(cb_data.split(':', 1)[1])
                        except Exception:
                            _nid = 0
                        show_domain_notify_preview(cfg, cb['message']['chat']['id'], cb_user_id, _nid, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('domain_notify_edit:'):
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            _parts = cb_data.split(':', 2)
                            _nid = int(_parts[1])
                            _bid = int(_parts[2])
                        except Exception:
                            _nid = 0
                            _bid = 0
                        # Pending: ввод текста для рассылки
                        try:
                            from bot_modules import db as _dbpe
                            _dbpe.set_pending(cb_user_id, f'domain_notify_edit:{_nid}:{_bid}')
                        except Exception:
                            pass
                        NLx = chr(10)
                        _instr = NLx.join([
                            '✏️ <b>РЕДАКТИРОВАНИЕ ТЕКСТА УВЕДОМЛЕНИЯ</b>',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '',
                            'Текущий текст:',
                            '<pre>' + _build_domain_notify_text(_nid)[:800] + '</pre>',
                            '',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '✏️ Отправь новый текст сообщением:'
                        ])
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': _instr,
                            'parse_mode': 'HTML'
                        })
                        continue
                    elif cb_data == 'manage_domain':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_domain(cfg, cb['message']['chat']['id'], cb_user_id)
                    elif cb_data == 'manage_proxies':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_proxies(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'manage_proxies_edit':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            from bot_modules import db as _dbpp
                            _dbpp.set_pending(cb_user_id, 'manage_proxies_edit')
                        except Exception:
                            pass
                        show_proxies_edit(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'manage_proxies_add':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            from bot_modules import db as _dbpp
                            _dbpp.set_pending(cb_user_id, 'manage_proxies_add')
                        except Exception:
                            pass
                        _NL = chr(10)
                        _add_txt = _NL.join([
                            '➕ <b>ДОБАВИТЬ ПРОКСИ</b>',
                            '━━━━━━━━━━━━━━━━━━━━',
                            'Отправьте один или несколько доменов / IP (каждый с новой строки).',
                            'Они будут добавлены к текущему списку без удаления старых.',
                        ])
                        _add_kb = {'inline_keyboard': [[{'text': '❌ Отмена', 'callback_data': 'manage_proxies'}]]}
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                            'chat_id': cb['message']['chat']['id'],
                            'message_id': cb['message']['message_id'],
                            'text': _add_txt, 'parse_mode': 'HTML', 'reply_markup': _add_kb
                        })
                    elif cb_data == 'manage_proxies_del':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        _cur_ips = [l.strip() for l in open(PROXIES_FILE) if l.strip()] if os.path.exists(PROXIES_FILE) else []
                        _del_rows = []
                        for _idx, _item in enumerate(_cur_ips):
                            _del_rows.append([{'text': f'❌ {_item}', 'callback_data': f'manage_proxies_rm_{_idx}'}])
                        _del_rows.append([{'text': '⬅️ Назад', 'callback_data': 'manage_proxies'}])
                        tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                            'chat_id': cb['message']['chat']['id'],
                            'message_id': cb['message']['message_id'],
                            'text': '🗑 <b>УДАЛЕНИЕ ПРОКСИ</b>\n━━━━━━━━━━━━━━━━━━━━\nНажмите на прокси, чтобы удалить его:',
                            'parse_mode': 'HTML',
                            'reply_markup': {'inline_keyboard': _del_rows}
                        })
                    elif cb_data.startswith('manage_proxies_rm_'):
                        try:
                            _rm_idx = int(cb_data.split('_')[-1])
                            _cur_ips = [l.strip() for l in open(PROXIES_FILE) if l.strip()] if os.path.exists(PROXIES_FILE) else []
                            if 0 <= _rm_idx < len(_cur_ips):
                                _removed = _cur_ips.pop(_rm_idx)
                                with open(PROXIES_FILE, 'w') as _f:
                                    _f.write(chr(10).join(_cur_ips) + (chr(10) if _cur_ips else ''))
                                _sync_proxies_to_db()
                                tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Удалено: {_removed}'})
                            else:
                                tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': 'Запись не найдена'})
                        except Exception as _e:
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Ошибка: {_e}'})
                        _cur_ips = [l.strip() for l in open(PROXIES_FILE) if l.strip()] if os.path.exists(PROXIES_FILE) else []
                        if _cur_ips:
                            _del_rows = [[{'text': f'❌ {_item}', 'callback_data': f'manage_proxies_rm_{_idx}'}] for _idx, _item in enumerate(_cur_ips)]
                            _del_rows.append([{'text': '⬅️ Назад', 'callback_data': 'manage_proxies'}])
                            tg_request(cfg['BOT_TOKEN'], 'editMessageText', {
                                'chat_id': cb['message']['chat']['id'],
                                'message_id': cb['message']['message_id'],
                                'text': '🗑 <b>УДАЛЕНИЕ ПРОКСИ</b>\n━━━━━━━━━━━━━━━━━━━━\nНажмите на прокси, чтобы удалить его:',
                                'parse_mode': 'HTML',
                                'reply_markup': {'inline_keyboard': _del_rows}
                            })
                        else:
                            handle_proxies(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'manage_payload':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_payload(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'manage_payload_edit':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            from bot_modules import db as _dbpl
                            _dbpl.set_pending(cb_user_id, 'manage_payload_edit')
                        except Exception:
                            pass
                        show_payload_edit(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'toggle_mode':
                        import sqlite3
                        _db_t = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
                        _cur_mode_row = _db_t.execute("SELECT value FROM settings WHERE key='MODE'").fetchone()
                        _cur_mode = _cur_mode_row[0] if _cur_mode_row else 'WS'
                        _new_mode = 'TLS' if _cur_mode == 'WS' else 'WS'
                        _db_t.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('MODE', ?)", (_new_mode,))
                        _db_t.commit()
                        _db_t.close()
                        
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                            'callback_query_id': cb['id'],
                            'text': f'✅ Режим изменен на {_new_mode}',
                            'show_alert': True
                        })
                        handle_services(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'restart_ws':
                        import subprocess as _sp
                        try:
                            _sp.run(['systemctl', 'restart', 'ws-proxy'], capture_output=True, timeout=10)
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '✅ ws-proxy перезапущен',
                                'show_alert': True
                            })
                        except Exception as e:
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': f'❌ Ошибка: {e}',
                                'show_alert': True
                            })
                    elif cb_data == 'admin_channels':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_channels(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                    elif cb_data == 'adm_ch_add':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_add_channel(cfg, cb['message']['chat']['id'], cb_user_id)
                        continue
                    elif cb_data == 'adm_ch_folder':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        _cur_f = ""
                        try:
                            import sqlite3 as _sqf
                            _c = _sqf.connect("/opt/happ-vpn/subscriptions.db", timeout=10.0)
                            _r = _c.execute("SELECT value FROM settings WHERE key='sponsor_folder_url'").fetchone()
                            _c.close()
                            _cur_f = (_r[0] if _r else "").strip()
                        except Exception:
                            pass
                        PENDING_ACTIONS[cb_user_id] = 'set_sponsor_folder'
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': f"📁 <b>ССЫЛКА НА ПАПКУ СПОНСОРОВ</b>\n━━━━━━━━━━━━━━━━━━━━\n\nТекущая: <code>{_cur_f or 'не задана'}</code>\n\nОтправь ответом новую ссылку <code>https://t.me/addlist/...</code> (или отправь <code>-</code>, чтобы отключить папку):",
                            'parse_mode': 'HTML',
                            'reply_markup': {'force_reply': True, 'selective': True}
                        })
                        continue
                    elif cb_data == 'adm_ch_del':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_delete_channels(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_ch_delok:'):
                        try:
                            _idx = int(cb_data.split(':', 1)[1])
                        except: _idx = 0
                        do_delete_channel(cfg, cb, _idx)
                        continue
                    elif cb_data == 'admin_manage':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                            'callback_query_id': cb['id']
                        })
                        manage_text = (
                            "⚙️ <b>Управление сервером</b>\n\n"
                            "<b>🔒 Прокси:</b>\n"
                            "<code>/proxies</code> — список\n"
                            "<code>/addproxy 1.2.3.4</code> — добавить\n"
                            "<code>/delproxy 2</code> — удалить №2\n\n"
                            "<b>🌐 Домен:</b>\n"
                            "<code>/domain</code> — показать\n"
                            "<code>/setdomain de.example.com</code> — изменить\n\n"
                            "<b>📦 Payload:</b>\n"
                            "<code>/payload</code> — показать\n"
                            "<code>/setpayload CONNECT ...</code> — изменить\n\n"
                            "<b>⚙️ Сервисы:</b>\n"
                            "<code>/services</code> — статус\n"
                            "<code>/restart ws-proxy</code> — перезапуск\n\n"
                            "<b>👥 Пользователи:</b>\n"
                            "<code>/users</code> — список\n"
                            "<code>/cleanup</code> — удалить истёкших\n\n"
                            "<b>🚫 Модерация:</b>\n"
                            "<code>/ban 123</code> | <code>/unban 123</code> | <code>/banlist</code>"
                        )
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': manage_text,
                            'parse_mode': 'HTML'
                        })
                    elif cb_data == 'mykey':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        handle_mykey(cfg, cb['message']['chat']['id'], cb_user_id)
                    elif cb_data.startswith('cab_key_delok:'):
                        key_name = cb_data.split(':', 1)[1]
                        _do_key_delete(cfg, cb, cb_user_id, key_name)
                        continue
                    elif cb_data == 'stars_pay':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        # Читаем pending stars_confirm
                        try:
                            from bot_modules import db as _dbs
                            _pend = _dbs.get_pending(cb_user_id) or ''
                        except: _pend = ''
                        if not _pend.startswith('stars_confirm:'):
                            send_message(cfg['BOT_TOKEN'], cb['message']['chat']['id'], '❌ Сессия истекла. Начни заново')
                            continue
                        try:
                            _parts = _pend.split(':')
                            _amt = float(_parts[1])
                            _stars = int(_parts[2])
                        except:
                            send_message(cfg['BOT_TOKEN'], cb['message']['chat']['id'], '❌ Ошибка сессии')
                            continue
                        # Отправляем счёт
                        import time as _t
                        _payload = f'stars_{cb_user_id}_{int(_t.time())}'
                        _prices = [{'label': f'Пополнение на {_amt:.2f} USDT', 'amount': _stars}]
                        _inv = tg_request(cfg['BOT_TOKEN'], 'sendInvoice', {
                            'chat_id': cb_user_id,
                            'title': 'Пополнение баланса',
                            'description': f'Пополнение на {_amt:.2f} USDT через Telegram Stars',
                            'payload': _payload,
                            'currency': 'XTR',
                            'prices': json.dumps(_prices),
                            'provider_token': ''
                        })
                        if _inv and _inv.get('ok'):
                            # Сохраняем в pending на случай перезапуска
                            try:
                                _dbs.set_pending(cb_user_id, f'stars_invoice:{_amt}:{_stars}:{_payload}')
                            except: pass
                            log.info(f'Stars invoice: user={cb_user_id} amt={_amt} stars={_stars}')
                        else:
                            _err = _inv.get('description', '?') if _inv else 'нет ответа'
                            send_message(cfg['BOT_TOKEN'], cb['message']['chat']['id'], f'❌ Ошибка счёта: {_err}')
                            log.error(f'Stars invoice error: {_err}')
                        continue
                    elif cb_data.startswith('vip_hwid_skip:'):
                        # Админ пропустил ввод HWID
                        try:
                            _parts_skip = cb_data.split(':', 2)
                            _tariff_skip = int(_parts_skip[1])
                        except:
                            _tariff_skip = 1
                        _name_skip = _parts_skip[2] if len(_parts_skip) > 2 else ""
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        try:
                            from bot_modules import db as _dbsk
                            _dbsk.clear_pending(cb_user_id)
                            _dbsk.set_pending(cb_user_id, f'vip_ready:{_tariff_skip}:{_name_skip}:')
                        except: pass
                        try:
                            from bot_modules.cabinet import show_vip_final_confirm as _svfc
                            _svfc(cfg, cb['message']['chat']['id'], cb_user_id, _tariff_skip, _name_skip)
                        except Exception as _e:
                            log.error(f"show_vip_final_confirm (skip): {_e}")
                        continue
                    elif cb_data.startswith('cab_key_extend:'):
                        _login = cb_data.split(':', 1)[1]
                        try:
                            from bot_modules.cabinet import show_extend_tariffs as _set
                            _set(cfg, cb['message']['chat']['id'], cb_user_id, _login, cb['message']['message_id'])
                        except Exception as _e:
                            log.error(f'cab_key_extend: {_e}')
                        continue
                    elif cb_data.startswith('cab_extend_pick:'):
                        _parts = cb_data.split(':')
                        _login = _parts[1]
                        try: _tid = int(_parts[2])
                        except: _tid = 1
                        try:
                            from bot_modules.cabinet import show_extend_confirm as _sec
                            _sec(cfg, cb['message']['chat']['id'], cb_user_id, _login, _tid, cb['message']['message_id'])
                        except Exception as _e:
                            log.error(f'cab_extend_pick: {_e}')
                        continue
                    elif cb_data.startswith('cab_extend_pay:'):
                        _parts = cb_data.split(':')
                        _login = _parts[1]
                        try: _tid = int(_parts[2])
                        except: _tid = 1
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '💎 Продлеваю...'})
                        try:
                            from bot_modules.cabinet import do_key_extend as _dke
                            _dke(cfg, cb['message']['chat']['id'], cb_user_id, _login, _tid, cb['message']['message_id'])
                        except Exception as _e:
                            log.error(f'cab_extend_pay: {_e}')
                        continue
                    elif cb_data.startswith('cab_vip_confirm:'):
                        # ПРОВЕРКА НА ОТСУТСТВИЕ @USERNAME
                        if not cb.get('from', {}).get('username'):
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '❌ Вам нужно установить @username в настройках Telegram, чтобы купить ключ!',
                                'show_alert': True
                            })
                            continue

                        try:
                            idx = int(cb_data.split(':', 1)[1])
                        except:
                            idx = 1
                        _do_vip_purchase(cfg, cb, cb_user_id, idx)
                        continue
                    elif cb_data.startswith('cab_'):
                        handle_cabinet_callback(cfg, cb_data, cb, cb_user_id, cb_first_name)
                        continue
                    elif cb_data == 'admin_newuser':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        instructions = (
                            "➕ <b>СОЗДАНИЕ ЮЗЕРА</b>\n"
                            "━━━━━━━━━━━━━━━━━━━━\n\n"
                            "Отправь команду одной строкой:\n\n"
                            "<code>/newuser логин пароль дни устройства ГБ</code>\n\n"
                            "<b>Пример:</b>\n"
                            "<code>/newuser test1 pass123 30 5 100</code>\n\n"
                            "<b>Параметры:</b>\n"
                            "  📱 Логин — 2-20 символов\n"
                            "  🔑 Пароль — любой\n"
                            "  ⏰ Дни — 0 = бессрочно\n"
                            "  📱 Устройства — число\n"
                            "  📊 ГБ — 0 = без лимита"
                        )
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': instructions,
                            'parse_mode': 'HTML'
                        })
                    elif cb_data == 'admin_cleanup':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                            'callback_query_id': cb['id'],
                            'text': '🗑️ Удаляем истёкших...',
                            'show_alert': False
                        })
                        handle_cleanup(cfg, cb['message']['chat']['id'], cb_user_id)
                    elif cb_data == 'adm_users_menu':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_users_menu(cfg, cb['message']['chat']['id'], cb_user_id, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_users_test:'):
                        _parts = cb_data.split(':')
                        try:
                            pg = int(_parts[1])
                        except: pg = 1
                        _show_all = (len(_parts) > 2 and _parts[2] == 'all')
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_users_test(cfg, cb['message']['chat']['id'], cb_user_id, pg, cb['message']['message_id'], show_all=_show_all)
                        continue
                    elif cb_data.startswith('adm_users_clients:'):
                        try:
                            _page = int(cb_data.split(':')[1])
                        except:
                            _page = 1
                        show_adm_users_clients(cfg, cb['message']['chat']['id'], cb_user_id, _page, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_client_view:'):
                        try:
                            _tid = int(cb_data.split(':')[1])
                        except:
                            continue
                        show_admin_client_profile(cfg, cb['message']['chat']['id'], cb_user_id, _tid, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_client_topup:'):
                        try:
                            _tid = int(cb_data.split(':')[1])
                        except:
                            continue
                        try:
                            from bot_modules import db as _dbt
                            _dbt.set_pending(cb_user_id, f'adm_topup:{_tid}')
                        except: pass
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': cb['message']['chat']['id'],
                            'text': f'💰 <b>Пополнение баланса</b> для ID <code>{_tid}</code>\n\nВведи сумму (можно с минусом) и комментарий:\n<code>10 бонус</code>\n<code>-5 штраф</code>',
                            'parse_mode': 'HTML'
                        })
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        continue
                    elif cb_data.startswith('adm_users_vip:'):
                        try:
                            pg = int(cb_data.split(':', 1)[1])
                        except: pg = 1
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_users_vip(cfg, cb['message']['chat']['id'], cb_user_id, pg, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_vip_key:'):
                        _login = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_admin_vip_key(cfg, cb['message']['chat']['id'], cb_user_id, _login, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_vip_unlock:'):
                        _login = cb_data.split(':', 1)[1]
                        try:
                            from bot_modules import db as _dbu
                            from bot_modules import cabinet as _cab
                            _dbu.set_vip_hwid_locked(_login, 0)
                            # Меняем пароль — старый конфиг перестанет работать
                            _new_pw = _cab.rotate_key_password(_login)
                            # Уведомление юзеру
                            try:
                                _k = _dbu.get_vip_key(_login) or {}
                                _tg = _k.get('tg_id')
                                if _tg:
                                    _umsg = (f"🔓 <b>Твой конфиг разблокирован</b>{chr(10)}"
                                             f"━━━━━━━━━━━━━━━━━━━━{chr(10)}"
                                             f"🔑 Ключ: <code>{_login}</code>{chr(10)}"
                                             f"🔐 Новый пароль: <code>{_new_pw or '?'}</code>{chr(10)}"
                                             f"{chr(10)}"
                                             f"⚠️ <b>Старый конфиг больше не работает!</b>{chr(10)}"
                                             f"Пересоздай: <b>Личный кабинет → Мои ключи → 🔄 Обновить</b>{chr(10)}"
                                             f"{chr(10)}"
                                             f"Теперь доступно до {_k.get('devices',1)} устройств.")
                                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': _tg, 'text': _umsg, 'parse_mode': 'HTML'})
                            except Exception: pass
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🔓 Открыто, пароль сменён', 'show_alert': False})
                        except Exception as e:
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Ошибка: {e}', 'show_alert': True})
                        show_admin_vip_key(cfg, cb['message']['chat']['id'], cb_user_id, _login, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_vip_lock:'):
                        _login = cb_data.split(':', 1)[1]
                        try:
                            from bot_modules import db as _dbu
                            from bot_modules import cabinet as _cab
                            _dbu.set_vip_hwid_locked(_login, 1)
                            _new_pw = _cab.rotate_key_password(_login)
                            try:
                                _k = _dbu.get_vip_key(_login) or {}
                                _tg = _k.get('tg_id')
                                if _tg:
                                    _umsg = (f"🔒 <b>Твой конфиг снова закрыт</b>{chr(10)}"
                                             f"━━━━━━━━━━━━━━━━━━━━{chr(10)}"
                                             f"🔑 Ключ: <code>{_login}</code>{chr(10)}"
                                             f"🔐 Новый пароль: <code>{_new_pw or '?'}</code>{chr(10)}"
                                             f"{chr(10)}"
                                             f"⚠️ <b>Старый конфиг больше не работает!</b>{chr(10)}"
                                             f"Пересоздай: <b>Личный кабинет → Мои ключи → 🔄 Обновить</b>{chr(10)}"
                                             f"{chr(10)}"
                                             f"Конфиг будет работать только на одном устройстве (с привязкой HWID).")
                                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': _tg, 'text': _umsg, 'parse_mode': 'HTML'})
                            except Exception: pass
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🔒 Закрыто, пароль сменён', 'show_alert': False})
                        except Exception as e:
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': f'Ошибка: {e}', 'show_alert': True})
                        show_admin_vip_key(cfg, cb['message']['chat']['id'], cb_user_id, _login, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_vip_del:'):
                        _login = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_admin_vip_del_confirm(cfg, cb['message']['chat']['id'], cb_user_id, _login, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_vip_delok:'):
                        _login = cb_data.split(':', 1)[1]
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '🗑 Удаляю...'})
                        _do_admin_vip_delete(cfg, cb['message']['chat']['id'], cb_user_id, _login, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('adm_users_tg:'):
                        try:
                            pg = int(cb_data.split(':', 1)[1])
                        except: pg = 1
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                        show_users_tg(cfg, cb['message']['chat']['id'], cb_user_id, pg, cb['message']['message_id'])
                        continue
                    elif cb_data.startswith('admin_users_'):
                        pg = cb_data.replace('admin_users_', '')
                        try: pg = int(pg)
                        except: pg = 1
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                            'callback_query_id': cb['id']
                        })
                        handle_users(cfg, cb['message']['chat']['id'], cb_user_id, pg, cb['message']['message_id'])
                    elif cb_data == 'noop':
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                            'callback_query_id': cb['id']
                        })
                    elif cb_data == 'check_username':
                        # Проверка @username после создания
                        if _has_username(cfg['BOT_TOKEN'], cb_user_id):
                            handle_start(cfg, cb['message']['chat']['id'], cb_user_id, cb_first_name)
                        else:
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '\u274C  @username не найден. Создай его в настройках Telegram.',
                                'show_alert': True
                            })
                        continue
                    # Юзер нажал "Я зашёл и поставил реакцию"
                    elif cb_data == 'check_verified':
                        channels = get_channels()
                        not_sub = []
                        for ch in channels:
                            if not check_subscription(cfg['BOT_TOKEN'], cb_user_id, ch):
                                not_sub.append(ch.lstrip('@'))
                        if not_sub:
                            # Показываем alert (popup) вместо нового сообщения
                            channels_list = ", ".join([f"@{ch}" for ch in not_sub])
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': f'❌ Ты ещё не подписался на: {channels_list}\n\nПодпишись и нажми кнопку ещё раз.',
                                'show_alert': True
                            })
                        else:
                            # Подписан — но verified НЕ ставим
                            # Verified ставится только через deep-link из поста
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '✅ Подписка есть! Теперь зайди в канал и нажми кнопку под постом.',
                                'show_alert': True
                            })
                            handle_start(cfg, cb['message']['chat']['id'], cb_user_id, cb_first_name, False)
                    # Пропустить HWID (только админ)
                    elif cb_data == 'test_hwid_skip':
                        if not is_admin(cfg, cb_user_id):
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '\u274C Только для админа',
                                'show_alert': True
                            })
                            continue
                        try:
                            from bot_modules import db as _tdbs
                            _tdbs.clear_pending(cb_user_id)
                        except: pass
                        handle_test(cfg, cb['message']['chat']['id'], cb_user_id, cb_first_name, cb['id'], hwid='')
                    # Кнопка из ЛИЧКИ → обычный /test
                    elif cb_data == 'get_test':
                        # ПРОВЕРКА НА ОТСУТСТВИЕ @USERNAME ДЛЯ ТЕСТА
                        if not cb.get('from', {}).get('username'):
                            tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {
                                'callback_query_id': cb['id'],
                                'text': '❌ Вам нужно установить @username в настройках Telegram, чтобы получить тестовый ключ!',
                                'show_alert': True
                            })
                            continue
                        handle_test(cfg, cb['message']['chat']['id'], cb_user_id, cb_first_name, cb['id'])
                    else:
                        tg_request(cfg['BOT_TOKEN'], 'answerCallbackQuery', {'callback_query_id': cb['id']})
                    continue
                if 'message' not in upd: continue
                msg = upd['message']; chat_id = msg['chat']['id']; user_id = msg['from']['id']; first_name = msg['from'].get('first_name','')
                text = msg.get('text','')

                # === PHOTO handler (чек пополнения) ===
                try:
                    from bot_modules import db as _dbp
                    _pend_ph = _dbp.get_pending(user_id)
                except: _pend_ph = None

                if 'photo' in msg:
                    if _pend_ph == 'topup_check':
                        _file_id = msg['photo'][-1]['file_id']
                        _dbp.set_pending(user_id, 'topup_amount:' + _file_id)
                        NLp = chr(10)
                        ask = NLp.join([
                            "✅ <b>ФОТО ПОЛУЧЕНО</b>",
                            "",
                            "━━━━━━━━━━━━━━━━━━━━",
                            "📝 <b>ШАГ 2/2</b>",
                            "━━━━━━━━━━━━━━━━━━━━",
                            "",
                            "Напиши сумму в <b>USDT</b>, которую",
                            "нужно зачислить на баланс.",
                            "",
                            "Например: <code>5</code> или <code>10.5</code>",
                            "",
                            "💡 Курс: 1 USDT ≈ 20 манат",
                            "Например, за 100 манат → ~5 USDT"
                        ])
                        send_message(cfg['BOT_TOKEN'], chat_id, ask, parse_mode='HTML')
                        continue
                    else:
                        NLp2 = chr(10)
                        hint = NLp2.join([
                            "⚠️ <b>Чтобы отправить чек:</b>",
                            "",
                            "1. /cabinet → 💰 Баланс",
                            "2. 💵 Пополнить → 💳 Ручное (TMCELL)",
                            "3. 📸 Отправить чек",
                            "",
                            "И тогда отправь фото 👇"
                        ])
                        send_message(cfg['BOT_TOKEN'], chat_id, hint, parse_mode='HTML')
                        continue

                if ('document' in msg or 'sticker' in msg) and _pend_ph == 'topup_check':
                    send_message(cfg['BOT_TOKEN'], chat_id,
                        "⚠️ Отправь именно <b>фото</b> (скриншот), не файл и не стикер.",
                        parse_mode='HTML')
                    continue
                
                # Обработка ввода промокода
                try:
                    from bot_modules import db as _db
                    pending = _db.get_pending(user_id)
                except: pending = None
                if pending and pending.startswith('manage_domain_edit:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    try:
                        _nid = int(pending.split(':', 1)[1])
                    except Exception:
                        _nid = 0
                    _new_dom = text.strip().replace('https://', '').replace('http://', '').split('/')[0].split(':')[0]
                    if not _new_dom or '.' not in _new_dom:
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': user_id,
                            'text': '❌  Неверный формат. Пример: <code>new.domain.com</code>',
                            'parse_mode': 'HTML'
                        })
                    else:
                        try:
                            _set_domain(_nid, _new_dom)
                            _domains = _get_all_domains()
                            _nm = '—'
                            for nid, nname, h, is_m in _domains:
                                if nid == _nid:
                                    _nm = nname
                                    break
                            NLx = chr(10)
                            _ok = NLx.join([
                                '✅  <b>ДОМЕН ИЗМЕНЁН</b>',
                                '━━━━━━━━━━━━━━━━━━━━',
                                '',
                                f'📍 {_nm}',
                                f'🌐 <code>{_new_dom}</code>',
                                '',
                                '⚠️ Клиентам нужно <b>пересоздать .dark</b>',
                                'для этого сервера.',
                            ])
                            _kb = {'inline_keyboard': [
                                [{'text': '📨 Уведомить клиентов', 'callback_data': f'domain_notify:{_nid}'}],
                                [{'text': '🌐 К списку доменов', 'callback_data': 'manage_domains'}],
                                [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                            ]}
                            tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                                'chat_id': user_id, 'text': _ok, 'parse_mode': 'HTML', 'reply_markup': _kb
                            })
                        except Exception as _e:
                            tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                                'chat_id': user_id, 'text': f'❌  Ошибка: {_e}', 'parse_mode': 'HTML'
                            })
                    continue
                if pending and pending.startswith('domain_notify_edit:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    try:
                        _parts = pending.split(':', 2)
                        _nid = int(_parts[1])
                        _bid = int(_parts[2])
                    except Exception:
                        _nid = 0
                        _bid = 0
                    try:
                        from bot_modules import db as _dbne
                        _dbne.update_broadcast(_bid, text=text)
                    except Exception as _e:
                        log.error(f'domain_notify_edit update: {_e}')
                    try:
                        total = len(_dbne.get_all_user_ids())
                        NLx = chr(10)
                        preview = NLx.join([
                            '📨 <b>УВЕДОМЛЕНИЕ О СМЕНЕ ДОМЕНА</b>',
                            '━━━━━━━━━━━━━━━━━━━━',
                            '',
                            text,
                            '',
                            '━━━━━━━━━━━━━━━━━━━━',
                            f'👥 Получателей: <b>{total}</b>',
                            'Подтверди отправку:'
                        ])
                        _kb = {'inline_keyboard': [
                            [{'text': '✅  Отправить', 'callback_data': f'broadcast_send:{_bid}'}],
                            [{'text': '✏️ Изменить', 'callback_data': f'domain_notify_edit:{_nid}:{_bid}'},
                             {'text': '❌  Отмена', 'callback_data': 'adm_main'}]
                        ]}
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': user_id, 'text': preview, 'parse_mode': 'HTML', 'reply_markup': _kb
                        })
                    except Exception as _e:
                        log.error(f'domain_notify_edit preview: {_e}')
                    continue
                if pending == 'manage_proxies_add' and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    _existing = [l.strip().lower() for l in open(PROXIES_FILE) if l.strip()] if os.path.exists(PROXIES_FILE) else []
                    _added = []
                    _skipped = []
                    for _ln in text.strip().splitlines():
                        _raw = _ln.strip().split()[0] if _ln.strip() else ''
                        _ip = _raw.lower().replace('https://', '').replace('http://', '').strip('/')
                        if _ip and '.' in _ip and all(c.isalnum() or c in '.-:' for c in _ip):
                            if _ip not in _existing:
                                _existing.append(_ip)
                                _added.append(_ip)
                            else:
                                _skipped.append(_ip)
                    _existing = sorted(set(_existing))
                    try:
                        with open(PROXIES_FILE, 'w') as _f:
                            _f.write(chr(10).join(_existing) + (chr(10) if _existing else ''))
                    except Exception as _e:
                        log.error(f'proxies_add: {_e}')
                    _sync_proxies_to_db()
                    NLx = chr(10)
                    _lines_msg = [
                        '✅  <b>ОБРАБОТКА ПРОКСИ</b>',
                        '━━━━━━━━━━━━━━━━━━━━',
                        f'➕ Добавлено новых: <b>{len(_added)}</b>',
                    ]
                    if _added:
                        _lines_msg.append('• ' + ', '.join(f'<code>{x}</code>' for x in _added))
                    if _skipped:
                        _lines_msg.append(f'⚠️ Уже были в списке: <b>{len(_skipped)}</b> (' + ', '.join(f'<code>{x}</code>' for x in _skipped) + ')')
                    _lines_msg.append(f'🔒 Всего в списке: <b>{len(_existing)}</b>')
                    _ok = NLx.join(_lines_msg)
                    _kb = {'inline_keyboard': [
                        [{'text': '🔒 К прокси', 'callback_data': 'manage_proxies'}],
                        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                    ]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                        'chat_id': user_id, 'text': _ok, 'parse_mode': 'HTML', 'reply_markup': _kb
                    })
                    continue
                if pending == 'manage_proxies_edit' and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    _txt = text.strip()
                    if _txt == '-':
                        try:
                            open(PROXIES_FILE, 'w').close()
                        except Exception:
                            pass
                    else:
                        # Извлекаем IP из строк
                        _lines = []
                        for _ln in _txt.splitlines():
                            _ip = _ln.strip().split()[0] if _ln.strip() else ''
                            if _ip and '.' in _ip and all(c.isalnum() or c in '.-:' for c in _ip):
                                _lines.append(_ip)
                        _lines = sorted(set(_lines))
                        try:
                            with open(PROXIES_FILE, 'w') as _f:
                                _f.write(chr(10).join(_lines) + (chr(10) if _lines else ''))
                        except Exception as _e:
                            log.error(f'proxies_edit: {_e}')
                    _sync_proxies_to_db()
                    NLx = chr(10)
                    _ok = NLx.join([
                        '✅  <b>ПРОКСИ СОХРАНЕНЫ</b>',
                        '━━━━━━━━━━━━━━━━━━━━',
                        f'🔒 Записей: <b>{len([l for l in open(PROXIES_FILE).read().splitlines() if l.strip()]) if os.path.exists(PROXIES_FILE) else 0}</b>',
                    ])
                    _kb = {'inline_keyboard': [
                        [{'text': '🔒 К прокси', 'callback_data': 'manage_proxies'}],
                        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                    ]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                        'chat_id': user_id, 'text': _ok, 'parse_mode': 'HTML', 'reply_markup': _kb
                    })
                    continue
                if pending == 'manage_payload_edit' and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    _txt = text.strip()
                    if _txt == '-':
                        _txt = ''
                    try:
                        with open(PAYLOAD_FILE, 'w') as _f:
                            _f.write(_txt + chr(10) if _txt else '')
                        import sqlite3 as _sq
                        _sdb = _sq.connect('/etc/UDPCustom/vpn.db', timeout=30.0)
                        _mrow = _sdb.execute("SELECT value FROM settings WHERE key='MODE'").fetchone()
                        _pkey = 'TLS_PAYLOAD' if (_mrow and _mrow[0] == 'TLS') else 'WS_PAYLOAD'
                        _sdb.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (_pkey, _txt))
                        _sdb.commit()
                        _sdb.close()
                    except Exception as _e:
                        log.error(f'payload_edit: {_e}')
                    NLx = chr(10)
                    _ok = NLx.join([
                        '✅  <b>PAYLOAD СОХРАНЁН</b>',
                        '━━━━━━━━━━━━━━━━━━━━',
                        f'📦 Символов: <b>{len(_txt)}</b>',
                    ])
                    _kb = {'inline_keyboard': [
                        [{'text': '📦 К payload', 'callback_data': 'manage_payload'}],
                        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                    ]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                        'chat_id': user_id, 'text': _ok, 'parse_mode': 'HTML', 'reply_markup': _kb
                    })
                    continue
                if pending and pending.startswith('wd_srv_edit:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    try:
                        _idx = int(pending.split(':', 1)[1])
                    except:
                        _idx = 0
                    _txt = text.strip()
                    _servers = _wd_read_servers()
                    if _txt == '-':
                        _servers[_idx] = ''
                    else:
                        _servers[_idx] = _txt
                    _wd_save_servers(_servers)
                    NLx = chr(10)
                    _ok_msg = NLx.join([
                        '✅ <b>Сохранено</b>',
                        '━━━━━━━━━━━━━━━━━━━━',
                        'Новое значение записано.',
                    ])
                    _kb = {'inline_keyboard': [
                        [{'text': '⬅️ К серверам', 'callback_data': 'wd_servers'}]
                    ]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                        'chat_id': user_id, 'text': _ok_msg, 'parse_mode': 'HTML', 'reply_markup': _kb
                    })
                    continue
                if pending and pending.startswith('wd_res_edit:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    try:
                        _idx = int(pending.split(':', 1)[1])
                    except:
                        _idx = 0
                    _txt = text.strip()
                    path = '/etc/UDPCustom/whitedns_resolvers.txt'
                    with open(path, 'w') as f:
                        f.write(_txt + chr(10) if _txt else '')
                    try:
                        import os as _os
                        _os.chmod(path, 0o600)
                    except: pass
                    # Удаляем сообщение пользователя (с гигантским списком)
                    try: 
                        tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception as e: 
                        print(f"Delete user msg error: {e}")
                        
                    # Удаляем старое превью, чтобы не засорять чат (если есть msg_id)
                    try:
                        import os as _os
                        _smart = f"/tmp/smart_{chat_id}"
                        if _os.path.exists(_smart):
                            _old_id = int(open(_smart).read().strip())
                            tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': _old_id})
                            _os.remove(_smart)
                    except: pass
                    
                    show_wd_resolvers(cfg, chat_id, user_id)
                    try:
                        from bot_modules.cabinet import get_main_reply_kb
                        _rkb = get_main_reply_kb(is_admin(cfg, user_id))
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': '👇 <b>Управление:</b>', 'reply_markup': _rkb, 'parse_mode': 'HTML'})
                    except Exception as e:
                        print(f"Error restoring kb: {e}")
                    continue
                if pending and pending.startswith('wd_prof_edit:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    try:
                        _pidx = int(pending.split(':', 1)[1])
                    except:
                        _pidx = 0
                    _txt = text.strip()
                    if _txt == '-':
                        _wd_save_profile(_pidx, '')
                    else:
                        _wd_save_profile(_pidx, _txt)
                    # Удаляем сообщение пользователя (с текстом настроек)
                    try: 
                        tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception as e: 
                        print(f"Delete user msg error: {e}")
                        
                    # Удаляем старое превью
                    try:
                        import os as _os
                        _smart = f"/tmp/smart_{chat_id}"
                        if _os.path.exists(_smart):
                            _old_id = int(open(_smart).read().strip())
                            tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': _old_id})
                            _os.remove(_smart)
                    except: pass
                    
                    show_wd_settings(cfg, chat_id, user_id)
                    try:
                        from bot_modules.cabinet import get_main_reply_kb
                        _rkb = get_main_reply_kb(is_admin(cfg, user_id))
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': '👇 <b>Управление:</b>', 'reply_markup': _rkb, 'parse_mode': 'HTML'})
                    except Exception as e:
                        print(f"Error restoring kb: {e}")
                    continue
                if pending and pending.startswith('adm_topup:'):
                    try:
                        _tid = int(pending.split(':')[1])
                        _db.clear_pending(user_id)
                        _parts = text.strip().split(maxsplit=1)
                        _amt = float(_parts[0].replace(',', '.'))
                        _comment = _parts[1] if len(_parts) > 1 else "Пополнение через профиль"
                        _new_bal = _db.add_balance(_tid, _amt, method='manual', meta={'comment': _comment, 'by_admin': user_id})
                        _sign = "+" if _amt >= 0 else ""
                        send_message(cfg['BOT_TOKEN'], chat_id, f"✅ Баланс ID <code>{_tid}</code> изменён на <b>{_sign}{_amt:.2f} USDT</b>.\n💰 Новый баланс: <b>{_new_bal:.2f} USDT</b>", parse_mode='HTML')
                        show_admin_client_profile(cfg, chat_id, user_id, _tid)
                    except Exception as e:
                        send_message(cfg['BOT_TOKEN'], chat_id, f"❌ Ошибка: {e}")
                    continue
                if pending and pending.startswith('vip_name:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    try:
                        tariff_idx = int(pending.split(':', 1)[1])
                    except:
                        tariff_idx = 1
                    # Валидация имени
                    ok, result = _validate_vip_name(text)
                    if not ok:
                        NLx = chr(10)
                        err_msg = NLx.join([
                            "❌ <b>Неверное имя</b>",
                            "",
                            f"{result}",
                            "",
                            "📝 Правила:",
                            "• Только a-z, 0-9, _",
                            "• Минимум 5 символов",
                            "• Максимум 15 символов",
                            "",
                            "Попробуй ещё раз:"
                        ])
                        from bot_modules.cabinet import _send as _csend
                        _cancel_kb = {'inline_keyboard': [[{'text': '\u274C Отмена', 'callback_data': 'cab_buy_vip'}]]}
                        _csend(cfg['BOT_TOKEN'], chat_id, err_msg, reply_markup=_cancel_kb)
                        # Снова запрашиваем
                        try:
                            from bot_modules import db as _db2
                            _db2.set_pending(user_id, f'vip_name:{tariff_idx}')
                        except: pass
                        continue
                    name = result
                    # VIP: пропускаем шаг HWID, сразу к подтверждению
                    try:
                        from bot_modules import db as _dbsk
                        _dbsk.set_pending(user_id, f'vip_ready:{tariff_idx}:{name}:')
                    except: pass
                    try:
                        from bot_modules.cabinet import show_vip_final_confirm as _svfc
                        _svfc(cfg, chat_id, user_id, tariff_idx, name)
                    except Exception as _e:
                        log.error(f"show_vip_final_confirm: {_e}")
                    continue

                if pending == 'test_hwid_ch' and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    _in = text.strip()
                    _clean = _in.replace(':', '').replace(' ', '').replace('-', '')
                    if not __import__('re').match(r'^[0-9A-Fa-f]{40}$', _clean):
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': '\u274C   HWID должен быть 40 hex-символов. Попробуй снова:', 'parse_mode': 'HTML'})
                        try:
                            _db.set_pending(user_id, 'test_hwid_ch')
                        except: pass
                        continue
                    handle_channel_test(cfg, user_id, first_name, hwid=_in)
                    continue
                if pending == 'test_hwid' and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    _in = text.strip()
                    _clean = _in.replace(':', '').replace(' ', '').replace('-', '')
                    if not __import__('re').match(r'^[0-9A-Fa-f]{40}$', _clean):
                        send_message(cfg['BOT_TOKEN'], chat_id, '\u274C   HWID должен быть 40 hex-символов. Попробуй снова:', parse_mode='HTML')
                        try:
                            _db.set_pending(user_id, 'test_hwid')
                        except: pass
                        continue
                    handle_test(cfg, chat_id, user_id, first_name, hwid=_in)
                    continue
                if pending and pending.startswith('cab_key_hwid:') and text and not text.startswith('/'):
                    _menu_btns = {'🏠 Начать', '👤 Профиль', '🛟 Помощь', '🔑 Мои ключи', 'Начать', 'Профиль', 'Помощь', 'Мои ключи'}
                    if text.strip() in _menu_btns:
                        _db.clear_pending(user_id)
                        pending = None
                if pending and pending.startswith('cab_key_hwid:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    _key_name = pending.split(':', 1)[1]
                    _in = text.strip()
                    _clean = _in.replace(':', '').replace(' ', '').replace('-', '')
                    if not __import__('re').match(r'^[0-9A-Fa-f]{40}$', _clean):
                        send_message(cfg['BOT_TOKEN'], chat_id, '\u274C   HWID должен быть 40 hex-символов. Попробуй снова:', parse_mode='HTML')
                        try:
                            _db.set_pending(user_id, 'cab_key_hwid:' + _key_name)
                        except: pass
                        continue
                    try:
                        from bot_modules.cabinet import do_key_reset_hwid as _dkrh
                        _dkrh(cfg, chat_id, user_id, _key_name, _in)
                    except Exception as _e:
                        log.error(f'cab_key_hwid handler: {_e}')
                        send_message(cfg['BOT_TOKEN'], chat_id, f'\u274C   Ошибка: {_e}')
                    continue
                if pending and pending.startswith('vip_hwid:') and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    _parts = pending.split(':', 2)
                    try:
                        _tariff_idx = int(_parts[1])
                    except:
                        _tariff_idx = 1
                    _name = _parts[2] if len(_parts) > 2 else ""
                    try:
                        from bot_modules.admin import is_admin as _is_adm2
                        _adm2 = _is_adm2(cfg, user_id)
                    except Exception:
                        _adm2 = False
                    _hwid_in = text.strip()
                    if _hwid_in == "-" and _adm2:
                        _hwid_val = None
                    elif _hwid_in == "-" and not _adm2:
                        send_message(cfg['BOT_TOKEN'], chat_id, "❌  HWID обязателен. Введи значение.", parse_mode='HTML')
                        try:
                            _db.set_pending(user_id, f'vip_hwid:{_tariff_idx}:{_name}')
                        except: pass
                        continue
                    else:
                        _clean = _hwid_in.replace(":", "").replace(" ", "").replace("-", "")
                        if not __import__('re').match(r'^[0-9A-Fa-f]{40}$', _clean):
                            send_message(cfg['BOT_TOKEN'], chat_id, "❌  HWID должен быть 40 hex-символов:", parse_mode='HTML')
                            try:
                                _db.set_pending(user_id, f'vip_hwid:{_tariff_idx}:{_name}')
                            except: pass
                            continue
                        _hwid_val = _hwid_in
                    try:
                        from bot_modules.cabinet import show_vip_final_confirm
                        show_vip_final_confirm(cfg, chat_id, user_id, _tariff_idx, _name)
                    except Exception as e:
                        log.error(f"show_vip_final_confirm: {e}")
                        send_message(cfg['BOT_TOKEN'], chat_id, f"❌  Ошибка: {e}")
                    try:
                        _hwid_store = _hwid_val if _hwid_val else ""
                        _db.set_pending(user_id, f'vip_ready:{_tariff_idx}:{_name}:{_hwid_store}')
                    except: pass
                    continue

                if pending == 'stars_amount' and text and not text.startswith('/'):
                    import math as _math
                    # Читаем конфиг
                    _rate = 0.015
                    _smin = 1.0
                    _smax = 100.0
                    try:
                        with open('/etc/UDPCustom/bot.conf') as _f:
                            for _l in _f:
                                if _l.startswith('STAR_RATE='):
                                    _rate = float(_l.split('=',1)[1].strip().strip('"'))
                                elif _l.startswith('STAR_MIN='):
                                    _smin = float(_l.split('=',1)[1].strip().strip('"'))
                                elif _l.startswith('STAR_MAX='):
                                    _smax = float(_l.split('=',1)[1].strip().strip('"'))
                    except: pass
                    try:
                        _amt = float(text.strip().replace(',', '.'))
                    except:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Отправь число. Например: <code>5</code>', parse_mode='HTML')
                        continue
                    if _amt < _smin:
                        send_message(cfg['BOT_TOKEN'], chat_id, f'❌ Минимум {_smin:.0f} USDT')
                        continue
                    if _amt > _smax:
                        send_message(cfg['BOT_TOKEN'], chat_id, f'❌ Максимум {_smax:.0f} USDT')
                        continue
                    # Считаем Stars (округление вверх)
                    _stars = int(_math.ceil(_amt / _rate))
                    # Запоминаем в pending
                    _db.set_pending(user_id, 'stars_confirm:' + str(_amt) + ':' + str(_stars))
                    NLs = chr(10)
                    _msg = NLs.join([
                        '⭐ <b>ПОДТВЕРЖДЕНИЕ ОПЛАТЫ</b>',
                        '━━━━━━━━━━━━━━━━━━━━',
                        '',
                        f'💵 К зачислению: <b>{_amt:.2f} USDT</b>',
                        f'⭐ К оплате: <b>{_stars} Stars</b>',
                        f'📊 Курс: 1 Star = {_rate} USDT',
                        '',
                        '━━━━━━━━━━━━━━━━━━━━',
                        '<i>Оплата через Telegram Stars</i>'
                    ])
                    _kb = {'inline_keyboard': [
                        [{'text': f'✅ Оплатить {_stars} ⭐', 'callback_data': 'stars_pay'}],
                        [{'text': '⬅️ Отмена', 'callback_data': 'cab_topup_stars'}]
                    ]}
                    send_message(cfg['BOT_TOKEN'], chat_id, _msg, reply_markup=_kb)
                    continue

                if pending and pending.startswith('topup_amount:') and text and not text.startswith('/'):
                    _file_id = pending.split(':', 1)[1]
                    try:
                        amount = float(text.strip().replace(',', '.'))
                    except:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Отправь число. Например: <code>10</code>', parse_mode='HTML')
                        continue
                    if amount < 1:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Минимум 1 USDT')
                        continue
                    if amount > 10000:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Слишком большая сумма. Максимум 10000 USDT')
                        continue
                    # Всё ок — чистим pending
                    _db.clear_pending(user_id)
                    user = _db.get_user(user_id) or {}
                    admin_id = cfg.get('ADMIN_ID', '')
                    balance = _db.get_balance(user_id)
                    u_name = user.get('first_name') or '—'
                    u_uname = user.get('username') or ''
                    # 0. ИИ-проверка через Gemini
                    _ai_caption = f"\U0001F4B5 \u0427\u0435\u043a \u043e\u0442 {u_name} (ID {user_id})"
                    _ai_admin_lines = []
                    try:
                        from bot_modules import gemini_check as _gc
                        _ai = _gc.check_receipt(cfg, _file_id, expected_sum=amount)
                        if _ai.get('ok'):
                            _susp = _ai.get('suspicious', False)
                            _conf = _ai.get('confidence', 0)
                            _sum_ai = _ai.get('sum') or '—'
                            _date_ai = _ai.get('date') or '—'
                            _notes = _ai.get('notes', '')
                            _is_rcpt = _ai.get('is_receipt', False)
                            if not _is_rcpt:
                                _ai_admin_lines = [
                                    '\u2501'*20,
                                    '\U0001F916 <b>\u0418\u0418-\u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430:</b> \u274C \u041d\u0415 \u0427\u0415\u041a',
                                    f'<i>{_notes}</i>',
                                ]
                                _ai_caption += '\n\n\u274C \u0418\u0418: \u041d\u0415 \u0427\u0415\u041a'
                            elif _susp:
                                _ai_admin_lines = [
                                    '\u2501'*20,
                                    f'\U0001F916 <b>\u0418\u0418-\u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430:</b> \u26A0\uFE0F \u041f\u041e\u0414\u041e\u0417\u0420\u0418\u0422\u0415\u041b\u042c\u041d\u041e ({int(_conf*100)}%)',
                                    f'\U0001F4B0 \u0421\u0443\u043c\u043c\u0430 \u043d\u0430 \u0447\u0435\u043a\u0435: <b>{_sum_ai}</b>',
                                    f'\U0001F4C5 \u0414\u0430\u0442\u0430: <b>{_date_ai}</b>',
                                    f'\U0001F4DD <i>{_notes}</i>',
                                ]
                                _ai_caption += f'\n\n\u26A0\uFE0F \u0418\u0418: \u041f\u041e\u0414\u041e\u0417\u0420\u0418\u0422\u0415\u041b\u042c\u041d\u041e ({int(_conf*100)}%)'
                            else:
                                _ai_admin_lines = [
                                    '\u2501'*20,
                                    f'\U0001F916 <b>\u0418\u0418-\u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430:</b> \u2705 \u041e\u041a ({int(_conf*100)}%)',
                                    f'\U0001F4B0 \u0421\u0443\u043c\u043c\u0430: <b>{_sum_ai}</b>  \U0001F4C5 {_date_ai}',
                                ]
                        else:
                            _ai_admin_lines = [
                                '\u2501'*20,
                                f'\U0001F916 \u0418\u0418: \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d ({str(_ai.get("error","?"))[:80]})',
                            ]
                    except Exception as _ai_e:
                        log.error(f"gemini_check wrapper: {_ai_e}")
                        _ai_admin_lines = []

                    # 1. Отправляем фото по file_id (forward не сработает — фото в другом сообщении)
                    try:
                        tg_request(cfg['BOT_TOKEN'], 'sendPhoto', {
                            'chat_id': admin_id,
                            'photo': _file_id,
                            'caption': _ai_caption
                        })
                    except Exception as e:
                        log.error(f'topup sendPhoto error: {e}')
                    # 2. Уведомление админу
                    NLx = chr(10)
                    admin_msg = NLx.join([
                        "💵 <b>НОВАЯ ЗАЯВКА НА ПОПОЛНЕНИЕ</b>",
                        "━━━━━━━━━━━━━━━━━━━━",
                        "",
                        f"👤 Имя: <b>{u_name}</b>",
                        f"🆔 ID: <code>{user_id}</code>",
                        f"📱 Username: @{u_uname}" if u_uname else "📱 Username: —",
                        f"💰 Баланс до: <b>{balance:.2f} USDT</b>",
                        "",
                        f"💵 Хочет получить: <b>{amount:.2f} USDT</b>",
                        "",
                        "━━━━━━━━━━━━━━━━━━━━",
                        f"Начислить: /admin → 💰 Начислить баланс",
                        f"Ввести: <code>{user_id} {amount:.2f}</code>",
                        *_ai_admin_lines,
                    ])
                    kb_admin = {'inline_keyboard': [
                        [{'text': '💰 Начислить баланс', 'callback_data': 'admin_addbalance'}]
                    ]}
                    try:
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                            'chat_id': admin_id,
                            'text': admin_msg,
                            'parse_mode': 'HTML',
                            'reply_markup': kb_admin
                        })
                    except Exception as e:
                        log.error(f'topup admin send: {e}')
                    # 3. Подтверждение юзеру
                    NLx2 = chr(10)
                    ok_text = NLx2.join([
                        "✅ <b>ЗАЯВКА ОТПРАВЛЕНА</b>",
                        "",
                        "━━━━━━━━━━━━━━━━━━━━",
                        "📸 Фото чека: ✅",
                        f"💵 Сумма: <b>{amount:.2f} USDT</b>",
                        "━━━━━━━━━━━━━━━━━━━━",
                        "",
                        "Админ проверит и пополнит баланс",
                        "в течение 15-30 минут.",
                        "",
                        f"💬 {get_support()} — если долго нет ответа"
                    ])
                    kb_ok = {'inline_keyboard': [
                        [{'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]
                    ]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                        'chat_id': chat_id,
                        'text': ok_text,
                        'parse_mode': 'HTML',
                        'reply_markup': kb_ok
                    })
                    continue

                if pending == 'cascade_set_url' and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    new_u = text.strip()
                    if not (new_u.startswith('http://') or new_u.startswith('https://')):
                        send_message(cfg['BOT_TOKEN'], chat_id, "❌ Ссылка должна начинаться с <code>http://</code> или <code>https://</code>", parse_mode='HTML')
                        continue
                    import sys as _sys
                    if '/usr/local/sbin' not in _sys.path: _sys.path.insert(0, '/usr/local/sbin')
                    import cascade_manager as _cm
                    c_cfg = _cm.load_cfg()
                    c_cfg['sub_url'] = new_u
                    _cm.save_cfg(c_cfg)
                    send_message(cfg['BOT_TOKEN'], chat_id, f"✅ <b>Ссылка подписки каскада сохранена!</b>\n<code>{new_u}</code>\n\nНажми «🔄 Обновить пул» в меню каскада, чтобы применить её на нодах.", parse_mode='HTML')
                    continue

                if pending == 'add_channel_parser' and text and not text.startswith('/'):
                    import re as _rc
                    s = text.strip()
                    nc = None
                    if s and ' ' not in s and not any(ord(c) > 127 for c in s):
                        m1 = _rc.match(r'^(?:https?://)?(?:t\.me|telegram\.me)/(\+[A-Za-z0-9_-]+|joinchat/[A-Za-z0-9_-]+)/?$', s, _rc.I)
                        m2 = _rc.match(r'^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,})/?$', s, _rc.I)
                        m3 = _rc.match(r'^@?([A-Za-z0-9_]{4,})$', s)
                        nc = ('https://t.me/' + m1.group(1)) if m1 else (('@' + m2.group(1)) if m2 else (('@' + m3.group(1)) if m3 else None))
                    if not nc:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Отправь <code>@username</code> или <code>https://t.me/+invite</code>', parse_mode='HTML')
                        continue
                    _db.clear_pending(user_id)
                    cf = '/etc/UDPCustom/donor_channels.txt'
                    chs = [l.strip() for l in open(cf, encoding='utf-8') if l.strip()] if os.path.exists(cf) else []
                    if nc not in chs:
                        chs.append(nc)
                        open(cf, 'w', encoding='utf-8').write(chr(10).join(chs) + chr(10))
                    kb = {'inline_keyboard': [[{'text': '📋 К списку каналов', 'callback_data': 'adm_list_channels'}]]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': f'✅ Канал <code>{nc}</code> сохранён!', 'parse_mode': 'HTML', 'reply_markup': kb})
                    continue

                if pending == 'add_recipient_parser' and text and not text.startswith('/'):
                    new_id = text.strip()
                    if not new_id.lstrip('-').isdigit():
                        send_message(cfg['BOT_TOKEN'], chat_id, "❌ Отправь корректный числовой Telegram ID (только цифры, например: <code>123456789</code>).", parse_mode='HTML')
                        continue
                    _db.clear_pending(user_id)
                    rec_file = "/etc/UDPCustom/parser_recipients.txt"
                    existing = []
                    if os.path.exists(rec_file):
                        with open(rec_file, 'r') as f:
                            existing = [l.strip() for l in f if l.strip()]
                    if new_id not in existing:
                        existing.append(new_id)
                        with open(rec_file, 'w') as f:
                            f.write('\n'.join(existing) + '\n')
                    _kb_rec = {'inline_keyboard': [[{'text': '👥 К списку получателей', 'callback_data': 'adm_list_recipients'}], [{'text': '🕷 В меню парсера', 'callback_data': 'adm_parser'}]]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': f"✅ Получатель <code>{new_id}</code> добавлен! Всего получателей: <b>{len(existing)}</b>", 'parse_mode': 'HTML', 'reply_markup': _kb_rec})
                    continue

                if pending and pending.startswith('crypto_amount:') and text and not text.startswith('/'):
                    _cur = pending.split(':', 1)[1]
                    _mins = {'USDT_BSC': 1.0, 'USDT_TRX': 5.0, 'TON': 3.5}
                    _mins_names = {'USDT_BSC': 'USDT BEP-20', 'USDT_TRX': 'USDT TRC-20', 'TON': 'TON'}
                    _cur_min = _mins.get(_cur, 1.0)
                    _cur_name = _mins_names.get(_cur, _cur)
                    try:
                        _amt = float(text.strip().replace(',', '.'))
                    except:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Отправь число. Например: <code>5</code>', parse_mode='HTML')
                        continue
                    if _amt < _cur_min:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Минимум ' + ('%.2f' % _cur_min) + ' USD')
                        continue
                    if _amt > 10000:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌ Максимум 10000 USD')
                        continue
                    _db.clear_pending(user_id)
                    from bot_modules import cryptocloud_pay as _pl
                    from bot_modules import db as _dbb
                    import time as _time
                    _order = 'trybit_' + str(user_id) + '_' + str(int(_time.time()))
                    _url = _pl.create_cryptocloud_invoice(_amt, _order)
                    if not _url:
                        send_message(cfg['BOT_TOKEN'], chat_id, '❌  Ошибка создания счёта. Попробуй позже.')
                        continue
                    _txn = _order
                    _dbb.add_payment(user_id, _amt, method='crypto', status='pending', external_id=_txn, meta={'order': _order, 'currency': _cur, 'url': _url})
                    NLc = chr(10)
                    _cm = NLc.join([
                        '🤖 <b>СЧЁТ СОЗДАН</b>',
                        '━━━━━━━━━━━━━━━━━━━━',
                        '',
                        '💵 Сумма: <b>' + ('%.2f' % _amt) + ' USD</b>',
                        '🎁 Бонус x2: <b>+ ' + ('%.2f' % _amt) + ' USD</b>',
                        '💰 К зачислению: <b>' + ('%.2f' % (_amt * 2)) + ' USD</b>',
                        '💎 Сеть: <b>' + _cur_name + '</b>',
                        '🆔 Заказ: <code>' + _order + '</code>',
                        '',
                        '━━━━━━━━━━━━━━━━━━━━',
                        'Нажми кнопку ниже — откроется',
                        'страница оплаты Trybit.',
                        '',
                        '<i>Баланс зачислится автоматически.</i>',
                    ])
                    _ckb = {'inline_keyboard': [
                        [{'text': '💳 Оплатить ' + ('%.2f' % _amt) + ' USD', 'url': _url}],
                        [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}],
                    ]}
                    tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                        'chat_id': chat_id,
                        'text': _cm,
                        'parse_mode': 'HTML',
                        'reply_markup': _ckb,
                    })
                    continue

                if pending == 'promo_input' and text and not text.startswith('/'):
                    _db.clear_pending(user_id)
                    code = text.strip()
                    ok, reason, value = _db.use_promo(code, user_id)
                    if ok:
                        _pinfo = _db.get_promo(code) or {}
                        _ptype = _pinfo.get('type', '')
                        if _ptype == 'topup_bonus':
                            _bonus_txt = f"🎁 Бонус: <b>+{int(value)}%</b> к следующему пополнению"
                            _extra_txt = "Бонус действует 7 дней с момента активации."
                        elif _ptype == 'days':
                            _bonus_txt = f"⏰ Бонус: <b>+{int(value)} дней</b> к VIP-ключу"
                            _extra_txt = "Проверь свои ключи в /cabinet"
                        elif _ptype == 'balance':
                            _bonus_txt = f"💰 Бонус: <b>+{value:.2f} USDT</b> на баланс"
                            _extra_txt = "Проверь баланс в /cabinet"
                        else:
                            _bonus_txt = f"🎁 Бонус активирован: {value}"
                            _extra_txt = ""
                        NLpm = chr(10)
                        msg_text = NLpm.join([
                            "🎉 <b>ПРОМОКОД АКТИВИРОВАН!</b>",
                            "",
                            f"Код: <code>{code}</code>",
                            _bonus_txt,
                            "",
                            _extra_txt
                        ])
                    else:
                        reasons = {
                            'not_found': '❌  Промокод не найден',
                            'expired': '⏰  Промокод истёк',
                            'exhausted': '🚫 Промокод больше не действует',
                            'already_used': '⚠️ Ты уже использовал этот промокод',
                            'no_vip_key': f'⚠️ У тебя нет активного VIP-ключа. Купи VIP: {get_support()}'
                        }
                        msg_text = reasons.get(reason, '❌  Ошибка активации')
                    send_message(cfg['BOT_TOKEN'], chat_id, msg_text, parse_mode='HTML')
                    continue

                # Обработка ответа на ForceReply
                if user_id in PENDING_ACTIONS and msg.get('reply_to_message'):
                    action = PENDING_ACTIONS.pop(user_id)
                    if action == 'set_sponsor_folder':
                        val = "" if text.strip() == "-" else text.strip()
                        try:
                            import sqlite3 as _sqf
                            _c = _sqf.connect("/opt/happ-vpn/subscriptions.db", timeout=15.0)
                            _c.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
                            _c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('sponsor_folder_url', ?)", (val,))
                            _c.commit()
                            _c.close()
                            send_message(cfg['BOT_TOKEN'], chat_id, f"✅ <b>Ссылка на папку обновлена:</b>\n<code>{val or 'отключена'}</code>", parse_mode='HTML')
                        except Exception as _ef:
                            send_message(cfg['BOT_TOKEN'], chat_id, f"❌ Ошибка сохранения: {_ef}")
                        continue
                    elif action == 'addchannel':
                        _do_addchannel(cfg['BOT_TOKEN'], chat_id, text)
                    elif action == 'addchannel_new':
                        _do_addchannel_new(cfg['BOT_TOKEN'], chat_id, text)
                    elif action == 'delchannel':
                        _do_delchannel(cfg['BOT_TOKEN'], chat_id, text)
                    elif action == 'newpromo':
                        _do_newpromo(cfg, chat_id, text)
                    elif action == 'addbalance':
                        _do_addbalance(cfg, chat_id, text)
                    elif action == 'wd_add_name':
                        import sqlite3
                        db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
                        db.execute('INSERT INTO whitedns_servers (name, conn) VALUES (?, "")', (text,))
                        db.commit()
                        db.close()
                        PENDING_ACTIONS[user_id] = f'wd_add_conn:{text}'
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': 'Теперь отправь Connection URL (ключ):', 'reply_markup': {'force_reply': True, 'selective': True}})
                        continue
                    elif action.startswith('wd_add_conn:'):
                        srv_name = action.split(':', 1)[1]
                        import sqlite3
                        db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
                        db.execute('UPDATE whitedns_servers SET conn=? WHERE name=?', (text, srv_name))
                        db.commit()
                        db.close()
                        send_message(cfg['BOT_TOKEN'], chat_id, "✅ Сервер добавлен!")
                        show_wd_manage_servers(cfg, chat_id, user_id)
                        # Восстанавливаем нижнюю клавиатуру
                        try:
                            from bot_modules.cabinet import get_main_reply_kb
                            _rkb = get_main_reply_kb(is_admin(cfg, user_id))
                            tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': '⚡️ <b>Быстрые кнопки к разделам 👇</b>', 'reply_markup': _rkb, 'parse_mode': 'HTML', 'disable_notification': True})
                        except Exception as e:
                            log.error(f"restore kb error: {e}")
                        continue
                    elif action.startswith('wd_edit_name:'):
                        old_name = action.split(':', 1)[1]
                        import sqlite3
                        db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
                        db.execute('UPDATE whitedns_servers SET name=? WHERE name=?', (text, old_name))
                        db.commit()
                        db.close()
                        PENDING_ACTIONS[user_id] = f'wd_edit_conn:{text}'
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': 'Название обновлено. Отправь новый Connection URL (или "-" чтобы оставить старый):', 'reply_markup': {'force_reply': True, 'selective': True}})
                        continue
                    elif action.startswith('wd_edit_conn:'):
                        srv_name = action.split(':', 1)[1]
                        if text != '-':
                            import sqlite3
                            db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15.0)
                            db.execute('UPDATE whitedns_servers SET conn=? WHERE name=?', (text, srv_name))
                            db.commit()
                            db.close()
                        send_message(cfg['BOT_TOKEN'], chat_id, "✅ Сервер обновлён!")
                        show_wd_manage_servers(cfg, chat_id, user_id)
                        # Восстанавливаем нижнюю клавиатуру
                        try:
                            from bot_modules.cabinet import get_main_reply_kb
                            _rkb = get_main_reply_kb(is_admin(cfg, user_id))
                            tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': '⚡️ <b>Быстрые кнопки к разделам 👇</b>', 'reply_markup': _rkb, 'parse_mode': 'HTML', 'disable_notification': True})
                        except Exception as e:
                            log.error(f"restore kb error: {e}")
                        continue
                    elif action.startswith('broadcast_text'):
                        _tgt = action.split(':', 1)[1] if ':' in action else 'all'
                        _do_broadcast_preview(cfg, chat_id, text, _tgt)
                    elif action.startswith('promo_post:'):
                        _pcode = action.split(':', 1)[1]
                        # Сохраняем текст во временный файл (для публикации)
                        try:
                            with open(f'/tmp/promo_post_{_pcode}.txt', 'w') as _pf:
                                _pf.write(text)
                        except Exception as _pe:
                            log.error(f'promo_post save: {_pe}')
                        _show_promo_preview(cfg, chat_id, _pcode, text)
                    elif action.startswith('edit_text:'):
                        _key = action.split(':', 1)[1]
                        if _key in EDIT_FILES:
                            _info = EDIT_FILES[_key]
                            _path = '/etc/UDPCustom/' + _info['file']
                            try:
                                with open(_path, 'w') as _f:
                                    _f.write(text)
                                    # Для SSH-баннера — перезапуск SSH
                                    if _key == 'ssh_banner':
                                        import subprocess as _sp
                                        _sp.run(['systemctl', 'restart', 'ssh'], capture_output=True, timeout=10)
                                        _sp.run(['systemctl', 'restart', 'sshd'], capture_output=True, timeout=10)
                                NLx = chr(10)
                                _ok = NLx.join([
                                    '✅ <b>ТЕКСТ СОХРАНЁН</b>',
                                    '━━━━━━━━━━━━━━━━━━━━',
                                    '',
                                    '📁 Файл: <code>' + _info['file'] + '</code>',
                                    '✏️ Размер: <b>' + str(len(text)) + '</b> символов',
                                    '',
                                    '🔄 Бот подхватит изменения автоматически'
                                ])
                                kb = {'inline_keyboard': [
                                    [{'text': '📝 К списку', 'callback_data': 'adm_edit_texts'}],
                                    [{'text': '🏠 В админ-панель', 'callback_data': 'adm_main'}]
                                ]}
                                tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                                    'chat_id': chat_id,
                                    'text': _ok,
                                    'parse_mode': 'HTML',
                                    'reply_markup': kb
                                })
                            except Exception as _e:
                                send_message(cfg['BOT_TOKEN'], chat_id, '❌ Ошибка сохранения: ' + str(_e))
                    continue
                if text.startswith('/start'):
                    # --- DEEP LINK: PROMO CODE ---
                    if 'promo' in text:
                        try:
                            from bot_modules import db as _db
                            _db.upsert_user(user_id, first_name, msg['from'].get('username', ''))
                            _db.set_pending(user_id, 'promo_input')
                            NL_promo = chr(10)
                            promo_text = NL_promo.join([
                                "✏️ <b>ВВОД ПРОМОКОДА</b>",
                                "━━━━━━━━━━━━━━━━━━━━",
                                "",
                                "Отправь промокод в чат.",
                                "Например: <code>WELCOME10</code>"
                            ])
                            send_message(cfg['BOT_TOKEN'], chat_id, promo_text, parse_mode='HTML')
                        except Exception as e:
                            log.error(f"Promo deep link error: {e}")
                        continue
                    # -----------------------------
                    # Обработка реферальной ссылки
                    import re as _re
                    ref_match = _re.search(r'ref_([a-zA-Z0-9]+)', text)
                    if ref_match:
                        ref_code = ref_match.group(1)
                        try:
                            from bot_modules import db as _db
                            # Сначала создаём/обновляем юзера
                            _db.upsert_user(user_id, first_name, msg['from'].get('username', ''))
                            inviter = _db.find_by_ref_code(ref_code)
                            if inviter and str(inviter['tg_id']) != str(user_id):
                                if _db.set_ref_by(user_id, inviter['tg_id']):
                                    log.info(f"Referral: {user_id} → {inviter['tg_id']} (code={ref_code})")
                                    # Уведомляем пригласившего
                                    try:
                                        ref_name = msg['from'].get('first_name', '') or 'Юзер'
                                        ref_uname = msg['from'].get('username', '') or ''
                                        ref_handle = f"@{ref_uname}" if ref_uname else f"id{user_id}"
                                        NLx = chr(10)
                                        notif = NLx.join([
                                            "👥 <b>НОВЫЙ РЕФЕРАЛ!</b>",
                                            "━━━━━━━━━━━━━━━━━━━━",
                                            "",
                                            f"👤 <b>{ref_name}</b> · {ref_handle}",
                                            "",
                                            "💎 Когда купит VIP, ты получишь:",
                                            "   💵 +1 USDT на баланс",
                                            "   ⏰ +5 дней к своему VIP"
                                        ])
                                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {
                                            'chat_id': inviter['tg_id'],
                                            'text': notif,
                                            'parse_mode': 'HTML'
                                        })
                                    except: pass
                        except Exception as e:
                            log.error(f"ref_ error: {e}")
                    # Проверяем deep link параметр (пришёл из канала)
                    if 'ch_' in text or 'from_channel' in text:
                        mins = int(cfg.get('VERIFIED_MINUTES', '60'))
                        hours = mins / 60
                        mark_verified(user_id, hours)
                        # Парсим имя канала из ?start=ch_<channel>
                        _src_ch = None
                        try:
                            import re as _re_ch
                            _m = _re_ch.search(r'ch_([A-Za-z0-9_]+)', text)
                            if _m:
                                _src_ch = _m.group(1)
                        except Exception:
                            _src_ch = None
                        try:
                            from bot_modules import db as _dbsrc
                            _dbsrc.set_user_source(user_id, 'channel')
                            if _src_ch:
                                _dbsrc.set_user_source_channel(user_id, _src_ch)
                        except Exception as _e:
                            log.error(f"set_user_source ch: {_e}")
                        log.info(f"Юзер {user_id} verified через канал {_src_ch or '(нет)'} (на {hours}ч)")
                        handle_start(cfg, chat_id, user_id, first_name, True)
                    else:
                        try:
                            from bot_modules import db as _dbsrc
                            _dbsrc.set_user_source(user_id, 'bot')
                        except Exception as _e:
                            log.error(f"set_user_source bot: {_e}")
                        handle_start(cfg, chat_id, user_id, first_name)
                elif text == '\U0001F4F2 Тест' or text.startswith('/test'): handle_test(cfg, chat_id, user_id, first_name)
                elif text.startswith('/post'): post_to_channel(cfg, chat_id, user_id)
                elif text.startswith('/stats'): handle_stats(cfg, chat_id, user_id)
                elif text.startswith('/banlist'): handle_banlist(cfg, chat_id, user_id)
                elif text.startswith('/unban'): handle_unban(cfg, chat_id, user_id, text[6:].strip())
                elif text.startswith('/ban'): handle_ban(cfg, chat_id, user_id, text[4:].strip())
                elif text.startswith('/users'): handle_users(cfg, chat_id, user_id, 1)
                elif text.startswith('/cleanup'): handle_cleanup(cfg, chat_id, user_id)
                elif text.startswith('/addproxy'): handle_addproxy(cfg, chat_id, user_id, text[9:].strip())
                elif text.startswith('/delproxy'): handle_delproxy(cfg, chat_id, user_id, text[9:].strip())
                elif text.startswith('/proxies'): handle_proxies(cfg, chat_id, user_id)
                elif text.startswith('/setdomain'): handle_setdomain(cfg, chat_id, user_id, text[10:].strip())
                elif text.startswith('/domain'): handle_domain(cfg, chat_id, user_id)
                elif text.startswith('/setpayload'): handle_setpayload(cfg, chat_id, user_id, text[11:].strip())
                elif text.startswith('/payload'): handle_payload(cfg, chat_id, user_id)
                elif text.startswith('/services'): handle_services(cfg, chat_id, user_id)
                elif text.startswith('/channels'): handle_channels(cfg, chat_id, user_id)
                elif text.startswith('/addchannel'): handle_addchannel(cfg, chat_id, user_id, text[11:].strip())
                elif text.startswith('/delchannel'): handle_delchannel(cfg, chat_id, user_id, text[11:].strip())
                elif text.startswith('/admins'): handle_admins(cfg, chat_id, user_id)
                elif text.startswith('/addadmin'): handle_addadmin(cfg, chat_id, user_id, text[9:].strip())
                elif text.startswith('/deladmin'): handle_deladmin(cfg, chat_id, user_id, text[9:].strip())
                elif text.startswith('/autopost'): handle_autopost(cfg, chat_id, user_id, text[9:].strip())
                elif text.startswith('/restart'): handle_restart(cfg, chat_id, user_id, text[8:].strip())
                elif text == '🏠 Начать' or text.startswith('/start'):
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    handle_start(cfg, chat_id, user_id, first_name)
                    continue
                elif text == '👤 Профиль' or text.startswith('/cabinet'):
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    try:
                        from bot_modules.cabinet import show_cabinet as _sc
                        _sc(cfg, chat_id, user_id, first_name)
                    except Exception as e: log.error(f"reply_kb cabinet: {e}")
                    continue
                elif text in ('🛟 Помощь', '🎁 Помощь') or text.startswith('/help'):
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    handle_help(cfg, chat_id)
                    continue
                
                elif text == '🔑 Мои ключи':
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    try:
                        from bot_modules.cabinet import show_my_keys as _smk
                        _smk(cfg, chat_id, user_id)
                    except Exception as e: log.error(f"reply_kb keys: {e}")
                    continue
                elif text == '🤖 Админка' or text.startswith('/admin'):
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    try:
                        show_admin_panel(cfg, chat_id, user_id)
                        from bot_modules.cabinet import get_main_reply_kb
                        _rkb = get_main_reply_kb(is_admin(cfg, user_id))
                        tg_request(cfg['BOT_TOKEN'], 'sendMessage', {'chat_id': chat_id, 'text': '⚡️ <b>Быстрые кнопки к разделам 👇</b>', 'reply_markup': _rkb, 'parse_mode': 'HTML', 'disable_notification': True})
                    except Exception as e:
                        import traceback
                        send_message(cfg['BOT_TOKEN'], chat_id, f'❌  Ошибка: {e}' + chr(10) + f'<pre>{traceback.format_exc()}</pre>')
                    continue
                elif text == '💎 Купить VIP':
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    try:
                        from bot_modules.cabinet import show_buy_vip as _sbv
                        _sbv(cfg, chat_id, user_id)
                    except Exception as e: log.error(f"reply_kb buy_vip: {e}")
                    continue
                elif text in ('🛟 Помощь', '🎁 Помощь') or text.startswith('/help'):
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    handle_help(cfg, chat_id)
                    continue
                elif text == '🏠 Начать' or text.startswith('/start'):
                    try: tg_request(cfg['BOT_TOKEN'], 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    handle_start(cfg, chat_id, user_id, first_name)
                    continue

                elif text == '🤖 Админка' or text.startswith('/admin'):
                    try:
                        send_message(cfg['BOT_TOKEN'], chat_id, '🔄 Открываю админку...')
                        show_admin_panel(cfg, chat_id, user_id)
                    except Exception as e:
                        import traceback
                        send_message(cfg['BOT_TOKEN'], chat_id, f'❌ Ошибка: {e}\n<pre>{traceback.format_exc()}</pre>')
                    continue
                elif text == '\U0001F381 Помощь' or text.startswith('/help'): handle_help(cfg, chat_id)
        except KeyboardInterrupt: log.info("Остановка"); break
        except Exception as e:
            import time
            import traceback
            log.error(f"Ошибка в main loop: {e}")
            tb = traceback.format_exc()
            try:
                send_message(cfg['BOT_TOKEN'], user_id, f"❌ <b>ОШИБКА В БОТЕ:</b>\n<code>{e}</code>\n\n<pre>{tb[-500:]}</pre>", parse_mode='HTML')
            except: pass
            time.sleep(5)

if __name__ == '__main__':
    main()



