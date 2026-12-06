from aiogram import Router, F, types
from aiogram.types import InlineKeyboardMarkup
from app.bot.keyboards import _btn, get_back_menu

guides_router = Router()

HOW_TO_CONNECT_TEXT = (
    "📖 <b>Подробная инструкция по подключению:</b>\n\n"
    "💡 <i>Наша подписка универсальная — её можно вставить не только в <b>Happ</b>, но и в любое приложение с поддержкой VLESS / Trojan / Shadowsocks подписок!</i>\n\n"
    "1️⃣ <b>Скачайте удобное приложение:</b>\n\n"
    "🤖 <b>Android:</b>\n"
    "• <a href='https://www.happ.su/main/ru'>Happ</a> — простой и быстрый (рекомендуем)\n"
    "• <a href='https://incy.cc/'>Incy</a> — удобный клиент для всех устройств\n"
    "• <a href='https://github.com/hiddify/hiddify-app/releases/latest'>Hiddify</a> — современный с автовыбором сервера\n"
    "• <a href='https://github.com/2dust/v2rayNG/releases/latest'>v2rayNG</a> — лёгкий классический клиент\n"
    "• <a href='https://github.com/MatsuriDayo/NekoBoxForAndroid/releases/latest'>NekoBox</a> — для продвинутых настроек\n\n"
    "🍏 <b>iOS (iPhone / iPad):</b>\n"
    "• <a href='https://www.happ.su/main/ru'>Happ</a> | <a href='https://incy.cc/'>Incy</a>\n"
    "• <a href='https://apps.apple.com/app/hiddify-proxy-vpn/id6596777532'>Hiddify</a> | <a href='https://apps.apple.com/app/streisand/id6450534064'>Streisand</a> | <a href='https://apps.apple.com/app/foxray/id6448898396'>FoXray</a> | <a href='https://apps.apple.com/app/npv-tunnel/id1629465476'>NPV Tunnel</a>\n\n"
    "💻 <b>Windows / macOS / Linux:</b>\n"
    "• <a href='https://www.happ.su/main/ru'>Happ</a> | <a href='https://incy.cc/'>Incy</a> | <a href='https://github.com/hiddify/hiddify-app/releases/latest'>Hiddify</a>\n"
    "• <a href='https://github.com/MatsuriDayo/nekoray/releases'>NekoRay</a> | <a href='https://github.com/2dust/v2rayN/releases/latest'>v2rayN</a>\n\n"
    "2️⃣ <b>Скопируйте ссылку:</b>\n"
    "Откройте <b>«👤 Профиль»</b> (или возьмите бесплатный тест) и нажмите на ссылку — она скопируется в буфер.\n\n"
    "3️⃣ <b>Добавьте подписку:</b>\n"
    "В приложении нажмите <b>«+»</b> → <b>«Импорт из буфера обмена»</b>.\n\n"
    "4️⃣ <b>Подключитесь:</b>\n"
    "Выберите сервер и нажмите кнопку запуска.\n\n"
    "🔄 <i>Для обновления списка серверов нажмите значок обновления подписки в приложении.</i>"
)

CASCADE_GUIDE_TEXT = (
    "🚀 <b>КАК НАСТРОИТЬ КАСКАД (ЦЕПОЧКУ СЕРВЕРОВ) В v2rayNG</b>\n\n"
    "Если обычные ключи напрямую не подключаются из-за жёстких блокировок, используйте <b>каскад (Pre-proxy / Proxy Chain)</b>.\n\n"
    "💡 <b>Схема работы:</b>\n"
    "📱 <code>Телефон</code> ➡️ 🌉 <code>Входной сервер (Мост)</code> ➡️ ⚡ <code>Быстрый VIP-сервер</code> ➡️ 🌍 <code>Интернет</code>\n\n"
    "Провайдер видит подключение только к незаблокированному мосту, а вся скорость и обход блокировок идут через быстрый зарубежный сервер из нашей подписки!\n\n"
    "📋 <b>ЧТО ПОНАДОБИТСЯ:</b>\n"
    "1️⃣ Приложение <a href='https://github.com/2dust/v2rayNG/releases/latest'>v2rayNG</a>.\n"
    "2️⃣ <b>Входной сервер (Мост)</b> — любой рабочий ключ, который стабильно коннектится у вас напрямую (обычно Trojan / VLESS на базе Cloudflare CDN).\n"
    "3️⃣ <b>Наша подписка</b> — с быстрыми серверами (от 25+ Мбит/с), которые будут работать вторым звеном.\n\n"
    "🛠 <b>ПОШАГОВАЯ НАСТРОЙКА:</b>\n\n"
    "🔹 <b>Шаг 1. Добавляем входной сервер (Мост)</b>\n"
    "• Скопируйте ключ вашего рабочего «моста».\n"
    "• В <b>v2rayNG</b> нажмите <b>«+»</b> (справа вверху) ➡️ <b>«Импорт профиля из буфера обмена»</b>.\n"
    "• Проверьте его напрямую: запустите подключение (кнопка <b>V</b>) и нажмите на нижнюю панель — должен появиться пинг.\n"
    "• Нажмите на карандаш <b>✏️</b> рядом с мостом и переименуйте его в <code>🌉 МОСТ (НЕ УДАЛЯТЬ)</code>.\n\n"
    "🔹 <b>Шаг 2. Добавляем нашу подписку</b>\n"
    "• Скопируйте вашу ссылку подписки в разделе <b>«👤 Мой профиль»</b>.\n"
    "• В <b>v2rayNG</b> откройте меню <b>☰</b> (слева вверху) ➡️ <b>«Настройки подписки»</b> ➡️ нажмите <b>«+»</b>.\n"
    "• В поле <b>Заметка</b> укажите <code>ArsenKeys VIP ⚡</code>, в поле <b>URL</b> вставьте ссылку и нажмите галочку <b>✓</b>.\n"
    "• Вернитесь на главный экран, нажмите <b>⋮</b> (справа вверху) ➡️ <b>«Обновить подписку»</b>.\n\n"
    "🔹 <b>Шаг 3. Связываем серверы в каскад</b>\n"
    "• Нажмите на иконку карандаша <b>✏️</b> у любого быстрого сервера из подписки.\n"
    "• Пролистайте вниз до пункта <b>Pre-proxy</b> (<i>Предварительный прокси / Прокси-цепочка / dialerProxy</i>).\n"
    "• Выберите из списка ваш <code>🌉 МОСТ (НЕ УДАЛЯТЬ)</code> и нажмите галочку <b>✓</b> вверху.\n\n"
    "🔹 <b>Шаг 4. Запуск и проверка</b>\n"
    "• Выберите настроенный сервер с каскадом и нажмите круглую кнопку <b>V</b> внизу.\n"
    "• Нажмите на нижнюю панель статуса: если появился пинг (например, <code>450–700 ms</code>) — <b>каскад работает!</b>\n"
    "• Если пинг <code>-1</code> — просто укажите <code>Pre-proxy</code> для соседнего верхнего сервера из списка.\n\n"
    "⚠️ <b>ВАЖНЫЕ СОВЕТЫ:</b>\n"
    "• 🔄 <b>После обновления подписки:</b> список серверов перезаписывается — просто заново укажите <code>🌉 МОСТ</code> в поле <code>Pre-proxy</code> для 1–2 верхних серверов (занимает 5 секунд).\n"
    "• ⚡ <b>Выбирайте верхние серверы:</b> у нас стоят только серверы от <b>25+ Мбит/с</b>, отсортированные от самых быстрых к остальным.\n\n"
    "📢 Канал: @ArsenVipKeys | 🆘 Поддержка: @ArsenSupportBot"
)


def _guide_kb(other_text: str, other_cb: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn(other_text, style="primary", callback_data=other_cb)],
        [_btn("👤 Мой профиль", style="primary", callback_data="my_profile")],
        [_btn("⬅️ Назад в меню", callback_data="menu_main")]
    ])


@guides_router.callback_query(F.data == "how_to_connect")
async def how_to_connect(callback: types.CallbackQuery):
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(
        HOW_TO_CONNECT_TEXT,
        reply_markup=_guide_kb("🌉 Настроить каскад (v2rayNG)", "cascade_guide"),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await callback.answer()


@guides_router.callback_query(F.data == "cascade_guide")
async def cascade_guide(callback: types.CallbackQuery):
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(
        CASCADE_GUIDE_TEXT,
        reply_markup=_guide_kb("📖 Обычное подключение (Happ / др.)", "how_to_connect"),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await callback.answer()
