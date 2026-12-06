import re, html, sqlite3, asyncio
from aiogram import Router, F, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from app.core.config import settings
from app.bot.posts import is_autopost_enabled, publish_test_to_channels, get_autopost_hours, fmt_hours

router = Router()
DB_PATH = "/root/vpn-subscription/subscriptions.db"
KEYS_FILE = "/root/vpn-subscription/working_keys.txt"

class AdminStates(StatesGroup):
    add_sponsor = State()
    add_source = State()
    set_cdn_ip = State()
    set_parse_limit = State()
    set_parse_interval = State()
    add_filter_rule = State()
    edit_filter_rule = State()

def is_admin(uid: int) -> bool:
    return uid == settings.ADMIN_ID

def db_conn():
    return sqlite3.connect(DB_PATH, timeout=30.0)

def get_setting(key: str, default: str = "") -> str:
    conn = db_conn()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return str(row[0]) if (row and row[0] is not None) else default

def set_setting(key: str, value: str):
    conn = db_conn()
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
    conn.close()

async def edit_or_send(target, text: str, kb: InlineKeyboardMarkup):
    if isinstance(target, types.CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            await target.message.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

def kb_admin_root() -> InlineKeyboardMarkup:
    conn = db_conn()
    src_cnt = conn.execute("SELECT COUNT(*) FROM source_channels").fetchone()[0]
    sp_cnt = conn.execute("SELECT COUNT(*) FROM sponsors").fetchone()[0]
    conn.close()
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Сводка проекта", callback_data="adm_summary")],
        [InlineKeyboardButton(text="🕷 Парсер и фильтры", callback_data="adm_parser")],
        [InlineKeyboardButton(text=f"📡 Каналы-доноры ({src_cnt})", callback_data="adm_sources_0")],
        [InlineKeyboardButton(text=f"📢 Спонсоры ({sp_cnt})", callback_data="adm_sponsors")],
        [InlineKeyboardButton(text="🤖 Автопост в канал", callback_data="adm_autopost")],
        [InlineKeyboardButton(text="⬅️ Выйти из админки", callback_data="menu_main")]
    ])

@router.callback_query(F.data == "admin_menu")
async def cb_admin_menu(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear()
    await edit_or_send(cb, "👮‍♂️ <b>Админ-панель ArsenKeys</b>\n\nВыберите раздел управления:", kb_admin_root())
    await cb.answer()

@router.callback_query(F.data == "adm_summary")
async def cb_adm_summary(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    conn = db_conn()
    def _q(sql, default=0):
        try:
            r = conn.execute(sql).fetchone()
            return r[0] if (r and r[0] is not None) else default
        except Exception:
            return default
    tot_u = _q("SELECT COUNT(*) FROM users", 0)
    vip_u = _q("SELECT COUNT(*) FROM users WHERE plan = 'vip' AND expires_at > datetime('now')", 0)
    tst_u = _q("SELECT COUNT(*) FROM users WHERE plan = 'test' AND expires_at > datetime('now')", 0)
    bal = _q("SELECT COALESCE(SUM(balance), 0) FROM users", 0.0)
    src_cnt = _q("SELECT COUNT(*) FROM source_channels", 0)
    en_r = _q("SELECT COUNT(*) FROM filter_rules WHERE enabled = 1", 0)
    try:
        last_log = conn.execute("SELECT found, saved FROM parser_logs ORDER BY id DESC LIMIT 1").fetchone()
    except Exception:
        last_log = None
    conn.close()
    try:
        with open(KEYS_FILE, encoding="utf-8") as f:
            k_cnt = sum(1 for l in f if l.strip() and not l.startswith("#"))
    except Exception:
        k_cnt = 0
    l_str = f"найдено {last_log[0]} → живых {last_log[1]}" if last_log else "нет данных"
    text = (
        "📊 <b>Сводка проекта</b>\n\n"
        f"👥 Всего пользователей: <b>{tot_u}</b>\n"
        f"💎 Активных VIP: <b>{vip_u}</b> | 🎁 Тест: <b>{tst_u}</b>\n"
        f"💰 Сумма балансов: <b>{float(bal):.2f}$</b>\n\n"
        f"🔑 Рабочих ключей: <b>{k_cnt}</b>\n"
        f"📡 Каналов-доноров: <b>{src_cnt}</b> | 🛡 Фильтров: <b>{en_r}</b>\n"
        f"🕷 Последний парсер: <code>{l_str}</code>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="adm_summary")],
        [InlineKeyboardButton(text="⬅️ Назад в админку", callback_data="admin_menu")]
    ])
    await edit_or_send(cb, text, kb)
    await cb.answer()

async def cb_adm_parser_msg(msg: types.Message, notice: str):
    conn = db_conn()
    en_r, tot_r = conn.execute("SELECT COALESCE(SUM(enabled), 0), COUNT(*) FROM filter_rules").fetchone()
    conn.close()
    text = f"{notice}\n\n🕷 <b>Парсер и фильтры</b>\n\n• Лимит: <b>{get_setting('parse_limit', '50')}</b> | Интервал: <b>{get_setting('parse_interval', '1')} ч.</b>\n• CDN IP: <code>{get_setting('cdn_ip', '') or 'Не задан'}</code>\n• Активных фильтров: <b>{en_r} из {tot_r}</b>"
    await msg.answer(text, reply_markup=kb_parser_section(), parse_mode="HTML")

def kb_parser_section() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Запустить парсер сейчас", callback_data="admin_run_parser")],
        [InlineKeyboardButton(text="🛡 Фильтры парсера (Вкл/Выкл/Ред.)", callback_data="adm_filters")],
        [InlineKeyboardButton(text="⚙️ Лимит", callback_data="adm_set_limit"), InlineKeyboardButton(text="⏱ Интервал", callback_data="adm_set_interval")],
        [InlineKeyboardButton(text="🌐 CDN IP", callback_data="adm_set_cdn"), InlineKeyboardButton(text="📜 Логи", callback_data="admin_parser_logs")],
        [InlineKeyboardButton(text="⬅️ В админ-меню", callback_data="admin_menu")]
    ])

@router.callback_query(F.data.in_({"adm_parser", "admin_parser_menu"}))
async def cb_adm_parser(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear()
    conn = db_conn()
    en_r, tot_r = conn.execute("SELECT COALESCE(SUM(enabled), 0), COUNT(*) FROM filter_rules").fetchone()
    conn.close()
    text = f"🕷 <b>Парсер и фильтры</b>\n\n• Лимит: <b>{get_setting('parse_limit', '50')}</b> | Интервал: <b>{get_setting('parse_interval', '1')} ч.</b>\n• CDN IP: <code>{get_setting('cdn_ip', '') or 'Не задан'}</code>\n• Активных фильтров: <b>{en_r} из {tot_r}</b>"
    await edit_or_send(cb, text, kb_parser_section()); await cb.answer()

@router.callback_query(F.data == "admin_run_parser")
async def cb_run_parser(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    await cb.answer("🚀 Ручной запуск парсера...")
    status_msg = await cb.bot.send_message(
        cb.from_user.id,
        "⏳ <b>Парсер запущен вручную...</b>\n⏱ Прошло: <code>0.0с</code>\n\n<i>Ожидание первых данных...</i>",
        parse_mode="HTML"
    )
    async def _run():
        import time
        t0 = time.monotonic()
        lines = []
        proc = await asyncio.create_subprocess_shell(
            "cd /root/vpn-subscription && PYTHONUNBUFFERED=1 ./cron_parser.sh",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT
        )

        async def _reader():
            assert proc.stdout is not None
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                txt = raw.decode(errors="ignore").rstrip()
                if txt:
                    lines.append(txt)

        def _render(done: bool = False) -> str:
            elapsed = time.monotonic() - t0
            m, s = int(elapsed // 60), int(elapsed % 60)
            dur = f"{m}м {s:02d}с" if m else f"{elapsed:.1f}с"
            stage_lines = [l for l in lines if any(tag in l for tag in ("⏱ [Этап", "✅ [Этап", "🏁 Итого", "TM Filter:", "УСПЕХ.", "☁️ Google Drive", "🔄 Персональные", "🚀 Фоновая", "⏳ Парсер уже"))]
            tail_lines = lines[-12:]
            parts = [
                f"{'✅ <b>Парсер завершил работу!</b>' if done else '⏳ <b>Парсер выполняется...</b>'}",
                f"⏱ Время работы: <code>{dur}</code>"
            ]
            if stage_lines:
                parts.append("\n<b>Этапы:</b>\n<pre>" + html.escape("\n".join(stage_lines[-10:])) + "</pre>")
            if not done and tail_lines:
                parts.append("<b>Текущий лог:</b>\n<pre>" + html.escape("\n".join(tail_lines)[-1800:]) + "</pre>")
            elif done and lines:
                parts.append("<b>Итоговый вывод:</b>\n<pre>" + html.escape("\n".join(lines[-22:])[-2400:]) + "</pre>")
            return "\n".join(parts)[:4000]

        read_task = asyncio.create_task(_reader())
        last_sent = ""
        while proc.returncode is None:
            await asyncio.sleep(7)
            if proc.returncode is not None:
                break
            cur_text = _render(done=False)
            if cur_text != last_sent:
                try:
                    await status_msg.edit_text(cur_text, parse_mode="HTML")
                    last_sent = cur_text
                except Exception:
                    pass

        await read_task
        await proc.wait()
        final_text = _render(done=True)
        try:
            await status_msg.edit_text(final_text, parse_mode="HTML")
        except Exception:
            await cb.bot.send_message(cb.from_user.id, final_text, parse_mode="HTML")

    asyncio.create_task(_run())

@router.callback_query(F.data == "admin_parser_logs")
async def cb_parser_logs(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    conn = db_conn(); logs = conn.execute("SELECT timestamp, status, found, saved FROM parser_logs ORDER BY id DESC LIMIT 10").fetchall(); conn.close()
    lines = ["📜 <b>Последние 10 прогонов парсера:</b>\n"] + [f"{'✅' if s == 'success' else '❌'} <code>{t[:16]}</code> — найдено <b>{f}</b> → живых <b>{sv}</b>" for t, s, f, sv in logs]
    if not logs: lines.append("Логов пока нет.")
    await edit_or_send(cb, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_parser")]])); await cb.answer()

@router.callback_query(F.data == "adm_set_limit")
async def cb_parse_limit(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await edit_or_send(cb, f"⚙️ Лимит: <b>{get_setting('parse_limit', '50')}</b>.\nВведите число (10–200):", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm_parser")]]))
    await state.set_state(AdminStates.set_parse_limit); await cb.answer()

@router.message(AdminStates.set_parse_limit)
async def msg_parse_limit(msg: types.Message, state: FSMContext):
    if not is_admin(msg.from_user.id): return
    val = (msg.text or "").strip()
    if not val.isdigit() or not (10 <= int(val) <= 200): await msg.answer("❌ Введите число от 10 до 200:"); return
    set_setting("parse_limit", val); await state.clear(); await cb_adm_parser_msg(msg, f"✅ Лимит постов изменен на <b>{val}</b>!")

@router.callback_query(F.data == "adm_set_interval")
async def cb_parse_interval(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await edit_or_send(cb, f"⏱ Интервал: <b>{get_setting('parse_interval', '1')} ч.</b>\nВведите часы (1–24):", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm_parser")]]))
    await state.set_state(AdminStates.set_parse_interval); await cb.answer()

@router.message(AdminStates.set_parse_interval)
async def msg_parse_interval(msg: types.Message, state: FSMContext):
    if not is_admin(msg.from_user.id): return
    val = (msg.text or "").strip()
    if not val.isdigit() or not (1 <= int(val) <= 24): await msg.answer("❌ Введите число от 1 до 24:"); return
    set_setting("parse_interval", val); await state.clear(); await cb_adm_parser_msg(msg, f"✅ Интервал парсера изменен на <b>{val} ч.</b>!")

def _get_cdns() -> list[str]:
    return [x.strip() for x in re.split(r"[\s,;]+", get_setting("cdn_ip", "")) if x.strip()]

async def render_cdn_list(target, notice: str = ""):
    cdns = _get_cdns()
    head = f"{notice}\n\n" if notice else ""
    lines = [f"{head}🌐 <b>Cloudflare Proxy / CDN IP ({len(cdns)} шт.)</b>\n"]
    kb_rows = []
    if not cdns:
        lines.append("<i>Список пуст. Подмена CDN IP отключена.</i>")
    else:
        for i, ip in enumerate(cdns):
            lines.append(f"• <code>{ip}</code>")
            kb_rows.append([InlineKeyboardButton(text=f"❌ Удалить {ip}", callback_data=f"adm_del_cdn_{i}")])
    kb_rows.append([InlineKeyboardButton(text="➕ Добавить IP (можно списком)", callback_data="adm_add_cdn")])
    if cdns:
        kb_rows.append([InlineKeyboardButton(text="🗑 Очистить все IP", callback_data="adm_clr_cdn")])
    kb_rows.append([InlineKeyboardButton(text="⬅️ Назад в парсер", callback_data="adm_parser")])
    await edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows))

@router.callback_query(F.data == "adm_set_cdn")
async def cb_cdn_ip(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear()
    await render_cdn_list(cb)
    await cb.answer()

@router.callback_query(F.data == "adm_add_cdn")
async def cb_add_cdn(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm_set_cdn")]])
    await edit_or_send(cb, "➕ Отправьте один IP или целый список Cloudflare IP (столбиком, через пробел или запятую):", kb)
    await state.set_state(AdminStates.set_cdn_ip)
    await cb.answer()

@router.callback_query(F.data.startswith("adm_del_cdn_"))
async def cb_del_one_cdn(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    idx = int(cb.data.split("_")[-1])
    cdns = _get_cdns()
    if 0 <= idx < len(cdns):
        rem = cdns.pop(idx)
        set_setting("cdn_ip", ",".join(cdns))
        await cb.answer(f"Удалён {rem}")
    await render_cdn_list(cb)

@router.callback_query(F.data == "adm_clr_cdn")
async def cb_clear_cdn_ip(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear()
    set_setting("cdn_ip", "")
    await render_cdn_list(cb, "✅ <b>Список CDN IP очищен.</b>")
    await cb.answer("Очищено")

@router.message(AdminStates.set_cdn_ip)
async def msg_cdn_ip(msg: types.Message, state: FSMContext):
    if not is_admin(msg.from_user.id): return
    raw = [x.strip() for x in re.split(r"[\s,;]+", (msg.text or "").strip()) if x.strip()]
    valid = [x for x in raw if re.match(r"^(?:\d{1,3}\.){3}\d{1,3}$", x)]
    if not valid:
        await msg.answer("❌ Не найдено корректных IPv4-адресов. Отправьте список IP или нажмите «Отмена»:")
        return
    cur = _get_cdns()
    added = 0
    for ip in valid:
        if ip not in cur:
            cur.append(ip)
            added += 1
    set_setting("cdn_ip", ",".join(cur))
    await state.clear()
    await render_cdn_list(msg, f"✅ Добавлено новых IP: <b>{added}</b> (всего: <b>{len(cur)}</b>)")

FILTER_CATS = {
    "protocol": ("🔌 Протоколы", "vless, hy2, ss2022, vmess, trojan"),
    "geo_deny": ("🚫 Блок стран (GeoIP)", "Код страны: IR, CN, BY"),
    "bad_domain": ("🌐 Черный список SNI", "Домен: workers.dev"),
    "prio_prefix": ("⚡ Чистые IP / Домены", "IP, подсеть 47.84.0.0/16 или домен example.com"),
    "ip_deny": ("⛔ Блок IP / подсетей ТМ", "IP, префикс 185.81. или подсеть 185.81.0.0/24")
}

@router.callback_query(F.data == "adm_filters")
async def cb_adm_filters(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear()
    conn = db_conn(); rows = []
    for cat, (title, _) in FILTER_CATS.items():
        en, tot = conn.execute("SELECT COALESCE(SUM(enabled), 0), COUNT(*) FROM filter_rules WHERE category = ?", (cat,)).fetchone()
        rows.append([InlineKeyboardButton(text=f"{title} ({en}/{tot})", callback_data=f"fcat_{cat}_0")])
    conn.close()
    rows.append([InlineKeyboardButton(text="⬅️ Назад к парсеру", callback_data="adm_parser")])
    await edit_or_send(cb, "🛡 <b>Фильтры парсера</b>\nВыберите категорию правил:", InlineKeyboardMarkup(inline_keyboard=rows))
    await cb.answer()

async def render_filter_cat(target, cat: str, page: int = 0):
    title, _ = FILTER_CATS[cat]
    conn = db_conn(); rules = conn.execute("SELECT id, value, enabled FROM filter_rules WHERE category = ? ORDER BY id DESC", (cat,)).fetchall(); conn.close()
    tot_p = max(1, (len(rules) + 7) // 8); page = max(0, min(page, tot_p - 1)); kb_rows = []
    for rid, val, en in rules[page * 8:(page + 1) * 8]:
        kb_rows.append([InlineKeyboardButton(text=f"{'✅' if en else '❌'} {val}", callback_data=f"ftog_{cat}_{rid}_{page}"), InlineKeyboardButton(text="🗑", callback_data=f"fdel_{cat}_{rid}_{page}")])
    nav = []
    if page > 0: nav.append(InlineKeyboardButton(text="◀️", callback_data=f"fcat_{cat}_{page - 1}"))
    if tot_p > 1: nav.append(InlineKeyboardButton(text=f"{page + 1}/{tot_p}", callback_data="noop"))
    if page < tot_p - 1: nav.append(InlineKeyboardButton(text="▶️", callback_data=f"fcat_{cat}_{page + 1}"))
    if nav: kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton(text="➕ Добавить правило", callback_data=f"fadd_{cat}")])
    if cat == "prio_prefix":
        kb_rows.append([InlineKeyboardButton(text="🔄 Перезаписать после проверки", callback_data=f"frep_{cat}")])
    elif cat == "ip_deny":
        kb_rows.append([InlineKeyboardButton(text="🔄 Убрать ожившие после проверки", callback_data=f"frep_{cat}")])
    if rules:
        kb_rows.append([InlineKeyboardButton(text="📋 Показать всё одним списком", callback_data=f"fall_{cat}")])
    kb_rows.append([InlineKeyboardButton(text="⬅️ К фильтрам", callback_data="adm_filters")])
    await edit_or_send(target, f"<b>{title}</b> (всего: {len(rules)})\nНажмите на правило для Вкл/Выкл, 🗑 — удалить:", InlineKeyboardMarkup(inline_keyboard=kb_rows))



@router.callback_query(F.data.startswith("fall_"))
async def cb_fall_rules(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    cat = cb.data[5:]
    title, _ = FILTER_CATS.get(cat, (cat, ""))
    conn = db_conn()
    rules = conn.execute("SELECT value, enabled FROM filter_rules WHERE category = ? ORDER BY id DESC", (cat,)).fetchall()
    conn.close()
    only_en = "\n".join(v for v, en in rules if en) or "Пусто"
    disabled = [v for v, en in rules if not en]
    esc_en = html.escape(only_en)
    if len(esc_en) > 3400:
        esc_en = esc_en[:3400].rsplit("\n", 1)[0] + "\n... (показана часть списка)"
    text = f"📋 <b>{title} — весь список ({len(rules)} шт.)</b>\n\n<b>Активные (нажмите для копирования):</b>\n<pre>{esc_en}</pre>"
    if disabled and len(text) < 3500:
        esc_dis = html.escape(chr(10).join(disabled))[:3800 - len(text)]
        text += f"\n<b>Отключённые ({len(disabled)} шт.):</b>\n<pre>{esc_dis}</pre>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к списку", callback_data=f"fcat_{cat}_0")]])
    await edit_or_send(cb, text, kb)
    await cb.answer()

@router.callback_query(F.data.startswith("fcat_"))
async def cb_fcat(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear()
    p = cb.data.split("_"); await render_filter_cat(cb, "_".join(p[1:-1]), int(p[-1])); await cb.answer()

@router.callback_query(F.data.startswith("ftog_"))
async def cb_ftog(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    p = cb.data.split("_"); conn = db_conn()
    conn.execute("UPDATE filter_rules SET enabled = CASE WHEN enabled = 1 THEN 0 ELSE 1 END WHERE id = ?", (int(p[-2]),))
    conn.commit(); conn.close(); await render_filter_cat(cb, "_".join(p[1:-2]), int(p[-1])); await cb.answer("Изменено!")

@router.callback_query(F.data.startswith("fdel_"))
async def cb_fdel(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    p = cb.data.split("_"); conn = db_conn()
    conn.execute("DELETE FROM filter_rules WHERE id = ?", (int(p[-2]),))
    conn.commit(); conn.close(); await render_filter_cat(cb, "_".join(p[1:-2]), int(p[-1])); await cb.answer("Удалено!")

@router.callback_query(F.data.startswith("fadd_"))
async def cb_fadd(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    cat = cb.data[5:]; title, hint = FILTER_CATS[cat]
    await state.update_data(filter_cat=cat, filter_mode="append"); await state.set_state(AdminStates.add_filter_rule)
    await edit_or_send(cb, f"➕ <b>{title} (пополнение)</b>\nОтправьте значение (можно списком):\n<i>{hint}</i>\n\n<i>Существующие дубликаты будут пропущены, новые — добавлены с отчётом.</i>", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"fcat_{cat}_0")]]))
    await cb.answer()

@router.callback_query(F.data.startswith("frep_"))
async def cb_frep(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    cat = cb.data[5:]; title, hint = FILTER_CATS[cat]
    await state.update_data(filter_cat=cat, filter_mode="replace"); await state.set_state(AdminStates.add_filter_rule)
    if cat == "ip_deny":
        desc = f"🔄 <b>{title} — возврат оживших подсетей</b>\nВставьте подсети из чёрного списка, которые <b>начали пинговаться</b>:\n\n• Они будут <b>удалены</b> из чёрного списка.\n• И автоматически вернутся в <b>⚡ Чистые / Приоритетные IP</b>."
    else:
        desc = f"🔄 <b>{title} — перезапись после проверки</b>\nВставьте весь список проверенных рабочих подсетей:\n\n• Рабочие подсети перезапишут текущий список.\n• Подсети, которые были в базе, но <b>не вошли</b> в новый список, автоматически перенесутся в <b>⛔ Блок IP / подсетей ТМ</b>."
    await edit_or_send(cb, desc, InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"fcat_{cat}_0")]]))
    await cb.answer()

@router.message(AdminStates.add_filter_rule)
async def msg_fadd(msg: types.Message, state: FSMContext):
    import logging; logging.warning(f"[ADMIN_FADD] uid={msg.from_user.id} state={await state.get_state()} data={await state.get_data()} text_len={len(msg.text or "")}")
    if not is_admin(msg.from_user.id): return
    st = await state.get_data()
    cat = st.get("filter_cat")
    mode = st.get("filter_mode", "append")
    conn = db_conn()
    existing_rows = conn.execute("SELECT value FROM filter_rules WHERE category = ?", (cat,)).fetchall()
    existing_set = {r[0].strip() for r in existing_rows}

    raw_items = []
    seen_in_msg = set()
    for item in re.split(r"[\s,;]+", (msg.text or "").strip()):
        raw_v = item.strip()
        if not raw_v:
            continue
        if cat == "geo_deny":
            val = raw_v.upper()
        elif cat in ("protocol", "bad_domain", "sni_deny", "sni_allow", "prio_prefix"):
            raw_v = re.sub(r"^https?://", "", raw_v, flags=re.IGNORECASE).split("/", 1)[0].split(":", 1)[0]
            val = raw_v.strip().lower()
        else:
            val = raw_v
        if val and val not in seen_in_msg:
            seen_in_msg.add(val)
            raw_items.append(val)

    if mode == "replace":
        if not raw_items:
            conn.close()
            await msg.answer("⚠️ Список пуст, операция отменена.")
            return
        if cat == "ip_deny":
            revived = [v for v in raw_items if v in existing_set]
            not_in_deny = [v for v in raw_items if v not in existing_set]
            for v in revived:
                conn.execute("DELETE FROM filter_rules WHERE category = 'ip_deny' AND value = ?", (v,))
                conn.execute("INSERT OR IGNORE INTO filter_rules (category, value, enabled) VALUES ('prio_prefix', ?, 1)", (v,))
            conn.commit(); conn.close(); await state.clear()
            rep = [
                f"🔄 <b>Проверка чёрного списка завершена!</b>",
                f"✅ Удалено из блока и возвращено в Чистые IP: <b>{len(revived)}</b>",
            ]
            if revived:
                prev = ", ".join(revived[:20]) + ("..." if len(revived) > 20 else "")
                rep.append(f"⚡ <b>Ожившие подсети:</b> <code>{html.escape(prev)}</code>")
            if not_in_deny:
                rep.append(f"⏭ Не найдено в чёрном списке: <b>{len(not_in_deny)}</b>")
            await msg.answer("\n".join(rep), parse_mode="HTML")
            await render_filter_cat(msg, cat, 0)
            return
        added_list = [v for v in raw_items if v not in existing_set]
        kept_list = [v for v in raw_items if v in existing_set]
        removed_list = sorted(existing_set - seen_in_msg)

        conn.execute("DELETE FROM filter_rules WHERE category = ?", (cat,))
        for v in raw_items:
            conn.execute("INSERT OR IGNORE INTO filter_rules (category, value, enabled) VALUES (?, ?, 1)", (cat, v))
            if cat == "prio_prefix":
                conn.execute("DELETE FROM filter_rules WHERE category = 'ip_deny' AND value = ?", (v,))

        moved_to_deny = []
        if cat == "prio_prefix" and removed_list:
            for dead_v in removed_list:
                rc = conn.execute("INSERT OR IGNORE INTO filter_rules (category, value, enabled) VALUES ('ip_deny', ?, 1)", (dead_v,)).rowcount
                if rc:
                    moved_to_deny.append(dead_v)

        conn.commit(); conn.close(); await state.clear()
        report = [
            f"🔄 <b>Перезапись завершена!</b>",
            f"• Всего в новом списке: <b>{len(raw_items)}</b> (подтверждено: {len(kept_list)}, новых: {len(added_list)})",
        ]
        if added_list:
            preview_add = ", ".join(added_list[:15]) + ("..." if len(added_list) > 15 else "")
            report.append(f"➕ <b>Новые ({len(added_list)}):</b> <code>{html.escape(preview_add)}</code>")
        if removed_list:
            preview_rem = ", ".join(removed_list[:20]) + ("..." if len(removed_list) > 20 else "")
            report.append(f"⛔ <b>Не прошли проверку и перенесены в Чёрный список ({len(removed_list)}):</b> <code>{html.escape(preview_rem)}</code>")
        await msg.answer("\n".join(report), parse_mode="HTML")
        await render_filter_cat(msg, cat, 0)
        return

    # Обычный режим пополнения (append)
    added_list = []
    skipped_list = []
    for val in raw_items:
        if val in existing_set:
            skipped_list.append(val)
        else:
            rc = conn.execute("INSERT OR IGNORE INTO filter_rules (category, value, enabled) VALUES (?, ?, 1)", (cat, val)).rowcount
            if rc:
                added_list.append(val)
                existing_set.add(val)
                if cat == "prio_prefix":
                    conn.execute("DELETE FROM filter_rules WHERE category = 'ip_deny' AND value = ?", (val,))
                elif cat == "ip_deny":
                    conn.execute("DELETE FROM filter_rules WHERE category = 'prio_prefix' AND value = ?", (val,))
    conn.commit(); conn.close(); await state.clear()

    report = [
        f"📊 <b>Отчёт по добавлению:</b>",
        f"✅ Добавлено новых: <b>{len(added_list)}</b>",
        f"⏭ Пропущено (уже были): <b>{len(skipped_list)}</b>",
    ]
    if added_list:
        preview = "\n".join(added_list[:25]) + ("\n..." if len(added_list) > 25 else "")
        report.append(f"\n<b>Новые записи:</b>\n<code>{html.escape(preview)}</code>")
    await msg.answer("\n".join(report), parse_mode="HTML")
    await render_filter_cat(msg, cat, 0)

@router.callback_query(F.data.startswith("fedit_"))
async def cb_fedit(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    p = cb.data.split("_"); rid, page, cat = int(p[1]), int(p[-1]), "_".join(p[2:-1])
    conn = db_conn(); row = conn.execute("SELECT value FROM filter_rules WHERE id = ?", (rid,)).fetchone(); conn.close()
    if not row: await cb.answer("Не найдено", show_alert=True); return
    await state.update_data(edit_rid=rid, filter_cat=cat, filter_page=page); await state.set_state(AdminStates.edit_filter_rule)
    await edit_or_send(cb, f"✏️ Текущее: <code>{html.escape(row[0])}</code>\nОтправьте новое значение:", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"fcat_{cat}_{page}")]]))
    await cb.answer()

@router.message(AdminStates.edit_filter_rule)
async def msg_fedit(msg: types.Message, state: FSMContext):
    if not is_admin(msg.from_user.id): return
    d = await state.get_data(); cat, page, rid = d.get("filter_cat"), d.get("filter_page", 0), d.get("edit_rid")
    val = (msg.text or "").strip()
    if not val: await msg.answer("❌ Пустое значение:"); return
    val = val.upper() if cat == "geo_deny" else (val.lower() if cat == "protocol" else val)
    conn = db_conn(); conn.execute("UPDATE filter_rules SET value = ? WHERE id = ?", (val, rid)); conn.commit(); conn.close(); await state.clear()
    await msg.answer(f"✅ Обновлено: <code>{html.escape(val)}</code>", parse_mode="HTML"); await render_filter_cat(msg, cat, page)

async def render_sources_page(target, page: int = 0):
    conn = db_conn()
    sources = conn.execute(
        "SELECT id, channel_id, status, COALESCE(last_raw, 0), COALESCE(last_alive, 0) "
        "FROM source_channels ORDER BY last_alive DESC, last_raw DESC, id ASC"
    ).fetchall()
    conn.close()
    tot_p = max(1, (len(sources) + 7) // 8)
    page = max(0, min(page, tot_p - 1))
    kb_rows = []
    for sid, ch, st, raw_c, alive_c in sources[page * 8:(page + 1) * 8]:
        ic = "🔴" if st == "error" else ("🟢" if alive_c > 0 else ("🟡" if raw_c > 0 else "⚪️"))
        kb_rows.append([InlineKeyboardButton(text=f"{ic} {ch} ({alive_c}/{raw_c})", callback_data=f"srcinfo_{sid}_{page}")])
    nav = []
    if page > 0: nav.append(InlineKeyboardButton(text="◀️", callback_data=f"adm_sources_{page - 1}"))
    if tot_p > 1: nav.append(InlineKeyboardButton(text=f"Стр. {page + 1}/{tot_p}", callback_data="noop"))
    if page < tot_p - 1: nav.append(InlineKeyboardButton(text="▶️", callback_data=f"adm_sources_{page + 1}"))
    if nav: kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton(text="➕ Добавить канал", callback_data="adm_add_src"), InlineKeyboardButton(text="📊 Проверка качества", callback_data="adm_src_quality")])
    kb_rows.append([InlineKeyboardButton(text="⬅️ В админ-меню", callback_data="admin_menu")])
    text = f"📡 <b>Каналы-доноры (всего: {len(sources)})</b>\n\n🟢 — есть живые | 🟡 — 0 живых | ⚪️ — нет данных | 🔴 — ошибка\n<i>Формат: (живых / сырых за последний прогон)</i>"
    await edit_or_send(target, text, InlineKeyboardMarkup(inline_keyboard=kb_rows))

@router.callback_query(F.data.startswith("adm_sources_"))
async def cb_adm_sources(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear(); await render_sources_page(cb, int(cb.data.split("_")[-1])); await cb.answer()

@router.callback_query(F.data.startswith("srcinfo_"))
async def cb_src_info(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    _, sid_s, page_s = cb.data.split("_"); sid, page = int(sid_s), int(page_s)
    conn = db_conn(); row = conn.execute("SELECT channel_id, status, COALESCE(last_raw, 0), COALESCE(last_alive, 0), COALESCE(empty_streak, 0), COALESCE(last_checked, 'нет') FROM source_channels WHERE id = ?", (sid,)).fetchone(); conn.close()
    if not row: await cb.answer("Не найден", show_alert=True); return
    ch, st, raw_c, alive_c, streak, checked = row
    text = f"📡 <b>Канал-донор</b>\n\n• Канал: <code>{html.escape(ch)}</code>\n• Статус: <b>{st}</b>\n• Сырых: <b>{raw_c}</b> | Живых: <b>{alive_c}</b>\n• Серия нулей подряд: <b>{streak}</b>\n• Замер: <code>{checked}</code>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗑 Удалить канал", callback_data=f"srcdel_{sid}_{page}")], [InlineKeyboardButton(text="⬅️ К списку", callback_data=f"adm_sources_{page}")]])
    await edit_or_send(cb, text, kb); await cb.answer()

@router.callback_query(F.data.startswith("srcdel_"))
async def cb_src_del(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    _, sid_s, page_s = cb.data.split("_"); conn = db_conn()
    conn.execute("DELETE FROM source_channels WHERE id = ?", (int(sid_s),)); conn.commit(); conn.close()
    await cb.answer("🗑 Канал удален!"); await render_sources_page(cb, int(page_s))

@router.callback_query(F.data == "adm_add_src")
async def cb_add_source(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await edit_or_send(cb, "➕ Отправьте <b>@username</b> или HTTP-ссылку подписки (можно списком):", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm_sources_0")]]))
    await state.set_state(AdminStates.add_source); await cb.answer()

@router.message(AdminStates.add_source)
async def msg_add_source(msg: types.Message, state: FSMContext):
    if not is_admin(msg.from_user.id): return
    conn = db_conn(); added, skipped = 0, 0
    for ch in re.split(r"[\s,]+", (msg.text or "").strip()):
        u = ch.strip().rstrip("/")
        if not u: continue
        m_tme = re.match(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,})$", u, re.IGNORECASE)
        if m_tme:
            u = "@" + m_tme.group(1)
        elif not u.startswith(("@", "http://", "https://")):
            u = "@" + u
        exists = conn.execute("SELECT 1 FROM source_channels WHERE LOWER(channel_id) = LOWER(?)", (u,)).fetchone()
        if exists: skipped += 1
        else: conn.execute("INSERT INTO source_channels (channel_id, title, status) VALUES (?, ?, 'ok')", (u, u)); added += 1
    conn.commit(); conn.close(); await state.clear()
    await msg.answer(f"✅ Добавлено: <b>{added}</b> | Дублей: <b>{skipped}</b>", parse_mode="HTML"); await render_sources_page(msg, 0)

@router.callback_query(F.data == "adm_src_quality")
async def cb_src_quality(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    conn = db_conn()
    top_rows = conn.execute("SELECT channel_id, COALESCE(last_alive, 0), COALESCE(last_raw, 0) FROM source_channels WHERE COALESCE(last_alive, 0) > 0 ORDER BY last_alive DESC LIMIT 10").fetchall()
    bad_rows = conn.execute("SELECT channel_id, status, COALESCE(empty_streak, 0) FROM source_channels WHERE status = 'error' OR COALESCE(empty_streak, 0) >= 5 ORDER BY empty_streak DESC").fetchall()
    conn.close()
    lines = ["📊 <b>Качество каналов-доноров</b>\n\n🏆 <b>Топ-10 доноров:</b>"]
    for ch, al, rw in top_rows: lines.append(f"• <code>{ch}</code> — <b>{al}</b> жив. (из {rw})")
    if not top_rows: lines.append("<i>Запустите парсер для сбора статистики.</i>")
    lines.append(f"\n⚠️ <b>Кандидаты на удаление (ошибка или 0 живых ≥ 5 раз): {len(bad_rows)}</b>")
    for ch, st, sk in bad_rows[:10]: lines.append(f"• <code>{ch}</code> ({'ошибка' if st == 'error' else f'пусто {sk}x'})")
    kb = [[InlineKeyboardButton(text=f"🧹 Удалить неэффективные ({len(bad_rows)})", callback_data="adm_src_clean_bad")]] if bad_rows else []
    kb.append([InlineKeyboardButton(text="⬅️ К списку каналов", callback_data="adm_sources_0")])
    await edit_or_send(cb, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb)); await cb.answer()

@router.callback_query(F.data == "adm_src_clean_bad")
async def cb_src_clean_bad(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    conn = db_conn(); d = conn.execute("DELETE FROM source_channels WHERE status = 'error' OR COALESCE(empty_streak, 0) >= 5").rowcount; conn.commit(); conn.close()
    await cb.answer(f"🧹 Удалено: {d}", show_alert=True); await render_sources_page(cb, 0)

def _ensure_sp_vip_col(conn):
    try:
        conn.execute("ALTER TABLE sponsors ADD COLUMN is_vip INTEGER DEFAULT 0")
        conn.commit()
    except Exception:
        pass

async def render_sponsors(target):
    conn = db_conn()
    _ensure_sp_vip_col(conn)
    sponsors = conn.execute("SELECT id, channel_id, COALESCE(is_vip, 0) FROM sponsors ORDER BY is_vip DESC, id").fetchall()
    conn.close()
    folder_url = get_setting("sponsor_folder_url", "")
    lines = [
        "📢 <b>Каналы-спонсоры (обязательная подписка)</b>\n",
        f"📁 <b>Папка (1 клик):</b> <code>{folder_url or 'Не задана'}</code>",
        "<i>Обычные каналы открываются через папку, а ⭐ VIP-спонсоры — отдельной кнопкой.</i>\n"
    ]
    kb_rows = []
    for sp_id, ch, is_vip in sponsors:
        badge = "⭐ VIP" if is_vip else "📁 Папка"
        lines.append(f"• {badge}: <code>{ch}</code>")
        kb_rows.append([
            InlineKeyboardButton(text=f"{badge}: {ch}", callback_data=f"spvip_{sp_id}"),
            InlineKeyboardButton(text="❌", callback_data=f"spdel_{sp_id}")
        ])
    if not sponsors:
        lines.append("<i>Список спонсоров пуст.</i>")
    kb_rows.append([InlineKeyboardButton(text="📁 Ссылка на папку (addlist)", callback_data="adm_sp_folder")])
    kb_rows.append([InlineKeyboardButton(text="➕ Добавить спонсора", callback_data="adm_add_sp")])
    kb_rows.append([InlineKeyboardButton(text="⬅️ Назад в админку", callback_data="admin_menu")])
    await edit_or_send(target, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows))

@router.callback_query(F.data.startswith("spvip_"))
async def cb_sp_toggle_vip(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    sp_id = int(cb.data.split("_")[-1])
    conn = db_conn()
    _ensure_sp_vip_col(conn)
    conn.execute("UPDATE sponsors SET is_vip = CASE WHEN COALESCE(is_vip, 0) = 1 THEN 0 ELSE 1 END WHERE id = ?", (sp_id,))
    conn.commit()
    conn.close()
    await cb.answer("Статус спонсора переключён!")
    await render_sponsors(cb)

@router.callback_query(F.data == "adm_sp_folder")
async def cb_sp_folder(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    cur = get_setting("sponsor_folder_url", "")
    kb_rows = []
    if cur:
        kb_rows.append([InlineKeyboardButton(text="🗑 Удалить ссылку на папку", callback_data="adm_clr_sp_folder")])
    kb_rows.append([InlineKeyboardButton(text="❌ Отмена", callback_data="adm_sponsors")])
    await edit_or_send(
        cb,
        f"📁 <b>Ссылка на папку Telegram (addlist)</b>\n\nТекущая: <code>{cur or 'Не задана'}</code>\n\n"
        "Отправьте ссылку вида <code>https://t.me/addlist/...</code> (чтобы клиент подписывался на все каналы одной кнопкой):",
        InlineKeyboardMarkup(inline_keyboard=kb_rows)
    )
    await state.set_state(AdminStates.add_sponsor)
    await state.update_data(mode="folder")
    await cb.answer()

@router.callback_query(F.data == "adm_clr_sp_folder")
async def cb_clr_sp_folder(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear()
    set_setting("sponsor_folder_url", "")
    await cb.answer("Ссылка на папку удалена!")
    await render_sponsors(cb)

async def render_autopost(target):
    auto_on = is_autopost_enabled()
    hrs = get_autopost_hours()
    h_str = fmt_hours(hrs)
    st_label = f"ВКЛ ✅ (каждые {h_str} в :00)" if auto_on else "ВЫКЛ ❌"
    btn_txt = "🔴 Выключить автопост" if auto_on else "🟢 Включить автопост"
    text = (
        "🤖 <b>Автопостинг тестовых ключей</b>\n\n"
        f"• Статус: <b>{st_label}</b>\n"
        f"• Срок действия ключа в посте: <b>{h_str}</b>\n"
        "• Публикация идёт во все каналы из списка спонсоров.\n"
        "• Старые посты автоматически закрываются и чистятся."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=btn_txt, callback_data="toggle_autopost_new")],
        [InlineKeyboardButton(text=f"⏱ Интервал и срок ключа ({h_str})", callback_data="adm_ap_hours_menu")],
        [InlineKeyboardButton(text="📤 Опубликовать ключи сейчас", callback_data="post_now_new")],
        [InlineKeyboardButton(text="⬅️ Назад в админку", callback_data="admin_menu")]
    ])
    await edit_or_send(target, text, kb)

@router.callback_query(F.data == "adm_ap_hours_menu")
async def cb_ap_hours_menu(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    cur = get_autopost_hours()
    opts = [1, 2, 3, 4, 6, 8, 12, 24]
    row1 = [InlineKeyboardButton(text=f"{'✅ ' if h==cur else ''}{h} ч.", callback_data=f"adm_set_aph_{h}") for h in opts[:4]]
    row2 = [InlineKeyboardButton(text=f"{'✅ ' if h==cur else ''}{h} ч.", callback_data=f"adm_set_aph_{h}") for h in opts[4:]]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        row1, row2,
        [InlineKeyboardButton(text="⬅️ Назад в автопост", callback_data="adm_autopost")]
    ])
    await edit_or_send(cb, f"⏱ <b>Выберите интервал автопоста и срок жизни ключа:</b>\n\nСейчас установлено: <b>{fmt_hours(cur)}</b>", kb)
    await cb.answer()

@router.callback_query(F.data.startswith("adm_set_aph_"))
async def cb_set_aph(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    h = int(cb.data.split("_")[-1])
    set_setting("autopost_hours", str(h))
    await cb.answer(f"✅ Установлено: {fmt_hours(h)}")
    await render_autopost(cb)

@router.callback_query(F.data.in_({"adm_sponsors", "adm_sponsors_posts"}))
async def cb_sponsors(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear(); await render_sponsors(cb); await cb.answer()

@router.callback_query(F.data.in_({"adm_autopost", "admin_posts_menu"}))
async def cb_autopost(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await state.clear(); await render_autopost(cb); await cb.answer()

@router.callback_query(F.data.startswith("spdel_"))
async def cb_sp_del(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    conn = db_conn(); conn.execute("DELETE FROM sponsors WHERE id = ?", (int(cb.data.split("_")[-1]),)); conn.commit(); conn.close()
    await cb.answer("🗑 Спонсор удален!"); await render_sponsors(cb)

@router.callback_query(F.data == "adm_add_sp")
async def cb_add_sponsor(cb: types.CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return
    await edit_or_send(cb, "➕ Отправьте <b>@username</b> канала-спонсора (можно списком):", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm_sponsors")]]))
    await state.set_state(AdminStates.add_sponsor); await cb.answer()

@router.message(AdminStates.add_sponsor)
async def msg_add_sponsor(msg: types.Message, state: FSMContext):
    if not is_admin(msg.from_user.id): return
    st_data = await state.get_data()
    if st_data.get("mode") == "folder":
        url = (msg.text or "").strip()
        if not url.startswith("http"):
            await msg.answer("❌ Отправьте корректную ссылку (например, https://t.me/addlist/...):")
            return
        set_setting("sponsor_folder_url", url)
        await state.clear()
        await msg.answer(f"✅ Ссылка на папку сохранена:\n<code>{url}</code>", parse_mode="HTML")
        await render_sponsors(msg)
        return
    conn = db_conn(); added = 0
    for ch in re.split(r"[\s,]+", (msg.text or "").strip()):
        u = ch.strip()
        if not u: continue
        if not u.startswith(("@", "http://", "https://")): u = "@" + u
        link = f"https://t.me/{u[1:]}" if u.startswith("@") else u
        if not conn.execute("SELECT 1 FROM sponsors WHERE channel_id = ?", (u,)).fetchone():
            conn.execute("INSERT INTO sponsors (channel_id, channel_link, title) VALUES (?, ?, ?)", (u, link, u)); added += 1
    conn.commit(); conn.close(); await state.clear()
    await msg.answer(f"✅ Добавлено спонсоров: <b>{added}</b>", parse_mode="HTML"); await render_sponsors(msg)

@router.callback_query(F.data == "toggle_autopost_new")
async def cb_toggle_autopost_new(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    set_setting("auto_post_2h", "0" if is_autopost_enabled() else "1")
    await render_autopost(cb); await cb.answer("Статус автопоста изменен!")

@router.callback_query(F.data == "post_now_new")
async def cb_post_now_new(cb: types.CallbackQuery):
    if not is_admin(cb.from_user.id): return
    await cb.answer("⏳ Публикую пост...")
    _, msg = await publish_test_to_channels(cb.bot)
    await cb.message.answer(msg)

@router.callback_query(F.data == "noop")
async def cb_noop(cb: types.CallbackQuery):
    await cb.answer()
