from incydecrypt import extract_and_decode_incy
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram import Router, types, F, Bot
from aiogram.types import BufferedInputFile
import os, tempfile, re, urllib.parse, urllib.request, base64
import v2ray_file_extractor as vfe

router = Router()

def _format_proto_stats(uris):
    stats = {"vless": 0, "vmess": 0, "trojan": 0, "ss": 0, "hysteria2": 0, "other": 0}
    for u in uris:
        if u.startswith("vless://"): stats["vless"] += 1
        elif u.startswith("vmess://"): stats["vmess"] += 1
        elif u.startswith("trojan://"): stats["trojan"] += 1
        elif u.startswith("ss://"): stats["ss"] += 1
        elif u.startswith("hysteria2://") or u.startswith("hy2://"): stats["hysteria2"] += 1
        else: stats["other"] += 1
    parts = [f"{k}: {v}" for k, v in stats.items() if v > 0]
    return len(uris), " | ".join(parts)

def _extract_from_text(raw_text: str) -> list[str]:
    found = set()
    # Прямые URI
    for match in re.findall(r'(vless://[^\s]+|vmess://[^\s]+|trojan://[^\s]+|ss://[^\s]+|hysteria2://[^\s]+|hy2://[^\s]+)', raw_text, re.IGNORECASE):
        found.add(match.strip())
    # Ссылки incy://crypt1/
    for incy_url, _ in extract_and_decode_incy(raw_text):
        if incy_url.startswith(("http://", "https://")):
            try:
                body = urllib.request.urlopen(incy_url, timeout=8).read().decode("utf-8", errors="ignore")
                for chunk in (body, base64.b64decode(body.strip() + "=" * (-len(body.strip()) % 4)).decode("utf-8", errors="ignore")):
                    for m in re.findall(r'(vless://[^\s]+|vmess://[^\s]+|trojan://[^\s]+|ss://[^\s]+|hysteria2://[^\s]+|hy2://[^\s]+)', chunk, re.IGNORECASE):
                        found.add(m.strip())
            except Exception:
                pass
        else:
            for m in re.findall(r'(vless://[^\s]+|vmess://[^\s]+|trojan://[^\s]+|ss://[^\s]+|hysteria2://[^\s]+|hy2://[^\s]+)', incy_url, re.IGNORECASE):
                found.add(m.strip())

    # Ссылки happ://
    for happ in re.findall(r'(happ://[^\s]+)', raw_text, re.IGNORECASE):
        payload = happ[7:].strip()
        for cand in [payload, urllib.parse.unquote(payload)]:
            if cand.startswith(("http://", "https://")):
                try:
                    body = urllib.request.urlopen(cand, timeout=8).read().decode("utf-8", errors="ignore")
                    for m in re.findall(r'(vless://[^\s]+|vmess://[^\s]+|trojan://[^\s]+|ss://[^\s]+|hysteria2://[^\s]+|hy2://[^\s]+)', body, re.IGNORECASE):
                        found.add(m.strip())
                except Exception: pass
            else:
                try:
                    decoded = base64.b64decode(cand).decode("utf-8", errors="ignore")
                    for m in re.findall(r'(vless://[^\s]+|vmess://[^\s]+|trojan://[^\s]+|ss://[^\s]+|hysteria2://[^\s]+|hy2://[^\s]+)', decoded, re.IGNORECASE):
                        found.add(m.strip())
                except Exception: pass
    return list(found)

@router.message(StateFilter(None), F.document)
async def handle_document(message: types.Message, bot: Bot):
    doc = message.document
    if not doc.file_name:
        return
    if doc.file_name == "tm_valid.txt":
        return  # Пропускаем, этим занимается основной бот (если там есть)

    msg = await message.answer("⏳ Обрабатываю файл...")
    tmp_path = None
    try:
        file_info = await bot.get_file(doc.file_id)
        buf = await bot.download_file(file_info.file_path)
        raw_bytes = buf.read()

        suffix = os.path.splitext(doc.file_name)[1] or ".bin"
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        with os.fdopen(fd, "wb") as tf:
            tf.write(raw_bytes)

        file_uris = vfe.extract_v2ray_uris(tmp_path)
        if not file_uris:
            file_uris = vfe.extract_v2ray_uris(raw_bytes.decode("utf-8", errors="ignore"))

        cap_uris = []
        sub_urls = []
        donor_note = ""
        cap_txt = (message.caption or "").strip()
        cap_err = ""
        try:
            try:
                from app.bot import main as main_bot
            except ImportError:
                import main as main_bot
            donor_note = main_bot._register_forwarded_donor(message) or ""
            if cap_txt:
                cap_uris, cap_diag = main_bot._extract_from_text_or_sub(cap_txt)
                sub_urls = getattr(main_bot._extract_from_text_or_sub, "sub_urls", []) or []
                if cap_diag:
                    cap_err = cap_diag
        except Exception as _ce:
            cap_err = f"{type(_ce).__name__}: {_ce}" 

        uris = list(dict.fromkeys((file_uris or []) + (cap_uris or [])))

        if not uris and not sub_urls:
            extra = f"\nПодпись: <code>{cap_err}</code>" if cap_err else f" (cap_len={len(cap_txt)})"
            await msg.edit_text(f"⚠️ Из файла <code>{doc.file_name}</code> не удалось извлечь ключи.{extra}", parse_mode="HTML")
            return

        try:
            from app.bot import main as main_bot
            if uris:
                main_bot._queue_keys_for_parser(uris)
        except Exception:
            pass

        if not uris and sub_urls:
            import html as _html
            links_str = "\n".join(f"<code>{_html.escape(u)}</code>" for u in sub_urls)
            note_blk = f"\n{donor_note}" if donor_note else ""
            await msg.edit_text(f"🔗 <b>Ссылка на подписку:</b>\n{links_str}{note_blk}", parse_mode="HTML")
            return

        total_cnt, stats_line = _format_proto_stats(uris)
        out_name = f"{doc.file_name}.txt"
        out_bytes = ("\n".join(uris) + "\n").encode("utf-8")
        out_file = BufferedInputFile(out_bytes, filename=out_name)

        sub_blk = ""
        if sub_urls:
            import html as _html
            links_str = "\n".join(f"<code>{_html.escape(u)}</code>" for u in sub_urls)
            sub_blk = f"🔗 <b>Ссылка на подписку:</b>\n{links_str}\n\n"
        note_blk = f"\n{donor_note}" if donor_note else ""
        caption = (
            f"{sub_blk}"
            f"✅ <b>Успешно расшифровано</b>\n"
            f"📄 Файл: <code>{doc.file_name}</code>\n"
            f"🔑 Найдено ключей: <b>{total_cnt}</b> {stats_line}"
            f"{note_blk}"
        )
        await msg.delete()
        await message.answer_document(document=out_file, caption=caption, parse_mode="HTML")
    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {e}", parse_mode="HTML")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

@router.message(StateFilter(None), F.text)
async def handle_text(message: types.Message, state: FSMContext):
    if await state.get_state() is not None:
        return
    # Игнорируем команды
    if message.text.startswith("/"): return
    
    uris = _extract_from_text(message.text)
    if uris:
        total_cnt, stats_line = _format_proto_stats(uris)
        msg = f"✅ <b>Найдено {total_cnt} ключей</b>\n{stats_line}"
        if total_cnt > 10:
            out_bytes = ("\n".join(uris) + "\n").encode("utf-8")
            out_file = BufferedInputFile(out_bytes, filename="extracted_keys.txt")
            await message.reply(msg, parse_mode="HTML")
            await message.reply_document(out_file)
        else:
            await message.reply(msg, parse_mode="HTML")
