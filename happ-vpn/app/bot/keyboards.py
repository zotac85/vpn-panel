from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton

def _btn(text: str, style: str = None, **kwargs) -> InlineKeyboardButton:
    btn = InlineKeyboardButton(text=text, **kwargs)
    if style:
        try:
            btn = InlineKeyboardButton(text=text, style=style, **kwargs)
        except Exception:
            if getattr(btn, "model_extra", None) is not None:
                btn.model_extra["style"] = style
    return btn

def get_reply_menu(is_admin=False):
    kb = [
        [KeyboardButton(text="🏠 Начать"), KeyboardButton(text="👤 Мой профиль")]
    ]
    if is_admin:
        kb.append([KeyboardButton(text="👨‍💻 Админка")])
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)

def get_main_menu(is_admin=False):
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("🎁 Попробовать бесплатно", style="success", callback_data="buy_test_1h")],
        [_btn("💎 Купить VIP", style="success", callback_data="menu_vip")],
        [_btn("👤 Мой профиль", style="primary", callback_data="my_profile")],
        [_btn("💰 Баланс", style="primary", callback_data="back_to_balance"), _btn("🎁 Партнёрка 50%", style="primary", callback_data="ref_menu")],
        [_btn("📖 Как подключить", style="primary", callback_data="how_to_connect"), _btn("🌉 Каскад (v2rayNG)", style="primary", callback_data="cascade_guide")],
        [_btn("🆘 Поддержка", url="https://t.me/ArsenSupportBot")]
    ])

def get_vip_menu(balance: float = 0.0, back_cb: str = "menu_main"):
    plans = [
        (7, 1.0, "buy_vip_7d"),
        (30, 3.0, "buy_vip_30d"),
        (90, 8.0, "buy_vip_90d"),
    ]
    rows = []
    for days, price, cb in plans:
        if balance >= price:
            btn_text = f"✅ {days} дней — ${int(price)} • Купить"
            rows.append([_btn(btn_text, style="success", callback_data=cb)])
        else:
            need = price - balance
            btn_text = f"🔒 {days} дней — ${int(price)} (не хватает ${need:.2f})"
            rows.append([_btn(btn_text, style="primary", callback_data=cb)])
    if balance < 8.0:
        rows.append([_btn("💳 Пополнить баланс", style="success", callback_data="back_to_balance")])
    rows.append([_btn("⬅️ Назад в профиль" if back_cb == "my_profile" else "⬅️ Назад в меню", callback_data=back_cb)])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def get_profile_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("💎 Продлить / Купить VIP", style="success", callback_data="menu_vip_from_profile")],
        [_btn("💰 Баланс", style="success", callback_data="balance_from_profile")],
        [_btn("🎁 Партнёрская программа 50%", style="primary", callback_data="ref_from_profile")],
        [_btn("🗑 Удалить подписку", style="danger", callback_data="delete_sub")],
        [_btn("⬅️ Назад в меню", callback_data="menu_main")]
    ])

def get_empty_profile_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("🎁 Попробовать бесплатно", style="success", callback_data="buy_test_1h")],
        [_btn("💎 Купить VIP", style="success", callback_data="menu_vip_from_profile")],
        [_btn("💰 Баланс", style="success", callback_data="balance_from_profile")],
        [_btn("🎁 Партнёрская программа 50%", style="primary", callback_data="ref_from_profile")],
        [_btn("⬅️ Назад в меню", callback_data="menu_main")]
    ])

def get_test_done_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📖 Как подключить", callback_data="how_to_connect"), InlineKeyboardButton(text="👤 В профиль", callback_data="my_profile")],
        [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu_main")]
    ])

def get_back_menu():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="menu_main")]])

def get_admin_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Стата", callback_data="admin_stats"), InlineKeyboardButton(text="🕷 Парсер", callback_data="admin_parser_menu")],
        [InlineKeyboardButton(text="📋 Спонсоры", callback_data="admin_list_sponsors"), InlineKeyboardButton(text="📡 Сборщики", callback_data="admin_list_sources")],
        [InlineKeyboardButton(text="➕ Спонсор", callback_data="admin_add_sponsor"), InlineKeyboardButton(text="➕ Канал", callback_data="admin_add_source"), InlineKeyboardButton(text="🗑 Канал", callback_data="admin_del_source")],
        [InlineKeyboardButton(text="📝 Управление постами", callback_data="admin_posts_menu")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="menu_main")]
    ])

def get_parser_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Запуск", callback_data="admin_run_parser")],
        [InlineKeyboardButton(text="📊 Стата", callback_data="admin_parser_stats"), InlineKeyboardButton(text="📜 Логи", callback_data="admin_parser_logs")],
        [InlineKeyboardButton(text="🌐 CDN IP", callback_data="admin_cdn_ip"), InlineKeyboardButton(text="⚙️ Лимиты", callback_data="admin_parse_limit")],
        [InlineKeyboardButton(text="⏱ Интервал", callback_data="admin_parse_interval")],
        [InlineKeyboardButton(text="🧹 Очистить", callback_data="admin_parser_clear"), InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_menu")]
    ])

def get_posts_menu(auto_enabled: bool = True):
    st_text = "🔄 Авто-пост каждые 2ч: ВКЛ ✅" if auto_enabled else "🔄 Авто-пост каждые 2ч: ВЫКЛ ❌"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Опубликовать тест-ключ сейчас", callback_data="admin_publish_test")],
        [InlineKeyboardButton(text=st_text, callback_data="admin_toggle_autopost")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_menu")]
    ])
