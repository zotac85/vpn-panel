#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Telegram Support Bot с автоответами из FAQ"""
import os
import sys
import json
import time
import logging
import urllib.request
import threading

sys.path.insert(0, '/usr/local/bin')
from bot_modules import support_db as sdb

CONFIG_FILE = "/etc/UDPCustom/support_bot.conf"
FAQ_FILE = "/etc/UDPCustom/help_faq.txt"
KEYWORDS_FILE = "/etc/UDPCustom/faq_keywords.txt"
LOG_FILE = "/var/log/vpn-support-bot.log"

logging.basicConfig(filename=LOG_FILE, level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
log = logging.getLogger()


# ═══════════════════════════════════════════════════════════════
# КОНФИГ
# ═══════════════════════════════════════════════════════════════

LAST_MENU_MSGS = {}

def load_config():
    cfg = {
        'BOT_TOKEN': '',
        'ADMIN_ID': '',
        'MAIN_BOT': '',
        'SUPPORT_BOT': 'ArsenSupportBot',
        'AUTO_CLOSE_HOURS': '1',
    }
    if not os.path.exists(CONFIG_FILE):
        return cfg
    with open(CONFIG_FILE) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            k = k.strip(); v = v.strip()
            if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                v = v[1:-1]
            cfg[k] = v
    return cfg


# ═══════════════════════════════════════════════════════════════
# TELEGRAM API
# ═══════════════════════════════════════════════════════════════

def tg(token, method, params=None, timeout=35):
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
        log.error(f"TG ({method}): {e}")
        return None


def send(token, chat_id, text, reply_markup=None, parse_mode='HTML'):
    params = {'chat_id': chat_id, 'text': text, 'disable_web_page_preview': True}
    if parse_mode: params['parse_mode'] = parse_mode
    if reply_markup: params['reply_markup'] = reply_markup
    return tg(token, 'sendMessage', params)


# ═══════════════════════════════════════════════════════════════
# FAQ — ЧТЕНИЕ И ПОИСК
# ═══════════════════════════════════════════════════════════════

def parse_faq():
    """Парсит help_faq.txt на блоки. Возвращает dict: {title: full_block}"""
    if not os.path.exists(FAQ_FILE):
        return {}
    try:
        with open(FAQ_FILE) as f:
            content = f.read()
    except:
        return {}

    blocks = {}
    # Блоки разделяются "────────────────────" или начинаются с "🔴", "💎", "📱" и т.д.
    # Проще: разбиваем по "\n────────" и берём первый абзац как заголовок
    parts = content.split('\n────────────────────\n')
    for p in parts:
        p = p.strip()
        if not p:
            continue
        # Заголовок — первая строка, содержащая <b>...</b>
        lines = p.split('\n')
        title = None
        for l in lines:
            l_clean = l.replace('<b>', '').replace('</b>', '').strip()
            if l_clean.startswith('🔴') or l_clean.startswith('💎') or l_clean.startswith('📱') or l_clean.startswith('🗑') or l_clean.startswith('🔐'):
                title = l_clean
                break
        if title:
            blocks[title] = p
    return blocks


def parse_keywords():
    """Читает faq_keywords.txt. Возвращает list of (list_words, block_title)"""
    if not os.path.exists(KEYWORDS_FILE):
        return []
    result = []
    try:
        with open(KEYWORDS_FILE) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '|' not in line:
                    continue
                words_str, title = line.split('|', 1)
                words = [w.strip().lower() for w in words_str.split(',') if w.strip()]
                if words:
                    result.append((words, title.strip()))
    except: pass
    return result


def find_faq_answer(text):
    """Ищет блок FAQ по ключевым словам (выбирает наиболее точное совпадение)."""
    if not text:
        return None, None
    text_lower = text.lower()
    blocks = parse_faq()
    keywords = parse_keywords()
    
    best_title = None
    best_score = 0
    
    # Ищем блок с наибольшим количеством совпавших слов
    for words, title in keywords:
        score = 0
        for w in words:
            if w in text_lower:
                score += 1
        if score > best_score:
            best_score = score
            best_title = title
            
    if best_title:
        for btitle, btext in blocks.items():
            if btitle.startswith(best_title[:20]) or best_title in btitle:
                return btext, best_title
        return f"<b>{best_title}</b>", best_title
        
    return None, None
    text_lower = text.lower()
    blocks = parse_faq()
    keywords = parse_keywords()

    for words, title in keywords:
        for w in words:
            if w in text_lower:
                # Нашли — ищем блок с этим заголовком
                for btitle, btext in blocks.items():
                    # Сравниваем по началу (эмодзи + первые слова)
                    if btitle.startswith(title[:20]) or title in btitle:
                        return btext, title
                # Если блок не нашли — вернём просто заголовок
                return f"<b>{title}</b>", title
    return None, None


# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════

def handle_message(cfg, msg, token, admin_id):
    """Обработка входящего сообщения"""
    chat_id = msg['chat']['id']
    user_id = msg['from']['id']
    first_name = msg['from'].get('first_name', '') or ''
    username = msg['from'].get('username', '') or ''
    text = msg.get('text', '')

    # Обработка постоянных кнопок
    if text in ('📖 FAQ', '📖 Частые вопросы', '/faq'):
        try:
            with open('/etc/UDPCustom/help_faq.txt', 'r') as f:
                faq_text = f.read()
            # Подставляем переменные
            _sup = '@ArsenGuro'
            try:
                with open('/etc/UDPCustom/support.txt') as _f:
                    _sup = _f.read().strip() or '@ArsenGuro'
            except: pass
            _hours = cfg.get('TEST_HOURS', '2')
            _location = cfg.get('SERVER_LOCATION', '')
            faq_text = faq_text.replace('{support}', _sup).replace('{hours}', str(_hours)).replace('{location}', _location)
            # Подставляем тарифы
            _tariffs_str = ''
            try:
                with open('/etc/UDPCustom/bot.conf') as _f:
                    for _line in _f:
                        if _line.startswith('VIP_TARIFFS='):
                            _val = _line.split('=', 1)[1].strip().strip('"')
                            for _t in _val.split(','):
                                _p = _t.split('|')
                                if len(_p) >= 2:
                                    _tariffs_str += f'• {_p[0]} дней — {_p[1]} USDT\n'
                            break
            except: pass
            if _tariffs_str:
                faq_text = faq_text.replace('{tariffs}', _tariffs_str.strip())
            else:
                faq_text = faq_text.replace('{tariffs}', '• Актуальные цены в ЛК → Купить VIP')
            send(token, chat_id, faq_text, parse_mode='HTML')
        except Exception:
            send(token, chat_id, '❌ FAQ временно недоступен.')
        return
        
    if text in ('🤖 Бот', '🤖 Основной бот'):
        main_bot = cfg.get('MAIN_BOT', 'ArsenDarkBot')
        send(token, chat_id, f'🤖 <b>Основной бот:</b> @{main_bot}\n👉 https://t.me/{main_bot}', parse_mode='HTML')
        return
        
    if text in ('🏠 Старт', '🏠 Главное меню'):
        if str(user_id) == str(admin_id):
            show_admin_menu(cfg, chat_id)
        else:
            welcome_client(cfg, chat_id, first_name)
        return
        
    if text in ('🧠 ИИ', '🧠 Спросить у ИИ', '/ai'):
        AI_SESSIONS.add(user_id)
        send(token, chat_id, "🧠 <b>ИИ-помощник подключен!</b>\n\nТы можешь спросить:\n• Как купить ключ?\n• Как настроить VPN?\n• Как пользоваться основным ботом?\n\n<i>Для выхода и вызова человека напиши</i> /cancel", parse_mode='HTML')
        return

    # === Проверка: админ редактирует FAQ? ===
    if str(user_id) == str(admin_id) and user_id in PENDING_FAQ_EDIT and text:
        _idx = PENDING_FAQ_EDIT.pop(user_id)
        save_faq_block(cfg, chat_id, _idx, text)
        return

    # === Проверка: админ отвечает в тикет (текст или медиа)? ===
    _has_media = any(k in msg for k in ('photo', 'document', 'video', 'voice', 'audio'))
    _cap = (msg.get('caption') or '').strip()
    if str(user_id) == str(admin_id) and user_id in PENDING_TICKET_REPLY and ((text and not text.startswith('/')) or _has_media):
        _tid = PENDING_TICKET_REPLY.get(user_id)
        _tk = sdb.get_ticket(_tid)
        if _tk:
            _client_id = _tk["user_id"]
            if _has_media:
                _log_txt = ('🖼 [Фото]' + (f' {_cap}' if _cap else '')) if 'photo' in msg else ('📎 [Файл]' + (f' {_cap}' if _cap else ''))
                sdb.add_message(_tid, user_id, _client_id, _log_txt, is_admin=1)
                try:
                    tg(token, 'copyMessage', {'chat_id': _client_id, 'from_chat_id': chat_id, 'message_id': msg['message_id']})
                except Exception:
                    pass
            else:
                sdb.add_message(_tid, user_id, _client_id, text, is_admin=1)
                try:
                    send(token, _client_id, text)
                except Exception:
                    pass
            _pmid = PENDING_REPLY_PROMPTS.pop(user_id, None)
            if _pmid:
                try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': _pmid})
                except Exception: pass
            try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
            except Exception: pass
            refresh_admin_ticket_card(cfg, _tid, move_to_bottom=False)
        return

    # Сохраняем юзера
    sdb.upsert_user(user_id, username, first_name)

    # === АДМИН пишет (reply на сообщение клиента) ===
    if str(user_id) == str(admin_id):
        # /cancel — выход из режима ответа
        if text.startswith('/cancel'):
            if user_id in PENDING_TICKET_REPLY:
                _tid = PENDING_TICKET_REPLY.pop(user_id)
                NLx = chr(10)
                send(token, chat_id, NLx.join([
                    f'🚪 <b>Вышел из режима ответа</b>',
                    '',
                    f'Тикет #{_tid} остаётся открытым.',
                    'Клиент может писать — сообщения придут тебе.'
                ]))
                show_admin_menu(cfg, chat_id)
            else:
                send(token, chat_id, '🚪 Ты не в режиме ответа')
            show_admin_menu(cfg, chat_id)
            return
        reply = msg.get('reply_to_message')
        if reply:
            reply_text = reply.get('text', '') or reply.get('caption', '')
            # Ищем ticket_id в тексте reply
            import re as _re
            m = _re.search(r'#(\d+)', reply_text)
            if m:
                ticket_id = int(m.group(1))
                tk = sdb.get_ticket(ticket_id)
                if tk:
                    client_id = tk['user_id']
                    # Отправляем клиенту (текст или медиа)
                    if any(k in msg for k in ('photo', 'document', 'video', 'voice', 'audio')):
                        _rcap = (msg.get('caption') or '').strip()
                        _rlog = ('🖼 [Фото]' + (f' {_rcap}' if _rcap else '')) if 'photo' in msg else ('📎 [Файл]' + (f' {_rcap}' if _rcap else ''))
                        tg(token, 'copyMessage', {'chat_id': client_id, 'from_chat_id': chat_id, 'message_id': msg['message_id']})
                        sdb.add_message(ticket_id, user_id, client_id, _rlog, is_admin=1)
                    else:
                        send(token, client_id, text)
                        sdb.add_message(ticket_id, user_id, client_id, text, is_admin=1)
                    try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
                    except Exception: pass
                    refresh_admin_ticket_card(cfg, ticket_id, move_to_bottom=False)
                    # Включаем серию — следующие сообщения тоже уйдут
                    PENDING_TICKET_REPLY[user_id] = ticket_id
                    return
        # Если не reply — показываем статистику/меню админа
        if text.startswith('/start') or text.startswith('/admin'):
            PENDING_TICKET_REPLY.pop(user_id, None)
            try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
            except: pass
            show_admin_menu(cfg, chat_id)
        return

    # === КЛИЕНТ пишет ===
    if text.startswith('/start'):
        try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': msg['message_id']})
        except: pass
        welcome_client(cfg, chat_id, first_name)
        return
    if text.startswith('/help'):
        show_help(cfg, chat_id)
        return

    # === РЕЖИМ ИИ ===
    if user_id in AI_SESSIONS:
        if text.startswith('/cancel') or text in ('🏠 Старт', '/start', '📖 FAQ', '📖 Частые вопросы', '🤖 Бот', '🤖 Основной бот'):
            AI_SESSIONS.discard(user_id)
            if text.startswith('/cancel'):
                send(token, chat_id, "🚪 Вы вышли из режима ИИ. Если хотите оставить вопрос админу, просто напишите его.")
                return
        else:
            # Проверяем, просит ли клиент реквизиты или человека (тогда пересылаем админу)
            handover_words = ['номер', 'перевод', 'скинуть', 'карта', 'реквизит', 'человек', 'оператор', 'админ']
            if any(w in text.lower() for w in handover_words):
                AI_SESSIONS.discard(user_id)
                send(token, chat_id, "👨‍💻 <b>Передаю ваш вопрос администратору.</b>\nПожалуйста, ожидайте ответа.", parse_mode='HTML')
                # Не делаем return, чтобы код пошел дальше и создал тикет
            else:
                try:
                    # Показываем статус "Печатает..."
                    import urllib.request, json
                    _url = f"https://api.telegram.org/bot{token}/sendChatAction"
                    _data = json.dumps({'chat_id': chat_id, 'action': 'typing'}).encode()
                    _req = urllib.request.Request(_url, data=_data, headers={'Content-Type': 'application/json'})
                    try: urllib.request.urlopen(_req, timeout=2)
                    except: pass
                    
                    import google.generativeai as genai
                    # Читаем ключ из bot.conf
                    api_key = ''
                    try:
                        with open('/etc/UDPCustom/bot.conf') as _f:
                            for _line in _f:
                                if _line.startswith('GEMINI_API_KEY='):
                                    api_key = _line.split('=', 1)[1].strip().strip('"')
                                    break
                    except: pass

                    if not api_key:
                        raise ValueError("GEMINI_API_KEY не задан")
                    genai.configure(api_key=api_key)
                    
                    _model_names = ['gemini-3.8-flash', 'gemini-flash-latest', 'gemini-pro']
                    model = None
                    for _m in _model_names:
                        try:
                            model = genai.GenerativeModel(_m)
                            break
                        except Exception:
                            model = None
                            continue
                    if model is None:
                        model = genai.GenerativeModel('gemini-3.8-flash')
                    _main_bot = cfg.get('MAIN_BOT', 'ArsenDarkBot')
                    prompt = f"""Ты — умный и вежливый ИИ-помощник техподдержки VPN сервиса.
Отвечай кратко, дружелюбно и по делу.
Твои знания:
1. Основной бот: @{_main_bot}
2. Тарифы: 7д - 1$, 30д - 3$, 90д - 8$.
3. Оплата: TMCELL (перевод на номер) или CRYPTO USDT.
4. Как получить тест: Напиши /start в @{_main_bot}, подпишись на каналы и нажми кнопку.
5. Как купить VIP: Зайди в @{_main_bot} -> /cabinet -> Баланс (пополни) -> Купить VIP.
6. Как настроить: В /cabinet -> Мои ключи -> нажми на ключ -> скачай файл .dark и импортируй в DarkTunnel.
7. Если спрашивают конкретные реквизиты (номер карты), отвечай: "Напишите /cancel, и я передам вас администратору для получения номера".
Вопрос клиента: {text[:500]}"""
                    
                    resp = model.generate_content(prompt)
                    answer_text = resp.text.strip()
                    
                    send(token, chat_id, f"🧠 <b>ИИ-ответ:</b>\n{answer_text}\n\n<i>Если нужен человек, отправь</i> /cancel", parse_mode='HTML')
                    return
                except Exception as e:
                    log.error(f"AI error: {e}")
                    send(token, chat_id, "❌ <b>Ошибка ИИ.</b> Передаю ваш вопрос администратору...", parse_mode='HTML')
                    AI_SESSIONS.discard(user_id)
                    # Проваливаемся дальше для создания тикета
                # Пропускаем дальше, чтобы создался тикет

    # Пустое сообщение
    if not text:
        send(token, chat_id, '🤖 Отправь текстовый вопрос, я постараюсь помочь.')
        return

    # Проверяем: у клиента уже есть открытый тикет?
    tk = sdb.get_open_ticket(user_id)
    if tk:
        # Есть открытый тикет — сразу пересылаем админу
        sdb.add_message(tk['id'], user_id, admin_id, text, is_admin=0)
        forward_to_admin(cfg, tk['id'], user_id, first_name, username, text, is_followup=True)
        return

    # Автоответчик отключен: всегда создаем тикет
    answer, title = None, None
    if answer:
        # Подставляем плейсхолдеры в найденный ответ
        _sup = ''
        try:
            with open('/etc/UDPCustom/support.txt') as _f:
                _sup = _f.read().strip() or '@ArsenGuro'
        except: _sup = '@ArsenGuro'
        _hours = cfg.get('TEST_HOURS', '8')
        answer = (answer
                  .replace('{support}', _sup)
                  .replace('{hours}', str(_hours)))
        sdb.faq_hit(title or 'unknown')
        # Сохраняем какой блок показан (для feedback)
        try:
            with open(f'/tmp/support_last_block_{user_id}.txt', 'w') as f:
                f.write(title or '')
        except: pass
        # Сохраняем что юзер спросил (для кнопки "Нет")
        sdb.upsert_user(user_id, username, first_name)
        # Кэшируем "последний текст" в tickets? Нет — используем callback_data с текстом
        # Проще: сохраняем в файл /tmp/support_last_<uid>
        try:
            with open(f'/tmp/support_last_{user_id}.txt', 'w') as f:
                f.write(text)
        except: pass

        NL = chr(10)
        out = NL.join([
            '🔍 <b>Нашёл ответ на твой вопрос:</b>',
            '',
            '━━━━━━━━━━━━━━━━━━━━',
            answer,
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            '❓ Это помогло?'
        ])
        kb = {'inline_keyboard': [
            [{'text': '✅ Да, спасибо', 'callback_data': 'faq_ok'},
             {'text': '❌ Нет, нужна помощь', 'callback_data': 'faq_no'}]
        ]}
        send(token, chat_id, out, reply_markup=kb)
    else:
        # Не нашли — сразу создаём тикет
        ticket_id = sdb.create_ticket(user_id, text)
        sdb.add_message(ticket_id, user_id, admin_id, text, is_admin=0)
        forward_to_admin(cfg, ticket_id, user_id, first_name, username, text, is_followup=False)
        try:
            tg(token, 'setMessageReaction', {
                'chat_id': chat_id,
                'message_id': msg['message_id'],
                'reaction': [{'type': 'emoji', 'emoji': '👀'}]
            })
        except Exception:
            pass


def show_help(cfg, chat_id):
    """Экран /help"""
    token = cfg['BOT_TOKEN']
    main_bot = cfg.get('MAIN_BOT', 'ArsenDarkBot')
    NL = chr(10)
    text = NL.join([
        '❓ <b>КАК ПОЛЬЗОВАТЬСЯ БОТОМ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'Я бот поддержки <b>{main_bot}</b>.',
        '',
        '📌 <b>Что я умею:</b>',
        '• Отвечаю на частые вопросы',
        '• Передаю сложные вопросы админу',
        '• Отвечаем в течение 1-2 часов',
        '',
        '💬 <b>Как задать вопрос:</b>',
        'Просто напиши его текстом.',
        '',
        'Например:',
        '• «Ключ не работает»',
        '• «Забыл пароль»',
        '• «Как купить VIP»',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        f'🤖 <b>Основной бот:</b> @{main_bot}',
        '   <i>Получить ключ, личный кабинет</i>'
    ])
    kb = {'inline_keyboard': [
        [{'text': f'🤖 @{main_bot}', 'url': f'https://t.me/{main_bot}'}]
    ]}
    send(token, chat_id, text, reply_markup=kb)


def welcome_client(cfg, chat_id, first_name):
    """Приветствие клиента"""
    token = cfg['BOT_TOKEN']
    NL = chr(10)
    text = NL.join([
        f'👋 Привет, <b>{first_name}</b>!',
        'Я бот поддержки. Помогу с вопросами по VPN.',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        '💬 <b>Напиши свой вопрос прямо сюда</b>',
        'и я передам его администратору.',
        '⏳ <i>Обычно отвечаем в течение 1-2 часов.</i>',
        '',
        '📌 <b>Назначение кнопок:</b>',
        '• 📖 <b>FAQ</b> — ответы на частые вопросы',
        '• 🧠 <b>ИИ</b> — умный помощник (в разработке)',
        '• 🤖 <b>Бот</b> — переход в основной бот',
        '━━━━━━━━━━━━━━━━━━━━',
        '🔄 <i>Чтобы начать сначала, отправь</i> /start'
    ])
    reply_kb = {
        'keyboard': [
            [{'text': '📖 FAQ'}, {'text': '🧠 ИИ'}, {'text': '🤖 Бот'}]
        ],
        'resize_keyboard': True,
        'is_persistent': True
    }
    if chat_id in LAST_MENU_MSGS:
        for mid in LAST_MENU_MSGS[chat_id]:
            try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': mid})
            except: pass
        LAST_MENU_MSGS[chat_id] = []

    rw = send(token, chat_id, text, reply_markup=reply_kb)
    if rw and rw.get('ok'):
        LAST_MENU_MSGS.setdefault(chat_id, []).append(rw['result']['message_id'])



TICKET_CARD_MSGS = {}
PENDING_REPLY_PROMPTS = {}

def _esc_html(s):
    return (str(s or '')).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

def render_unified_ticket(ticket_id, user_id, first_name, username, is_open=True):
    safe_name = _esc_html(first_name or 'Клиент')
    tag = f" (@{_esc_html(username)})" if username else ""
    if not is_open:
        return f"✅ <b>Тикет #{ticket_id}</b> ({safe_name}{tag}) — <i>закрыт</i>"
    msgs = sdb.query("SELECT * FROM messages WHERE ticket_id=? ORDER BY created_at ASC", (int(ticket_id),)) or []
    if len(msgs) > 18:
        msgs = msgs[-18:]
        lines = ["<i>... ранние сообщения скрыты ...</i>"]
    else:
        lines = []
    for m in msgs:
        ts = time.strftime('%d.%m %H:%M', time.gmtime(m['created_at'] + 5 * 3600))
        who = '👨‍💼 Вы' if m['is_admin'] else '👤 Клиент'
        txt = _esc_html(m['text'] or '')
        lines.append(f"<b>{ts} {who}:</b> {txt}")
    body = "\n".join(lines) if lines else "<i>Нет сообщений</i>"
    return (
        f"🎫 <b>Тикет #{ticket_id}</b> | 🟢 Открыт\n"
        f"👤 <b>{safe_name}</b>{tag} · <code>{user_id}</code>\n"
        f"─────────────────\n"
        f"{body}\n"
        f"─────────────────\n"
        f"↩️ <i>Нажмите «Ответить» ниже или сделайте Reply на карточку.</i>"
    )

def refresh_admin_ticket_card(cfg, ticket_id, move_to_bottom=False):
    token = cfg['BOT_TOKEN']
    admin_id = cfg.get('ADMIN_ID', '')
    tk = sdb.get_ticket(ticket_id)
    if not tk:
        return
    uid = tk['user_id']
    u = sdb.get_user(uid) or {}
    text = render_unified_ticket(ticket_id, uid, u.get('first_name'), u.get('username'), is_open=(tk['status'] == 'open'))
    kb = {'inline_keyboard': [[
        {'text': '💬 Ответить', 'callback_data': f'adm_reply:{ticket_id}:{uid}'},
        {'text': '🔒 Закрыть тикет', 'callback_data': f'adm_quick_close:{ticket_id}'}
    ]]} if tk['status'] == 'open' else {'inline_keyboard': []}

    old_mid = TICKET_CARD_MSGS.get(int(ticket_id))
    if not move_to_bottom and old_mid:
        res = tg(token, 'editMessageText', {
            'chat_id': admin_id,
            'message_id': old_mid,
            'text': text,
            'parse_mode': 'HTML',
            'reply_markup': kb
        })
        if res and res.get('ok'):
            return

    if old_mid:
        try:
            tg(token, 'deleteMessage', {'chat_id': admin_id, 'message_id': old_mid})
        except Exception:
            pass

    sent = send(token, admin_id, text, reply_markup=kb)
    if sent and sent.get('ok'):
        TICKET_CARD_MSGS[int(ticket_id)] = sent['result']['message_id']

def forward_to_admin(cfg, ticket_id, user_id, first_name, username, text, is_followup=False):
    """Обновляет или присылает единую карточку тикета админу"""
    refresh_admin_ticket_card(cfg, ticket_id, move_to_bottom=True)


def show_admin_menu(cfg, chat_id):
    """Меню админа в боте поддержки"""
    token = cfg['BOT_TOKEN']
    stats = sdb.get_stats()
    NL = chr(10)
    out = NL.join([
        '⚙️ <b>АДМИН-ПАНЕЛЬ ПОДДЕРЖКИ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'👥 Юзеров: <b>{stats["total_users"]}</b>',
        f'🎫 Всего тикетов: <b>{stats["total_tickets"]}</b>',
        f'🟢 Открытых: <b>{stats["open_tickets"]}</b>',
        f'✅  Закрытых: <b>{stats["closed_tickets"]}</b>',
        f'🤖 FAQ-ответов: <b>{stats["faq_hits"]}</b>',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        'Выбери раздел:'
    ])
    if chat_id in LAST_MENU_MSGS:
        for mid in LAST_MENU_MSGS[chat_id]:
            try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': mid})
            except: pass
        LAST_MENU_MSGS[chat_id] = []

    r1 = send(token, chat_id, out, reply_markup={'remove_keyboard': True})
    if r1 and r1.get('ok'):
        LAST_MENU_MSGS.setdefault(chat_id, []).append(r1['result']['message_id'])

    kb = {'inline_keyboard': [
        [{'text': f'📋 Тикеты ({stats["open_tickets"]})', 'callback_data': 'adm_tickets'},
         {'text': '⏱ Статистика', 'callback_data': 'adm_resp_stats'}],
        [{'text': '📝 Управление FAQ', 'callback_data': 'adm_faq_edit'},
         {'text': '🔄 Обновить', 'callback_data': 'adm_refresh'}]
    ]}
    r2 = send(token, chat_id, '👇 <b>Управление:</b>', reply_markup=kb)
    if r2 and r2.get('ok'):
        LAST_MENU_MSGS.setdefault(chat_id, []).append(r2['result']['message_id'])

def handle_callback(cfg, cb, token, admin_id):
    """Обработка callback_query"""
    data = cb.get('data', '')
    user_id = cb['from']['id']
    chat_id = cb['message']['chat']['id']
    msg_id = cb['message']['message_id']
    cb_id = cb['id']

    if data.startswith('adm_reply:'):
        parts = data.split(':')
        if len(parts) >= 3:
            _tid = int(parts[1])
            PENDING_TICKET_REPLY[user_id] = _tid
            tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': 'Режим ответа включен'})

            # Удаляем старые панели админа, чтобы не мешали
            if chat_id in LAST_MENU_MSGS:
                for mid in LAST_MENU_MSGS[chat_id]:
                    try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': mid})
                    except: pass
                LAST_MENU_MSGS[chat_id] = []

            _pr = send(token, chat_id, f'✍️ <b>Режим ответа (Тикет #{_tid})</b>\n\nНапиши текст ответа (или /cancel для выхода):', parse_mode='HTML')
            if _pr and _pr.get('ok'):
                PENDING_REPLY_PROMPTS[user_id] = _pr['result']['message_id']
        return

    if data.startswith('adm_quick_close:'):
        _tid = int(data.split(':', 1)[1])
        _tk = sdb.get_ticket(_tid)
        if _tk:
            sdb.close_ticket(_tid)
            if PENDING_TICKET_REPLY.get(user_id) == _tid:
                PENDING_TICKET_REPLY.pop(user_id, None)
            _pmid = PENDING_REPLY_PROMPTS.pop(user_id, None)
            if _pmid:
                try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': _pmid})
                except Exception: pass
            try:
                send(token, _tk['user_id'], f'✅ <b>Тикет #{_tid} закрыт</b>\n\nСпасибо за обращение! Если возникнут вопросы — просто напишите снова.', parse_mode='HTML')
            except Exception:
                pass
            u = sdb.get_user(_tk['user_id']) or {}
            closed_txt = render_unified_ticket(_tid, _tk['user_id'], u.get('first_name'), u.get('username'), is_open=False)
            tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': closed_txt, 'parse_mode': 'HTML'})
            TICKET_CARD_MSGS.pop(_tid, None)
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'🔒 Тикет #{_tid} закрыт'})
        return


    if data == 'faq_ok':
        # Помогло
        _block = ''
        try:
            with open(f'/tmp/support_last_block_{user_id}.txt') as f:
                _block = f.read().strip()
        except: pass
        if _block:
            sdb.faq_feedback(_block, helped=True)
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '👍 Рад помочь!'})
        tg(token, 'editMessageReplyMarkup', {'chat_id': chat_id, 'message_id': msg_id, 'reply_markup': {'inline_keyboard': []}})
        return

    if data == 'faq_no':
        # Не помогло — создаём тикет с последним текстом
        _block = ''
        try:
            with open(f'/tmp/support_last_block_{user_id}.txt') as f:
                _block = f.read().strip()
        except: pass
        if _block:
            sdb.faq_feedback(_block, helped=False)
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        # Читаем последний текст
        text = ''
        try:
            with open(f'/tmp/support_last_{user_id}.txt') as f:
                text = f.read().strip()
        except: pass
        if not text:
            text = '(не указано)'
        first_name = cb['from'].get('first_name', '') or ''
        username = cb['from'].get('username', '') or ''
        ticket_id = sdb.create_ticket(user_id, text)
        sdb.add_message(ticket_id, user_id, admin_id, text, is_admin=0)
        forward_to_admin(cfg, ticket_id, user_id, first_name, username, text, is_followup=False)
        NL = chr(10)
        out = NL.join([
            '📨 <b>Передал твой вопрос в поддержку</b>',
            '',
            'Обычно отвечаем в течение 1-2 часов.',
            '',
            f'🎫 Тикет: <code>#{ticket_id}</code>'
        ])
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': out, 'parse_mode': 'HTML'})
        return


    if data == 'adm_tickets':
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        show_active_tickets(cfg, chat_id, msg_id)
        return
    if data.startswith('adm_ticket:') and not data.startswith('adm_ticket_'):
        tid = data.split(':', 1)[1]
        try: tid = int(tid)
        except: return
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        show_ticket_detail(cfg, chat_id, tid, msg_id)
        return
    if data.startswith('adm_ticket_reply:'):
        tid = data.split(':', 1)[1]
        try: tid = int(tid)
        except: return
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        start_ticket_reply(cfg, chat_id, user_id, tid)
        return
    if data.startswith('adm_ticket_close:'):
        tid = data.split(':', 1)[1]
        try: tid = int(tid)
        except: return
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        show_ticket_close_confirm(cfg, chat_id, tid, msg_id)
        return
    if data.startswith('adm_ticket_closeok:'):
        tid = data.split(':', 1)[1]
        try: tid = int(tid)
        except: return
        do_close_ticket(cfg, cb, tid)
        return
    if data == 'adm_resp_stats':
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        show_response_stats(cfg, chat_id, msg_id)
        return

    if data == 'adm_faq_stats':
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        show_faq_stats(cfg, chat_id, msg_id)
        return
    if data == 'adm_faq_edit':
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        show_faq_edit_list(cfg, chat_id, msg_id)
        return
    if data == 'adm_refresh':
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': '⚙️ Обновлено', 'parse_mode': 'HTML'})
        show_admin_menu(cfg, chat_id)
        return
    if data.startswith('faq_block:'):
        # Показать блок FAQ
        bkey = data.split(':', 1)[1]
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        show_faq_block(cfg, chat_id, msg_id, bkey)
        return
    if data.startswith('faq_edit_go:'):
        # Редактировать блок FAQ
        bkey = data.split(':', 1)[1]
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id})
        start_faq_edit(cfg, chat_id, user_id, bkey)
        return

def show_active_tickets(cfg, chat_id, msg_id=None):
    """Список активных тикетов с кнопками"""
    token = cfg['BOT_TOKEN']
    tickets = sdb.get_active_tickets()
    NL = chr(10)

    if not tickets:
        text = NL.join([
            '📋 <b>АКТИВНЫЕ ТИКЕТЫ</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            '✅ Нет открытых тикетов'
        ])
        kb = {'inline_keyboard': [[{'text': '⬅️ Назад', 'callback_data': 'adm_refresh'}]]}
    else:
        lines_txt = [
            f'📋 <b>АКТИВНЫЕ ТИКЕТЫ ({len(tickets)})</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            'Выбери тикет для просмотра:'
        ]
        text = NL.join(lines_txt)

        kb_rows = []
        for t in tickets[:10]:
            user = sdb.get_user(t['user_id']) or {}
            name = user.get('first_name') or 'Клиент'
            ago = int(time.time()) - t['updated_at']
            if ago < 60:
                t_ago = 'только что'
            elif ago < 3600:
                t_ago = f'{ago // 60}мин'
            else:
                t_ago = f'{ago // 3600}ч'
            btn = f'🎫 #{t["id"]} · {name[:15]} · {t_ago}'
            kb_rows.append([{'text': btn, 'callback_data': f'adm_ticket:{t["id"]}'}])
        kb_rows.append([{'text': '⬅️ Назад', 'callback_data': 'adm_refresh'}])
        kb = {'inline_keyboard': kb_rows}

    if msg_id:
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        send(token, chat_id, text, reply_markup=kb)


def show_ticket_detail(cfg, chat_id, ticket_id, msg_id=None):
    """Детали тикета с историей"""
    token = cfg['BOT_TOKEN']
    tk = sdb.get_ticket(ticket_id)
    if not tk:
        if msg_id:
            tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': '❌ Тикет не найден', 'parse_mode': 'HTML'})
        return

    user = sdb.get_user(tk['user_id']) or {}
    name = user.get('first_name') or 'Клиент'
    uname = f"@{user.get('username')}" if user.get('username') else f"id{tk['user_id']}"

    # История сообщений (последние 10)
    msgs = sdb.query("SELECT * FROM messages WHERE ticket_id=? ORDER BY created_at ASC LIMIT 10", (int(ticket_id),))

    NL = chr(10)
    status = '🟢 Открыт' if tk['status'] == 'open' else '✅ Закрыт'
    created = time.strftime('%d.%m %H:%M', time.localtime(tk['created_at']))

    lines_txt = [
        f'🎫 <b>ТИКЕТ #{ticket_id}</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'👤 <b>{name}</b> · {uname}',
        f'🆔 <code>{tk["user_id"]}</code>',
        f'🕐 Создан: {created}',
        f'📊 Статус: {status}',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        '💬 <b>История:</b>',
        ''
    ]

    if not msgs:
        lines_txt.append('<i>Нет сообщений</i>')
    else:
        for m in msgs:
            ts = time.strftime('%H:%M', time.localtime(m['created_at']))
            if m['is_admin']:
                who = '💬 Ты'
            else:
                who = f'👤 {name}'
            # Экранируем HTML теги в тексте
            txt = (m['text'] or '').replace('<', '&lt;').replace('>', '&gt;')
            lines_txt.append(f'<b>{who}</b> · <i>{ts}</i>')
            lines_txt.append(f'{txt}')
            lines_txt.append('')

    text = NL.join(lines_txt)

    kb_rows = []
    if tk['status'] == 'open':
        kb_rows.append([{'text': '💬 Ответить клиенту', 'callback_data': f'adm_ticket_reply:{ticket_id}'}])
        kb_rows.append([{'text': '🗑 Закрыть тикет', 'callback_data': f'adm_ticket_close:{ticket_id}'}])
    else:
        kb_rows.append([{'text': '🔄 Тикет закрыт', 'callback_data': 'noop'}])
    kb_rows.append([{'text': '🔄 Обновить', 'callback_data': f'adm_ticket:{ticket_id}'}])
    kb_rows.append([{'text': '⬅️ К тикетам', 'callback_data': 'adm_tickets'}])

    kb = {'inline_keyboard': kb_rows}
    if msg_id:
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        send(token, chat_id, text, reply_markup=kb)


def show_ticket_close_confirm(cfg, chat_id, ticket_id, msg_id=None):
    """Подтверждение закрытия тикета"""
    token = cfg['BOT_TOKEN']
    tk = sdb.get_ticket(ticket_id)
    if not tk:
        return
    user = sdb.get_user(tk['user_id']) or {}
    name = user.get('first_name') or 'Клиент'
    uname = f"@{user.get('username')}" if user.get('username') else f"id{tk['user_id']}"

    NL = chr(10)
    text = NL.join([
        f'🗑 <b>ЗАКРЫТЬ ТИКЕТ #{ticket_id}?</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'👤 {name} · {uname}',
        '',
        'Клиент получит уведомление о закрытии.',
        'Если он напишет снова — создастся новый тикет.'
    ])
    kb = {'inline_keyboard': [
        [{'text': '✅ Да, закрыть', 'callback_data': f'adm_ticket_closeok:{ticket_id}'}],
        [{'text': '⬅️ Отмена', 'callback_data': f'adm_ticket:{ticket_id}'}]
    ]}
    if msg_id:
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        send(token, chat_id, text, reply_markup=kb)


def do_close_ticket(cfg, cb, ticket_id):
    """Закрывает тикет + уведомляет клиента"""
    token = cfg['BOT_TOKEN']
    chat_id = cb['message']['chat']['id']
    msg_id = cb['message']['message_id']
    cb_id = cb['id']

    tk = sdb.get_ticket(ticket_id)
    if not tk:
        tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': '❌ Тикет не найден', 'show_alert': True})
        return

    client_id = tk['user_id']
    sdb.close_ticket(ticket_id)

    # Уведомляем клиента
    NL = chr(10)
    out = NL.join([
        f'✅ <b>Тикет #{ticket_id} закрыт</b>',
        '',
        'Спасибо за обращение! Если возникнут',
        'вопросы — просто напиши снова.'
    ])
    try:
        send(token, client_id, out)
    except: pass

    tg(token, 'answerCallbackQuery', {'callback_query_id': cb_id, 'text': f'✅ Тикет #{ticket_id} закрыт'})
    # Возврат к списку тикетов
    show_active_tickets(cfg, chat_id, msg_id)
    log.info(f'Ticket #{ticket_id} closed by admin')


def start_ticket_reply(cfg, chat_id, user_id, ticket_id):
    """Просит текст ответа (через reply или ForceReply)"""
    token = cfg['BOT_TOKEN']
    tk = sdb.get_ticket(ticket_id)
    if not tk:
        send(token, chat_id, '❌ Тикет не найден')
        return
    PENDING_TICKET_REPLY[user_id] = ticket_id
    # Удаляем старые панели админа, чтобы не мешали
    if chat_id in LAST_MENU_MSGS:
        for mid in LAST_MENU_MSGS[chat_id]:
            try: tg(token, 'deleteMessage', {'chat_id': chat_id, 'message_id': mid})
            except: pass
        LAST_MENU_MSGS[chat_id] = []
    NL = chr(10)
    out = NL.join([
        f'💬 <b>ОТВЕТ В ТИКЕТ #{ticket_id}</b>',
        '',
        'Напиши ответ клиенту.',
        '<i>Все следующие сообщения будут уходить ему же.</i>',
        '<i>Выход: /cancel</i>'
    ])
    send(token, chat_id, out)


# Pending: какой тикет отвечаем (user_id -> ticket_id)
PENDING_TICKET_REPLY = {}





def _fmt_time(sec):
    """Форматирует секунды в человеко-читаемый вид"""
    sec = int(sec)
    if sec < 60:
        return f"{sec} сек"
    if sec < 3600:
        return f"{sec // 60} мин"
    h = sec // 3600
    m = (sec % 3600) // 60
    if m == 0:
        return f"{h} ч"
    return f"{h}ч {m}мин"


def show_response_stats(cfg, chat_id, msg_id=None):
    """Статистика времени ответа по тикетам"""
    token = cfg['BOT_TOKEN']
    try:
        stats = sdb.get_response_stats()
    except Exception as e:
        if msg_id:
            tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': f'❌ Ошибка: {e}', 'parse_mode': 'HTML'})
        return

    NL = chr(10)
    if not stats or stats['total'] == 0:
        text = NL.join([
            '⏱ <b>СТАТИСТИКА ОТВЕТОВ</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            '📭 Пока нет тикетов',
            '',
            '<i>Статистика появится после первых обращений</i>'
        ])
    else:
        answered = stats['answered']
        total = stats['total']
        pct = int(answered * 100 / total) if total > 0 else 0

        lines_txt = [
            '⏱ <b>СТАТИСТИКА ОТВЕТОВ</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            f'📊 Проанализировано: <b>{total}</b> тикетов',
            ''
        ]
        if answered > 0:
            lines_txt += [
                '⏱ <b>Время ответа:</b>',
                f'   • Среднее: <b>{_fmt_time(stats["avg"])}</b>',
                f'   • Медиана: <b>{_fmt_time(stats["median"])}</b>',
                f'   • Быстрейший: <b>{_fmt_time(stats["min"])}</b>',
                f'   • Медленнейший: <b>{_fmt_time(stats["max"])}</b>',
                ''
            ]
        else:
            lines_txt += ['⏱ <i>Пока нет ответов</i>', '']

        lines_txt += [
            '━━━━━━━━━━━━━━━━━━━━',
            f'✅ Отвечено: <b>{answered}/{total}</b> ({pct}%)',
            f'❌ Без ответа: <b>{stats["no_answer"]}</b>'
        ]
        text = NL.join(lines_txt)

    kb = {'inline_keyboard': [
        [{'text': '🔄 Обновить', 'callback_data': 'adm_resp_stats'}],
        [{'text': '⬅️ Назад', 'callback_data': 'adm_refresh'}]
    ]}
    if msg_id:
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        send(token, chat_id, text, reply_markup=kb)


def show_faq_stats(cfg, chat_id, msg_id=None):
    """Статистика по блокам FAQ"""
    token = cfg['BOT_TOKEN']
    rows = sdb.query("SELECT * FROM faq_stats ORDER BY hits DESC")
    NL = chr(10)
    if not rows:
        text = NL.join([
            '📊 <b>FAQ СТАТИСТИКА</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            '📭 Пока нет данных',
            '',
            '<i>Данные появятся после показов FAQ клиентам</i>'
        ])
    else:
        lines_txt = [
            '📊 <b>FAQ СТАТИСТИКА</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            ''
        ]
        total_hits = sum(r['hits'] for r in rows)
        total_helped = sum(r['helped'] for r in rows)
        total_not = sum(r['not_helped'] for r in rows)
        for r in rows[:15]:
            block = r['block_name'] or '—'
            # Обрезаем длинный заголовок
            if len(block) > 35:
                block = block[:32] + '...'
            pct = 0
            total_fb = r['helped'] + r['not_helped']
            if total_fb > 0:
                pct = int(r['helped'] * 100 / total_fb)
            lines_txt.append(f'<b>{block}</b>')
            lines_txt.append(f'   👁 {r["hits"]} · ✅ {r["helped"]} · ❌ {r["not_helped"]}')
            if total_fb > 0:
                lines_txt.append(f'   📈 Успех: {pct}%')
            lines_txt.append('')
        lines_txt.append('━━━━━━━━━━━━━━━━━━━━')
        lines_txt.append(f'🤖 Всего показов: <b>{total_hits}</b>')
        lines_txt.append(f'✅ Помогло: <b>{total_helped}</b>')
        lines_txt.append(f'❌ Не помогло: <b>{total_not}</b>')
        text = NL.join(lines_txt)
    kb = {'inline_keyboard': [[{'text': '⬅️ Назад', 'callback_data': 'adm_refresh'}]]}
    if msg_id:
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        send(token, chat_id, text, reply_markup=kb)


def get_faq_blocks():
    """Возвращает список блоков FAQ: [(index, title, text), ...]"""
    if not os.path.exists(FAQ_FILE):
        return []
    try:
        with open(FAQ_FILE) as f:
            content = f.read()
    except:
        return []
    parts = content.split(chr(10) + '────────────────────' + chr(10))
    result = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        lines_p = p.split(chr(10))
        title = None
        for l in lines_p:
            clean = l.replace('<b>', '').replace('</b>', '').strip()
            if clean and (clean[0] in '🔴💎📱🗑🔐❓🎁🔥' or clean.startswith('❓')):
                title = clean
                break
        if title:
            result.append((len(result), title, p))
    return result


def show_faq_edit_list(cfg, chat_id, msg_id=None):
    """Список блоков FAQ для редактирования"""
    token = cfg['BOT_TOKEN']
    blocks = get_faq_blocks()
    NL = chr(10)
    if not blocks:
        text = '📝 FAQ файл не найден или пуст'
        kb = {'inline_keyboard': [[{'text': '⬅️ Назад', 'callback_data': 'adm_refresh'}]]}
    else:
        lines_txt = [
            f'📝 <b>УПРАВЛЕНИЕ FAQ</b>',
            '━━━━━━━━━━━━━━━━━━━━',
            '',
            f'Всего блоков: <b>{len(blocks)}</b>',
            '',
            'Выбери блок для редактирования:'
        ]
        text = NL.join(lines_txt)
        kb_rows = []
        for idx, title, _ in blocks:
            # Обрезаем длинный заголовок для кнопки
            btn_text = title if len(title) <= 45 else title[:42] + '...'
            kb_rows.append([{'text': btn_text, 'callback_data': f'faq_block:{idx}'}])
        kb_rows.append([{'text': '⬅️ Назад', 'callback_data': 'adm_refresh'}])
        kb = {'inline_keyboard': kb_rows}
    if msg_id:
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})
    else:
        send(token, chat_id, text, reply_markup=kb)


def show_faq_block(cfg, chat_id, msg_id, bkey):
    """Показывает содержимое блока FAQ"""
    token = cfg['BOT_TOKEN']
    try:
        idx = int(bkey)
    except:
        return
    blocks = get_faq_blocks()
    if idx < 0 or idx >= len(blocks):
        tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': '❌ Блок не найден', 'parse_mode': 'HTML'})
        return
    _, title, content = blocks[idx]
    NL = chr(10)
    text = NL.join([
        '📝 <b>БЛОК FAQ</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'📌 <b>{title}</b>',
        '',
        '━━━━━━━━━━━━━━━━━━━━',
        '📄 <b>Текущий текст:</b>',
        '',
        content,
        '',
        '━━━━━━━━━━━━━━━━━━━━'
    ])
    kb = {'inline_keyboard': [
        [{'text': '✏️ Редактировать текст', 'callback_data': f'faq_edit_go:{idx}'}],
        [{'text': '🔄 Обновить', 'callback_data': f'faq_block:{idx}'}],
        [{'text': '⬅️ К списку', 'callback_data': 'adm_faq_edit'}]
    ]}
    tg(token, 'editMessageText', {'chat_id': chat_id, 'message_id': msg_id, 'text': text, 'parse_mode': 'HTML', 'reply_markup': kb})


def start_faq_edit(cfg, chat_id, user_id, bkey):
    """Начало редактирования блока FAQ"""
    token = cfg['BOT_TOKEN']
    try:
        idx = int(bkey)
    except:
        return
    blocks = get_faq_blocks()
    if idx < 0 or idx >= len(blocks):
        send(token, chat_id, '❌ Блок не найден')
        return
    _, title, content = blocks[idx]
    # Сохраняем pending — ждём текст
    PENDING_FAQ_EDIT[user_id] = idx
    NL = chr(10)
    out = NL.join([
        '✏️ <b>РЕДАКТИРОВАНИЕ БЛОКА</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'📌 <b>{title}</b>',
        '',
        '⚠️ Отправь <b>новый текст ответа</b> (без заголовка).',
        'Заголовок останется неизменным.',
        '',
        'Поддерживается HTML:',
        '<code>&lt;b&gt;жирный&lt;/b&gt;</code>',
        '<code>&lt;i&gt;курсив&lt;/i&gt;</code>',
        '<code>&lt;code&gt;моно&lt;/code&gt;</code>',
        '',
        '👇 Жду текст:'
    ])
    send(token, chat_id, out)


def save_faq_block(cfg, chat_id, idx, new_text):
    """Сохраняет изменения в файл FAQ"""
    token = cfg['BOT_TOKEN']
    if not os.path.exists(FAQ_FILE):
        send(token, chat_id, '❌ FAQ файл не найден')
        return
    try:
        with open(FAQ_FILE) as f:
            content = f.read()
    except Exception as e:
        send(token, chat_id, f'❌ Ошибка чтения: {e}')
        return

    # Разбиваем на блоки
    parts = content.split(chr(10) + '────────────────────' + chr(10))
    # Первая часть — заголовок FAQ ("❓ ЧАСТЫЕ ВОПРОСЫ...")
    # Далее блоки

    # Собираем блоки как (idx, title, full_block)
    block_indices = []
    for i, p in enumerate(parts):
        p_stripped = p.strip()
        if not p_stripped:
            continue
        lines_p = p_stripped.split(chr(10))
        title = None
        for l in lines_p:
            clean = l.replace('<b>', '').replace('</b>', '').strip()
            if clean and (clean[0] in '🔴💎📱🗑🔐❓🎁🔥' or clean.startswith('❓')):
                title = clean
                break
        if title:
            block_indices.append((i, title))

    if idx < 0 or idx >= len(block_indices):
        send(token, chat_id, '❌ Блок не найден')
        return

    part_idx, title = block_indices[idx]

    # Перестраиваем блок: заголовок + новый текст
    new_block = f'{title}' + chr(10) + new_text.strip()

    parts[part_idx] = new_block

    # Собираем обратно
    new_content = (chr(10) + '────────────────────' + chr(10)).join(parts)

    try:
        # Бэкап
        bak = FAQ_FILE + '.bak_' + time.strftime('%F_%H%M')
        with open(bak, 'w') as f:
            f.write(content)
        with open(FAQ_FILE, 'w') as f:
            f.write(new_content)
    except Exception as e:
        send(token, chat_id, f'❌ Ошибка записи: {e}')
        return

    NL = chr(10)
    out = NL.join([
        '✅ <b>БЛОК ОБНОВЛЁН</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        '',
        f'📌 {title}',
        f'✏️ Размер: <b>{len(new_text)}</b> символов',
        '',
        '🔄 Изменения применены — оба бота',
        '   (VPN + поддержка) увидят новый текст'
    ])
    kb = {'inline_keyboard': [
        [{'text': '⬅️ К списку FAQ', 'callback_data': 'adm_faq_edit'}],
        [{'text': '🏠 В админ-панель', 'callback_data': 'adm_refresh'}]
    ]}
    send(token, chat_id, out, reply_markup=kb)
    log.info(f'FAQ block updated: {title}')


# Pending редактирования FAQ (user_id -> block_idx)
PENDING_FAQ_EDIT = {}
AI_SESSIONS = set()


def auto_close_loop(cfg):
    """Автозакрытие тикетов каждый час"""
    hours = int(cfg.get('AUTO_CLOSE_HOURS', '1') or '1')
    while True:
        try:
            time.sleep(3600)  # каждый час
            cnt = sdb.auto_close_old(hours)
            if cnt:
                log.info(f"Auto-closed {cnt} tickets")
        except Exception as e:
            log.error(f"auto_close: {e}")



def process_channel_post(cfg, msg):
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
        import threading, random, time
        def _delayed_react_sup(tok, cid, mid, emj):
            delay = random.randint(10, 60)
            time.sleep(delay)
            try:
                tg(tok, 'setMessageReaction', {
                    'chat_id': cid,
                    'message_id': mid,
                    'reaction': [{'type': 'emoji', 'emoji': emj}]
                })
            except: pass
        threading.Thread(target=_delayed_react_sup, args=(cfg['BOT_TOKEN'], msg['chat']['id'], msg['message_id'], emoji), daemon=True).start()

def main():
    cfg = load_config()
    token = cfg.get('BOT_TOKEN', '')
    admin_id = cfg.get('ADMIN_ID', '')
    if not token:
        log.error("BOT_TOKEN не задан")
        sys.exit(1)

    # Автосинхронизация username в /etc/UDPCustom/support.txt
    try:
        _me = tg(token, 'getMe')
        _un = (_me or {}).get('result', {}).get('username', '')
        if _un:
            _sf = '/etc/UDPCustom/support.txt'
            _cur = ''
            try:
                with open(_sf) as _f:
                    _cur = _f.read().strip()
            except: pass
            _want = f"@{_un}"
            if _cur != _want:
                with open(_sf, 'w') as _f:
                    _f.write(_want + "\n")
                try:
                    import os as _os
                    _os.chmod(_sf, 0o600)
                except: pass
                log.info(f"support.txt обновлён: {_cur!r} -> {_want!r}")
            else:
                log.info(f"support.txt OK: {_want}")
    except Exception as _se:
        log.error(f"support.txt sync: {_se}")
    log.info("━━━ Support Bot запущен ━━━")
    log.info(f"Token: ...{token[-8:]}")
    log.info(f"Admin: {admin_id}")
    tg(token, 'deleteWebhook')
    # Команды для ВСЕХ
    
    # Команды только для админа (scope: chat)
    
    # Убираем старое глобальное меню (если было)
    try:
        tg(token, 'deleteMyCommands', {'scope': {'type': 'default'}})
    except: pass

    # Поток для автозакрытия
    threading.Thread(target=auto_close_loop, args=(cfg,), daemon=True).start()

    offset = 0
    # Автоматическая регистрация команд
    try:
        import urllib.request, json
        _token = cfg.get("BOT_TOKEN", "")
        if _token:
            cmds = {
                "commands": [
                    {"command": "start", "description": "🏠 Главное меню"},
                    {"command": "faq", "description": "📖 Частые вопросы"},
                    {"command": "ai", "description": "🧠 Спросить у ИИ"}
                ],
                "scope": {"type": "all_private_chats"}
            }
            req = urllib.request.Request(f"https://api.telegram.org/bot{_token}/setMyCommands", data=json.dumps(cmds).encode(), headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5)
            # setChatMenuButton отключен для предотвращения появления меню в группах
    except Exception:
        pass

    while True:
        try:
            updates = tg(token, 'getUpdates', {'offset': offset, 'timeout': 30,
                                               'allowed_updates': ['message', 'callback_query', 'channel_post']})
            if not updates or not updates.get('ok'):
                time.sleep(3); continue
            for upd in updates.get('result', []):
                offset = upd['update_id'] + 1
                
                if 'channel_post' in upd:
                    process_channel_post(cfg, upd['channel_post'])
                    continue
                try:
                    if 'callback_query' in upd:
                        handle_callback(cfg, upd['callback_query'], token, admin_id)
                    elif 'message' in upd:
                        handle_message(cfg, upd['message'], token, admin_id)
                except Exception as e:
                    log.error(f"handle error: {e}")
        except KeyboardInterrupt:
            break
        except Exception as e:
            log.error(f"main loop: {e}")
            time.sleep(5)



if __name__ == '__main__':
    main()
