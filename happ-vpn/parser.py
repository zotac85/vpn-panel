from incydecrypt import extract_and_decode_incy
import v2ray_file_extractor
import socket
import random
import urllib.request
import re, socket, asyncio, os, base64, requests, subprocess, time, sqlite3, json, sys
import datetime as dt
from urllib.parse import urlparse
import logging
logging.getLogger("telethon").setLevel(logging.ERROR)
from telethon import TelegramClient
from telethon.errors import ChannelPrivateError, UsernameNotOccupiedError, ChannelInvalidError
from dotenv import load_dotenv

load_dotenv("/root/vpn-subscription/.env.parser")
load_dotenv("/root/vpn-subscription/.env", override=True)

API_ID = int(os.getenv("API_ID"))
API_HASH = os.getenv("API_HASH")
KEYS_FILE = "/root/vpn-subscription/working_keys.txt"
DB_PATH = "/root/vpn-subscription/subscriptions.db"

KEY_REGEX = re.compile(r"(?:vless|trojan|vmess|ss|hy2|hysteria)://[^\s<>\"\']+", re.IGNORECASE)
HAPP_REGEX = re.compile(r"(happ://(?:crypt\d+|add)\s*/\s*(?:[A-Za-z0-9+/=_\-]+\s*)+)", re.IGNORECASE)
URL_REGEX = re.compile(r"(https?://[^\s]+)")

import ipaddress

def match_ip_rule(host: str, rule: str) -> bool:
    rule = (rule or "").strip()
    if not host or not rule:
        return False
    if "/" in rule:
        try:
            ip_obj = ipaddress.ip_address(host)
            net_obj = ipaddress.ip_network(rule, strict=False)
            return ip_obj in net_obj
        except Exception:
            return False
    if rule.endswith("."):
        return host.startswith(rule)
    return host == rule or host.startswith(rule + ".")

def get_db_setting(key_name):
    try:
        conn = sqlite3.connect(DB_PATH, timeout=15.0)
        cur = conn.cursor()
        cur.execute("SELECT value FROM settings WHERE key = ?", (key_name,))
        row = cur.fetchone()
        conn.close()
        return row[0] if row else None
    except: return None

def get_channels_from_db():
    try:
        conn = sqlite3.connect(DB_PATH, timeout=15.0)
        channels = [row[0] for row in conn.cursor().execute("SELECT channel_id FROM source_channels")]
        conn.close()
        return channels
    except: return []

def get_flag_emoji(cc):
    if not cc or len(cc) != 2: return "🏴‍☠️"
    return "".join(chr(ord(c) + 127397) for c in cc.upper())

def get_country(host):
    try:
        r = requests.get(f"http://ip-api.com/json/{host}?fields=countryCode", timeout=3)
        return r.json().get("countryCode", "UN")
    except: return "UN"

def parse_host_port(key):
    # Для vmess (Base64 JSON)
    if key.startswith("vmess://"):
        try:
            b64 = key.replace("vmess://", "").split("#")[0]
            b64 += "=" * ((4 - len(b64) % 4) % 4)
            data = json.loads(base64.b64decode(b64).decode('utf-8'))
            return data.get("add"), int(data.get("port", 0))
        except Exception: 
            return None, None
            
    # Для ss в формате Base64 (ss://BASE64#name)
    if key.startswith("ss://") and "@" not in key.split("#", 1)[0]:
        try:
            b64 = key[5:].split("#", 1)[0].split("?", 1)[0].strip()
            b64 += "=" * (-len(b64) % 4)
            dec = base64.b64decode(b64).decode("utf-8", errors="ignore")
            if "@" in dec:
                hp = dec.rsplit("@", 1)[1]
                h, _, port_s = hp.rpartition(":")
                if h and port_s.isdigit():
                    return h.strip("[]"), int(port_s)
        except Exception:
            pass

    # Для ss в формате Base64 (ss://BASE64#name)
    if key.startswith("ss://") and "@" not in key.split("#", 1)[0]:
        try:
            b64 = key[5:].split("#", 1)[0].split("?", 1)[0].strip()
            b64 += "=" * (-len(b64) % 4)
            dec = base64.b64decode(b64).decode("utf-8", errors="ignore")
            if "@" in dec:
                hp = dec.rsplit("@", 1)[1]
                h, _, port_s = hp.rpartition(":")
                if h and port_s.isdigit():
                    return h.strip("[]"), int(port_s)
        except Exception:
            pass

    # Для vless, trojan, ss, hy2
    try:
        p = urlparse(key)
        if p.hostname: return p.hostname, p.port
        m = re.search(r'@([^:]+):(\d+)', key)
        return (m.group(1), int(m.group(2))) if m else (None, None)
    except Exception: 
        return None, None


def _is_valid_vmess_uri(uri: str) -> bool:
    try:
        b64 = uri[8:].split("#", 1)[0].strip()
        b64 += "=" * (-len(b64) % 4)
        data = json.loads(base64.b64decode(b64).decode("utf-8", errors="ignore"))
        if not isinstance(data, dict):
            return False
        add = str(data.get("add") or "").strip()
        port = int(data.get("port") or 0)
        uid = str(data.get("id") or "").strip()
        net = str(data.get("net") or "tcp").strip().lower()
        htype = str(data.get("type") or "none").strip().lower()
        path = str(data.get("path") or "")
        if not add or port <= 0 or port > 65535 or not uid:
            return False
        if "#" in path or htype not in ("", "none", "http", "srtp", "utp", "wechat-video", "dtls", "wireguard"):
            return False
        if net == "tcp" and htype not in ("", "none", "http"):
            return False
        return True
    except Exception:
        return False

def canonical_key_sig(uri: str) -> str:
    from urllib.parse import urlparse, parse_qs, unquote
    s = (uri or "").strip()
    if not s or "://" not in s:
        return s
    scheme = s.split("://", 1)[0].lower()
    if scheme == "vmess":
        try:
            b64 = s[8:].split("#", 1)[0].strip()
            b64 += "=" * (-len(b64) % 4)
            data = json.loads(base64.b64decode(b64).decode("utf-8", errors="ignore"))
            host = str(data.get("add") or "").strip().lower()
            port = str(data.get("port") or "").strip()
            uid = str(data.get("id") or "").strip().lower()
            net = str(data.get("net") or "tcp").strip().lower()
            sni = str(data.get("sni") or data.get("host") or "").strip().lower()
            path = str(data.get("path") or "").split("#", 1)[0].strip()
            if host and port and uid:
                return f"vmess|{host}:{port}|{uid}|{net}|{sni}|{path}"
        except Exception:
            pass
    try:
        no_frag = s.split("#", 1)[0].strip()
        p = urlparse(no_frag)
        host = (p.hostname or "").lower()
        port = str(p.port or "")
        user = unquote(p.username or "")
        pwd = unquote(p.password or "")
        qs = parse_qs(p.query, keep_blank_values=False)
        net = (qs.get("type") or ["tcp"])[0].strip().lower()
        sec = (qs.get("security") or ["none"])[0].strip().lower()
        sni = (qs.get("sni") or qs.get("peer") or qs.get("host") or [""])[0].strip().lower()
        path = (qs.get("path") or qs.get("serviceName") or [""])[0].strip()
        pbk = (qs.get("pbk") or [""])[0].strip()
        if host and port:
            return f"{scheme}|{host}:{port}|{user}:{pwd}|{net}|{sec}|{sni}|{path}|{pbk}"
    except Exception:
        pass
    return s.split("#", 1)[0].strip()

def deduplicate_keys(keys_iterable) -> list[str]:
    seen_sigs = set()
    unique_list = []
    for k in keys_iterable:
        k_clean = (k or "").strip()
        if not k_clean:
            continue
        sig = canonical_key_sig(k_clean)
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            unique_list.append(k_clean)
    return unique_list

_STATS = {"happ_links": 0, "happ_keys": 0, "files": {}}

def _reset_stats():
    _STATS["happ_links"] = 0
    _STATS["happ_keys"] = 0
    _STATS["files"] = {}

def _safe_http_get(url: str, headers=None, max_bytes: int = 524288) -> str:
    try:
        with requests.get(url, headers=headers, timeout=(4, 6), stream=True, allow_redirects=True) as r:
            if r.status_code >= 400:
                return ""
            chunks = []
            total = 0
            for chunk in r.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                chunks.append(chunk)
                total += len(chunk)
                if total >= max_bytes:
                    break
            return b"".join(chunks).decode("utf-8", errors="ignore")
    except Exception:
        return ""

def extract_from_text(text):
    keys = set()
    
    # 1. Прямые ключи
    for m in KEY_REGEX.findall(text): keys.add(m.strip())
    for u in v2ray_file_extractor.extract_v2ray_uris(text): keys.add(u)
    
    # 2. Happ ссылки
    happ_matches = HAPP_REGEX.findall(text)
    if happ_matches:
        _STATS["happ_links"] += len(happ_matches)
    for happ in happ_matches:
        try:
            clean_happ = "happ://" + re.sub(r"\s+", "", happ.split("://", 1)[1]).rstrip(".,;:!?")
            res = subprocess.run(["/root/.cargo/bin/hpwnr", clean_happ], capture_output=True, text=True, timeout=10)
            out_url = res.stdout.strip()
            if res.returncode == 0 and out_url.startswith("http"):
                raw_b = _safe_http_get(out_url, headers={"User-Agent": "Happ/3.24.1", "x-hwid": "abc123"}).strip()
                try:
                    padded = raw_b.replace("\n", "").replace("\r", "")
                    padded += "=" * (-len(padded) % 4)
                    decoded = base64.b64decode(padded).decode("utf-8", errors="ignore")
                except Exception:
                    decoded = raw_b
                _before_h = len(keys)
                for k in KEY_REGEX.findall(decoded): keys.add(k.strip())
                for k in KEY_REGEX.findall(raw_b): keys.add(k.strip())
                _STATS["happ_keys"] += max(0, len(keys) - _before_h)
            elif res.returncode == 0 and out_url:
                _before_h = len(keys)
                for k in KEY_REGEX.findall(out_url): keys.add(k.strip())
                _STATS["happ_keys"] += max(0, len(keys) - _before_h)
        except Exception: pass

    # 2.5. Incy crypt1 ссылки
    for incy_url, _incy_name in extract_and_decode_incy(text):
        try:
            if incy_url.startswith(("http://", "https://")):
                raw_b = _safe_http_get(incy_url, headers={"User-Agent": "INCY/3.9.1", "x-hwid": "abc123"}).strip()
                try:
                    padded = raw_b.replace("\n", "").replace("\r", "")
                    padded += "=" * (-len(padded) % 4)
                    decoded = base64.b64decode(padded).decode("utf-8", errors="ignore")
                except Exception:
                    decoded = raw_b
                for k in KEY_REGEX.findall(decoded): keys.add(k.strip())
                for k in KEY_REGEX.findall(raw_b): keys.add(k.strip())
            else:
                for k in KEY_REGEX.findall(incy_url): keys.add(k.strip())
        except Exception:
            pass

    # 3. Прямые HTTP ссылки (подписки, в т.ч. Google Drive и вложенные happ/incy)
    for url in URL_REGEX.findall(text):
        if any(x in url for x in ['t.me', 'telegram', '.jpg', '.png', '.gif', 'youtube', 'github', 'localhost']):
            continue
        raw_sub = _safe_http_get(url)
        if raw_sub:
            decoded = ""
            try:
                padded = raw_sub.strip().replace("\n", "").replace("\r", "")
                padded += "=" * (-len(padded) % 4)
                decoded = base64.b64decode(padded).decode('utf-8', errors='ignore')
            except Exception:
                pass
            for blob in (raw_sub, decoded):
                if not blob:
                    continue
                for k in KEY_REGEX.findall(blob):
                    keys.add(k.strip())
                for incy_u, _ in extract_and_decode_incy(blob):
                    for k in KEY_REGEX.findall(incy_u):
                        keys.add(k.strip())
                for h_m in HAPP_REGEX.findall(blob):
                    try:
                        c_h = "happ://" + re.sub(r"\s+", "", h_m.split("://", 1)[1]).rstrip(".,;:!?")
                        r_h = subprocess.run(["/root/.cargo/bin/hpwnr", c_h], capture_output=True, text=True, timeout=10)
                        if r_h.returncode == 0 and r_h.stdout.strip():
                            for k in KEY_REGEX.findall(r_h.stdout.strip()):
                                keys.add(k.strip())
                    except Exception:
                        pass

    # Очистка посторонних query-параметров (serverDescription) у ss:// для совместимости с xray-knife
    cleaned = set()
    for k in keys:
        if k.lower().startswith("ss://") and "?" in k:
            base_part, _, frag = k.partition("#")
            uri_main, _, qs = base_part.partition("?")
            if "serverdescription=" in qs.lower() and "plugin=" not in qs.lower():
                k = f"{uri_main}#{frag}" if frag else uri_main
        cleaned.add(k)
    return cleaned


import ipaddress
import urllib.parse

_CF_NETS = [
    ipaddress.ip_network(c) for c in (
        "104.16.0.0/12", "172.64.0.0/13", "162.158.0.0/15",
        "108.162.192.0/18", "198.41.128.0/17", "197.234.240.0/22",
        "188.114.96.0/20", "190.93.240.0/20", "141.101.64.0/18",
        "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
        "131.0.72.0/22", "173.245.48.0/20"
    )
]
_DNS_CF_CACHE = {}

def _is_cf_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str.strip("[]"))
        return any(ip_obj in net for net in _CF_NETS)
    except ValueError:
        return False

def _host_points_to_cf(hostname: str) -> bool:
    h = (hostname or "").strip().strip("[]").lower()
    if not h:
        return False
    if _is_cf_ip(h):
        return True
    try:
        ipaddress.ip_address(h)
        return False  # Другой IP (Fastly, прямой VPS и т.д.)
    except ValueError:
        pass
    if h in _DNS_CF_CACHE:
        return _DNS_CF_CACHE[h]
    try:
        infos = socket.getaddrinfo(h, None, socket.AF_INET)
        res = any(_is_cf_ip(info[4][0]) for info in infos)
    except Exception:
        res = False
    _DNS_CF_CACHE[h] = res
    return res

def fix_cf_ip(key, cdn_ip):
    """Подменяет IP на Cloudflare только если исходный адрес или host/sni реально привязаны к Cloudflare (игнорирует Fastly, прямые VPS и Reality)"""
    if not cdn_ip:
        return key
    low = key.lower()
    if "security=reality" in low or "type=grpc" in low or "type=tcp" in low:
        return key
    if key.startswith("vless://") and ("type=ws" in low or "type=xhttp" in low) and ("security=tls" in low or "security=none" in low):
        try:
            ip_list = [x.strip() for x in re.split(r"[\s,;]+", str(cdn_ip)) if x.strip()]
            if not ip_list:
                return key
            auth_start = key.find('@') + 1
            auth_end = key.find('?', auth_start)
            if auth_end == -1:
                auth_end = len(key)
            auth = key[auth_start:auth_end]
            if ':' not in auth:
                return key
            orig_host, port = auth.rsplit(':', 1)

            qs = urllib.parse.parse_qs(key[auth_end + 1:].split('#')[0]) if auth_end < len(key) else {}
            ws_host = (qs.get("host", [""])[0] or "").strip()
            sni_host = (qs.get("sni", [""])[0] or "").strip()

            # Подмена на CDN IP допускается ТОЛЬКО если явно указан доменный host= (не пустой и не IP)
            if not ws_host or re.match(r"^\d+\.\d+\.\d+\.\d+$", ws_host):
                return key
            if not _host_points_to_cf(ws_host):
                return key
            if sni_host and not _host_points_to_cf(sni_host):
                return key

            chosen_ip = random.choice(ip_list)
            new_auth = f"{chosen_ip}:{port}"
            key = key[:auth_start] + new_auth + key[auth_end:]
        except Exception:
            pass
    return key

import time as _time

def _fmt_dur(sec: float) -> str:
    sec = max(0.0, sec)
    if sec < 60:
        return f"{sec:.1f}с"
    m = int(sec // 60)
    s = int(sec % 60)
    return f"{m}м {s:02d}с"

async def main():
    # Проверка интервала
    force_run = len(sys.argv) > 1 and sys.argv[1] == 'force'
    if not force_run:
        try:
            interval = int(get_db_setting("parse_interval") or 1)
            conn = sqlite3.connect(DB_PATH, timeout=15.0)
            cur = conn.cursor()
            cur.execute("SELECT timestamp FROM parser_logs WHERE status='success' ORDER BY id DESC LIMIT 1")
            last_run = cur.fetchone()
            conn.close()
            if last_run:
                last_time = dt.datetime.strptime(last_run[0], '%Y-%m-%d %H:%M:%S')
                if (dt.datetime.now() - last_time).total_seconds() / 3600.0 < interval:
                    print(f"Пропуск. С последнего раза прошло меньше {interval} ч.")
                    return
        except Exception as e: print("Ошибка интервала:", e)

    channels = get_channels_from_db()
    if not channels: return

    limit_val = get_db_setting("parse_limit")
    parse_limit = int(limit_val) if limit_val else 50
    _t_total = _time.monotonic()
    _t_step = _t_total
    print(f"⏱ [Этап 1/4] Сбор из каналов ({len(channels)} шт., лимит {parse_limit})...", flush=True)

    client = TelegramClient("parser_session", API_ID, API_HASH)
    await client.start()
    _reset_stats()
    all_keys = set()
    channel_raw_keys = {}
    
    conn_db = sqlite3.connect(DB_PATH, timeout=15.0)
    cur_db = conn_db.cursor()
    try:
        cur_db.execute("ALTER TABLE source_channels ADD COLUMN last_msg_id INTEGER DEFAULT 0")
        conn_db.commit()
    except Exception:
        pass
    last_ids_map = {}
    for _cid, _lmid in cur_db.execute("SELECT channel_id, COALESCE(last_msg_id, 0) FROM source_channels").fetchall():
        last_ids_map[(_cid or "").strip().lower()] = int(_lmid or 0)
    total_new_posts = 0

    def fetch_sub_url(url, timeout=15):
        keys = set()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(2 * 1024 * 1024).decode("utf-8", errors="ignore")
            try:
                keys.update(extract_from_text(base64.b64decode(body.strip()).decode("utf-8", errors="ignore")))
            except Exception:
                pass
            keys.update(extract_from_text(body))
        except Exception as e:
            print(f"⚠️ Ошибка URL {url}: {e}")
        return keys

    for ch in channels:
        m_tme = re.match(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,})/?$", ch.strip(), re.IGNORECASE)
        if m_tme:
            ch = "@" + m_tme.group(1)
        if ch.startswith(("http://", "https://")):
            print(f"Скачиваем URL: {ch}...")
            got = fetch_sub_url(ch)
            channel_raw_keys[ch] = got
            if got:
                all_keys.update(got)
                cur_db.execute("UPDATE source_channels SET status = 'ok' WHERE channel_id = ?", (ch,))
            else:
                cur_db.execute("UPDATE source_channels SET status = 'error' WHERE channel_id = ?", (ch,))
            continue
        ch_got = set()
        prev_last_id = last_ids_map.get(ch.lower(), 0)
        max_seen_id = prev_last_id
        ch_new_posts = 0
        iter_kwargs = {"min_id": prev_last_id, "limit": max(parse_limit, 100)} if prev_last_id > 0 else {"limit": parse_limit}
        try:
            async for msg in client.iter_messages(ch, **iter_kwargs):
                if getattr(msg, "id", 0) and msg.id > max_seen_id:
                    max_seen_id = msg.id
                ch_new_posts += 1
                total_new_posts += 1
                if msg.text: ch_got.update(extract_from_text(msg.text))
                fname_raw = ""
                if msg.document:
                    if msg.file and fname_raw:
                        fname_raw = fname_raw
                    else:
                        for attr in getattr(msg.document, "attributes", []):
                            if getattr(attr, "file_name", None):
                                fname_raw = attr.file_name
                                break
                fname_low = fname_raw.lower()
                if fname_low.endswith((".txt", ".dark", ".hc", ".nm")):
                    if msg.file.size and msg.file.size <= 2097152 and (dt.datetime.now(dt.timezone.utc) - msg.date).total_seconds() <= 604800:
                        try:
                            raw_bytes = await client.download_media(msg, file=bytes)
                            ext = fname_low.rsplit(".", 1)[-1]
                            f_st = _STATS["files"].setdefault(ext, {"cnt": 0, "keys": 0})
                            f_st["cnt"] += 1
                            if ext == "txt":
                                txt_body = raw_bytes.decode("utf-8", errors="ignore")
                                _txt_keys = set()
                                try:
                                    _txt_keys.update(extract_from_text(base64.b64decode(txt_body.strip()).decode("utf-8", errors="ignore")))
                                except Exception:
                                    pass
                                _txt_keys.update(extract_from_text(txt_body))
                                f_st["keys"] += len(_txt_keys)
                                ch_got.update(_txt_keys)
                            else:
                                post_text = getattr(msg, "message", "") or getattr(msg, "text", "") or ""
                                extra_keys = v2ray_file_extractor.NPV_KEY_RE.findall(post_text) if ext in ("npv", "npvs") else None
                                extracted = v2ray_file_extractor.extract_v2ray_uris(raw_bytes, file_ext=ext, extra_keys=extra_keys)
                                f_st["keys"] += len(extracted)
                                ch_got.update(extracted)
                                os.makedirs("/root/vpn-subscription/samples", exist_ok=True)
                                with open(f"/root/vpn-subscription/samples/last.{ext}", "wb") as sf:
                                    sf.write(raw_bytes)
                        except Exception as e:
                            print(f"⚠️ Ошибка файла {fname_raw}: {e}")
            if ch_new_posts > 0:
                print(f"Читаем: {ch} (новых постов: {ch_new_posts}, ключей: {len(ch_got)})...", flush=True)
            ch_dedup = set(deduplicate_keys(ch_got))
            channel_raw_keys[ch] = ch_dedup
            all_keys.update(ch_dedup)
            cur_db.execute("UPDATE source_channels SET status = 'ok', last_msg_id = ? WHERE LOWER(channel_id) = LOWER(?)", (max_seen_id, ch))
        except (ChannelPrivateError, UsernameNotOccupiedError, ChannelInvalidError) as e:
            print(f"❌ Канал недоступен {ch}: {e}")
            cur_db.execute("UPDATE source_channels SET status = 'error' WHERE channel_id = ?", (ch,))
        except Exception as e: 
            print(f"Ошибка {ch}: {e}")
            
    conn_db.commit()
    conn_db.close()
        
    await client.disconnect()
    print(f"📡 Каналов проверено: {len(channels)} | Новых постов: {total_new_posts}", flush=True)

    if _STATS["files"]:
        f_parts = [f".{ext}: {d['cnt']} шт. ({d['keys']} кл.)" for ext, d in sorted(_STATS["files"].items())]
        tot_f = sum(d["cnt"] for d in _STATS["files"].values())
        tot_fk = sum(d["keys"] for d in _STATS["files"].values())
        print(f"📂 Файлы из каналов: {tot_f} шт. → {tot_fk} ключей [{', '.join(f_parts)}]", flush=True)
    else:
        print("📂 Файлы из каналов: 0 шт.", flush=True)
    print(f"🔗 Happ-ссылок на каналах: {_STATS['happ_links']} шт. (извлечено ключей: {_STATS['happ_keys']})", flush=True)
    
    bot_q_file = "/root/vpn-subscription/bot_extracted_keys.txt"
    if os.path.exists(bot_q_file):
        try:
            with open(bot_q_file, "r", encoding="utf-8", errors="ignore") as bf:
                bot_keys = {line.strip() for line in bf if line.strip() and "://" in line}
            if bot_keys:
                all_keys.update(bot_keys)
                print(f"📥 Добавлено из буфера бота: {len(bot_keys)} ключей")
            os.remove(bot_q_file)
        except Exception as be:
            print(f"⚠️ Ошибка чтения буфера бота: {be}")

    all_keys_file = "/root/vpn-subscription/all_keys.txt"
    MAX_POOL_KEYS = 3000

    # 1. Подгружаем общий накопленный пул найденных ключей без дублей (all_keys.txt)
    prev_pool = []
    if os.path.exists(all_keys_file):
        try:
            with open(all_keys_file, "r", encoding="utf-8", errors="ignore") as af:
                prev_pool = [line.strip() for line in af if line.strip() and not line.startswith("#") and "://" in line]
            if prev_pool:
                print(f"📦 Загружено из общего пула (all_keys.txt): {len(prev_pool)} ключей", flush=True)
        except Exception as _ae:
            print(f"⚠️ Ошибка чтения общего пула: {_ae}")

    # 2. Подгружаем рабочие ключи (working_keys.txt) как гарантированный резерв
    prev_working = []
    if os.path.exists(KEYS_FILE):
        try:
            with open(KEYS_FILE, "r", encoding="utf-8", errors="ignore") as kf:
                prev_working = [line.strip() for line in kf if line.strip() and not line.startswith("#") and "://" in line]
            if prev_working:
                print(f"♻️ Добавлено из прошлой проверки: {len(prev_working)} рабочих ключей", flush=True)
        except Exception as _pe:
            print(f"⚠️ Ошибка чтения прошлых ключей: {_pe}")

    # Новые ключи из каналов и буфера бота ставим первыми, чтобы при обрезке лимита старые вытеснялись первыми
    ordered_candidates = list(all_keys) + prev_working + prev_pool
    if not ordered_candidates:
        print("Ключей нет.")
        return

    raw_total_before = len(ordered_candidates)
    dedup_list = deduplicate_keys(ordered_candidates)[:MAX_POOL_KEYS]
    all_keys = set(dedup_list)
    removed_dups = raw_total_before - len(all_keys)
    print(f"✅ [Этап 1/4] Сбор и дедупликация: {len(all_keys)} уник. (-{removed_dups} дубл.) за {_fmt_dur(_time.monotonic() - _t_step)}", flush=True)
    _t_step = _time.monotonic()
    print(f"⏱ [Этап 2/4] Проверка Xray для {len(all_keys)} ключей...", flush=True)
    valid_file = "/root/vpn-subscription/valid.txt"

    with open(all_keys_file, "w", encoding="utf-8") as f:
        f.write("\n".join(dedup_list))
    
    # Запуск xray-knife с singbox и допустимым пингом 2000мс
    cmd = ["/usr/local/bin/xray-knife", "http", "-f", all_keys_file, "--url", "https://www.gstatic.com/generate_204", "--mdelay", "1000", "--core", "auto"]
    try: subprocess.run(cmd, cwd="/root/vpn-subscription", timeout=1200)
    except: print("Таймаут Xray.")
    
    if os.path.exists(valid_file):
        with open(valid_file, "r") as f: valid_keys = [k for k in f.read().strip().split("\n") if k.strip()]
        
        print(f"✅ [Этап 2/4] Проверка Xray завершена (живых: {len(valid_keys)}) за {_fmt_dur(_time.monotonic() - _t_step)}", flush=True)
        _t_step = _time.monotonic()
        # --- TM FILTER (SNI + GeoIP) ---
        print("⏱ [Этап 3/4] Применение TM Filter и правил БД...", flush=True)
        try:
            from tm_filter import filter_keys, Geo, resolve_ip
            geo_r = Geo()
            valid_keys, tm_stats = filter_keys(valid_keys, geo=geo_r, geo_deny={"BY", "CN", "IR"})
            print(f"TM Filter: осталось {len(valid_keys)}/{tm_stats['total']} | UDP/NoTLS: -{tm_stats['proto_dropped']}, CF: -{tm_stats['cf_dropped']}, GeoIP: -{tm_stats['geo_dropped']}, DPI/SNI: -{tm_stats['sni_dropped']}")
        except Exception as e:
            print(f"⚠️ Ошибка TM Filter: {e}")
        
        prio_items = []
        regular_items = []
        seen_base = set()
        bad_domains = []
        ip_deny_rules = []
        prio_rules = []
        cdn_ip_setting = get_db_setting("cdn_ip") or ""
        try:
            _c_bd = sqlite3.connect(DB_PATH, timeout=10.0)
            _db_bd = [r[0] for r in _c_bd.execute("SELECT value FROM filter_rules WHERE category = 'bad_domain' AND enabled = 1").fetchall()]
            ip_deny_rules = [r[0] for r in _c_bd.execute("SELECT value FROM filter_rules WHERE category = 'ip_deny' AND enabled = 1").fetchall()]
            prio_rules = [r[0] for r in _c_bd.execute("SELECT value FROM filter_rules WHERE category = 'prio_prefix' AND enabled = 1").fetchall()]
            _c_bd.close()
            if _db_bd:
                bad_domains = _db_bd
        except Exception:
            pass
        dropped_sni = 0
        dropped_ip = 0

        for key in valid_keys:
            if not key.strip(): continue
            if key.lower().startswith("vmess://") and not _is_valid_vmess_uri(key):
                continue

            def _key_matches_bad_domain(_k: str, _rules: list[str]) -> bool:
                if not _rules:
                    return False
                hosts = set()
                kl = _k.strip()
                if kl.lower().startswith("vmess://"):
                    try:
                        b64 = kl[8:].split("#", 1)[0].strip()
                        b64 += "=" * (-len(b64) % 4)
                        d = json.loads(base64.b64decode(b64).decode("utf-8", errors="ignore"))
                        for fld in ("add", "sni", "host"):
                            v = str(d.get(fld) or "").strip().lower()
                            if v:
                                hosts.add(v)
                    except Exception:
                        pass
                else:
                    try:
                        pu = urllib.parse.urlparse(kl.split("#", 1)[0].strip())
                        if pu.hostname:
                            hosts.add(pu.hostname.lower())
                        qs = urllib.parse.parse_qs(pu.query)
                        for qk in ("sni", "host", "peer"):
                            for qv in qs.get(qk, []):
                                if qv.strip():
                                    hosts.add(qv.strip().lower())
                    except Exception:
                        pass
                for raw_r in _rules:
                    r = (raw_r or "").strip().lower()
                    if not r:
                        continue
                    if r.startswith("*.") or r.startswith("."):
                        dom = r.lstrip("*.")
                        if any(h == dom or h.endswith("." + dom) for h in hosts):
                            return True
                    else:
                        if r in hosts:
                            return True
                return False

            if _key_matches_bad_domain(key, bad_domains):
                dropped_sni += 1
                continue

            key_fixed = fix_cf_ip(key.split('#')[0].strip(), cdn_ip_setting)
            sig = canonical_key_sig(key_fixed)
            if key_fixed in seen_base or sig in seen_base: continue
            seen_base.add(key_fixed)
            seen_base.add(sig)
            host, port = parse_host_port(key_fixed)
            if host:
                if any(match_ip_rule(host, r) for r in ip_deny_rules):
                    dropped_ip += 1
                    continue
                cc = get_country(host)
                labeled = f"{key_fixed}#{get_flag_emoji(cc)} @ArsenVipKeys ⚡"
                if any(match_ip_rule(host, r) for r in prio_rules):
                    prio_items.append(labeled)
                else:
                    regular_items.append(labeled)

        final_keys = prio_items + regular_items
        if dropped_sni > 0:
            print(f"  [-] Отброшено по Blacklist SNI: {dropped_sni}")
        if dropped_ip > 0:
            print(f"  [-] Отброшено по Блок-листу IP/подсетей ТМ: {dropped_ip}")
        if prio_items:
            print(f"  [+] Поднято в топ по Приоритетным IP: {len(prio_items)}")

        def _publish_all_gdrive(tag=""):
            try:
                from app.services.gdrive_helper import upload_subscription, delete_subscription_file, update_active_test_posts
                keys_body = open(KEYS_FILE, encoding="utf-8").read().strip()
                if not keys_body:
                    return
                all_lines = [l.strip() for l in keys_body.splitlines() if l.strip() and not l.startswith("#")]
                test_body_20 = "\n".join(all_lines[:20])
                gdrive_url = upload_subscription("candidates", "all", keys_body)
                if gdrive_url:
                    print(f"☁️ Google Drive {tag}(общий) обновлен: {gdrive_url}")
                t_posts_cnt = update_active_test_posts(test_body_20)
                if t_posts_cnt:
                    print(f"🎁 Google Drive {tag}(тест 20 ключей) обновлено постов: {t_posts_cnt}")

                conn_u = sqlite3.connect(DB_PATH, timeout=15.0)
                now_iso = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(" ")
                active_rows = conn_u.execute(
                    "SELECT telegram_id, plan, expires_at, client_name FROM users WHERE expires_at > ? AND plan IS NOT NULL AND plan != 'none'",
                    (now_iso,)
                ).fetchall()
                conn_u.close()

                srv_cnt = len([l for l in keys_body.splitlines() if l.strip() and not l.startswith("#")])
                announce_str = (
                    "👋 Добро пожаловать в ArsenKeys VPN!\n\n"
                    "📢 Наш канал: @ArsenVipKeys\n🤖 Наш бот: @ArsenHappBot\n"
                    "🆘 Поддержка: @ArsenSupportBot\n\n"
                    "Нажмите на кнопки ниже, чтобы открыть ссылки."
                )
                announce_b64 = base64.b64encode(announce_str.encode("utf-8")).decode("utf-8")
                updated_cnt = 0
                for tg_id, u_plan, exp_raw, c_name in active_rows:
                    try:
                        exp_dt = dt.datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00"))
                        if exp_dt.tzinfo is None:
                            exp_dt = exp_dt.replace(tzinfo=dt.timezone.utc)
                        expire_ts = int(exp_dt.timestamp())
                        u_body = test_body_20 if (u_plan or "vip") == "test" else keys_body
                        u_srv_cnt = min(15, srv_cnt) if (u_plan or "vip") == "test" else srv_cnt
                        title_str = f"ArsenKeys⚡ | {c_name or 'Client'} ({u_srv_cnt} серверов)"
                        title_b64 = base64.b64encode(title_str.encode("utf-8")).decode("utf-8")
                        meta = (
                            f"#providerid eKcdssxi\n"
                            f"#profile-title: base64:{title_b64}\n"
                            f"#profile-update-interval: 1\n"
                            f"#support-url: https://t.me/ArsenSupportBot\n"
                            f"#profile-web-page-url: https://t.me/ArsenVipKeys\n"
                            f"#announce: base64:{announce_b64}\n"
                            f"#subscription-userinfo: upload=0; download=0; total=0; expire={expire_ts}\n\n"
                        )
                        if upload_subscription(tg_id, u_plan or "vip", meta + u_body):
                            updated_cnt += 1
                            if (u_plan or "vip") != "test":
                                delete_subscription_file(tg_id, "test")
                    except Exception as ue:
                        print(f"⚠️ Ошибка обновления Drive для {tg_id}: {ue}")
                print(f"🔄 Персональные подписки {tag}на Google Drive обновлены для {updated_cnt}/{len(active_rows)} активных клиентов.")
            except Exception as e:
                print(f"⚠️ Ошибка Google Drive {tag}: {e}")

        if final_keys:
            with open(KEYS_FILE, "w") as f: f.write("\n".join(final_keys))
            print(f"УСПЕХ. Предварительно сохранено (до SpeedTest): {len(final_keys)}", flush=True)
            
            # Обновление метрик качества по каждому каналу + логирование в БД
            try:
                conn = sqlite3.connect(DB_PATH, timeout=30.0)
                alive_bases = {fk.split('#')[0].strip() for fk in final_keys}
                now_str = dt.datetime.now().strftime('%Y-%m-%d %H:%M')
                for ch_name, raw_set in channel_raw_keys.items():
                    r_cnt = len(raw_set)
                    a_cnt = sum(1 for rk in raw_set if rk.split('#')[0].strip() in alive_bases)
                    if a_cnt > 0:
                        conn.execute(
                            "UPDATE source_channels SET last_raw = ?, last_alive = ?, empty_streak = 0, last_checked = ? WHERE channel_id = ?",
                            (r_cnt, a_cnt, now_str, ch_name)
                        )
                    else:
                        conn.execute(
                            "UPDATE source_channels SET last_raw = ?, last_alive = 0, empty_streak = COALESCE(empty_streak, 0) + 1, last_checked = ? WHERE channel_id = ?",
                            (r_cnt, now_str, ch_name)
                        )
                print(f"✅ [Этап 3/4] Фильтры и сохранение: {len(final_keys)} ключей за {_fmt_dur(_time.monotonic() - _t_step)}", flush=True)
                _t_step = _time.monotonic()
                conn.execute("INSERT INTO parser_logs (status, found, saved) VALUES ('success', ?, ?)", (len(all_keys), len(final_keys)))
                conn.commit()
                conn.close()
            except Exception as _me:
                print(f"⚠️ Ошибка записи метрик каналов: {_me}")
        else: print("Рабочих ключей нет.")
    else: print("valid.txt не создан.", flush=True)
    print(f"🏁 Итого время работы парсера: {_fmt_dur(_time.monotonic() - _t_total)}", flush=True)


_PRIO_DNS_CACHE = {}

def _resolve_host_ip_cached(host: str) -> str:
    h = (host or "").strip().lower().strip("[]")
    if not h:
        return ""
    if h in _PRIO_DNS_CACHE:
        return _PRIO_DNS_CACHE[h]
    try:
        ipaddress.ip_address(h)
        _PRIO_DNS_CACHE[h] = h
        return h
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(h)
        _PRIO_DNS_CACHE[h] = ip
        return ip
    except Exception:
        _PRIO_DNS_CACHE[h] = ""
        return ""

def _matches_prio_rule(base_uri: str, host: str, rules: list[str]) -> bool:
    if not rules:
        return False
    h = (host or "").strip().lower().strip("[]")
    rip = _resolve_host_ip_cached(h) if h else ""
    extra_hosts = {h} if h else set()
    try:
        if base_uri.lower().startswith("vmess://"):
            b64 = base_uri[8:].split("#", 1)[0].strip()
            b64 += "=" * (-len(b64) % 4)
            d = json.loads(base64.b64decode(b64).decode("utf-8", errors="ignore"))
            for fld in ("add", "sni", "host"):
                v = str(d.get(fld) or "").strip().lower()
                if v:
                    extra_hosts.add(v)
        else:
            pu = urllib.parse.urlparse(base_uri.split("#", 1)[0].strip())
            qs = urllib.parse.parse_qs(pu.query)
            for qk in ("sni", "host", "peer"):
                for qv in qs.get(qk, []):
                    if qv.strip():
                        extra_hosts.add(qv.strip().lower())
    except Exception:
        pass

    for r in rules:
        rv = (r or "").strip().lower()
        if not rv:
            continue
        is_ip_like = False
        try:
            if "/" in rv:
                ipaddress.ip_network(rv, strict=False)
                is_ip_like = True
            else:
                ipaddress.ip_address(rv.rstrip("."))
                is_ip_like = True
        except Exception:
            if rv.endswith(".") and all(part.isdigit() for part in rv.rstrip(".").split(".") if part):
                is_ip_like = True

        if is_ip_like:
            if (h and match_ip_rule(h, rv)) or (rip and match_ip_rule(rip, rv)):
                return True
        else:
            for eh in extra_hosts:
                if eh == rv or eh.endswith("." + rv):
                    return True
    return False

def run_background_speed_filter(min_mbps: float = 8.0):
    """Фоновая проверка реального скачивания по сохраненным ключам: удаляет медленные (< min_mbps) и сортирует быстрые в топ."""
    import json
    if not os.path.exists(KEYS_FILE):
        return
    with open(KEYS_FILE, "r", encoding="utf-8") as f:
        lines = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    if not lines:
        return

    print(f"🚀 [SpeedTest] Запуск фоновой проверки скорости скачивания для {len(lines)} серверов (порог >= {min_mbps} Мбит/с)...")
    sp_in = "/root/vpn-subscription/speed_in.txt"
    sp_out = "/root/vpn-subscription/speed_out.json"
    if os.path.exists(sp_out):
        try: os.remove(sp_out)
        except Exception: pass

    with open(sp_in, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    cmd = [
        "/usr/local/bin/xray-knife", "http",
        "-f", sp_in,
        "-o", sp_out,
        "-x", "json",
        "-t", "25",
        "--mdelay", "1000",
        "--core", "auto",
        "--speedtest",
        "--amount", "1500",
        "--speedtest-timeout", "8",
        "--speedtest-url", "https://speed.cloudflare.com/__down?bytes=2000000"
    ]
    try:
        subprocess.run(cmd, cwd="/root/vpn-subscription", timeout=300, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print(f"⚠️ [SpeedTest] Таймаут/ошибка запуска: {e}")
        return

    if not os.path.exists(sp_out):
        print("⚠️ [SpeedTest] Файл результатов не создан.")
        return

    try:
        raw_text = open(sp_out, "r", encoding="utf-8").read().strip()
        results = json.loads(raw_text) if raw_text.startswith("[") else [json.loads(x) for x in raw_text.splitlines() if x.strip()]
    except Exception as e:
        print(f"⚠️ [SpeedTest] Ошибка разбора JSON: {e}")
        return

    speed_map = {}
    delay_map = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        link = (item.get("link") or item.get("config") or item.get("uri") or "").strip()
        if not link:
            continue
        base = link.split("#")[0].strip()
        status = str(item.get("status") or "").lower()
        if status and status not in ("passed", "ok", "success", "true"):
            continue
        # Ищем поле скорости скачивания в ответе xray-knife (обычно download / download_speed / down_mbps)
        dl_raw = item.get("download") or item.get("download_speed") or item.get("down_speed") or item.get("dl") or 0
        try:
            if isinstance(dl_raw, str):
                num = float(re.findall(r"[0-9.]+", dl_raw)[0])
                if "kb" in dl_raw.lower():
                    mbps = (num * 8.0) / 1000.0
                elif "mb/s" in dl_raw.lower() or "mib/s" in dl_raw.lower():
                    mbps = num * 8.0
                else:
                    mbps = num
            else:
                val = float(dl_raw)
                # Если xray-knife отдаёт байты/сек (> 10000), переводим в Мбит/с
                mbps = (val * 8.0 / 1_000_000.0) if val > 10000 else val
        except Exception:
            mbps = 0.0

        d_val = item.get("delay") or item.get("latency") or 9999
        try:
            d_ms = float(re.findall(r"[0-9.]+", str(d_val))[0])
        except Exception:
            d_ms = 9999.0

        speed_map[base] = mbps
        delay_map[base] = d_ms

    if not speed_map:
        print("⚠️ [SpeedTest] Не удалось извлечь метрики скорости, оставляем текущий список.")
        return

    prio_rules = []
    try:
        _c = sqlite3.connect(DB_PATH, timeout=10.0)
        prio_rules = [r[0] for r in _c.execute("SELECT value FROM filter_rules WHERE category = 'prio_prefix' AND enabled = 1").fetchall()]
        _c.close()
    except Exception:
        pass

    def _collect(thresh_mbps):
        fp, fr, dr = [], [], 0
        for line in lines:
            base = line.split("#")[0].strip()
            mbps = speed_map.get(base, 0.0)
            d_ms = delay_map.get(base, 9999.0)
            if mbps < thresh_mbps or d_ms > 1000:
                dr += 1
                continue
            # Комбинированный рейтинг: скорость + бонус за низкий пинг
            score = mbps - (d_ms / 100.0) * 1.5
            host, _ = parse_host_port(base)
            is_prio = _matches_prio_rule(base, host, prio_rules)
            if is_prio:
                fp.append((score, mbps, d_ms, line))
            else:
                fr.append((score, mbps, d_ms, line))
        fp.sort(key=lambda x: x[0], reverse=True)
        fr.sort(key=lambda x: x[0], reverse=True)
        return fp, fr, dr

    fast_prio, fast_reg, dropped_slow = _collect(min_mbps)
    if len(fast_prio) + len(fast_reg) < 25 and min_mbps > 3.0:
        print(f"⚠️ [SpeedTest] На пороге {min_mbps} Мбит/с найдено меньше 5 серверов, временно снижаем до 3.0 Мбит/с...")
        fast_prio, fast_reg, dropped_slow = _collect(3.0)
    raw_sorted = [x[3] for x in fast_prio] + [x[3] for x in fast_reg]

    # Убираем дубликаты одного сервера (одинаковые host/ip + port + id/uuid), оставляя самый быстрый вариант
    def _uniq_sig(uri):
        u_clean = uri.split("#", 1)[0].strip()
        if u_clean.startswith("vmess://"):
            try:
                raw_b64 = u_clean[8:] + "=" * (-len(u_clean[8:]) % 4)
                d = json.loads(base64.b64decode(raw_b64).decode("utf-8", errors="ignore"))
                return ("vmess", str(d.get("add", "")).lower().strip(), str(d.get("port", "")).strip(), str(d.get("id", "")).strip(), str(d.get("net", "")).lower())
            except Exception:
                return u_clean
        try:
            from urllib.parse import urlsplit, parse_qs
            p = urlsplit(u_clean)
            q = parse_qs(p.query)
            net = (q.get("type", ["tcp"])[0]).lower()
            return (p.scheme.lower(), (p.hostname or "").lower(), str(p.port or ""), p.username or "", net)
        except Exception:
            return u_clean

    seen_sigs = set()
    sorted_fast = []
    for k_line in raw_sorted:
        sig = _uniq_sig(k_line)
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            sorted_fast.append(k_line)

    if len(sorted_fast) < 3:
        print(f"⚠️ [SpeedTest] Слишком мало серверов прошло порог ({len(sorted_fast)}), оставляем исходный список для безопасности.")
        return

    sorted_fast = sorted_fast[:100]
    print(f"🧹 [SpeedTest] Оставлено {len(sorted_fast)} уникальных быстрых серверов (без дублей)", flush=True)

    with open(KEYS_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted_fast))

    top_item = fast_prio[0] if fast_prio else (fast_reg[0] if fast_reg else (0.0, 0.0, 0.0, ""))
    prio_kept = sum(1 for k in sorted_fast if _matches_prio_rule(k.split("#")[0].strip(), parse_host_port(k.split("#")[0].strip())[0], prio_rules))
    print(f"✅ [Этап 4/4] SpeedTest завершён! Сохранено: {len(sorted_fast)} ключей (>= {min_mbps} Мбит/с) | Приоритетных (чистые IP/домены): {prio_kept} | Топ: {top_item[1]:.1f} Мбит/с ({top_item[2]:.0f} мс) | Отсеяно медленных: {dropped_slow}", flush=True)
    try:
        _c_log = sqlite3.connect(DB_PATH, timeout=15.0)
        _c_log.execute("UPDATE parser_logs SET saved = ? WHERE id = (SELECT MAX(id) FROM parser_logs)", (len(sorted_fast),))
        _c_log.commit()
        _c_log.close()
    except Exception:
        pass

    # Повторная выгрузка очищенной и отсортированной подписки на Google Drive
    try:
        from app.services.gdrive_helper import upload_subscription, delete_subscription_file, update_active_test_posts
        keys_body = open(KEYS_FILE, encoding="utf-8").read().strip()
        test_body_20 = "\n".join(sorted_fast[:15])
        upload_subscription("candidates", "all", keys_body)
        update_active_test_posts(test_body_20)
        conn_u = sqlite3.connect(DB_PATH, timeout=15.0)
        now_iso = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(" ")
        active_rows = conn_u.execute(
            "SELECT telegram_id, plan, expires_at, client_name FROM users WHERE expires_at > ? AND plan IS NOT NULL AND plan != 'none'",
            (now_iso,)
        ).fetchall()
        conn_u.close()
        srv_cnt = len(sorted_fast)
        announce_str = (
            "👋 Добро пожаловать в ArsenKeys VPN!\n\n"
            "📢 Наш канал: @ArsenVipKeys\n🤖 Наш бот: @ArsenHappBot\n"
            "🆘 Поддержка: @ArsenSupportBot\n\n"
            "Нажмите на кнопки ниже, чтобы открыть ссылки."
        )
        announce_b64 = base64.b64encode(announce_str.encode("utf-8")).decode("utf-8")
        for tg_id, u_plan, exp_raw, c_name in active_rows:
            try:
                exp_dt = dt.datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=dt.timezone.utc)
                expire_ts = int(exp_dt.timestamp())
                u_body = test_body_20 if (u_plan or "vip") == "test" else keys_body
                u_srv_cnt = min(20, srv_cnt) if (u_plan or "vip") == "test" else srv_cnt
                title_str = f"ArsenKeys⚡ | {c_name or 'Client'} ({u_srv_cnt} серверов)"
                title_b64 = base64.b64encode(title_str.encode("utf-8")).decode("utf-8")
                meta = (
                    f"#providerid eKcdssxi\n"
                    f"#profile-title: base64:{title_b64}\n"
                    f"#profile-update-interval: 1\n"
                    f"#support-url: https://t.me/ArsenSupportBot\n"
                    f"#profile-web-page-url: https://t.me/ArsenVipKeys\n"
                    f"#announce: base64:{announce_b64}\n"
                    f"#subscription-userinfo: upload=0; download=0; total=0; expire={expire_ts}\n\n"
                )
                upload_subscription(tg_id, u_plan or "vip", meta + u_body)
                if (u_plan or "vip") != "test":
                    delete_subscription_file(tg_id, "test")
            except Exception:
                pass
        print(f"☁️ [SpeedTest] Google Drive перезалит быстрыми ключами для всех {len(active_rows)} клиентов!")
    except Exception as e:
        print(f"⚠️ [SpeedTest] Ошибка перезаливки на Drive: {e}")

if __name__ == "__main__":
    import sys
    if "--speed-only" in sys.argv:
        run_background_speed_filter(min_mbps=25.0)
    else:
        _t_all_run = _time.monotonic()
        asyncio.run(main())
        print("⏱ [Этап 4/4] Запуск проверки скорости (SpeedTest) и обновление подписок...", flush=True)
        _t_st = _time.monotonic()
        try:
            run_background_speed_filter(min_mbps=25.0)
            print(f"⏱ Время SpeedTest: {_fmt_dur(_time.monotonic() - _t_st)} | Общее время: {_fmt_dur(_time.monotonic() - _t_all_run)}", flush=True)
        except Exception as _se:
            print(f"⚠️ Ошибка SpeedTest: {_se}", flush=True)
