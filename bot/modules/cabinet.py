import os
SMART_FILES_DIR = "/etc/UDPCustom/smart_files"
os.makedirs(SMART_FILES_DIR, exist_ok=True)

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Модуль личного кабинета пользователя"""
import os
import json
import time
import base64
import logging
import threading
import urllib.request
from bot_modules import db
from bot_modules import nodes_client as nc

# ─── Пути ───
SMART_DIR = "/etc/UDPCustom/smart_chat"
ISSUED_DB = "/etc/UDPCustom/bot_issued.db"
PASSWORDS_DIR = "/etc/UDPCustom/passwords"
EXPIRE_DIR = "/etc/UDPCustom/expire_ts"
TRAFFIC_DIR = "/etc/UDPCustom/traffic"
TRAFFIC_LIMITS_DIR = "/etc/UDPCustom/traffic_limits"
LIMITS_DIR = "/etc/UDPCustom/limits"
DOMAIN_FILE = "/etc/vpn-domain"
PAYLOAD_FILE = "/etc/UDPCustom/payload.txt"
PROXIES_FILE = "/etc/UDPCustom/proxies.txt"
CONFIG_FILE = "/etc/UDPCustom/bot.conf"
LOG_FILE = "/var/log/vpn-tg-bot.log"

cab_log = logging.getLogger("cabinet")
if not cab_log.handlers:
    cab_log.setLevel(logging.INFO)
    _h = logging.FileHandler(LOG_FILE)
    _h.setFormatter(logging.Formatter('%(asctime)s [CABINET] %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))
    cab_log.addHandler(_h)


# ═══════════════════════════════════════════════════════════════
# БАЗОВЫЕ УТИЛИТЫ
# ═══════════════════════════════════════════════════════════════

def _tg(token, method, params=None, timeout=35):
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
        cab_log.error(f"TG ({method}): {e}")
        return None


def _send(token, chat_id, text, reply_markup=None, parse_mode='HTML'):
    """Умный чат: редактирует предыдущее сообщение (не скрывает reply-клавиатуру)."""
    try:
        os.makedirs(SMART_DIR, exist_ok=True)
        path = f"{SMART_DIR}/{chat_id}"
        old_id = None
        if os.path.exists(path):
            try:
                old_id = int(open(path).read().strip())
            except: pass
        # 1) Пробуем отредактировать старое (сохраняет reply-клавиатуру)
        if old_id:
            r = _edit(token, chat_id, old_id, text, reply_markup)
            if r and r.get('ok'):
                return r
            # если edit упал — ПРИНУДИТЕЛЬНО УДАЛЯЕМ старое сообщение, чтобы не засорять чат
            try: _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': old_id})
            except Exception: pass
        # 2) Новое сообщение
        params = {'chat_id': chat_id, 'text': text,
                  'disable_web_page_preview': True, 'parse_mode': parse_mode}
        if reply_markup:
            params['reply_markup'] = reply_markup
        result = _tg(token, 'sendMessage', params)
        if result and result.get('ok'):
            try:
                with open(path, 'w') as f:
                    f.write(str(result['result']['message_id']))
            except: pass
        return result
    except Exception as e:
        cab_log.error(f"_send smart error: {e}")
        params = {'chat_id': chat_id, 'text': text,
                  'disable_web_page_preview': True, 'parse_mode': parse_mode}
        if reply_markup:
            params['reply_markup'] = reply_markup
        return _tg(token, 'sendMessage', params)



def _edit(token, chat_id, msg_id, text, reply_markup=None):
    params = {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML',
              'disable_web_page_preview': True}
    if reply_markup:
        params['reply_markup'] = reply_markup
    r = _tg(token, 'editMessageText', params)
    # Обновляем SMART_DIR чтобы _send знал актуальный msg_id
    if r and r.get('ok'):
        try:
            os.makedirs(SMART_DIR, exist_ok=True)
            with open(f"{SMART_DIR}/{chat_id}", 'w') as _f:
                _f.write(str(msg_id))
        except: pass
    return r


def _send_new(token, chat_id, text, reply_markup=None, parse_mode='HTML'):
    """Удаляет старые бот-сообщения и шлёт новое."""
    try:
        os.makedirs(SMART_DIR, exist_ok=True)
        path = f"{SMART_DIR}/{chat_id}"
        import json
        old_ids = []
        if os.path.exists(path):
            try:
                old_ids = json.load(open(path))
                if not isinstance(old_ids, list):
                    old_ids = [int(old_ids)]
            except: pass
            for old_id in old_ids:
                try:
                    _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': old_id})
                except: pass
            try: os.remove(path)
            except: pass

        params = {'chat_id': chat_id, 'text': text,
                  'disable_web_page_preview': True, 'parse_mode': parse_mode}
        if reply_markup:
            params['reply_markup'] = reply_markup
        result = _tg(token, 'sendMessage', params)
        if result and result.get('ok'):
            try:
                old_ids.append(result['result']['message_id'])
                old_ids = old_ids[-10:]
                with open(path, 'w') as f:
                    json.dump(old_ids, f)
            except: pass
        return result
    except Exception as e:
        cab_log.error(f"_send_new error: {e}")
        return None

def _human_bytes(b):
    try:
        b = int(b)
    except:
        return "0 B"
    if b >= 1073741824:
        return f"{b/1073741824:.2f} GB"
    if b >= 1048576:
        return f"{b/1048576:.1f} MB"
    if b >= 1024:
        return f"{b/1024:.0f} KB"
    return f"{b} B"


def _human_time(sec):
    try:
        sec = int(sec)
    except:
        return "—"
    if sec <= 0:
        return "истёк"
    h = sec // 3600
    m = (sec % 3600) // 60
    if h >= 24:
        d = h // 24
        h = h % 24
        return f"{d}д {h}ч"
    if h > 0:
        return f"{h}ч {m}мин"
    return f"{m}мин"


# ═══════════════════════════════════════════════════════════════
# ПОЛУЧЕНИЕ ДАННЫХ
# ═══════════════════════════════════════════════════════════════

def get_user_keys(user_id):
    """Возвращает список ключей: [{'name': ..., 'ts': ..., 'exp': ..., 'traffic': ..., 'limit': ...}]"""
    keys = []
    if not os.path.exists(ISSUED_DB):
        return keys

    seen = set()
    try:
        with open(ISSUED_DB) as f:
            for line in f:
                parts = line.strip().split('|')
                if len(parts) < 3:
                    continue
                if parts[0] != str(user_id):
                    continue
                try:
                    ts = int(parts[1])
                except:
                    continue
                name = parts[2]
                if name in seen:
                    continue
                seen.add(name)

                # expire timestamp
                exp_ts = 0
                exp_file = f"{EXPIRE_DIR}/{name}"
                if os.path.exists(exp_file):
                    try:
                        exp_ts = int(open(exp_file).read().strip())
                    except:
                        pass

                # traffic
                used = 0
                tf = f"{TRAFFIC_DIR}/{name}"
                if os.path.exists(tf):
                    try:
                        used = int(open(tf).read().strip())
                    except:
                        pass

                limit = 0
                lf = f"{TRAFFIC_LIMITS_DIR}/{name}"
                if os.path.exists(lf):
                    try:
                        limit = int(open(lf).read().strip())
                    except:
                        pass

                # devices limit
                devices = 1
                df = f"{LIMITS_DIR}/{name}"
                if os.path.exists(df):
                    try:
                        devices = int(open(df).read().strip())
                    except:
                        pass

                keys.append({
                    'name': name,
                    'ts': ts,
                    'exp_ts': exp_ts,
                    'traffic': used,
                    'traffic_limit': limit,
                    'devices': devices,
                    'active': exp_ts == 0 or exp_ts > int(time.time())
                })
    except Exception as e:
        cab_log.error(f"get_user_keys: {e}")

    # Сортируем: активные сверху, потом по времени
    keys.sort(key=lambda k: (not k['active'], -k['ts']))
    return keys


def get_password(name):
    p = f"{PASSWORDS_DIR}/{name}"
    if os.path.exists(p):
        try:
            return open(p).read().strip()
        except:
            pass
    return None


def get_domain():
    if os.path.exists(DOMAIN_FILE):
        try:
            return open(DOMAIN_FILE).read().strip()
        except:
            pass
    return ""


def get_ws_port():
    try:
        with open('/usr/local/bin/ws-proxy.py') as f:
            for line in f:
                if 'listen_port' in line:
                    digits = ''.join(ch for ch in line if ch.isdigit())
                    if digits:
                        return digits
    except:
        pass
    return "80"


def get_random_proxy():
    if not os.path.exists(PROXIES_FILE):
        return None
    try:
        proxies = [l.strip() for l in open(PROXIES_FILE) if l.strip() and not l.startswith('#')]
        if proxies:
            import secrets
            return secrets.choice(proxies)
    except:
        pass
    return None


def get_payload():
    if os.path.exists(PAYLOAD_FILE):
        try:
            pl = open(PAYLOAD_FILE).read().strip()
            if pl:
                return pl
        except:
            pass
    return ""


def _format_config_name(username, loc='VPN'):
    """Красивое имя для DarkTunnel."""
    u = username.lower()
    if u.startswith('test'):
        try:
            row = db.query_one("SELECT created_at FROM test_keys WHERE login=?", (username,))
            if row and row.get('created_at'):
                from datetime import datetime as _dt
                date_str = _dt.fromtimestamp(row['created_at']).strftime('%d.%m')
                return f"🎁 TEST {loc} {date_str}"
        except: pass
        suffix = username[4:]
        return f"🎁 TEST {loc} {suffix}" if suffix else f"🎁 TEST {loc}"
    if u.startswith('vip_'):
        suffix = username[4:]
        parts = suffix.split('_')
        if len(parts) > 1 and parts[0].isdigit():
            suffix = parts[-1]
        return f"💎 VIP {loc} {suffix}" if suffix else f"💎 VIP {loc}"
    return f"⭐  {username}"

def make_darktunnel_url(username, password, domain, ws_port, proxy, loc='VPN'):
    if not (username and password and domain):
        return None
        
    import sqlite3
    try:
        _db = sqlite3.connect('/etc/UDPCustom/vpn.db')
        _m = _db.execute("SELECT value FROM settings WHERE key='MODE'").fetchone()
        current_mode = _m[0] if _m else 'WS'
        
        if current_mode == 'TLS':
            _tls_dom = _db.execute("SELECT tls_host FROM nodes WHERE host=? OR name=?", (domain, loc)).fetchone()
            if _tls_dom and _tls_dom[0]:
                domain = _tls_dom[0]
            sport = 443
            pport = 443
            if proxy and ':' in proxy:
                proxy_host = proxy.split(':')[0]
                try:
                    pport = int(proxy.split(':')[1])
                except: pass
            else:
                proxy_host = proxy or "104.18.0.3"
            _sni_row = _db.execute("SELECT value FROM settings WHERE key='TLS_SNI'").fetchone()
            sni = _sni_row[0] if _sni_row and _sni_row[0] else "ruzone27.shop"
            mode = "PROXY_SNI"
            _pl = _db.execute("SELECT value FROM settings WHERE key='TLS_PAYLOAD'").fetchone()
            pcfg = _pl[0] if _pl else "HEAD / HTTP/1.1[crlf]Host: cdnstore.scia.net[crlf]User-Agent: Mozilla/5.0[crlf][crlf]POST / HTTP/1.1[crlf]Host: [host][crlf]Connection: upgrade[crlf]Upgrade: websocket[crlf][crlf]"
        else:
            sport = int(ws_port) if str(ws_port).isdigit() else 80
            pport = sport
            proxy_host = proxy if proxy else ""
            # --- ИСПРАВЛЕНИЕ: Разделяем хост и порт прокси ---
            if proxy and ':' in proxy:
                proxy_host = proxy.split(':')[0]
                try:
                    pport = int(proxy.split(':')[1])
                except:
                    pass
            # ------------------------------------------------
            sni = ""
            mode = "PROXY"
            _pl = _db.execute("SELECT value FROM settings WHERE key='WS_PAYLOAD'").fetchone()
            pcfg = _pl[0] if _pl else "CONNECT / HTTP/1.1[crlf]Host: ya.ru[crlf]User-Agent: Mozilla/5.0[crlf][crlf]POST / HTTP/1.1[crlf]Host: [host][crlf]Connection: upgrade[crlf]Upgrade: websocket[crlf][crlf]"
        _db.close()
    except Exception:
        sport = 80; pport = 80; proxy_host = proxy; sni = ""; mode = "PROXY"; pcfg = get_payload()

    config = {
        "type": "SSH",
        "name": _format_config_name(username, loc),
        "sshTunnelConfig": {
            "sshConfig": {
                "host": domain, "port": sport, "username": username, "password": password
            },
            "injectConfig": {
                "mode": mode, "serverNameIndication": sni, "proxyHost": proxy_host,
                "proxyPort": pport, "payload": pcfg
            }
        }
    }
    try:
        j = json.dumps(config, ensure_ascii=False, separators=(',', ':'))
        b = base64.urlsafe_b64encode(j.encode("utf-8")).decode("ascii").rstrip("=")
        return "darktunnel://" + b
    except Exception as e:
        cab_log.error(f"make_darktunnel_url: {e}")
        return None

def get_main_reply_kb(is_admin=False):
    if is_admin:
        kb = [
            [{'text': '🏠 Начать'}, {'text': '👤 Профиль'}],
            [{'text': '🛟 Помощь'}, {'text': '🔑 Мои ключи'}],
            [{'text': '🤖 Админка'}]
        ]
    else:
        kb = [
            [{'text': '🏠 Начать'}, {'text': '👤 Профиль'}],
            [{'text': '🛟 Помощь'}, {'text': '🔑 Мои ключи'}]
        ]
    return {'keyboard': kb, 'resize_keyboard': True, 'is_persistent': True}


def show_cabinet(cfg, chat_id, user_id, first_name="", msg_id=None):
    """Главное меню кабинета — данные из БД"""
    token = cfg['BOT_TOKEN']
    user = db.get_user(user_id)
    if not user:
        user = db.upsert_user(user_id, first_name)
    name = user.get('first_name') or first_name or "друг"
    balance = float(user.get('balance') or 0)
    test_keys = db.get_test_keys(user_id, active_only=True)
    vip_keys  = db.get_vip_keys(user_id, active_only=True)
    all_test  = db.get_test_keys(user_id)
    all_vip   = db.get_vip_keys(user_id)
    active_count = len(test_keys) + len(vip_keys)
    total_count  = len(all_test) + len(all_vip)

    NL = chr(10)
    lines = [
        "👤 <b>ЛИЧНЫЙ КАБИНЕТ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"👋 Добро пожаловать, <b>{name}</b>!",
        "",
        f"🆔 ID пользователя: <code>{user_id}</code>",
        f"💰 Текущий баланс: <b>{balance:.2f} USDT</b>",
        f"🔑 Активных ключей: <b>{active_count}</b>",
        f"👥 Приглашено рефералов: <b>{db.get_ref_count(user_id)}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        "💡 <i>Подсказка:</i>",
        "💎 <b>Купить VIP ключ</b> — тарифы и покупка доступа.",
        "💰 <b>Баланс</b> — пополнение Stars, tmcell, CRYPTO и история.",
        "🔑 <b>Мои ключи</b> — твои ключи для Android, ПК и iOS.",
        "",
        "🔒 <i>Все разделы (ПК, iPhone, WhiteDns) доступны после покупки VIP.</i>"
    ]
    text = NL.join(lines)

    try:
        _tariffs = _parse_vip_tariffs(cfg)
        _parts = [f"{t['days']}д — {t['price']:g}$" for t in _tariffs]
        _buy_text = "💎 VIP: " + " | ".join(_parts) if _parts else "💎 КУПИТЬ VIP-КЛЮЧ"
    except Exception:
        _buy_text = "💎 КУПИТЬ VIP-КЛЮЧ"

    keyboard = {'inline_keyboard': [
        [{'text': '💎 Купить VIP доступ (Все разделы)', 'callback_data': 'cab_buy_vip'}],
        [{'text': f'🔑 Мои ключи ({active_count})', 'callback_data': 'cab_keys'},
         {'text': '💰 Баланс', 'callback_data': 'cab_balance'},
         {'text': '🎫 Промокод', 'callback_data': 'cab_promo'}],
        [{'text': '💻 Для ПК', 'callback_data': 'cab_pc_soon'},
         {'text': '🍏 Для iPhone', 'callback_data': 'cab_udp_soon'},
         {'text': '💎 WhiteDns', 'callback_data': 'cab_whitedns'}],
        [{'text': '👥 Рефералы', 'callback_data': 'cab_refs'},
         {'text': '\U0001F6DF Помощь', 'callback_data': 'cab_help'},
         {'text': '🏠 Меню', 'callback_data': 'cab_exit'}]
    ]}

    if msg_id:
        _edit(token, chat_id, msg_id, text, keyboard)
    else:
        _send_new(token, chat_id, text, keyboard)


def show_my_keys(cfg, chat_id, user_id, kind='all', msg_id=None):
    """Короткий список активных ключей с кнопкой удаления. kind: 'all' | 'test' | 'vip'"""
    token = cfg['BOT_TOKEN']

    test_keys = db.get_test_keys(user_id, active_only=True)
    vip_keys  = db.get_vip_keys(user_id, active_only=True)

    if kind == 'test':
        items = [('test', k) for k in test_keys]
        title = "🎁 ТЕСТОВЫЕ КЛЮЧИ"
    elif kind == 'vip':
        items = [('vip', k) for k in vip_keys]
        title = "💎 VIP-КЛЮЧИ"
    else:
        items = [('test', k) for k in test_keys] + [('vip', k) for k in vip_keys]
        title = "🔑 МОИ КЛЮЧИ"

    NL = chr(10)
    lines = [f"{title} ({len(items)})", "━━━━━━━━━━━━━━━━━━━━", ""]
    if not items:
        lines.append("❌ Нет активных ключей")
        lines.append("")
        # Читаем каналы
        channels = []
        try:
            with open("/etc/UDPCustom/channels.txt") as f:
                channels = [l.strip().lstrip('@') for l in f if l.strip() and not l.startswith('#')]
        except: pass
        primary = channels[0] if channels else "ArsenVipKeys"
        sponsors = channels[1:] if len(channels) > 1 else []
        # Читаем шаблон из файла (редактируемый через /admin)
        _hours   = cfg.get('TEST_HOURS', '8')
        _gb      = cfg.get('TEST_TRAFFIC_GB', '50')
        _dev     = cfg.get('TEST_DEVICES', '1')
        _support = _get_support()
        if sponsors:
            _sp_lines = "3️⃣ Подпишись на спонсоров (обязательно!):"
            _sp_lines += chr(10) + chr(10)
            for s in sponsors:
                _sp_lines += f"   📢 @{s}" + chr(10)
            _sp_lines += "   ⚠️ Без подписки ключ не дадут"
            _sp_lines += chr(10) + chr(10)
            _step = "4️⃣"
        else:
            _sp_lines = ""
            _step = "3️⃣"
        try:
            with open("/etc/UDPCustom/my_keys_empty.txt", encoding="utf-8") as _f:
                _tpl = _f.read()
            _tpl = _tpl.replace("{primary}", primary)
            _tpl = _tpl.replace("{sponsors_block}", _sp_lines)
            _tpl = _tpl.replace("{step}", _step)
            _tpl = _tpl.replace("{hours}", str(_hours))
            _tpl = _tpl.replace("{gb}", str(_gb))
            _tpl = _tpl.replace("{devices}", str(_dev))
            _tpl = _tpl.replace("{support}", _support or "")
            lines.append(_tpl)
        except Exception as _e:
            # Fallback — старая логика
            lines.append("━━━━━━━━━━━━━━━━━━━━")
            lines.append("🎁 <b>КАК ПОЛУЧИТЬ БЕСПЛАТНЫЙ ТЕСТ</b>")
            lines.append("━━━━━━━━━━━━━━━━━━━━")
            lines.append("")
            lines.append(f"1️⃣ Зайди в канал @{primary}")
            lines.append("2️⃣ Поставь 👍 лайки на 3 последних поста")
            lines.append("")
            if sponsors:
                lines.append("3️⃣ Подпишись на спонсоров:")
                for s in sponsors:
                    lines.append(f"   📢 @{s}")
                lines.append("")
            lines.append(f"Найди в @{primary} пост с кнопкой «💎 Получить VIP-ключ»")
            lines.append("")
            lines.append("━━━━━━━━━━━━━━━━━━━━")
            lines.append(f"🎁 Тест:  {_hours} часов · {_gb} ГБ · {_dev} устр.")
            lines.append(f"💎 VIP:   {_support}")
    else:
        for kk, k in items:
            if k['expires_at'] == 0:
                t = "♾ бессрочно"
            else:
                left = k['expires_at'] - int(time.time())
                t = _human_time(left) if left > 0 else "❌ истёк"
            used = _human_bytes(k['traffic_used'])
            if k['traffic_limit'] > 0:
                limit = _human_bytes(k['traffic_limit'])
                traffic_str = f"{used} / {limit}"
            else:
                traffic_str = f"{used} / ∞"
            icon = "💎" if kk == 'vip' else "🎁"
            name_line = k.get('client_name') or ''
            lines.append(f"{icon} <b>{k['login']}</b>")
            lines.append(f"     ⏰ {t} · 📊 {traffic_str}")
            lines.append("")
        lines.append("<i>Тапни по ключу — детали и конфиг</i>")
    text = NL.join(lines)

    keyboard = {'inline_keyboard': []}
    if not items:
        me = _tg(token, 'getMe')
        bot_u = me['result'].get('username', '') if me and me.get('ok') else ''
        keyboard['inline_keyboard'].append([
            {'text': '💎 Получить VIP-ключ', 'url': f'https://t.me/{bot_u}?start=go'}
        ])
        keyboard['inline_keyboard'].append([
            {'text': '💎 Купить VIP ключ', 'callback_data': 'cab_buy_vip'}
        ])
    else:
        keyboard['inline_keyboard'].append([
            {'text': f"🎁 Тестовые ({len(test_keys)})", 'callback_data': 'cab_keys_test'},
            {'text': f"💎 VIP ({len(vip_keys)})", 'callback_data': 'cab_keys_vip'}
        ])
        # Кнопки: ключ + сброс пароля + продлить (VIP) + удалить
        for kk, k in items[:10]:
            icon = "💎" if kk == 'vip' else "🎁"
            row = [
                {'text': f"{icon} {k['login']}", 'callback_data': f"cab_key:{k['login']}"},
                {'text': '🔄', 'callback_data': f"cab_key_reset:{k['login']}"}
            ]
            row.append({'text': '🗑', 'callback_data': f"cab_key_del:{k['login']}"})
            keyboard['inline_keyboard'].append(row)
    keyboard['inline_keyboard'].append([
        {'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}
    ])

    if msg_id:
        _edit(token, chat_id, msg_id, text, keyboard)
    else:
        _send(token, chat_id, text, keyboard)


def show_key_reset_confirm(cfg, chat_id, user_id, key_name, msg_id=None):
    """Подтверждение обновления конфига (HWID + пароль)."""
    token = cfg['BOT_TOKEN']
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "\u274C  Ключ не найден")
        return
    # Открытый VIP-ключ — пароль меняется, HWID не запрашивается
    # VIP-ключи обновляются без HWID, тестовые — строго через HWID
    _open_vip = key_name.startswith('vip_')
    NL = chr(10)
    if _open_vip:
        text = NL.join([
            "\U0001F504 <b>ОБНОВИТЬ ПАРОЛЬ?</b>",
            "\u2501"*20,
            "",
            f"\U0001F511 Логин: <code>{key_name}</code>",
            "",
            "\u2501"*20,
            "\U0001F513 <b>Ключ открытый</b>",
            "",
            "HWID запрашиваться не будет,",
            "конфиг останется открытым",
            f"(до {key['devices']} устройств).",
            "",
            "\U0001F4F2 <b>Пригодится, если:</b>",
            "  \u2022 кто-то узнал пароль",
            "  \u2022 нужно обновить доступ",
            "",
            "Старый конфиг <b>перестанет работать</b>.",
        ])
    else:
        text = NL.join([
            "\U0001F504 <b>ОБНОВИТЬ КОНФИГ?</b>",
            "\u2501"*20,
            "",
            f"\U0001F511 Логин: <code>{key_name}</code>",
            "",
            "\u2501"*20,
            "\u26A0\uFE0F <b>Важно!</b>",
            "",
            "Будет создан новый конфиг,",
            "привязанный к <b>текущему устройству</b>.",
            "",
            "\U0001F4F2 <b>Пригодится, если:</b>",
            "  \u2022 сменил телефон",
            "  \u2022 переустановил приложение",
            "  \u2022 сменился HWID",
            "",
            "Старый конфиг <b>перестанет работать</b>.",
        ])
    kb = {'inline_keyboard': [
        [{'text': '\U0001F504 Обновить', 'callback_data': f'cab_key_resethwid:{key_name}'}],
        [{'text': '\u2B05\uFE0F Отмена', 'callback_data': f'cab_key:{key_name}'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)



def ask_key_hwid(cfg, chat_id, user_id, key_name, msg_id=None):
    """Просит HWID для обновления конфига. Сохраняет pending."""
    token = cfg['BOT_TOKEN']
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "\u274C  Ключ не найден")
        return
    try:
        db.set_pending(user_id, f'cab_key_hwid:{key_name}')
    except Exception as e:
        cab_log.error(f"set_pending cab_key_hwid: {e}")
    NL = chr(10)
    text = NL.join([
        "\U0001F194 <b>Отправь свой HWID</b>",
        "\u2501"*20,
        "HWID \u2014 это ID устройства.",
        "Новый конфиг будет привязан к нему.",
        "",
        "Как узнать:",
        "DarkTunnel \u2192 \u2699\uFE0F Settings \u2192 внизу <b>Hardware ID</b>",
        "",
        "\U0001F4CB Скопируй и отправь сюда:",
    ])
    kb = {'inline_keyboard': [
        [{'text': '\u2B05\uFE0F Отмена', 'callback_data': f'cab_key:{key_name}'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def rotate_key_password(key_name):
    """Меняет только пароль ключа (HWID не трогает). Возвращает новый пароль или None.
    Используется админ-панелью при переключении открытый/закрытый конфиг."""
    import subprocess as _sp
    import secrets as _sec
    import string as _str
    import os as _os
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key:
        return None
    alphabet = _str.ascii_letters + _str.digits
    new_password = ''.join(_sec.choice(alphabet) for _ in range(12))
    _devices = int(key['devices']) if key and key.get('devices') else 1
    _traffic_limit = int(key['traffic_limit']) if key and key.get('traffic_limit') else 0
    _exp_ts = int(key['expires_at']) if key and key.get('expires_at') else 0
    _exp_date = time.strftime('%Y-%m-%d', time.localtime(_exp_ts + 172800)) if _exp_ts else ''
    bash_script = f"""
set -e
username="{key_name}"
password="{new_password}"
devices={_devices}
traffic_bytes={_traffic_limit}
exp_ts={_exp_ts}
exp_date="{_exp_date}"
if ! id -u "$username" >/dev/null 2>&1; then
    useradd -M -s /bin/false "$username"
fi
echo "$username:$password" | chpasswd
usermod -s /bin/false "$username" 2>/dev/null || true
grep -q "^${{username}}$" /etc/UDPCustom/users.db 2>/dev/null || echo "$username" >> /etc/UDPCustom/users.db
sort -u -o /etc/UDPCustom/users.db /etc/UDPCustom/users.db
mkdir -p /etc/UDPCustom/limits /etc/UDPCustom/traffic /etc/UDPCustom/traffic_limits /etc/UDPCustom/expire_ts /etc/UDPCustom/passwords
echo "$devices" > "/etc/UDPCustom/limits/$username"
if [ "$traffic_bytes" -gt 0 ]; then
    echo "$traffic_bytes" > "/etc/UDPCustom/traffic_limits/$username"
fi
[ -f "/etc/UDPCustom/traffic/$username" ] || echo "0" > "/etc/UDPCustom/traffic/$username"
uid=$(id -u "$username")
if iptables -L VPN_TRAFFIC -n >/dev/null 2>&1; then
    iptables -C VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || \
        iptables -A VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || true
fi
if [ -n "$exp_date" ]; then
    chage -E "$exp_date" "$username" 2>/dev/null || true
fi
echo "$exp_ts" > "/etc/UDPCustom/expire_ts/$username"
echo "$password" > "/etc/UDPCustom/passwords/$username"
chmod 600 "/etc/UDPCustom/passwords/$username"
echo "OK"
"""
    try:
        _r = _sp.run(['bash', '-c', bash_script], capture_output=True, text=True, timeout=30)
        if 'OK' not in _r.stdout:
            cab_log.error(f"rotate bash error: {_r.stderr}")
            return None
    except Exception as e:
        cab_log.error(f"rotate bash exception: {e}")
        return None
    try:
        with open(f"{PASSWORDS_DIR}/{key_name}", 'w') as f:
            f.write(new_password)
        _os.chmod(f"{PASSWORDS_DIR}/{key_name}", 0o600)
    except Exception as e:
        cab_log.error(f"rotate passwd file: {e}")
    # Синхронизация нового пароля на все ноды
    try:
        _dev_lim = None
        _exp_ts_sync = None
        try:
            _dev_lim = int(key['devices']) if key and key['devices'] else None
        except Exception:
            _dev_lim = None
        try:
            _exp_ts_sync = int(key['expires_at']) if key and key['expires_at'] else None
        except Exception:
            _exp_ts_sync = None
        sync_res = nc.sync_user_to_all_nodes(key_name, new_password, action="add", device_limit=_dev_lim, exp_ts=_exp_ts_sync)
        for node_name, (ok, msg) in sync_res.items():
            cab_log.info(f"rotate sync {key_name} -> {node_name}: {'OK' if ok else 'FAIL'} {msg}")
        try:
            nc.unban_all_nodes()
            cab_log.info(f"rotate unban_all_nodes done for {key_name}")
        except Exception as _e:
            cab_log.error(f"rotate unban_all_nodes failed: {_e}")
    except Exception as e:
        cab_log.error(f"Node sync rotate failed for {key_name}: {e}")
    try:
        new_trojan_pwd = ''.join(_sec.choice('0123456789abcdef') for _ in range(16))
        db.execute("UPDATE vip_keys SET password=?, trojan_password=?, hwid='' WHERE login=?", (new_password, new_trojan_pwd, key_name))
        db.execute("UPDATE test_keys SET password=?, hwid='' WHERE login=?", (new_password, key_name))
        _sp.Popen(['python3', '/usr/local/bin/vpn-xray-sync.py'], stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
    except Exception as e:
        cab_log.error(f"rotate db update: {e}")
    return new_password

def do_key_reset_hwid(cfg, chat_id, user_id, key_name, new_hwid, msg_id=None):
    """Меняет пароль Linux-юзера + обновляет hwid и password в БД."""
    import subprocess as _sp
    import secrets as _sec
    import string as _str
    import os as _os
    token = cfg['BOT_TOKEN']
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "\u274C  Ключ не найден")
        return
    alphabet = _str.ascii_letters + _str.digits
    new_password = ''.join(_sec.choice(alphabet) for _ in range(12))
    # Полный блок как при создании: гарантируем shell, файлы, лимиты
    _devices = int(key['devices']) if key and key.get('devices') else 1
    _traffic_limit = int(key['traffic_limit']) if key and key.get('traffic_limit') else 0
    _exp_ts = int(key['expires_at']) if key and key.get('expires_at') else 0
    _days_left = max(1, (_exp_ts - int(time.time())) // 86400) if _exp_ts else 30
    _exp_date = time.strftime('%Y-%m-%d', time.localtime(_exp_ts + 172800)) if _exp_ts else ''

    bash_script = f"""
set -e
username="{key_name}"
password="{new_password}"
devices={_devices}
traffic_bytes={_traffic_limit}
exp_ts={_exp_ts}
exp_date="{_exp_date}"

# Гарантируем юзера и правильный shell
if ! id -u "$username" >/dev/null 2>&1; then
    useradd -M -s /bin/false "$username"
fi
echo "$username:$password" | chpasswd
usermod -s /bin/false "$username" 2>/dev/null || true

# users.db
grep -q "^${{username}}$" /etc/UDPCustom/users.db 2>/dev/null || echo "$username" >> /etc/UDPCustom/users.db
sort -u -o /etc/UDPCustom/users.db /etc/UDPCustom/users.db

# Лимиты
mkdir -p /etc/UDPCustom/limits /etc/UDPCustom/traffic /etc/UDPCustom/traffic_limits /etc/UDPCustom/expire_ts /etc/UDPCustom/passwords
echo "$devices" > "/etc/UDPCustom/limits/$username"

# Лимит трафика (счётчик НЕ трогаем — только предел)
if [ "$traffic_bytes" -gt 0 ]; then
    echo "$traffic_bytes" > "/etc/UDPCustom/traffic_limits/$username"
fi
[ -f "/etc/UDPCustom/traffic/$username" ] || echo "0" > "/etc/UDPCustom/traffic/$username"

# iptables
uid=$(id -u "$username")
if iptables -L VPN_TRAFFIC -n >/dev/null 2>&1; then
    iptables -C VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || \
        iptables -A VPN_TRAFFIC -m owner --uid-owner "$uid" -j RETURN 2>/dev/null || true
fi

# Срок действия
if [ -n "$exp_date" ]; then
    chage -E "$exp_date" "$username" 2>/dev/null || true
fi
echo "$exp_ts" > "/etc/UDPCustom/expire_ts/$username"
echo "$password" > "/etc/UDPCustom/passwords/$username"
chmod 600 "/etc/UDPCustom/passwords/$username"
echo "OK"
"""
    try:
        _r = _sp.run(['bash', '-c', bash_script], capture_output=True, text=True, timeout=30)
        if 'OK' not in _r.stdout:
            cab_log.error(f"reset bash error: {_r.stderr}")
    except Exception as e:
        cab_log.error(f"reset bash exception: {e}")
    # Синхронизация нового пароля на ноды
    try:
        _dev_lim = None
        _exp_ts = None
        try:
            _dev_lim = int(key['devices']) if key and key['devices'] else None
        except Exception:
            _dev_lim = None
        try:
            _exp_ts = int(key['expires_at']) if key and key['expires_at'] else None
        except Exception:
            _exp_ts = None
        sync_res = nc.sync_user_to_all_nodes(key_name, new_password, action="add", device_limit=_dev_lim, exp_ts=_exp_ts)
        for node_name, (ok, msg) in sync_res.items():
            cab_log.info(f"sync passwd {key_name} -> {node_name}: {'OK' if ok else 'FAIL'} {msg}")
        # Разбаниваем всех на нодах (клиент мог попасть в бан после старого пароля)
        try:
            nc.unban_all_nodes()
            cab_log.info(f"unban_all_nodes done for reset {key_name}")
        except Exception as _e:
            cab_log.error(f"unban_all_nodes failed: {_e}")
    except Exception as e:
        cab_log.error(f"Node sync passwd failed for {key_name}: {e}")
    try:
        with open(f"{PASSWORDS_DIR}/{key_name}", 'w') as f:
            f.write(new_password)
        _os.chmod(f"{PASSWORDS_DIR}/{key_name}", 0o600)
    except Exception as e:
        cab_log.error(f"password file error: {e}")
    try:
        db.update_key_hwid_password(key_name, new_hwid, new_password)
    except Exception as e:
        cab_log.error(f"db update error: {e}")
    NL = chr(10)
    text = NL.join([
        "\u2705  <b>КОНФИГ ОБНОВЛЁН</b>",
        "\u2501"*20,
        "",
        f"\U0001F511 Логин: <code>{key_name}</code>",
        "",
        "\u2501"*20,
        "\U0001F4F2 <b>Что делать:</b>",
        "1. Удали старый конфиг из DarkTunnel",
        "2. Скачай новый из сообщения ниже",
        "3. Импортируй и подключись",
    ])
    kb = {'inline_keyboard': [[{'text': '🔑 Мои ключи', 'callback_data': 'cab_keys'}, {'text': '👤 Личный кабинет', 'callback_data': 'cab_main'}]]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)
    # Автоотправка .dark после сброса
    try:
        threading.Thread(target=send_dark_files_all_nodes, args=(cfg, chat_id, user_id, key_name), daemon=True).start()
    except Exception as _e:
        cab_log.error(f"auto send_dark on reset: {_e}")
    cab_log.info(f"Key config reset (hwid+pw): {key_name} by tg={user_id}")


def show_key_delete_confirm(cfg, chat_id, user_id, key_name, msg_id=None):
    """Подтверждение удаления ключа с расчётом возврата"""
    token = cfg['BOT_TOKEN']

    # Ищем ключ
    key = db.get_test_key(key_name)
    kind = 'test'
    if not key:
        key = db.get_vip_key(key_name)
        kind = 'vip'
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "❌ Ключ не найден")
        return

    now = int(time.time())
    exp = key['expires_at'] or 0
    created = key['created_at'] or now

    # Считаем остаток
    if exp == 0:
        left_days = None
    elif exp > now:
        left_days = (exp - now) / 86400
    else:
        left_days = 0

    # Считаем возврат для VIP
    refund = 0.0
    if kind == 'vip':
        price = float(key.get('price_paid') or 0)
        total_secs = max(1, exp - created) if exp > 0 else 0
        left_secs = max(0, exp - now) if exp > 0 else 0
        if total_secs > 0 and price > 0:
            refund = price * (left_secs / total_secs) * 0.8
            refund = round(refund, 2)

    NL = chr(10)
    icon = "💎" if kind == 'vip' else "🎁"
    lines = [
        "🗑 <b>УДАЛИТЬ КЛЮЧ?</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"{icon} Логин: <code>{key_name}</code>",
    ]
    if exp > 0 and left_days is not None:
        if left_days >= 1:
            lines.append(f"⏰ Осталось: <b>{left_days:.0f} дней</b>")
        else:
            hours = int(left_days * 24)
            lines.append(f"⏰ Осталось: <b>{hours} ч</b>")
    elif exp == 0:
        lines.append("⏰ Срок: <b>бессрочно</b>")

    if kind == 'vip':
        lines.append(f"💰 Куплено за: <b>{float(key.get('price_paid') or 0):.2f} USDT</b>")
        lines.append("")
        lines.append("━━━━━━━━━━━━━━━━━━━━")
        if refund > 0:
            lines.append(f"💵 Возврат на баланс: <b>{refund:.2f} USDT</b>")
            lines.append(f"<i>(пропорционально остатку срока)</i>")
        else:
            lines.append("💵 Возврат: <b>0.00 USDT</b>")
    else:
        lines.append("")
        lines.append("━━━━━━━━━━━━━━━━━━━━")
        lines.append("⚠️ <i>Тестовые ключи бесплатны — возврат не положен</i>")

    lines.append("")
    lines.append("━━━━━━━━━━━━━━━━━━━━")
    if kind == "vip" and refund > 0:
        lines.append("")
        lines.append("⚠️ <b>Важно!</b> С возврата удерживается комиссия <b>20%</b>")
        lines.append("   (это покрывает расходы на выпуск и обслуживание ключа)")
    lines.append("Это действие нельзя отменить.")
    text = NL.join(lines)

    btn_text = f"✅ Удалить" + (f" (+{refund:.2f} USDT)" if refund > 0 else "")
    kb = {'inline_keyboard': [
        [{'text': btn_text, 'callback_data': f'cab_key_delok:{key_name}'}],
        [{'text': '⬅️ Отмена', 'callback_data': 'cab_keys'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_extend_tariffs(cfg, chat_id, user_id, key_name, msg_id=None):
    """Экран выбора тарифа для продления VIP-ключа."""
    token = cfg['BOT_TOKEN']
    key = db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "\u274C Ключ не найден")
        return
    tariffs = _parse_vip_tariffs(cfg)
    if not tariffs:
        _send(token, chat_id, "\u274C Тарифы не настроены")
        return
    balance = db.get_balance(user_id)
    NL = chr(10)
    lines = [
        "\U0001F48E <b>ПРОДЛЕНИЕ КЛЮЧА</b>",
        "\u2501"*20,
        "",
        f"\U0001F511 Ключ: <code>{key_name}</code>",
        f"\U0001F4B0 Баланс: <b>{balance:.2f} USDT</b>",
        "",
        "\u2501"*20,
        "Выбери тариф для продления:",
        "",
        "<i>Срок и трафик добавятся к текущим,</i>",
        "<i>устройств — по новому тарифу.</i>",
    ]
    text = NL.join(lines)
    kb_rows = []
    for i, t in enumerate(tariffs, 1):
        btn = f"\U0001F48E +{t['days']}д · {t['gb']}ГБ · {t['devices']}устр · {t['price']:.2f}$"
        kb_rows.append([{'text': btn, 'callback_data': f'cab_extend_pick:{key_name}:{i}'}])
    kb_rows.append([{'text': '\u2B05\uFE0F Отмена', 'callback_data': f'cab_key:{key_name}'}])
    kb = {'inline_keyboard': kb_rows}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)

def show_extend_confirm(cfg, chat_id, user_id, key_name, tariff_idx, msg_id=None):
    """Подтверждение продления."""
    token = cfg['BOT_TOKEN']
    key = db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "\u274C Ключ не найден")
        return
    tariffs = _parse_vip_tariffs(cfg)
    if not tariffs or tariff_idx < 1 or tariff_idx > len(tariffs):
        _send(token, chat_id, "\u274C Тариф не найден")
        return
    t = tariffs[tariff_idx - 1]
    balance = db.get_balance(user_id)
    if balance < t['price']:
        _send(token, chat_id, f"\u274C Недостаточно средств. Нужно {t['price']:.2f} USDT, у тебя {balance:.2f}")
        return
    now = int(time.time())
    cur_exp = key.get('expires_at') or 0
    cur_used = key.get('traffic_used') or 0
    cur_limit = key.get('traffic_limit') or 0
    new_exp = (cur_exp if cur_exp > now else now) + int(t['days']) * 86400
    new_limit = int(t['gb']) * 1073741824
    NL = chr(10)
    from datetime import datetime as _dt
    lines = [
        "\U0001F48E <b>ПОДТВЕРДИ ПРОДЛЕНИЕ</b>",
        "\u2501"*20,
        "",
        f"\U0001F511 Ключ: <code>{key_name}</code>",
        f"\U0001F4E6 Тариф: <b>+{t['days']}д · {t['gb']}ГБ · {t['devices']}устр</b>",
        f"\U0001F4B5 Цена: <b>{t['price']:.2f} USDT</b>",
        f"\U0001F4B0 Баланс: <b>{balance:.2f} USDT</b>",
        "",
        "\u2501"*20,
        "<b>Что изменится:</b>",
        "",
        f"\u23F0 Срок: <code>{_dt.fromtimestamp(cur_exp).strftime('%d.%m.%Y') if cur_exp else '—'}</code> \u2192 <code>{_dt.fromtimestamp(new_exp).strftime('%d.%m.%Y')}</code>",
        f"\U0001F4CA Лимит трафика: <code>{_human_bytes(cur_limit)}</code> \u2192 <code>{_human_bytes(new_limit)}</code>",
        f"\U0001F4F1 Устройств: <code>{key.get('devices',1)}</code> \u2192 <code>{t['devices']}</code>",
        "",
        f"<i>Использовано трафика сохранится ({_human_bytes(cur_used)})</i>",
    ]
    text = NL.join(lines)
    kb = {'inline_keyboard': [
        [{'text': f'\u2705 Оплатить {t['price']:.2f} USDT', 'callback_data': f'cab_extend_pay:{key_name}:{tariff_idx}'}],
        [{'text': '\u2B05\uFE0F Отмена', 'callback_data': f'cab_key:{key_name}'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)

def do_key_extend(cfg, chat_id, user_id, key_name, tariff_idx, msg_id=None):
    """Выполняет продление VIP-ключа."""
    token = cfg['BOT_TOKEN']
    key = db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "\u274C Ключ не найден")
        return
    tariffs = _parse_vip_tariffs(cfg)
    if not tariffs or tariff_idx < 1 or tariff_idx > len(tariffs):
        _send(token, chat_id, "\u274C Тариф не найден")
        return
    t = tariffs[tariff_idx - 1]
    balance = db.get_balance(user_id)
    if balance < t['price']:
        _send(token, chat_id, f"\u274C Недостаточно средств")
        return
    # Списываем
    try:
        db.add_balance(user_id, -t['price'], method='purchase',
                       meta={'tariff': f'extend_{t["days"]}d', 'key': key_name})
    except Exception as e:
        cab_log.error(f"extend balance charge: {e}")
        _send(token, chat_id, f"\u274C Ошибка списания: {e}")
        return
    now = int(time.time())
    cur_exp = key.get('expires_at') or 0
    cur_used = key.get('traffic_used') or 0
    new_exp = (cur_exp if cur_exp > now else now) + int(t['days']) * 86400
    new_limit = int(t['gb']) * 1073741824
    # Обновляем БД
    try:
        db.execute(
            "UPDATE vip_keys SET expires_at=?, traffic_limit=?, devices=?, tariff=? WHERE login=?",
            (new_exp, new_limit, int(t['devices']), f"vip_{t['days']}d", key_name)
        )
    except Exception as e:
        cab_log.error(f"extend DB update: {e}")
    # Берем текущий пароль (НЕ меняем его при продлении, чтобы старый конфиг работал)
    new_pw = key.get('password')
    # Синхронизируем обновленные сроки и лимиты на ноды
    try:
        _dev_lim = int(t['devices'])
        sync_res = nc.sync_user_to_all_nodes(key_name, new_pw, action="add", device_limit=_dev_lim, exp_ts=new_exp)
        for node_name, (ok, msg) in sync_res.items():
            cab_log.info(f"extend sync {key_name} -> {node_name}: {'OK' if ok else 'FAIL'} {msg}")
    except Exception as e:
        cab_log.error(f"extend sync nodes: {e}")
    # Обновляем срок в expire_ts и chage
    import subprocess as _sp
    try:
        _sp.run(['bash', '-c',
            f'echo {new_exp} > /etc/UDPCustom/expire_ts/{key_name}; '
            f'echo {new_limit} > /etc/UDPCustom/traffic_limits/{key_name}; '
            f'echo {t["devices"]} > /etc/UDPCustom/limits/{key_name}; '
            f'chage -E $(date -d "@{new_exp + 172800}" +%Y-%m-%d) {key_name}'
        ], capture_output=True, timeout=15)
    except Exception as e:
        cab_log.error(f"extend linux update: {e}")
    # Уведомление админу о продлении
    try:
        _admin_id = cfg.get('ADMIN_ID', '')
        if _admin_id:
            _u = db.get_user(user_id) or {}
            _date_str = time.strftime('%d.%m.%Y %H:%M', time.localtime(new_exp))
            _a_msg = chr(10).join([
                "🔄 <b>ПРОДЛЕНИЕ VIP</b>",
                "",
                f"👤 Имя: {_u.get('first_name') or '—'}",
                f"🆔 ID: <code>{user_id}</code>",
                f"📱 @{_u.get('username') or '—'}",
                "",
                f"📦 +{t['days']}д / {t['gb']}ГБ / {t['devices']} устр.",
                f"💵 {t['price']:.2f} USDT",
                f"🔑 Ключ: <code>{key_name}</code>",
                f"📅 Новый срок: {_date_str}"
            ])
            _tg(token, 'sendMessage', {'chat_id': _admin_id, 'text': _a_msg, 'parse_mode': 'HTML'})
    except Exception as e:
        cab_log.error(f"Admin extend notification error: {e}")

    # Уведомление юзеру
    NL = chr(10)
    from datetime import datetime as _dt
    _txt = NL.join([
        "\u2705 <b>КЛЮЧ ПРОДЛЁН</b>",
        "\u2501"*20,
        "",
        f"\U0001F511 Ключ: <code>{key_name}</code>",
        f"\U0001F4E6 Тариф: <b>+{t['days']}д · {t['gb']}ГБ · {t['devices']}устр</b>",
        f"\U0001F4B5 Списано: <b>{t['price']:.2f} USDT</b>",
        f"\U0001F4B0 Баланс: <b>{db.get_balance(user_id):.2f} USDT</b>",
        "",
        f"\u23F0 Новый срок до: <code>{_dt.fromtimestamp(new_exp).strftime('%d.%m.%Y %H:%M')}</code>",
        "",
        "\U0001F513 Твой конфиг остаётся действительным,",
        "если нужен новый пароль — пересоздай конфиг.",
    ])
    kb = {'inline_keyboard': [
        [{'text': '\U0001F4F2 Получить конфиг', 'callback_data': f'cab_dt:{key_name}'}],
        [{'text': '\u2B05\uFE0F К ключу', 'callback_data': f'cab_key:{key_name}'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, _txt, kb)
    else:
        _send(token, chat_id, _txt, kb)
    cab_log.info(f"VIP extended {key_name} by user {user_id}: +{t['days']}d/{t['gb']}GB/{t['devices']}dev")

def format_key_card(cfg, key_name):
    """Единый формат карточки ключа. Возвращает (text, keyboard)."""
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key:
        return None, None
    is_vip = key_name.startswith('vip_')
    icon = "💎" if is_vip else "🎁"
    now = int(time.time())
    exp_ts = key.get('expires_at') or 0
    if exp_ts == 0:
        t_left = "♾"
    elif exp_ts > now:
        t_left = _human_time(exp_ts - now)
    else:
        t_left = "❌  истёк"
    used = key.get('traffic_used') or 0
    limit = key.get('traffic_limit') or 0
    def _gb(b):
        try: b = int(b)
        except: return "0"
        if b >= 1073741824:
            v = b / 1073741824
            return f"{v:.0f}" if v == int(v) else f"{v:.1f}"
        if b >= 1048576: return f"{b/1048576:.0f}M"
        if b >= 1024: return f"{b/1024:.0f}K"
        return f"{b}B"
    traffic = f"{_gb(used)}/{_gb(limit)} GB" if limit else f"{_gb(used)}/∞"
    devices = key.get('devices', 1)
    
    _locs = []
    try:
        import sqlite3 as _sq
        _con = _sq.connect("/etc/UDPCustom/vpn.db")
        _rows = _con.execute("SELECT name FROM nodes WHERE is_active=1 AND (is_master=1 OR status='online') ORDER BY is_master DESC, id").fetchall()
        _con.close()
        _locs = [r[0] for r in _rows]
    except Exception as _e:
        cab_log.error(f"format_key_card locs: {_e}")
        
    _flags = []
    for _l in _locs:
        _em = ''
        for _ch in _l:
            if ord(_ch) > 0x1F000:
                _em += _ch
        _flags.append(_em if _em else _l[:2].upper())
    flags_str = ' '.join(_flags) if _flags else '🇩🇪'
    
    NL = chr(10)
    lines = [
        f"{icon} <b>{key_name}</b>",
        f"⏰   {t_left}  ·  📊 {traffic}  ·  📱 {devices}",
        "",
        f"📡 Локации: {flags_str}",
        "",
        "<b>👇 Выбери конфиг для устройства:</b>",
        "📱 <b>Android</b>: файл <code>.dark</code>",
        "🍏 <b>iPhone</b>: подписка NPV",
        "💻 <b>ПК</b>: подписка ArsenVPN",
        "🚀 <b>Trojan</b>: для всех устройств",
        "",
        "<i>Нажми на кнопку ниже.</i>"
    ]
    text = NL.join(lines)
    
    kb = {'inline_keyboard': []}
    if is_vip:
        kb['inline_keyboard'].append([
            {'text': '⏰ Продлить', 'callback_data': f'cab_key_extend:{key_name}'}
        ])
        
    kb['inline_keyboard'].append([
        {'text': '📱 Android', 'callback_data': f'cab_darkfile:{key_name}'},
        {'text': '🍏 iPhone', 'callback_data': f'cab_npvt:{key_name}'}
    ])
    kb['inline_keyboard'].append([
        {'text': '💻 ПК', 'callback_data': f'cab_pcsub:{key_name}'},
        {'text': '🚀 Trojan', 'callback_data': f'cab_gen_trojan:{key_name}'}
    ])
    
    kb['inline_keyboard'].append([
        {'text': '🔑 Ключи', 'callback_data': 'cab_keys'},
        {'text': '👤 Кабинет', 'callback_data': 'cab_main'}
    ])
    return text, kb

def send_npvt_file(cfg, chat_id, user_id, key_name):
    token = cfg['BOT_TOKEN']
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "❌ Ключ не найден")
        return

    _dom = "de.cdnstore.shop"
    try:
        import re
        _dom = re.search(r'DOMAIN="([^"]+)"', open("/etc/UDPCustom/domain.conf").read()).group(1)
    except: pass

    try:
        import sys, os
        sys.path.append(os.path.dirname(__file__))
        import gdrive_helper
        sub_url = gdrive_helper.get_drive_link(key_name, "sub") or f"https://{_dom}/sub/{key_name}"
    except Exception:
        sub_url = f"https://{_dom}/sub/{key_name}"
    NL = chr(10)
    text = NL.join([
        "🍏 <b>Подписка для iPhone (NPV Tunnel)</b>",
        "",
        "1. Скачай приложение: <a href='https://apps.apple.com/us/app/npv-tunnel/id1629465476'>App Store</a>",
        "2. Перейди во вкладку <b>Configs</b> (внизу по центру)",
        "3. Нажми на кнопку <b>➕</b> в правом нижнем углу",
        "4. Выбери <b>Add subscription</b> и вставь ссылку ниже" + chr(10) + chr(10) + \
                "🚀 <b>Также доступен Trojan (WS) для NekoBox / v2rayNG.</b>",
        "",
        f"<code>{sub_url}</code>"
    ])
    _kb = {'inline_keyboard': [[{'text': '⬅️ Назад к ключу', 'callback_data': f'cab_key:{key_name}'}]]}
    
    _send_instr(token, chat_id, text, _kb)

def _send_instr(token, chat_id, text, kb=None):
    import os
    instr_file = f"/tmp/smart_instr_{chat_id}"
    if os.path.exists(instr_file):
        try:
            old_id = int(open(instr_file).read().strip())
            _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': old_id})
        except: pass
        try: os.remove(instr_file)
        except: pass

    # Удаляем также предыдущее главное сообщение (например, "Ключ продлён"), чтобы не засорять чат
    main_file = f"{SMART_DIR}/{chat_id}"
    if os.path.exists(main_file):
        try:
            old_main_id = int(open(main_file).read().strip())
            # Проверяем, что это не сообщение с клавиатурой
            kb_file = f"{SMART_DIR}/{chat_id}_kb"
            is_kb = False
            if os.path.exists(kb_file):
                if int(open(kb_file).read().strip()) == old_main_id:
                    is_kb = True
            
            if not is_kb:
                _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': old_main_id})
        except: pass
        try: os.remove(main_file)
        except: pass
    res = _tg(token, 'sendMessage', {'chat_id': chat_id, 'text': text, 'reply_markup': kb, 'parse_mode': 'HTML', 'disable_web_page_preview': True})
    if res and res.get('ok'):
        try: open(instr_file, 'w').write(str(res['result']['message_id']))
        except: pass
    return res


def send_pdf_document(token, chat_id, file_path, caption):
    import urllib.request, os
    if not os.path.exists(file_path): return False
    boundary = '----WebKitFormBoundary7MA4YWxkTrZu0gW'
    body = []
    body.append(f'--{boundary}')
    body.append('Content-Disposition: form-data; name="chat_id"')
    body.append('')
    body.append(str(chat_id))
    body.append(f'--{boundary}')
    body.append('Content-Disposition: form-data; name="caption"')
    body.append('')
    body.append(caption)
    body.append(f'--{boundary}')
    body.append('Content-Disposition: form-data; name="parse_mode"')
    body.append('')
    body.append('HTML')
    body.append(f'--{boundary}')
    body.append(f'Content-Disposition: form-data; name="document"; filename="{os.path.basename(file_path)}"')
    body.append('Content-Type: application/pdf')
    body.append('')
    
    with open(file_path, 'rb') as f:
        file_data = f.read()
        
    body_bytes = '\r\n'.join(body).encode('utf-8') + b'\r\n' + file_data + f'\r\n--{boundary}--\r\n'.encode('utf-8')
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendDocument",
        data=body_bytes,
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'}
    )
    try:
        import json
        r = urllib.request.urlopen(req, timeout=30)
        resp = json.loads(r.read().decode())
        if resp.get('ok'): return resp['result']['message_id']
    except Exception as e:
        cab_log.error(f"send_pdf error: {e}")
    return None

def show_key_detail(cfg, chat_id, user_id, key_name, msg_id=None):
    try:
        token = cfg['BOT_TOKEN']
        # Очищаем старые .dark файлы перед показом карточки
        try: _smart_files_clear(token, chat_id)
        except: pass
        key = db.get_test_key(key_name) or db.get_vip_key(key_name)
        if not key or int(key['tg_id']) != int(user_id):
            _send(token, chat_id, "❌   Ключ не найден")
            return
        text, keyboard = format_key_card(cfg, key_name)
        if not text:
            _send(token, chat_id, "❌   Ошибка генерации карточки")
            return
        
        # Удаляем старое сообщение (чтобы обойти ошибку edit)
        if msg_id:
            try:
                _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg_id})
            except:
                pass
        
        # Шлем новое сообщение напрямую
        _tg(token, 'sendMessage', {
            'chat_id': chat_id,
            'text': text,
            'reply_markup': keyboard,
            'parse_mode': 'HTML',
            'disable_web_page_preview': True
        })
    except Exception as e:
        import traceback
        err = traceback.format_exc()
        cab_log.error(f"show_key_detail error: {err}")
        try:
            _send(token, chat_id, f"🚨 <b>ОШИБКА КЛЮЧА:</b>\n<code>{err}</code>")
        except:
            pass

def _build_dark_url_for_key(cfg, key_name, domain=None, ws_port=None, location_name=None, proxy=None):
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key: return None, None
    password = key['password']
    if not password: return None, None

    import sqlite3
    mode = "WS"
    try:
        _db = sqlite3.connect('/etc/UDPCustom/vpn.db')
        _m = _db.execute("SELECT value FROM settings WHERE key='MODE'").fetchone()
        if _m and _m[0] == 'TLS': mode = "TLS"
        _db.close()
    except: pass
    
    _loc = location_name if location_name else cfg.get("SERVER_LOCATION", "VPN")
    if domain is None: domain = get_domain()

    if not proxy: proxy = get_random_proxy()
    try: _hwid = key.get('hwid')
    except: _hwid = None
    
    # Защита от пустого HWID (чтобы не падало)
    if not _hwid or _hwid == "":
        _hwid = None
    
    if key_name.startswith('vip_'):
        try:
            if not db.is_vip_hwid_locked(key_name): _hwid = None
        except: pass

    if _hwid:
        try:
            from bot_modules import dark_gen
            import sqlite3
            
            _db = sqlite3.connect('/etc/UDPCustom/vpn.db')
            
            if mode == 'TLS':
                _tls_dom = _db.execute("SELECT tls_host FROM nodes WHERE host=? OR name=?", (domain, _loc)).fetchone()
                if _tls_dom and _tls_dom[0]:
                    domain = _tls_dom[0]
                sport = 443
                pport = 443
                if proxy and ':' in proxy:
                    _proxyhost = proxy.split(':')[0]
                    try:
                        pport = int(proxy.split(':')[1])
                    except:
                        pass
                else:
                    _proxyhost = proxy or "104.18.0.3"
                _sni_row = _db.execute("SELECT value FROM settings WHERE key='TLS_SNI'").fetchone()
                _sni = _sni_row[0] if _sni_row and _sni_row[0] else "ruzone27.shop"
                _dt_mode = "PROXY_SNI"
                _pl = _db.execute("SELECT value FROM settings WHERE key='TLS_PAYLOAD'").fetchone()
                _payload = _pl[0] if _pl else "HEAD / HTTP/1.1[crlf]Host: cdnstore.scia.net[crlf]User-Agent: Mozilla/5.0[crlf][crlf]POST / HTTP/1.1[crlf]Host: [host][crlf]Connection: upgrade[crlf]Upgrade: websocket[crlf][crlf]"
            else:
                sport = 80
                pport = 80
                _proxyhost = proxy.split(':')[0] if proxy else ""
                _sni = ""
                _dt_mode = "PROXY"
                _pl = _db.execute("SELECT value FROM settings WHERE key='WS_PAYLOAD'").fetchone()
                _payload = _pl[0] if _pl else "CONNECT / HTTP/1.1[crlf]Host: ya.ru[crlf]User-Agent: Mozilla/5.0[crlf][crlf]POST / HTTP/1.1[crlf]Host: [host][crlf]Connection: upgrade[crlf]Upgrade: websocket[crlf][crlf]"
            _db.close()

            if key_name.startswith('vip_'): _cfg_name = f"\U0001F48E VIP {_loc} {key_name[4:]}"
            elif key_name.startswith('test'): _cfg_name = f"\U0001F381 TEST {_loc} {key_name[4:]}"
            else: _cfg_name = f"\u2B50  {key_name}"

            dt_url = dark_gen.generate(
                hwid=_hwid, host=domain, port=str(sport), user=key_name, pw=password,
                proxyhost=_proxyhost, proxyport=str(pport), name=_cfg_name, payload=_payload,
                sni=_sni, mode=_dt_mode
            )
            return dt_url, _cfg_name
        except Exception as e:
            cab_log.error(f"dark_gen error: {e}")
            return None, None
    else:
        from bot_modules.cabinet import make_darktunnel_url
        dt_url = make_darktunnel_url(key_name, password, domain, ws_port, proxy, _loc)
        _cfg_name = f"VIP {_loc} {key_name[4:]}" if key_name.startswith('vip_') else f"TEST {_loc} {key_name[4:]}" if key_name.startswith('test') else key_name
        return dt_url, _cfg_name
    return None, None

def _smart_files_clear(token, chat_id):
    """Удаляет все ранее отправленные .dark файлы бота в этом чате."""
    import os as _os
    path = f"{SMART_FILES_DIR}/{chat_id}"
    if not _os.path.exists(path):
        return
    try:
        with open(path) as f:
            ids = [int(x.strip()) for x in f if x.strip().isdigit()]
        for mid in ids:
            try:
                import urllib.request as _ur, urllib.parse as _up, json as _j
                url = f"https://api.telegram.org/bot{token}/deleteMessage"
                data = _up.urlencode({'chat_id': chat_id, 'message_id': mid}).encode()
                req = _ur.Request(url, data=data)
                _ur.urlopen(req, timeout=5).read()
            except Exception:
                pass
        _os.remove(path)
    except Exception as e:
        cab_log.error(f"_smart_files_clear: {e}")

def _smart_files_save(chat_id, msg_id):
    """Сохраняет ID файла в список для удаления при следующей отправке."""
    import os as _os
    try:
        _os.makedirs(SMART_FILES_DIR, exist_ok=True)
        path = f"{SMART_FILES_DIR}/{chat_id}"
        with open(path, 'a') as f:
            f.write(f"{msg_id}\n")
    except Exception as e:
        cab_log.error(f"_smart_files_save: {e}")

def send_dark_files_all_nodes(cfg, chat_id, user_id, key_name):
    """Отправляет .dark для каждой активной ноды (мастер + online-ноды).
    Возвращает список названий локаций, куда отправка прошла успешно."""
    import os as _os, tempfile, subprocess
    token = cfg['BOT_TOKEN']
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key:
        _send(token, chat_id, "\u274C  Ключ не найден")
        return []
    if key['expires_at'] > 0 and key['expires_at'] < int(time.time()):
        _send(token, chat_id, "\u274C  Ключ истёк")
        return []

    nodes = []
    try:
        import sqlite3
        con = sqlite3.connect("/etc/UDPCustom/vpn.db")
        rows = con.execute(
            "SELECT name, host, ws_port, is_master, status FROM nodes "
            "WHERE is_active=1 AND (is_master=1 OR status='online') "
            "ORDER BY is_master DESC, id"
        ).fetchall()
        con.close()
        for nname, nhost, nws, is_master, nstatus in rows:
            if is_master:
                nodes.append((nname, get_domain(), get_ws_port()))
            else:
                nodes.append((nname, nhost, int(nws)))
    except Exception as e:
        cab_log.error(f"send_dark_files_all_nodes nodes: {e}")
        nodes.append((cfg.get("SERVER_LOCATION", "VPN"), get_domain(), get_ws_port()))

    if not nodes:
        _send(token, chat_id, "\u274C  Нет доступных нод")
        return []

    # Удаляем предыдущие .dark файлы этого чата
    try:
        _smart_files_clear(token, chat_id)
    except Exception as _e:
        cab_log.error(f"clear prev dark: {_e}")
    sent = []
    for loc_name, dom, port in nodes:
        try:
            dt_url, _cfg_name = _build_dark_url_for_key(
                cfg, key_name, domain=dom, ws_port=port, location_name=loc_name
            )
            if not dt_url:
                continue
            safe_name = key_name.replace('/', '_')
            # Короткий код из домена (de/lit/frans)
            try:
                flag = (dom or 'node').split('.')[0]
            except Exception:
                flag = 'node'
            flag = ''.join(ch for ch in flag if ch.isalnum() or ch in '_-') or 'node'
            import time as _t
            import secrets as _ss
            _suf = _ss.token_hex(3)
            fname = f"{safe_name}_{flag}_{int(_t.time())}_{_suf}.dark"
            fd, tmp_path = tempfile.mkstemp(suffix='.dark')
            with _os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(dt_url)
            caption = "\U0001F4E5 <b>" + loc_name + "</b>"
            # Отправка через urllib (чтобы получить message_id для smart-удаления)
            try:
                import urllib.request as _ur, json as _j
                with open(tmp_path, 'rb') as _f:
                    _file_data = _f.read()
                _bnd = '----SmartDark' + _ss.token_hex(8)
                _body = b''
                _body += f'--{_bnd}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'.encode('utf-8')
                _body += f'--{_bnd}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption}\r\n'.encode('utf-8')
                _body += f'--{_bnd}\r\nContent-Disposition: form-data; name="parse_mode"\r\n\r\nHTML\r\n'.encode('utf-8')
                _body += f'--{_bnd}\r\nContent-Disposition: form-data; name="document"; filename="{fname}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode('utf-8')
                _body += _file_data + b'\r\n'
                _body += f'--{_bnd}--\r\n'.encode('utf-8')
                _req = _ur.Request(
                    f"https://api.telegram.org/bot{token}/sendDocument",
                    data=_body,
                    headers={'Content-Type': f'multipart/form-data; boundary={_bnd}'}
                )
                with _ur.urlopen(_req, timeout=35) as _r:
                    _resp = _j.loads(_r.read().decode('utf-8'))
                if _resp and _resp.get('ok'):
                    _mid = _resp['result']['message_id']
                    _smart_files_save(chat_id, _mid)
                    cab_log.info(f"dark file sent: {fname} ({loc_name}) mid={_mid}")
                else:
                    cab_log.error(f"send dark fail: {_resp}")
            except Exception as _e:
                cab_log.error(f"send dark urllib: {_e}")
            sent.append(loc_name)
            try: _os.remove(tmp_path)
            except: pass
        except Exception as e:
            cab_log.error(f"send_dark_files_all_nodes {loc_name}: {e}")

    return sent


def show_darktunnel_url(cfg, chat_id, user_id, key_name, msg_id=None):
    """Показывает меню: текст + отправляет .dark файлы со всех нод."""
    token = cfg['BOT_TOKEN']
    key = db.get_test_key(key_name) or db.get_vip_key(key_name)
    if not key or int(key['tg_id']) != int(user_id):
        _send(token, chat_id, "\u274C  Ключ не найден")
        return
    if key['expires_at'] > 0 and key['expires_at'] < int(time.time()):
        _send(token, chat_id, "\u274C  Ключ истёк")
        return

    # Список активных нод (мастер + online)
    locs = []
    try:
        import sqlite3 as _sq
        _con = _sq.connect("/etc/UDPCustom/vpn.db")
        _rows = _con.execute(
            "SELECT name FROM nodes WHERE is_active=1 AND (is_master=1 OR status='online') ORDER BY is_master DESC, id"
        ).fetchall()
        _con.close()
        locs = [r[0] for r in _rows]
    except Exception as e:
        cab_log.error(f"show_darktunnel_url nodes: {e}")

    # Сразу отправляем .dark файлы со всех нод (без промежуточного сообщения)
    try:
        send_dark_files_all_nodes(cfg, chat_id, user_id, key_name)
    except Exception as _e:
        cab_log.error(f"auto send_dark_files: {_e}")
    except Exception as _e:
        cab_log.error(f"auto send_dark_files: {_e}")


def show_balance(cfg, chat_id, user_id, msg_id=None):
    """Экран баланса с последними 5 операциями"""
    token = cfg['BOT_TOKEN']
    balance = db.get_balance(user_id)
    payments = db.get_payments(user_id, limit=5, offset=0)

    NL = chr(10)
    lines = [
        "💰 <b>БАЛАНС</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        "",
        f"💵 Текущий баланс: <b>{balance:.2f} USDT</b>",
    ]
    if payments:
        lines.append("")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("📊 <b>Последние операции</b>")
        lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("")
        for p in payments:
            amt = float(p['amount'])
            sign = "+" if amt >= 0 else ""
            method = p.get('method') or 'manual'
            st = (p.get('status') or 'paid').lower()
            labels = {
                'manual': 'Пополнение от админа',
                'referral_bonus': 'Реферальный бонус',
                'promo': 'Промокод',
                'purchase': 'Покупка',
                'usdt': 'USDT-платёж',
                'crypto': 'Крипто-платёж',
                'stars': 'Telegram Stars'
            }
            label = labels.get(method, method)
            if st == 'pending':
                icon = "⏳"
                suffix = " <i>(ожидание)</i>"
            elif st in ('failed', 'cancelled', 'expired'):
                icon = "❌"
                suffix = " <i>(отменён)</i>"
            else:
                icon = "🟢" if amt >= 0 else "🔴"
                suffix = ""
            from datetime import datetime as _dt
            dt = _dt.fromtimestamp(p['created_at']).strftime('%d.%m.%Y %H:%M')
            lines.append(icon + " <b>" + sign + ("%.2f" % amt) + " USDT</b>" + suffix)
            lines.append("   " + label)
            lines.append("   <i>" + dt + "</i>")
            lines.append("")

    else:
        lines.append("")
        lines.append("<i>Пока операций нет</i>")

    text = NL.join(lines)

    kb = {'inline_keyboard': [
        [{'text': '💵 Пополнить', 'callback_data': 'cab_topup'},
         {'text': '📜 Вся история', 'callback_data': 'cab_hist:1'}],
        [{'text': '💎 Купить VIP ключ', 'callback_data': 'cab_buy_vip'},
         {'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_balance_history(cfg, chat_id, user_id, page=1, msg_id=None):
    """Полная история платежей с пагинацией"""
    token = cfg['BOT_TOKEN']
    per_page = 10
    total = db.count_payments(user_id)
    total_pages = max(1, (total + per_page - 1) // per_page)
    if page < 1: page = 1
    if page > total_pages: page = total_pages
    offset = (page - 1) * per_page
    payments = db.get_payments(user_id, limit=per_page, offset=offset)

    NL = chr(10)
    lines = [
        f"📜 <b>ИСТОРИЯ ОПЕРАЦИЙ</b>",
        f"━━━━━━━━━━━━━━━━━━━━",
        f"<i>Стр. {page}/{total_pages} · всего {total}</i>",
        ""
    ]
    if not payments:
        lines.append("<i>История пуста</i>")
    else:
        from datetime import datetime as _dt
        labels = {
            'manual': 'Пополнение',
            'referral_bonus': 'Реферальный бонус',
            'promo': 'Промокод',
            'purchase': 'Покупка',
            'usdt': 'USDT-платёж',
            'crypto': 'Крипто-платёж',
            'stars': 'Telegram Stars'
        }
        for p in payments:
            amt = float(p['amount'])
            sign = "+" if amt >= 0 else ""
            st = (p.get('status') or 'paid').lower()
            label = labels.get(p.get('method'), p.get('method', '—'))
            if st == 'pending':
                icon = "⏳"
                suffix = " <i>(ожидание)</i>"
            elif st in ('failed', 'cancelled', 'expired'):
                icon = "❌"
                suffix = " <i>(отменён)</i>"
            else:
                icon = "🟢" if amt >= 0 else "🔴"
                suffix = ""
            dt = _dt.fromtimestamp(p['created_at']).strftime('%d.%m.%y %H:%M')
            lines.append(icon + " <b>" + sign + ("%.2f" % amt) + " USDT</b> · " + label + suffix)
            lines.append("   <i>" + dt + "</i>")
            lines.append("")

    text = NL.join(lines)

    # Навигация
    nav = []
    if page > 1:
        nav.append({'text': '◀', 'callback_data': f'cab_hist:{page-1}'})
    nav.append({'text': f'{page}/{total_pages}', 'callback_data': 'noop'})
    if page < total_pages:
        nav.append({'text': '▶', 'callback_data': f'cab_hist:{page+1}'})
    kb = {'inline_keyboard': []}
    if nav:
        kb['inline_keyboard'].append(nav)
    kb['inline_keyboard'].append([{'text': '⬅️ К балансу', 'callback_data': 'cab_balance'}])

    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_promo(cfg, chat_id, user_id, msg_id=None):
    """Экран промокода у юзера"""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    lines = [
        "🎫 <b>ПРОМОКОД</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        "🎁 Есть промокод?",
        "Введи его и получи бонус",
        "к своим активным ключам!",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "📢 Промокоды публикуем в канале",
        f"💬 Не работает? {_get_support()}"
    ]
    text = NL.join(lines)
    keyboard = {'inline_keyboard': [
        [{'text': '✏️ Ввести промокод', 'callback_data': 'cab_promo_input'}],
        [{'text': '📢 Наш канал', 'url': 'https://t.me/ArsenVipKeys'}],
        [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, keyboard)
    else:
        _send(token, chat_id, text, keyboard)


def _get_support():
    """Контакты поддержки из /etc/UDPCustom/support.txt"""
    try:
        with open('/etc/UDPCustom/support.txt') as f:
            t = f.read().strip()
            return t if t else '@ArsenGuro'
    except: return '@ArsenGuro'


def _get_rate():
    """Читает курс из /etc/UDPCustom/rate.txt (USDT → манат)."""
    try:
        with open('/etc/UDPCustom/rate.txt') as f:
            return float(f.read().strip())
    except:
        return 20.0


def _parse_vip_tariffs(cfg):
    """Парсит VIP_TARIFFS из конфига. Возвращает список dict."""
    raw = cfg.get('VIP_TARIFFS', '15|2.5|100|1,30|5|300|1,90|13|900|1')
    tariffs = []
    for item in raw.split(','):
        parts = item.strip().split('|')
        if len(parts) < 4:
            continue
        try:
            tariffs.append({
                'days': int(parts[0]),
                'price': float(parts[1]),
                'gb': int(parts[2]),
                'devices': int(parts[3])
            })
        except:
            continue
    return tariffs


def show_buy_vip(cfg, chat_id, user_id, msg_id=None):
    """Экран покупки VIP-ключа с выбором тарифа"""
    token = cfg['BOT_TOKEN']
    tariffs = _parse_vip_tariffs(cfg)
    balance = db.get_balance(user_id)

    # Генерим текст тарифов
    tariffs_lines = []
    kb_rows = []
    for i, t in enumerate(tariffs, 1):
        can_buy = balance >= t['price']
        mark = "✅ " if can_buy else "❌ "
        tariffs_lines.append(f"{mark} <b>{t['days']} дней</b> — {t['price']:.0f} USDT")
        tariffs_lines.append(f"   📊 {t['gb']} ГБ · 📱 {t['devices']} устр.")
        tariffs_lines.append("")
        kb_rows.append([{
            'text': f"💎 {t['days']}д — {t['price']:.0f} USDT",
            'callback_data': f'cab_vip_buy:{i}'
        }])
    tariffs_text = chr(10).join(tariffs_lines).rstrip()

    # Читаем шаблон из файла
    tpl = None
    try:
        with open('/etc/UDPCustom/vip_buy.txt') as f:
            tpl = f.read().strip()
    except: pass

    if tpl:
        text = (tpl
                .replace('{balance}', f"{balance:.2f}")
                .replace('{tariffs}', tariffs_text))
    else:
        NL = chr(10)
        text = NL.join([
            "💎 <b>КУПИТЬ VIP-КЛЮЧ</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            f"💰 Твой баланс: <b>{balance:.2f} USDT</b>",
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            "📋 <b>Тарифы:</b>",
            "",
            tariffs_text
        ])

    kb_rows.append([
        {'text': '💵 Пополнить', 'callback_data': 'cab_topup'},
        {'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}
    ])
    kb = {'inline_keyboard': kb_rows}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_vip_confirm(cfg, chat_id, user_id, tariff_idx, msg_id=None):
    """Шаг 2 — просим имя ключа (перед покупкой)"""
    token = cfg['BOT_TOKEN']
    tariffs = _parse_vip_tariffs(cfg)
    if tariff_idx < 1 or tariff_idx > len(tariffs):
        _send(token, chat_id, "❌ Тариф не найден")
        return
    t = tariffs[tariff_idx - 1]
    balance = db.get_balance(user_id)

    # Проверяем хватает ли баланса
    if balance < t['price']:
        diff = t['price'] - balance
        NL = chr(10)
        text = NL.join([
            "⚠️ <b>НЕ ХВАТАЕТ БАЛАНСА</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            f"Тариф: <b>{t['days']} дней</b> · {t['gb']} ГБ",
            f"Стоимость: <b>{t['price']:.2f} USDT</b>",
            f"У тебя: <b>{balance:.2f} USDT</b>",
            f"Не хватает: <b>{diff:.2f} USDT</b>",
            "",
            "Пополни баланс и попробуй снова"
        ])
        kb = {'inline_keyboard': [
            [{'text': '💵 Пополнить', 'callback_data': 'cab_topup'}],
            [{'text': '⬅️ К тарифам', 'callback_data': 'cab_buy_vip'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        return

    # Всё ок — просим имя
    NL = chr(10)
    text = NL.join([
        "💎 <b>ПОКУПКА VIP — ИМЯ КЛЮЧА</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"📦 Тариф: <b>{t['days']} дней</b>",
        f"📊 Трафик: <b>{t['gb']} ГБ</b>",
        f"📱 Устройств: <b>{t['devices']}</b>",
        f"💵 Цена: <b>{t['price']:.2f} USDT</b>",
        f"💰 Баланс: <b>{balance:.2f} USDT</b>",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "✏️ <b>Придумай имя для ключа</b>",
        "",
        "Чтобы отличать ключи (если будет несколько).",
        "",
        "📝 Правила:",
        "• Только латиница: <b>a-z, 0-9, _</b>",
        "• Минимум 5 символов",
        "",
        "Пример: <code>my_phone</code>, <code>for_mom</code>",
        "",
        "Логин будет: <code>vip_имя</code>"
    ])
    kb = {'inline_keyboard': [
        [{'text': '⬅️ Отмена', 'callback_data': 'cab_buy_vip'}]
    ]}
    _edit(token, chat_id, msg_id, text, kb)
    # Просим ввести имя через ForceReply + запоминаем pending
    try:
        db.set_pending(user_id, f'vip_name:{tariff_idx}')
    except Exception as e:
        cab_log.error(f"set_pending vip_name: {e}")
    _send(token, chat_id, "✏️ Напиши имя ключа ответом на это сообщение 👇",
          {'force_reply': True, 'selective': True})


def show_vip_final_confirm(cfg, chat_id, user_id, tariff_idx, name, msg_id=None):
    """Финальное подтверждение после ввода имени"""
    token = cfg['BOT_TOKEN']
    tariffs = _parse_vip_tariffs(cfg)
    if tariff_idx < 1 or tariff_idx > len(tariffs):
        _send(token, chat_id, "❌ Тариф не найден")
        return
    t = tariffs[tariff_idx - 1]
    balance = db.get_balance(user_id)

    NL = chr(10)
    text = NL.join([
        "💎 <b>ПОДТВЕРДИ ПОКУПКУ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"👤 Имя: <b>{name}</b>",
        f"📱 Логин: <code>vip_{name}</code>",
        "",
        f"📦 Тариф: <b>{t['days']} дней</b>",
        f"📊 Трафик: <b>{t['gb']} ГБ</b>",
        f"📱 Устройств: <b>{t['devices']}</b>",
        "",
        f"💵 Цена: <b>{t['price']:.2f} USDT</b>",
        f"💰 Баланс после: <b>{balance - t['price']:.2f} USDT</b>",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "Подтверждаешь?"
    ])
    kb = {'inline_keyboard': [
        [{'text': f"✅ Купить за {t['price']:.0f} USDT", 'callback_data': f'cab_vip_confirm:{tariff_idx}'}],
        [{'text': '✏️ Изменить имя', 'callback_data': f'cab_vip_buy:{tariff_idx}'}],
        [{'text': '❌ Отмена', 'callback_data': 'cab_buy_vip'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)




def show_referrals(cfg, chat_id, user_id, msg_id=None):
    """Реферальная программа — условия"""
    token = cfg['BOT_TOKEN']

    user = db.get_user(user_id)
    ref_code = user['ref_code'] if user else 'unknown'
    bot_username = 'ArsenDarkBot'
    me = _tg(token, 'getMe')
    if me and me.get('ok'):
        bot_username = me['result'].get('username', bot_username)
    ref_link = f"https://t.me/{bot_username}?start=ref_{ref_code}"

    inv = db.get_ref_count(user_id)
    earned = db.get_ref_bonus_total(user_id)

    NL = chr(10)
    text = NL.join([
        "👥 <b>РЕФЕРАЛЬНАЯ ПРОГРАММА</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        "💎 <b>Награда за друга, купившего VIP:</b>",
        "",
        "   💵 <b>+1.00 USDT</b> на баланс",
        "   ⏰ <b>+5 дней</b> к твоему VIP-ключу",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "🔗 <b>Твоя ссылка:</b>",
        f"<code>{ref_link}</code>",
        "",
        f"📊 Приглашено: <b>{inv}</b>",
        f"💰 Заработано: <b>{earned:.2f} USDT</b>",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "<i>Поделись ссылкой с друзьями 👇</i>"
    ])
    keyboard = {'inline_keyboard': [
        [{'text': '📤 Поделиться', 'callback_data': 'cab_share_ref'}],
        [{'text': '📋 Мои рефералы', 'callback_data': 'cab_ref_list'}],
        [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, keyboard)
    else:
        _send(token, chat_id, text, keyboard)


def show_ref_list(cfg, chat_id, user_id, msg_id=None):
    """Список приглашённых рефералов"""
    token = cfg['BOT_TOKEN']
    refs = db.get_ref_list(user_id)
    NL = chr(10)
    lines = [
        "👥 <b>МОИ РЕФЕРАЛЫ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"<i>Всего: {len(refs)}</i>",
        ""
    ]
    if not refs:
        lines.append("<i>Пока никого нет</i>")
        lines.append("")
        lines.append("Отправь друзьям свою ссылку 👇")
    else:
        from datetime import datetime as _dt
        for r in refs:
            name = r.get('first_name') or '—'
            uname = r.get('username') or ''
            dt = _dt.fromtimestamp(r['ts']).strftime('%d.%m.%Y')
            test_ok = "✅" if r.get('test_bonus_paid') else "⏳"
            buy_ok = "✅" if r.get('bonus_paid') else "⏳"
            handle = f"@{uname}" if uname else f"id{r['invited_id']}"
            lines.append(f"👤 <b>{name}</b> · {handle}")
            lines.append(f"   🎁 тест: {test_ok} · 💵 покупка: {buy_ok}")
            lines.append(f"   <i>{dt}</i>")
            lines.append("")
    text = NL.join(lines)
    kb = {'inline_keyboard': [
        [{'text': '⬅️ К рефералам', 'callback_data': 'cab_refs'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_create_key(cfg, chat_id, user_id, msg_id=None):
    """Меню создания ключа"""
    token = cfg['BOT_TOKEN']
    text = (
        f"➕ <b>СОЗДАТЬ КЛЮЧ</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🎁 <b>Тестовый</b> — бесплатно на 8 часов\n"
        f"💎 <b>VIP</b> — платный, без ограничений\n\n"
        f"Что создаём?"
    )
    keyboard = {'inline_keyboard': [
        [{'text': '🎁 Тестовый ключ', 'callback_data': 'cab_create_test'}],
        [{'text': '💎 VIP-ключ', 'callback_data': 'cab_create_vip'}],
        [{'text': '⬅️ Назад', 'callback_data': 'cab_main'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, keyboard)
    else:
        _send(token, chat_id, text, keyboard)


def _apply_placeholders(text, cfg):
    """Подставляет все поддерживаемые плейсхолдеры в текст."""
    if not text:
        return text
    # Каналы
    try:
        with open('/etc/UDPCustom/channels.txt') as f:
            _chs = [l.strip().lstrip('@') for l in f if l.strip() and not l.startswith('#')]
    except:
        _chs = []
    _primary = _chs[0] if _chs else ''
    _sponsors = [c for c in _chs if c != _primary]
    _sponsors_list = ', '.join('@' + s for s in _sponsors) if _sponsors else '—'
    # bot.conf
    _hours = cfg.get('TEST_HOURS', '')
    _gb = cfg.get('TEST_TRAFFIC_GB', '')
    _devices = cfg.get('TEST_DEVICES', '')
    _location = cfg.get('SERVER_LOCATION', '')
    _bot_name = cfg.get('CONFIG_NAME', 'VPN')

    # Формируем список тарифов
    _tariffs_list = ''
    try:
        _t_list = _parse_vip_tariffs(cfg)
        if _t_list:
            _tariffs_list = "\n".join([f"• {t['days']} дней — {t['price']:g} USDT" for t in _t_list])
    except Exception:
        pass

    return (text
        .replace('{tariffs}', _tariffs_list)
        .replace('{support}', _get_support())
        .replace('{primary}', _primary)
        .replace('{sponsors_list}', _sponsors_list)
        .replace('{bot_name}', str(_bot_name))
        .replace('{hours}', str(_hours))
        .replace('{gb}', str(_gb))
        .replace('{devices}', str(_devices))
        .replace('{location}', str(_location)))


def _get_help_text(cfg=None):
    """Главный экран /help"""
    try:
        with open('/etc/UDPCustom/help.txt') as f:
            t = f.read().strip()
            return _apply_placeholders(t, cfg or {}) if t else None
    except: return None


def _get_help_instruction(cfg=None):
    """Инструкция подключения"""
    try:
        with open('/etc/UDPCustom/help_instruction.txt') as f:
            t = f.read().strip()
            return _apply_placeholders(t, cfg or {}) if t else None
    except: return None


def _get_help_faq(cfg=None):
    """FAQ"""
    try:
        with open('/etc/UDPCustom/help_faq.txt') as f:
            t = f.read().strip()
            if not t: return None
            return _apply_placeholders(t, cfg or {})
    except: return None


def show_help_instruction(cfg, chat_id, user_id, msg_id=None):
    """Инструкция по подключению"""
    token = cfg['BOT_TOKEN']
    text = _get_help_instruction(cfg)
    if not text:
        text = "📖 <b>Инструкция</b>\n\nОтредактируй /etc/UDPCustom/help_instruction.txt"
    keyboard = {'inline_keyboard': [
        [{'text': '⬅️ Назад', 'callback_data': 'cab_help_back'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, keyboard)
    else:
        _send(token, chat_id, text, keyboard)


def show_help_faq(cfg, chat_id, user_id, msg_id=None):
    """FAQ"""
    token = cfg['BOT_TOKEN']
    text = _get_help_faq(cfg)
    if not text:
        text = "❓ <b>FAQ</b>\n\nОтредактируй /etc/UDPCustom/help_faq.txt"
    keyboard = {'inline_keyboard': [
        [{'text': '⬅️ Назад', 'callback_data': 'cab_help_back'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, keyboard)
    else:
        _send(token, chat_id, text, keyboard)


def _get_help_generic(fname, cfg=None):
    try:
        with open(fname) as f:
            t = f.read().strip()
            if not t: return None
            return _apply_placeholders(t, cfg or {})
    except: return None


def _help_back_kb():
    return {'inline_keyboard': [
        [{'text': '\u2B05\uFE0F Назад', 'callback_data': 'cab_help'}]
    ]}


def show_help_darktunnel(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    text = _get_help_generic('/etc/UDPCustom/help_darktunnel.txt', cfg) or \
        "\u2699\uFE0F <b>DarkTunnel</b>\n\nОтредактируй /etc/UDPCustom/help_darktunnel.txt"
    kb = _help_back_kb()
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_help_npv(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    text = _get_help_generic('/etc/UDPCustom/help_npv.txt', cfg) or \
        "🍏 <b>NPV Tunnel</b>\n\nИнструкция временно недоступна."
    kb = _help_back_kb()
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_help_whitedns(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    
    # Удаляем старый PDF перед показом нового
    try: _smart_files_clear(token, chat_id)
    except: pass

    text = _get_help_generic('/etc/UDPCustom/help_whitedns.txt', cfg) or \
        "🌐 <b>WhiteDNS</b>\n\nИнструкция недоступна."
    kb = _help_back_kb()
    
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)
        
    # Отправляем PDF и сохраняем его ID, чтобы потом удалить
    pdf_path = '/etc/UDPCustom/whitedns_guide.pdf'
    pdf_mid = send_pdf_document(token, chat_id, pdf_path, '📄 <b>PDF-инструкция WhiteDNS</b>')
    if pdf_mid:
        _smart_files_save(chat_id, pdf_mid)

def show_help_video(cfg, chat_id, user_id, msg_id=None):
    token = cfg['BOT_TOKEN']
    text = _get_help_generic('/etc/UDPCustom/help_video.txt', cfg) or \
        "\U0001F3AC <b>Видео</b>\n\nОтредактируй /etc/UDPCustom/help_video.txt"
    kb = _help_back_kb()
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def show_ad(cfg, chat_id, user_id, msg_id=None):
    """Раздел Реклама — условия спонсорства."""
    token = cfg['BOT_TOKEN']
    try:
        with open('/etc/UDPCustom/ad.txt') as f:
            text = f.read().strip()
        if not text:
            text = "\U0001F4E3 <b>Реклама</b>\n\nОтредактируй /etc/UDPCustom/ad.txt"
        text = _apply_placeholders(text, cfg)
    except Exception as e:
        cab_log.error(f"show_ad: {e}")
        text = "\U0001F4E3 <b>Реклама</b>\n\nОтредактируй /etc/UDPCustom/ad.txt"
    kb = {'inline_keyboard': [
        [{'text': '\U0001F4AC Поддержка', 'url': f'https://t.me/{_get_support().lstrip(chr(64))}'}],
        [{'text': '\U0001F3E0 Меню', 'callback_data': 'cab_exit'}],
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send_new(token, chat_id, text, kb)


def show_help_back(cfg, chat_id, user_id, msg_id=None):
    """Главное меню Помощи."""
    token = cfg['BOT_TOKEN']
    ch_file = "/etc/UDPCustom/channels.txt"
    channels = []
    if os.path.exists(ch_file):
        try:
            channels = [l.strip() for l in open(ch_file) if l.strip() and not l.startswith('#')]
        except: pass
    primary = channels[0].lstrip('@') if channels else 'ArsenVipKeys'
    _sup = _get_support() or ''
    support = _sup.lstrip('@') or 'support'
    text = "📖 <b>ПОМОЩЬ</b>\n\n"
    text += "📌 <b>Что делает каждая кнопка:</b>\n"
    text += "⚙️ <b>DarkTunnel / NPV Tunnel / WhiteDns</b> — инструкции по настройке\n"
    text += "❓ <b>Вопросы</b> — ответы на частые вопросы\n"
    text += "🎬 <b>Видео</b> — видео-уроки\n"
    text += "💬 <b>Поддержка</b> — написать в поддержку\n"
    text += "👤 <b>Кабинет</b> — твои ключи и баланс\n"
    text += "📢 <b>Канал</b> — новости и обновления\n"
    text += "🏠 <b>Меню</b> — вернуться в главное меню"
    kb = {'inline_keyboard': [
        [{'text': '\u2699\uFE0F DarkTunnel', 'callback_data': 'cab_help_darktunnel'},
         {'text': '⚙️ NPV Tunnel', 'callback_data': 'cab_help_npv'},
         {'text': '\u2699\uFE0F WhiteDns', 'callback_data': 'cab_help_whitedns'}],
        [{'text': '\u2753 Вопросы', 'callback_data': 'cab_help_faq'},
         {'text': '\U0001F3AC Видео', 'callback_data': 'cab_help_video'},
         {'text': '\U0001F4AC Поддержка', 'url': f'https://t.me/{support}'}],
        [{'text': '\U0001F464 Кабинет', 'callback_data': 'cab_main'},
         {'text': f'\U0001F4E2 Канал', 'url': f'https://t.me/{primary}'},
         {'text': '\U0001F3E0 Меню', 'callback_data': 'cab_exit'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send_new(token, chat_id, text, kb)



def handle_cabinet_callback(cfg, cb_data, cb, user_id, first_name):
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    msg_id = cb['message']['message_id']

    if cb_data == 'cab_main' or cb_data == 'cab_exit':
        try: _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg_id})
        except: pass
        show_cabinet(cfg, chat_id, user_id, first_name)
        return True

    if cb_data == 'cab_buy_vip':
        show_buy_vip(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_topup':
        NL = chr(10)
        balance = db.get_balance(user_id)
        text = NL.join([
            "💵 <b>ПОПОЛНЕНИЕ БАЛАНСА</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            f"💰 Текущий баланс: <b>{balance:.2f} USDT</b>",
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            "Выбери способ пополнения:"
        ])
        kb = {'inline_keyboard': [
            [{'text': '⭐  Telegram Stars', 'callback_data': 'cab_topup_stars'}],
            [{'text': '💳 Ручное (TMCELL)', 'callback_data': 'cab_topup_manual'}],
            [{'text': '🪙 CRYPTO USDT (x2 БОНУС)', 'callback_data': 'cab_topup_crypto'}],
            [{'text': '⬅️ К балансу', 'callback_data': 'cab_balance'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data == 'cab_topup_stars':
        NL = chr(10)
        _rate = 0.015  # будет читаться из конфига
        _smin = 1
        _smax = 100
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
        text = NL.join([
            "⭐ <b>ПОПОЛНЕНИЕ ЧЕРЕЗ STARS</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            f"💡 Курс: <b>1 Star ≈ {_rate} USDT</b>",
            "",
            "Введи сумму в USDT для пополнения баланса.",
            "",
            f"📊 Мин: <b>{_smin:.0f}</b> · Макс: <b>{_smax:.0f}</b> USDT",
            "",
            "Например: <code>5</code>"
        ])
        kb = {'inline_keyboard': [
            [{'text': '⬅️ Отмена', 'callback_data': 'cab_topup'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        # Запоминаем что ждём сумму для Stars
        db.set_pending(user_id, 'stars_amount')
        return True

    if cb_data == 'cab_topup_manual':
        NL = chr(10)
        rate = _get_rate()
        text = NL.join([
            "💳 <b>ПОПОЛНЕНИЕ ЧЕРЕЗ TMCELL</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "📋 <b>ИНСТРУКЦИЯ:</b>",
            "",
            f"1️⃣ Напиши админу {_get_support()}",
            "   Уточни <b>АКТУАЛЬНЫЙ</b> номер TMCELL",
            "   (номер может меняться)",
            "",
            "2️⃣ Переведи нужную сумму на этот номер",
            "",
            "3️⃣ Вернись сюда и нажми кнопку",
            "   «📸 Отправить чек»",
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            f"💵 Курс: <b>1 USDT ≈ {rate:.0f} манат</b>",
            "",
            "⚠️ <b>Важно:</b> уточни номер у админа",
            "ПЕРЕД переводом!"
        ])
        kb = {'inline_keyboard': [
            [{'text': f'💬 Написать {_get_support()}', 'url': f'https://t.me/{_get_support().lstrip(chr(64))}'}],
            [{'text': '📸 Отправить чек', 'callback_data': 'cab_topup_photo'}],
            [{'text': '⬅️ Назад', 'callback_data': 'cab_topup'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data.startswith('cab_hist:'):
        _tg(token, 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': 'Загрузка...'})
        page = int(cb_data.split(':')[1])
        limit = 5
        offset = (page - 1) * limit
        import sqlite3
        import time
        conn = sqlite3.connect('/etc/UDPCustom/vpn.db')
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM payments WHERE tg_id = ?", (user_id,))
        total = c.fetchone()[0]
        c.execute("SELECT * FROM payments WHERE tg_id = ? ORDER BY id DESC LIMIT ? OFFSET ?", (user_id, limit, offset))
        rows = c.fetchall()
        conn.close()
        NL = chr(10)
        lines_out = ["📜 <b>ИСТОРИЯ ОПЕРАЦИЙ</b>", "━━━━━━━━━━━━━━━━━━━━", ""]
        if not rows:
            lines_out.append("У вас пока нет операций.")
        else:
            for r in rows:
                amt = r['amount']
                stat = r['status']
                meth = r['method']
                ts = r['created_at']
                dt = time.strftime('%d.%m.%Y %H:%M', time.localtime(ts)) if ts else ''
                if stat == 'success':
                    icon = "🟢"
                    st_txt = "Успешно"
                elif stat == 'pending':
                    icon = "⏳"
                    st_txt = "Ожидание"
                else:
                    icon = "🔴"
                    st_txt = "Отклонено"
                m_txt = "Крипто" if meth == 'crypto' else ("Промокод" if meth == 'promo' else meth)
                lines_out.append(f"{icon} <b>+{amt:.2f} USDT</b> ({st_txt})")
                lines_out.append(f"└ {m_txt} · {dt}")
                lines_out.append("")
        kb_buttons = []
        nav = []
        if page > 1:
            nav.append({'text': '◀ Назад', 'callback_data': f'cab_hist:{page-1}'})
        if offset + limit < total:
            nav.append({'text': 'Вперед ▶', 'callback_data': f'cab_hist:{page+1}'})
        if nav:
            kb_buttons.append(nav)
        kb_buttons.append([{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}])
        text = NL.join(lines_out)
        kb = {'inline_keyboard': kb_buttons}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data == 'cab_ref':
        _tg(token, 'answerCallbackQuery', {'callback_query_id': cb['id']})
        ref_code = db.get_ref_code(user_id) or 'error'
        ref_count = db.get_ref_count(user_id)
        ref_bonus = db.get_ref_bonus_total(user_id)
        NL = chr(10)
        text = NL.join([
            "👥 <b>РЕФЕРАЛЬНАЯ ПРОГРАММА</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "💎 <b>Награда за друга, купившего VIP:</b>",
            "",
            "💵 +1.00 USDT на баланс",
            "⏰ +5 дней к твоему VIP-ключу",
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            f"🔗 <b>Твоя ссылка:</b>",
            f"https://t.me/ArsenDarkBot?start=ref_{ref_code}",
            "",
            f"📊 Приглашено: <b>{ref_count}</b>",
            f"💰 Заработано: <b>{ref_bonus:.2f} USDT</b>",
            "",
            "<i>Поделись ссылкой с друзьями 👇</i>"
        ])
        kb = {'inline_keyboard': [
            [{'text': '📤 Поделиться', 'callback_data': 'cab_share_ref'}],
            [{'text': '📋 Мои рефералы', 'callback_data': 'cab_ref_list'}],
            [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data == 'cab_share_ref':
        _tg(token, 'answerCallbackQuery', {'callback_query_id': cb['id']})
        ref_code = db.get_ref_code(user_id)
        if not ref_code:
            send_message(cfg['BOT_TOKEN'], chat_id, '❌ Ошибка: код не найден')
            return True
        bot_username = 'ArsenDarkBot'
        ref_link = f'https://t.me/{bot_username}?start=ref_{ref_code}'
        share_url = f'https://t.me/share/url?url={ref_link}&text=🔥 Присоединяйся к ArsenKeys VPN! Быстрый и безопасный интернет без блокировок.'
        NL = chr(10)
        text = NL.join([
            '📤 <b>ПОДЕЛИТЬСЯ ССЫЛКОЙ</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            'Нажми на кнопку ниже, чтобы отправить ссылку друзьям.',
            'За каждого друга, купившего VIP, ты получишь бонус!'
        ])
        kb = {'inline_keyboard': [
            [{'text': '🚀 Отправить друзьям', 'url': share_url}],
            [{'text': '⬅️ Назад', 'callback_data': 'cab_ref'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data == 'cab_ref_list':
        _tg(token, 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': 'Загрузка...'})
        refs = db.get_ref_list(user_id)
        NL = chr(10)
        lines_out = ['📋 <b>МОИ РЕФЕРАЛЫ</b>', '━━━━━━━━━━━━━━━━━━━━', '']
        if not refs:
            lines_out.append('У тебя пока нет приглашенных друзей.')
            lines_out.append('Нажми «Поделиться» и пригласи первого!')
        else:
            for idx, r in enumerate(refs, 1):
                # Пытаемся достать имя (на случай разных ключей в БД)
                _name = r.get('first_name') or r.get('name') or 'Пользователь'
                _uname = r.get('username')
                _u_txt = f' (@{_uname})' if _uname else ''
                _paid = r.get('first_purchase')
                _status = '✅ Купил VIP' if _paid else '⏳ Ожидание покупки'
                lines_out.append(f'{idx}. <b>{_name}</b>{_u_txt}')
                lines_out.append(f'   └ {_status}')
                lines_out.append('')
        kb = {'inline_keyboard': [
            [{'text': '⬅️ Назад', 'callback_data': 'cab_ref'}]
        ]}
        _edit(token, chat_id, msg_id, NL.join(lines_out), kb)
        return True

    if cb_data == 'cab_promo_input':
        _tg(token, 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': 'Введи промокод в чат...'})
        db.set_pending(user_id, 'promo_input')
        NL_promo = chr(10)
        text = NL_promo.join([
            '✏️ <b>ВВОД ПРОМОКОДА</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            'Отправь промокод в чат.',
            'Например: <code>WELCOME10</code>'
        ])
        kb = {'inline_keyboard': [
            [{'text': '⬅️ Отмена', 'callback_data': 'cab_main'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data == 'cab_topup_crypto':
        NL = chr(10)
        text = NL.join([
            "🤖 <b>КРИПТО-БОТ (USDT BEP-20)</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "💵 Введи сумму в USD для пополнения:",
            "Например: <code>5</code>",
            "",
            "ℹ️ <i>Минимальная сумма: 1 USDT</i>"
        ])
        db.set_pending(user_id, 'crypto_amount:USDT_BSC')
        kb = {'inline_keyboard': [
            [{'text': '⬅️ Отмена', 'callback_data': 'cab_topup'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data == 'cab_topup_photo':
        NL = chr(10)
        text = NL.join([
            "📸 <b>ОТПРАВКА ЧЕКА (шаг 1/2)</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "Отправь скриншот из приложения",
            "с <b>успешным переводом</b>.",
            "",
            "⚠️ На скрине должно быть видно:",
            "• Сумма перевода",
            "• Номер получателя",
            "• Дата/время",
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            "Просто отправь <b>фото</b> следующим",
            "сообщением 👇"
        ])
        kb = {'inline_keyboard': [
            [{'text': '⬅️ Отмена', 'callback_data': 'cab_topup_manual'}]
        ]}
        _edit(token, chat_id, msg_id, text, kb)
        try:
            db.set_pending(user_id, 'topup_check')
        except Exception as e:
            cab_log.error(f"set_pending topup_check: {e}")
        return True

    if cb_data.startswith('cab_crypto_'):
        _cur = cb_data.replace('cab_crypto_', '')
        _mins = {'USDT_BSC': 1.0, 'USDT_TRX': 5.0, 'TON': 3.5}
        _mins_names = {'USDT_BSC': 'USDT BEP-20', 'USDT_TRX': 'USDT TRC-20', 'TON': 'TON'}
        _cur_min = _mins.get(_cur, 1.0)
        _cur_name = _mins_names.get(_cur, _cur)
        
        db.set_pending(user_id, f'crypto_amount:{_cur}')
        
        text = (
            f"🤖 <b>ПОПОЛНЕНИЕ ЧЕРЕЗ КРИПТУ</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Выбрана сеть: <b>{_cur_name}</b>\n"
            f"Минимум: <b>{_cur_min} USD</b>\n\n"
            f"Введи сумму в USD для пополнения:\n"
            f"Например: <code>10</code>"
        )
        kb = {'inline_keyboard': [[{'text': '⬅️ Отмена', 'callback_data': 'cab_topup_crypto'}]]}
        _edit(token, chat_id, msg_id, text, kb)
        return True

    if cb_data == 'cab_balance':
        show_balance(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_promo':
        show_promo(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_refs':
        show_referrals(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_pc_soon':
        _is_vip = False
        try:
            _vip_keys = db.get_vip_keys(user_id, active_only=True)
            if _vip_keys:
                _is_vip = True
        except Exception as _e:
            cab_log.error(f"VIP check error: {_e}")
        if _is_vip:
            _pc_text = (
                "💻 <b>Приложение для ПК (ArsenVPN)</b>" + chr(10) + chr(10) +
                "Вы VIP клиент! Теперь вы можете получить ключи для Windows, macOS и Linux." + chr(10) + chr(10) +
                "👇 <b>Как получить:</b>" + chr(10) +
                "1️⃣ Перейди в раздел <b>🔑 Мои ключи</b>." + chr(10) +
                "2️⃣ Нажми на свой <b>VIP-ключ</b>." + chr(10) +
                "3️⃣ Нажми кнопку <b>💻 ПК</b>." + chr(10) +
                "4️⃣ Скопируй ссылку и вставь её в приложение." + chr(10) + chr(10) +
                "🚀 <b>Также доступен Trojan (WS) для Happ, Nekoray и других клиентов.</b>" + chr(10) + chr(10) +
                "📥 <b>Скачать приложения:</b>" + chr(10) +
                "🖥 <b>ArsenVPN:</b> <a href='https://github.com/zotac85/ArsenVpn'>GitHub</a> <i>(DarkTunnel)</i>" + chr(10) +
                "🌐 <b>Happ:</b> <a href='https://www.happ.su/main/ru'>Сайт</a> <i>(Trojan)</i>" + chr(10) +
                "🐈 <b>Nekoray:</b> <a href='https://github.com/Matsuridayo/nekoray/releases'>GitHub</a> <i>(Trojan)</i>"
            )
            _pc_kb = {'inline_keyboard': [
                [{'text': '🔑 Мои ключи', 'callback_data': 'cab_keys'}],
                [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
            ]}
        else:
            _pc_text = (
                "💻 <b>Ключ для ПК (ArsenVPN)</b>" + chr(10) + chr(10) +
                "🔒 <i>Раздел доступен только VIP клиентам.</i>" + chr(10) + chr(10) +
                "Купите VIP ключ, чтобы получить доступ к быстрому и стабильному VPN для вашего компьютера (Windows, macOS, Linux)." + chr(10) + chr(10) +
                "✅  Высокая скорость и стабильность." + chr(10) +
                "✅  Поддержка всех ПК-платформ." + chr(10) + chr(10) +
                "🚀 <b>Также доступен Trojan (WS) для Happ, Nekoray и других клиентов.</b>" + chr(10) + chr(10) +
                "📥 <b>Скачать приложения:</b>" + chr(10) +
                "🖥 <b>ArsenVPN:</b> <a href='https://github.com/zotac85/ArsenVpn'>GitHub</a> <i>(DarkTunnel)</i>" + chr(10) +
                "🌐 <b>Happ:</b> <a href='https://www.happ.su/main/ru'>Сайт</a> <i>(Trojan)</i>" + chr(10) +
                "🐈 <b>Nekoray:</b> <a href='https://github.com/Matsuridayo/nekoray/releases'>GitHub</a> <i>(Trojan)</i>" + chr(10) + chr(10) +
                "👇 <b>Оформи VIP ключ</b>, чтобы получить доступ!"
            )
            _pc_kb = {'inline_keyboard': [
                [{'text': '💎 Купить VIP доступ (Все разделы)', 'callback_data': 'cab_buy_vip'}],
                [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
            ]}
        _send(token, chat_id, _pc_text, reply_markup=_pc_kb, parse_mode='HTML')
        return True

    if cb_data == 'cab_udp_soon':
        _is_vip = False
        try:
            _vip_keys = db.get_vip_keys(user_id, active_only=True)
            if _vip_keys:
                _is_vip = True
        except Exception as _e:
            cab_log.error(f"VIP check error: {_e}")
        if _is_vip:
            _udp_text = (
                "🍏 <b>NPV Tunnel (для iPhone)</b>" + chr(10) + chr(10) +
                "Вы VIP клиент! Теперь вы можете получить ключи для iOS." + chr(10) + chr(10) +
                "👉 <b>Как получить:</b>" + chr(10) +
                "1️⃣ Перейди в раздел <b>🔑 Мои ключи</b>." + chr(10) +
                "2️⃣ Нажми на свой <b>VIP-ключ</b>." + chr(10) +
                "3️⃣ Выбери кнопку <b>🍏 Ключ для iPhone</b>." + chr(10) + chr(10) +
                "📲 <i>Ссылка на подписку автоматически подтянет все ваши локации!</i>" + chr(10) + chr(10) +
                "🚀 <b>Также доступен Trojan (WS) для Streisand, Happ и других клиентов.</b>" + chr(10) + chr(10) +
                "📥 <b>Скачать приложения:</b>" + chr(10) +
                "🍏 <b>NPV Tunnel:</b> <a href='https://apps.apple.com/us/app/npv-tunnel/id1629465476'>App Store</a> <i>(DarkTunnel)</i>" + chr(10) +
                "🍏 <b>Streisand:</b> <a href='https://apps.apple.com/us/app/streisand/id6450534064'>App Store</a> <i>(Trojan)</i>" + chr(10) +
                "🌐 <b>Happ:</b> <a href='https://www.happ.su/main/ru'>Сайт</a> <i>(Trojan)</i>"
            )
            _udp_kb = {'inline_keyboard': [
                [{'text': '🔑 Мои ключи', 'callback_data': 'cab_keys'}],
                [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
            ]}
        else:
            _udp_text = (
                "🍏 <b>Ключ для iPhone (NPV Tunnel)</b>" + chr(10) + chr(10) +
                "🔒 <i>Раздел доступен только VIP клиентам.</i>" + chr(10) + chr(10) +
                "Купите VIP ключ, чтобы получить доступ к максимальной скорости и стабильности на вашем iPhone или iPad." + chr(10) + chr(10) +
                "✅  Технология UDP для игр и стриминга без лагов." + chr(10) +
                "✅  Экономия батареи и обход блокировок (DPI)." + chr(10) + chr(10) +
                "🚀 <b>Также доступен Trojan (WS) для Streisand, Happ и других клиентов.</b>" + chr(10) + chr(10) +
                "📥 <b>Скачать приложения:</b>" + chr(10) +
                "🍏 <b>NPV Tunnel:</b> <a href='https://apps.apple.com/us/app/npv-tunnel/id1629465476'>App Store</a> <i>(DarkTunnel)</i>" + chr(10) +
                "🍏 <b>Streisand:</b> <a href='https://apps.apple.com/us/app/streisand/id6450534064'>App Store</a> <i>(Trojan)</i>" + chr(10) +
                "🌐 <b>Happ:</b> <a href='https://www.happ.su/main/ru'>Сайт</a> <i>(Trojan)</i>" + chr(10) + chr(10) +
                "👇 <b>Оформи VIP ключ</b>, чтобы получить доступ!"
            )
            _udp_kb = {'inline_keyboard': [
                [{'text': '💎 Купить VIP доступ (Все разделы)', 'callback_data': 'cab_buy_vip'}],
                [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
            ]}
        _send(token, chat_id, _udp_text, reply_markup=_udp_kb, parse_mode='HTML')
        return True

    if cb_data == 'cab_whitedns':
        show_whitedns_menu(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data.startswith('cab_wd_srv:'):
        idx = int(cb_data.split(':')[1])
        show_whitedns_confirm(cfg, chat_id, user_id, idx, msg_id)
        return True

    if cb_data.startswith('cab_wd_send:'):
        idx = int(cb_data.split(':')[1])
        send_whitedns_files(cfg, chat_id, user_id, idx)
        return True

    if cb_data == 'cab_keys':
        try: _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg_id})
        except: pass
        show_my_keys(cfg, chat_id, user_id)
        return True

    if cb_data == 'cab_keys_test':
        try: _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg_id})
        except: pass
        show_my_keys(cfg, chat_id, user_id, kind='test')
        return True

    if cb_data == 'cab_keys_vip':
        try: _tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg_id})
        except: pass
        show_my_keys(cfg, chat_id, user_id, kind='vip')
        return True

    if cb_data.startswith('cab_key:'):
        try: db.clear_pending(user_id)
        except Exception: pass
        key_name = cb_data.split(':', 1)[1]
        show_key_detail(cfg, chat_id, user_id, key_name, msg_id)
        return True

    if cb_data.startswith('cab_pcsub:'):
        key_name = cb_data.split(':', 1)[1]
        try: _smart_files_clear(token, chat_id)
        except: pass
        _dom = "de.cdnstore.shop"
        try:
            import re as _re
            _dom = _re.search(r'DOMAIN="([^"]+)"', open("/etc/UDPCustom/domain.conf").read()).group(1)
        except: pass
        try:
            import sys, os
            sys.path.append(os.path.dirname(__file__))
            import gdrive_helper
            _sub_url = gdrive_helper.get_drive_link(key_name, "sub_dark") or f"https://{_dom}/sub_dark/{key_name}"
        except Exception as e:
            _sub_url = f"https://{_dom}/sub_dark/{key_name}"
        _text = "💻 <b>Подписка для ПК (ArsenVPN)</b>\n\n1. Скачай приложение: <a href='https://github.com/zotac85/ArsenVpn'>GitHub</a>\n2. Открой приложение и нажми кнопку <b>«Подписка»</b>.\n3. Вставь ссылку ниже.\n\n🚀 <b>Также доступен Trojan (WS) для Happ, Nekoray и других клиентов.</b>\n\n📥 <b>Скачать приложения:</b>\n🖥 <b>ArsenVPN:</b> <a href='https://github.com/zotac85/ArsenVpn'>GitHub</a>\n🌐 <b>Happ:</b> <a href='https://www.happ.su/main/ru'>Официальный сайт</a>\n🐈 <b>Nekoray:</b> <a href='https://github.com/Matsuridayo/nekoray/releases'>GitHub</a>\n\n<code>" + _sub_url + "</code>"
        _kb = {'inline_keyboard': [[{'text': '⬅️ Назад к ключу', 'callback_data': f'cab_key:{key_name}'}]]}
        _send_instr(token, chat_id, _text, _kb)
        return True

    if cb_data.startswith('cab_gen_trojan:'):
        key_name = cb_data.split(':', 1)[1]
        try: _smart_files_clear(token, chat_id)
        except: pass
        _vk = db.get_vip_key(key_name) if hasattr(db, 'get_vip_key') else None
        if not _vk:
            _text = "🚀 <b>Протокол Trojan (WebSocket)</b>\n\n🔒 <b>Внимание!</b> Trojan доступен только для VIP-ключей.\n\n💡 <b>Как использовать:</b>\n1. Приобретите VIP-ключ.\n2. Нажмите кнопку «Trojan» в меню ключа."
            _kb = {'inline_keyboard': [[{'text': '🔑 Мои ключи', 'callback_data': 'cab_keys'}]]}
            _send_instr(token, chat_id, _text, _kb)
            return True
        sub_domain = "sub.ruzone27.shop"
        try:
            with open('/etc/UDPCustom/domain.conf') as _f:
                for _l in _f:
                    if 'DOMAIN=' in _l:
                        sub_domain = _l.split('=', 1)[1].strip().strip('"').strip("'")
                        break
        except: pass
        try:
            import sys, os
            sys.path.append(os.path.dirname(__file__))
            import gdrive_helper
            sub_url = gdrive_helper.get_drive_link(key_name, "trojan") or f"https://{sub_domain}/trojan/{key_name}"
        except Exception:
            sub_url = f"https://{sub_domain}/trojan/{key_name}"
        _text = "🚀 <b>Trojan (WebSocket) — для всех устройств</b>\n\nУниверсальный протокол для любых приложений (Happ, NekoBox, v2rayNG).\n\n💡 <b>Как использовать:</b>\n1. Скопируй ссылку ниже.\n2. В приложении выбери «Добавить подписку».\n3. Вставь ссылку.\n\n📥 <b>Ссылка-подписка:</b>\n<code>" + sub_url + "</code>"
        _kb = {'inline_keyboard': [[{'text': '⬅️ Назад к ключу', 'callback_data': f'cab_key:{key_name}'}]]}
        _send_instr(token, chat_id, _text, _kb)
        return True

    if cb_data.startswith('cab_darkfile:') or cb_data.startswith('cab_dt:'):
        key_name = cb_data.split(':', 1)[1]
        _tg(token, 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '⏳ Генерирую конфиги...'})
        try: _smart_files_clear(token, chat_id)
        except: pass
        _inst_text = "📱 <b>Ключи для Android (DarkTunnel)</b>\n\n1. Скачай приложение: <a href='https://play.google.com/store/apps/details?id=net.darktunnel.app'>Google Play</a>\n2. Нажми на файл ключа ниже\n3. Выбери <b>Открыть с помощью DarkTunnel</b>\n\n🚀 <b>Также доступен Trojan (WS) для NekoBox / v2rayNG.</b>"
        _inst_kb = {'inline_keyboard': [[{'text': '⬅️ Назад к ключу', 'callback_data': f'cab_key:{key_name}'}]]}
        _send_instr(token, chat_id, _inst_text, _inst_kb)
        import threading
        threading.Thread(target=send_dark_files_all_nodes, args=(cfg, chat_id, user_id, key_name), daemon=True).start()
        return True

    if cb_data.startswith('cab_npvt:'):
        key_name = cb_data.split(':', 1)[1]
        try: _smart_files_clear(token, chat_id)
        except: pass
        send_npvt_file(cfg, chat_id, user_id, key_name)
        return True

    if cb_data.startswith('cab_key_resethwid:'):
        key_name = cb_data.split(':', 1)[1]
        if key_name.startswith('vip_'):
            _tg(token, 'answerCallbackQuery', {'callback_query_id': cb['id'], 'text': '⏳ Обновляю пароль ключа...'})
            new_pwd = rotate_key_password(key_name)
            if new_pwd:
                try:
                    db.clear_pending(user_id)
                except Exception:
                    pass
                show_key_detail(cfg, chat_id, user_id, key_name, msg_id)
                _send(token, chat_id, f"✅ <b>Пароль ключа <code>{key_name}</code> обновлён!</b>\n\nСтарый конфиг больше не работает. Скачай новый конфиг или обнови подписку.")
            else:
                _send(token, chat_id, "❌ Ошибка при обновлении пароля ключа. Попробуй позже.")
        else:
            ask_key_hwid(cfg, chat_id, user_id, key_name, msg_id)
        return True

    if cb_data.startswith('cab_key_reset:'):
        show_key_reset_confirm(cfg, chat_id, user_id, cb_data.split(':', 1)[1], msg_id)
        return True

    if cb_data.startswith('cab_key_del:'):
        show_key_delete_confirm(cfg, chat_id, user_id, cb_data.split(':', 1)[1], msg_id)
        return True

    if cb_data == 'cab_vip_buy' or cb_data.startswith('cab_vip_buy:'):
        if ':' in cb_data:
            idx = int(cb_data.split(':')[1])
            show_vip_confirm(cfg, chat_id, user_id, idx, msg_id)
        else:
            show_buy_vip(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_help' or cb_data == 'cab_help_back':
        show_help_back(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_help_darktunnel':
        show_help_darktunnel(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_help_npv':
        show_help_npv(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_help_whitedns':
        show_help_whitedns(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_help_video':
        show_help_video(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_help_instruction':
        show_help_instruction(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_help_faq':
        show_help_faq(cfg, chat_id, user_id, msg_id)
        return True

    if cb_data == 'cab_ad':
        show_ad(cfg, chat_id, user_id, msg_id)
        return True

    return True

def show_whitedns_menu(cfg, chat_id, user_id, msg_id=None):
    """Меню WhiteDNS. Проверка VIP + выбор сервера."""
    token = cfg['BOT_TOKEN']
    vip_keys = db.get_vip_keys(user_id, active_only=True)
    has_vip = len(vip_keys) > 0
    NL = chr(10)
    if not has_vip:
        text = NL.join([
            "🌐 <b>WhiteDNS (Резервный доступ)</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "🔒 <i>Раздел доступен только VIP клиентам.</i>",
            "",
            "Купите VIP ключ, чтобы получить доступ к резервному VPN для мобильного интернета и обхода жестких блокировок.",
            "",
            "✅  <b>5+ серверов на выбор:</b> 🇩🇪 Германия · 🇫🇮 Финляндия · 🇳🇱 Нидерланды и др.",
            "✅  <b>Единые настройки и резолверы</b> для всех серверов",
            "🛡️ <b>Работает даже при полном локдауне сети!</b>",
            "",
            "📥 <b>Скачать WhiteDNS:</b>",
            "📱 <b>Android:</b> <a href='https://github.com/WhiteDNS/WhiteDNS-Android'>Скачать</a>",
            "💻 <b>ПК (Windows):</b> <a href='https://github.com/WhiteDNS/WhiteDNS-Desktop'>Скачать</a>",
            "🍏 <b>iOS (CoreForge):</b> <a href='https://whitedns.online/tools/coreforge/'>Скачать</a>",
            "",
            "👇 <b>Оформи VIP ключ</b>, чтобы получить доступ!"
        ])
        kb = {'inline_keyboard': [
            [{'text': '💎 Купить VIP доступ (Все разделы)', 'callback_data': 'cab_buy_vip'}],
            [{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}]
        ]}
    else:
        _srv_lines = []
        kb_rows = []
        row = []
        import sqlite3
        try:
            _db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15)
            _srv_data = _db.execute('SELECT name, conn FROM whitedns_servers ORDER BY id').fetchall()
            _db.close()
            if not _srv_data:
                _srv_lines.append("❌ Список серверов пуст")
            for _idx, (_s_name, _s_conn) in enumerate(_srv_data):
                _ok = bool(_s_conn) and bool(_wd_c_read_file(WD_RES_PATHS[0]))
                _srv_lines.append(_s_name + (' — ✅  активен' if _ok else ' — ⏳  настройка'))
                row.append({'text': _s_name, 'callback_data': f'cab_wd_srv:{_idx}'})
                if len(row) == 2:
                    kb_rows.append(row)
                    row = []
            if row:
                kb_rows.append(row)
        except Exception as e:
            _srv_lines.append(f"❌ Ошибка: {e}")
            
        text = NL.join([
            "🌐 <b>WhiteDNS (Резервный доступ)</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "Вы VIP клиент! Теперь вам доступен резервный VPN для мобильного интернета и обхода жестких блокировок.",
            "",
            "👉 <b>Как получить:</b>",
            "1️⃣ Выбери сервер",
            "2️⃣ Выбери профиль",
            "3️⃣ Подтверди и получи файлы",
            "",
            "🛡️ <i>Работает даже при полном локдауне сети!</i>",
            "",
            "📥 <b>Скачать WhiteDNS (GitHub):</b>",
            "📱 <b>Android:</b> <a href='https://github.com/WhiteDNS/WhiteDNS-Android'>Скачать</a>",
            "💻 <b>ПК (Windows):</b> <a href='https://github.com/WhiteDNS/WhiteDNS-Desktop'>Скачать</a>",
            "🍏 <b>iOS (CoreForge):</b> <a href='https://whitedns.online/tools/coreforge/'>Скачать</a>",
            "",
            "📝 <b>Важно:</b> Открывай файлы как текст (TXT) через файловый редактор.",
            "📱 <b>X-Plore (Android):</b> <a href='https://play.google.com/store/apps/details?id=com.lonelycatgames.Xplore'>Скачать</a>",
            "",
            "━━ 🌐 <b>СЕРВЕРЫ</b> ━━",
        ] + _srv_lines + [
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            "👇 <b>Выбери сервер для получения ключа:</b>",
        ])
        
        kb_rows.append([{'text': '⬅️ В кабинет', 'callback_data': 'cab_main'}])
        kb = {'inline_keyboard': kb_rows}

    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


# ──────────────────────────────────────────────────────────────
# WHITEDNS — клиентские функции
# ──────────────────────────────────────────────────────────────

def _get_wd_srv_names():
    import sqlite3
    try:
        db = sqlite3.connect('/etc/UDPCustom/vpn.db')
        rows = db.execute('SELECT name FROM whitedns_servers ORDER BY id').fetchall()
        db.close()
        return [r[0] for r in rows]
    except:
        return []
WD_SRV_NAMES = _get_wd_srv_names()
if not WD_SRV_NAMES:
    WD_SRV_NAMES = ['🇬🇧 Англия', '🇩🇪 Германия', '🇫🇮 Финляндия', '🇵🇱 Польша', '🇳🇱 Нидерланды']
WD_PROF_NAMES = ['📱 3G', '📶 WiFi', '🖥 ADSL']
WD_RES_PATHS = ['/etc/UDPCustom/whitedns_resolvers.txt']
WD_SET_PATHS = ['/etc/UDPCustom/whitedns_settings.txt']
WD_SRV_FILE = '/etc/UDPCustom/whitedns_servers.txt'
WD_ISSUED_LOG = '/etc/UDPCustom/whitedns_issued.log'

def _wd_c_read_servers():
    import sqlite3
    try:
        db = sqlite3.connect('/etc/UDPCustom/vpn.db')
        rows = db.execute('SELECT conn FROM whitedns_servers ORDER BY id').fetchall()
        db.close()
        return [r[0] for r in rows]
    except:
        return []

def _wd_c_read_file(path):
    try:
        with open(path) as f:
            return f.read().rstrip(chr(10))
    except:
        return ''

def _wd_c_log(user_id, username, server_idx, prof_idx=0):
    from datetime import datetime as _dt
    try:
        with open(WD_ISSUED_LOG, 'a') as f:
            f.write(str(user_id) + '|' + str(username) + '|' + WD_SRV_NAMES[server_idx] + '|' + _dt.now().strftime('%F %H:%M') + chr(10))
    except: pass

def send_whitedns_files(cfg, chat_id, user_id, server_idx):
    import requests
    import os
    import json
    token = cfg['BOT_TOKEN']
    
    # --- ЗАЩИТА ОТ ОШИБКИ INDEX ---
    _srv_list = _wd_c_read_servers()
    if not _srv_list or server_idx >= len(_srv_list) or server_idx < 0:
        server_idx = 0  # Если индекс битый, берем первый сервер
    # ------------------------------
    
    _wd_c_log(user_id, chat_id, server_idx, 0)
    
    # 1. Удаляем предыдущие файлы, если они были
    msg_log = f"/tmp/wd_files_{user_id}.json"
    if os.path.exists(msg_log):
        try:
            with open(msg_log, 'r') as f:
                old_ids = json.load(f)
            for mid in old_ids:
                try:
                    requests.post(f"https://api.telegram.org/bot{token}/deleteMessage", data={'chat_id': chat_id, 'message_id': mid}, timeout=5)
                except: pass
            os.remove(msg_log)
        except: pass

    # Читаем данные
    res_data = _wd_c_read_file(WD_RES_PATHS[0])
    set_data = _wd_c_read_file(WD_SET_PATHS[0])
    conn_data = _wd_c_read_servers()[server_idx]
    
    # Создаем временные файлы
    conn_file = f"/tmp/wd_conn_{user_id}.txt"
    res_file = f"/tmp/wd_res_{user_id}.txt"
    set_file = f"/tmp/wd_set_{user_id}.txt"
    
    with open(conn_file, 'w') as f: f.write(conn_data)
    with open(res_file, 'w') as f: f.write(res_data)
    with open(set_file, 'w') as f: f.write(set_data)
    
    text = f"✅ <b>Твои файлы готовы!</b>\n\n🌐 Сервер: {WD_SRV_NAMES[server_idx]}\n\n⚠️ <b>Внимание!</b> Импортируй файлы строго в эти разделы:\n🧩 connection → «Connection»\n⚙️ settings → «Setting»\n🔢 resolvers → «Resolver»\n\n👇 Файлы ниже:"
    _kb = {'inline_keyboard': [[{'text': '⬅️ Назад к серверам', 'callback_data': 'cab_whitedns'}]]}
    _send(token, chat_id, text, reply_markup=_kb)
    
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    new_ids = []
    try:
        # Отправляем Connection и сохраняем ID
        r1 = requests.post(url, data={'chat_id': chat_id, 'caption': f'🧩 Connection ({WD_SRV_NAMES[server_idx]})'}, files={'document': open(conn_file, 'rb')})
        if r1.status_code == 200: new_ids.append(r1.json()['result']['message_id'])
        
        # Отправляем Settings и сохраняем ID
        r2 = requests.post(url, data={'chat_id': chat_id, 'caption': '⚙️ Settings (setings)'}, files={'document': open(set_file, 'rb')})
        if r2.status_code == 200: new_ids.append(r2.json()['result']['message_id'])
        
        # Отправляем Resolvers и сохраняем ID
        r3 = requests.post(url, data={'chat_id': chat_id, 'caption': '🔢 Resolvers (resolvers)'}, files={'document': open(res_file, 'rb')})
        if r3.status_code == 200: new_ids.append(r3.json()['result']['message_id'])
        
        # Записываем ID в файл для следующего удаления
        with open(msg_log, 'w') as f:
            json.dump(new_ids, f)
            
    except Exception as e:
        pass
        
    os.remove(conn_file)
    os.remove(res_file)
    os.remove(set_file)

def show_whitedns_profiles(cfg, chat_id, user_id, server_idx, msg_id=None):
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    if server_idx < 0 or server_idx > 3:
        server_idx = 0
    text = NL.join([
        WD_SRV_NAMES[server_idx] + ' — <b>WHITEDNS</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '2️⃣ <b>ВЫБЕРИ ПРОФИЛЬ:</b>',
        '',
        '📱 3G   — мобильная сеть',
        '📶 WiFi — домашний Wi-Fi',
        '🖥 ADSL — проводной интернет',
    ])
    kb = {'inline_keyboard': [
        [{'text': '📱 3G', 'callback_data': 'cab_wd_prof:0:' + str(server_idx)},
         {'text': '📶 WiFi', 'callback_data': 'cab_wd_prof:1:' + str(server_idx)},
         {'text': '🖥 ADSL', 'callback_data': 'cab_wd_prof:2:' + str(server_idx)}],
        [{'text': '⬅️ Назад', 'callback_data': 'cab_whitedns'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)


def _get_srv_name_by_idx(idx):
    import sqlite3
    try:
        db = sqlite3.connect('/etc/UDPCustom/vpn.db', timeout=15)
        rows = db.execute('SELECT name FROM whitedns_servers ORDER BY id').fetchall()
        db.close()
        if 0 <= idx < len(rows):
            return rows[idx][0]
        return 'Неизвестно'
    except:
        return 'Ошибка БД'

def show_whitedns_confirm(cfg, chat_id, user_id, server_idx, msg_id=None):
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    if server_idx < 0:
        server_idx = 0
    res = _wd_c_read_file(WD_RES_PATHS[0])
    res_count = len([l for l in res.split(chr(10)) if l.strip()]) if res else 0
    text = NL.join([
        '⚠️ <b>ПРОВЕРЬ ВЫБОР</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '📌 <b>Ты выбрал:</b>',
        '',
        '🌐 Сервер: ' + _get_srv_name_by_idx(server_idx),
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        '⚠️ Импортировать нужно ИМЕННО в эти разделы:',
        '',
        '🔗 conection → «Connection»',
        '⚙️ setings → «Setting»',
        '🔢 resolvers → «Resolver»',
        '',
        '❌ Перепутаешь — не заработает!',
    ])
    kb = {'inline_keyboard': [
        [{'text': '✅  ПОЛУЧИТЬ ФАЙЛЫ', 'callback_data': 'cab_wd_send:' + str(server_idx)}],
        [{'text': '❌ Отмена', 'callback_data': 'cab_whitedns'}]
    ]}
    if msg_id:
        _edit(token, chat_id, msg_id, text, kb)
    else:
        _send(token, chat_id, text, kb)
