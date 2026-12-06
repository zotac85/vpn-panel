import base64, ipaddress, json, logging, os, random, socket, struct, threading, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger("tm_filter")
CACHE_PATH = os.environ.get("TM_FILTER_CACHE", "/root/vpn-subscription/tm_filter_cache.json")
SNI_TTL, IP_TTL = 6 * 3600, 12 * 3600

CALIBRATION_BLOCKED = ["www.youtube.com", "www.instagram.com", "www.facebook.com", "twitter.com"]
CONTROL_SNIS = ["www.google.com", "ya.ru", "vk.com"]
FALLBACK_TM_PREFIXES = [
    "95.85.96.0/19", "95.85.128.0/19", "217.174.224.0/20",
    "185.246.72.0/22", "93.171.220.0/22", "178.170.128.0/18"
]
PROBE_PORT, PROBE_WAIT, PROBE_ATTEMPTS = 443, 1.2, 2

def _is_ip(s):
    try:
        ipaddress.ip_address(s)
        return True
    except (ValueError, TypeError):
        return False

def _b64decode(s):
    s = s.strip() + "=" * (-len(s.strip()) % 4)
    try: return base64.urlsafe_b64decode(s.encode()).decode("utf-8", "ignore")
    except Exception: return base64.b64decode(s.encode()).decode("utf-8", "ignore")

def _is_valid_tm_ss(key):
    try:
        raw = key[len("ss://"):].split("#", 1)[0]
        if "plugin=" in raw.lower():
            return True
        userinfo = raw.split("@", 1)[0]
        if ":" in userinfo:
            method = userinfo.split(":", 1)[0].lower()
        else:
            dec = _b64decode(userinfo)
            method = dec.split(":", 1)[0].lower() if ":" in dec else ""
        return method.startswith("2022-blake3-")
    except Exception:
        return False

ALLOWED_TM_PORTS = set(range(1, 65536))
BAD_TLDS = (".ir", ".by", ".cn")
BAD_PUBLIC_HOSTS = (
    "ferrin.uk", "mother-earth.fyi", "bankai.party", "fastestrelay.com",
    "telegram--", "marambashi", "@nufilter",
    "h1clayd.click", "cda0862a-0f87-4be9-8ed8-1d0c9e382839",
    "trycloudflare.com", ".pages.dev", "sni=www.cloudflare.com",
    "sni=yahoo.com", "fp=unsafe",
    "0ab6c98dae3b48e8b9c4a776b6c9c19a", "sky-vault.top",
    "keno.su", "yingdigame.com", "v2less.site", "learnpodedu.com",
    "9a597d68-6688-4046-bf24-a5a541e115e0", "6fi4vm9wlqegvjycvldqlz1jokrzzhtfgl9eqtbn6hu",
    "03786aa4-21a5-4e7c-83d6-873aafc41217", "neverspy.tech",
    "56b7fb67-aae8-435d-9fb1-545dcfb2fb7e", "bestsellers1.site",
    "352a250d-080b-47b5-b7db-f9f8fa31c551", "cdnjs.com",
    "lucheeebezlimitnoekino.stream", "koteika3528.dev", "gorobsub.com",
    "574ck.xyz", "kadrhub.tech", "russianpiwo.fun", "check-looks.space",
    "sync.2ml.bid", "xn--p1ai", "sni=www.apple.com", "tagderdeutscheneinheit.de", "kuruish.org", "8yo3anwefuugs1lrkxecqa1fehxlwfv2ppqmcbazo5y0", "mjAyMi1ibGFrZTMtY2hhY2hhMjAtcG9seTEzMDU6OHlPM0FOV2VmdXVHczFsUktYRUNRQTFGRWh4bFdGVjJwcFFNY0JhWm81WT0".lower()
)

CLEAN_TM_CDN_ENDPOINTS = [
    "leonardo.ai",
    "copilot.microsoft.com",
    "104.16.12.3",
    "104.16.13.3",
    "104.18.22.222",
    "104.18.23.222",
]
CLEAN_TM_CDN_SET = {x.lower() for x in CLEAN_TM_CDN_ENDPOINTS}

CF_RANGES = [
    ipaddress.ip_network(x) for x in (
        "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
        "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
        "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
        "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22"
    )
]

def _rewrite_cf_cdn_key(key, info, ip_str):
    if info["scheme"] not in ("vless", "trojan"): return key, False
    k_low = key.lower()
    if "security=tls" not in k_low: return key, False
    if not any(t in k_low for t in ("type=ws", "type=xhttp")): return key, False
    if ip_str in CLEAN_TM_CDN_SET or (info["host"] or "").lower() in CLEAN_TM_CDN_SET:
        return key, True
    try:
        ip_obj = ipaddress.ip_address(ip_str)
        if any(ip_obj in net for net in CF_RANGES):
            clean_target = random.choice(CLEAN_TM_CDN_ENDPOINTS)
            head, sep, tail = key.partition("@")
            if sep and ":" in tail:
                hp, q_sep, rest = tail.partition("?")
                _, _, port = hp.rpartition(":")
                new_key = f"{head}@{clean_target}:{port}{q_sep}{rest}"
                return new_key, True
    except Exception:
        pass
    return key, False

def parse_key(key):
    key = key.strip()
    info = {"scheme": "", "host": None, "port": None, "sni": None}
    if "://" not in key: return info
    scheme = key.split("://", 1)[0].lower()
    info["scheme"] = scheme
    try:
        if scheme == "vmess":
            d = json.loads(_b64decode(key[len("vmess://"):].split("#", 1)[0]))
            info["host"], info["port"] = d.get("add"), int(d.get("port") or 0) or None
            if str(d.get("tls", "")).lower() in ("tls", "reality"):
                sni = d.get("sni") or d.get("host") or info["host"]
                info["sni"] = sni.strip() if sni and not _is_ip(sni.strip()) else None
        elif scheme in ("vless", "trojan"):
            u = urlsplit(key)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            info["host"], info["port"] = u.hostname, u.port
            security = q.get("security", "").lower() or ("tls" if scheme == "trojan" else "")
            if security in ("tls", "reality", "xtls"):
                sni = q.get("sni") or q.get("peer") or q.get("serverName") or info["host"]
                info["sni"] = sni.strip() if sni and not _is_ip(sni.strip()) else None
        elif scheme in ("hy2", "hysteria2", "hysteria", "tuic"):
            u = urlsplit(key)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            info["host"], info["port"] = u.hostname, u.port
            sni = q.get("sni") or info["host"]
            info["sni"] = sni.strip() if sni and not _is_ip(sni.strip()) else None
        elif scheme == "ss":
            u = urlsplit(key)
            if "@" in u.netloc and u.hostname: info["host"], info["port"] = u.hostname, u.port
            else:
                dec = _b64decode(key[len("ss://"):].split("#", 1)[0])
                if "@" in dec:
                    h, _, p = dec.rsplit("@", 1)[1].rpartition(":")
                    info["host"], info["port"] = h, int(p) if p.isdigit() else None
    except Exception: pass
    return info

def resolve_ip(host):
    if not host: return None
    if _is_ip(host): return host
    try: return socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    except OSError: return None

class Geo:
    def __init__(self, path=None):
        self.reader = None
        for p in [path, os.environ.get("TM_GEOIP_DB"), "/usr/share/GeoIP/GeoLite2-Country.mmdb", "/var/lib/GeoIP/GeoLite2-Country.mmdb", "/root/vpn-subscription/GeoLite2-Country.mmdb"]:
            if p and os.path.exists(p):
                try:
                    import maxminddb
                    self.reader = maxminddb.open_database(p)
                    break
                except Exception: pass
    def country(self, ip):
        if not self.reader or not ip: return None
        try:
            rec = self.reader.get(ip) or {}
            return (rec.get("country") or rec.get("registered_country") or {}).get("iso_code")
        except Exception: return None
    def networks(self, cc):
        out = []
        if not self.reader: return out
        try:
            for net, rec in self.reader:
                c = (rec.get("country") or rec.get("registered_country") or {}).get("iso_code")
                if c == cc and net.version == 4: out.append(str(net))
        except Exception: pass
        return out

def _checksum(data):
    if len(data) % 2: data += b"\x00"
    s = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    s = (s >> 16) + (s & 0xFFFF)
    return ~(s + (s >> 16)) & 0xFFFF

def build_client_hello(sni):
    def ext(t, b): return struct.pack("!HH", t, len(b)) + b
    try: host = sni.encode("idna")
    except UnicodeError: host = sni.encode("ascii", "ignore")
    sn = struct.pack("!BH", 0, len(host)) + host
    exts = (ext(0, struct.pack("!H", len(sn)) + sn) +
            ext(10, struct.pack("!H3H", 6, 0x001D, 0x0017, 0x0018)) +
            ext(11, b"\x01\x00") +
            ext(13, struct.pack("!H8H", 16, 0x0403, 0x0804, 0x0401, 0x0503, 0x0805, 0x0501, 0x0806, 0x0601)) +
            ext(16, struct.pack("!H", 12) + b"\x02h2\x08http/1.1") +
            ext(43, b"\x04" + struct.pack("!2H", 0x0304, 0x0303)) +
            ext(51, struct.pack("!HH", 36, 0x001D) + struct.pack("!H", 32) + os.urandom(32)))
    ciphers = struct.pack("!7H", 0x1301, 0x1302, 0x1303, 0xC02B, 0xC02F, 0xCCA9, 0xCCA8)
    body = struct.pack("!H", 0x0303) + os.urandom(32) + b"\x20" + os.urandom(32) + struct.pack("!H", len(ciphers)) + ciphers + b"\x01\x00" + struct.pack("!H", len(extensions := exts)) + extensions
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + struct.pack("!H", len(hs)) + hs

def build_tcp_packet(src, dst, sport, dport, seq, ack, payload, flags=0x18):
    def tcp(csum): return struct.pack("!HHLLBBHHH", sport, dport, seq, ack, 5 << 4, flags, 64240, csum, 0)
    pseudo = socket.inet_aton(src) + socket.inet_aton(dst) + struct.pack("!BBH", 0, 6, 20 + len(payload))
    th = tcp(_checksum(pseudo + tcp(0) + payload))
    total = 20 + len(th) + len(payload)
    def iph(csum): return struct.pack("!BBHHHBBH4s4s", 0x45, 0, total, random.randint(0, 65535), 0x4000, 64, 6, csum, socket.inet_aton(src), socket.inet_aton(dst))
    return iph(_checksum(iph(0))) + th + payload

def _local_ip_for(dst):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((dst, 9))
        return s.getsockname()[0]
    finally: s.close()

class Prober:
    def __init__(self, wait=PROBE_WAIT, attempts=PROBE_ATTEMPTS):
        if os.name != "posix" or os.geteuid() != 0: raise PermissionError("нужен root")
        self.wait, self.attempts = wait, attempts
        self.tx = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_RAW)
        self.rx = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_TCP)
        self.rx.settimeout(0.5)
        self.events, self.lock, self.running, self.used_ports = {}, threading.Lock(), True, set()
        threading.Thread(target=self._sniff, daemon=True).start()
    def _sniff(self):
        while self.running:
            try: data, _ = self.rx.recvfrom(65535)
            except (socket.timeout, OSError): continue
            ihl = (data[0] & 0x0F) * 4
            if len(data) >= ihl + 14 and (data[ihl + 13] & 0x04):
                with self.lock: self.events[(socket.inet_ntoa(data[12:16]), struct.unpack("!H", data[ihl + 2:ihl + 4])[0])] = time.time()
    def _port(self):
        with self.lock:
            while True:
                p = random.randint(20000, 60000)
                if p not in self.used_ports: self.used_ports.add(p); return p
    def probe(self, ip, sni):
        ch = build_client_hello(sni)
        try: src = _local_ip_for(ip)
        except OSError: return False
        for _ in range(self.attempts):
            sport = self._port()
            pkt = build_tcp_packet(src, ip, sport, PROBE_PORT, random.getrandbits(32), random.getrandbits(32), ch, flags=0x18)
            try: self.tx.sendto(pkt, (ip, 0))
            except OSError: return False
            deadline = time.time() + self.wait
            while time.time() < deadline:
                with self.lock:
                    if (ip, sport) in self.events:
                        del self.events[(ip, sport)]; self.used_ports.discard(sport); return True
                time.sleep(0.04)
            with self.lock: self.used_ports.discard(sport)
        return False
    def close(self):
        self.running = False
        for s in (self.tx, self.rx):
            try: s.close()
            except OSError: pass

def find_sensitive_ips(prober, candidates, need=3, workers=12):
    def check(ip):
        if any(prober.probe(ip, c) for c in CONTROL_SNIS): return None
        for d in CALIBRATION_BLOCKED:
            if prober.probe(ip, d): return ip
        return None
    good = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for ip in ex.map(check, candidates):
            if ip:
                good.append(ip)
                if len(good) >= need: break
    return good

def sample_candidates(networks, per_net=15, cap=800):
    nets = list(networks); random.shuffle(nets); out = []
    for n in nets:
        net = ipaddress.ip_network(n)
        if net.num_addresses < 8: continue
        for _ in range(per_net): out.append(str(net[random.randint(1, net.num_addresses - 2)]))
        if len(out) >= cap: break
    return out

def _load_cache(path):
    try:
        with open(path) as f: return json.load(f)
    except Exception: return {"ips": {"ts": 0, "list": []}, "sni": {}}

def _save_cache(path, cache):
    try:
        with open(path + ".tmp", "w") as f: json.dump(cache, f)
        os.replace(path + ".tmp", path)
    except Exception: pass


def load_db_filter_rules(db_path="/root/vpn-subscription/subscriptions.db"):
    rules = {"geo_deny": set(), "prio_prefix": [], "protocol": set(), "has_db": False}
    try:
        import sqlite3
        conn = sqlite3.connect(db_path, timeout=10.0)
        rows = conn.execute("SELECT category, value FROM filter_rules WHERE enabled = 1").fetchall()
        conn.close()
        if rows:
            rules["has_db"] = True
            for cat, val in rows:
                v = str(val).strip()
                if not v: continue
                if cat == "geo_deny":
                    rules["geo_deny"].add(v.upper())
                elif cat == "prio_prefix":
                    rules["prio_prefix"].append(v)
                elif cat == "protocol":
                    rules["protocol"].add(v.lower())
    except Exception:
        pass
    return rules

def filter_keys(keys, country_fn=None, geo=None, geo_deny=("BY", "CN", "IR"), geo_allow=None, sni_check=False, cache_path=CACHE_PATH, workers=12, prober=None):
    db_rules = load_db_filter_rules()
    if db_rules["has_db"] and db_rules["geo_deny"]:
        geo_deny = db_rules["geo_deny"]
    allowed_protos = db_rules["protocol"] if (db_rules["has_db"] and db_rules["protocol"]) else {"vless", "hy2", "hysteria2", "ss2022", "vmess", "trojan"}
    geo_deny, geo_allow = {c.upper() for c in geo_deny}, ({c.upper() for c in geo_allow} if geo_allow else None)
    geo = geo or Geo(); country = country_fn or geo.country
    stats = {"total": len(keys), "proto_dropped": 0, "cf_dropped": 0, "geo_dropped": 0, "sni_dropped": 0, "sni_checked": 0, "sni_skipped_reason": None, "dropped": []}
    parsed = [(k, parse_key(k)) for k in keys]
    hosts = {i["host"] for _, i in parsed if i["host"]}
    with ThreadPoolExecutor(max_workers=workers) as ex: ip_of = dict(zip(hosts, ex.map(resolve_ip, hosts)))
    after_geo = []
    for k, i in parsed:
        if not i["host"] or not i["port"]: continue
        sch_norm = "hy2" if i["scheme"] in ("hy2", "hysteria2") else ("ss2022" if i["scheme"] == "ss" else i["scheme"])
        if sch_norm not in allowed_protos:
            stats["proto_dropped"] += 1; continue
        if i["scheme"] not in ("hy2", "hysteria2", "hysteria", "tuic") and int(i["port"]) not in ALLOWED_TM_PORTS:
            stats["proto_dropped"] += 1; continue
        h_low = (i["host"] or "").lower()
        s_low = (i["sni"] or "").lower()
        k_low = k.lower()
        if any(h_low.endswith(t) or s_low.endswith(t) for t in BAD_TLDS):
            stats["geo_dropped"] += 1; continue
        pass  # BAD_PUBLIC_HOSTS disabled; managed via DB blacklist
        # Ключи без SNI разрешены
        if i["scheme"] == "hysteria":
            stats["proto_dropped"] += 1; continue
        # hy2/tuic без SNI разрешены
        if i["scheme"] == "ss" and not _is_valid_tm_ss(k):
            stats["proto_dropped"] += 1; continue
        if i["scheme"] == "ss" and not _is_valid_tm_ss(k):
            stats["proto_dropped"] += 1
            continue
        ip_str = ip_of.get(i["host"])
        if not ip_str:
            stats["geo_dropped"] += 1
            continue
        cc = country(ip_str)
        if (cc in geo_deny) or (geo_allow is not None and cc not in geo_allow):
            stats["geo_dropped"] += 1
            continue
        is_cdn = ip_str in CLEAN_TM_CDN_SET or (i["host"] or "").lower() in CLEAN_TM_CDN_SET
        i["resolved_ip"] = ip_str
        i["is_clean_cdn"] = is_cdn
        after_geo.append((k, i))
    kept = after_geo
    # Собираем все значения из поля сервер (host + его IP) и SNI для проверки через ТМ-DPI
    targets = set()
    for _, i in after_geo:
        if i["host"] and not _is_ip(i["host"]): targets.add(i["host"].strip().lower())
        if i["sni"] and not _is_ip(i["sni"]): targets.add(i["sni"].strip().lower())
    targets_list = sorted(targets)
    if sni_check and targets_list:
        own_prober = False
        try:
            cache, now = _load_cache(cache_path), time.time()
            if prober is None: prober, own_prober = Prober(), True
            ips = cache["ips"]["list"] if now - cache["ips"]["ts"] < IP_TTL else []
            if not ips:
                priority = ["217.174.224.0/20", "95.85.96.0/19", "95.85.128.0/19", "185.246.72.0/22"]
                other = [n for n in (geo.networks("TM") or []) if n not in priority]
                cands = ["217.174.229.235"] + sample_candidates(priority, per_net=40, cap=400) + sample_candidates(other, per_net=10, cap=400)
                ips = find_sensitive_ips(prober, cands, need=3, workers=20)
                cache["ips"] = {"ts": now, "list": ips}
            if not ips:
                stats["sni_skipped_reason"] = "не найдено чувствительных IP в ТМ"
            else:
                todo = [t for t in targets_list if t not in cache["sni"] or now - cache["sni"][t]["ts"] > SNI_TTL]
                need_hits = 2 if len(ips) >= 2 else 1
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    for t, blocked in ex.map(lambda t: (t, sum(1 for ip in ips[:4] if prober.probe(ip, t)) >= need_hits), todo):
                        cache["sni"][t] = {"ts": now, "blocked": blocked}
                blocked_set = {t for t in targets_list if cache["sni"].get(t, {}).get("blocked")}
                stats["sni_checked"] = len(targets_list)
                kept = []
                for k, i in after_geo:
                    h = (i["host"] or "").strip().lower()
                    rip = i.get("resolved_ip", "")
                    s = (i["sni"] or "").strip().lower()
                    if h in blocked_set or rip in blocked_set or s in blocked_set:
                        stats["sni_dropped"] += 1
                    else:
                        kept.append((k, i))
            _save_cache(cache_path, cache)
        except Exception as e:
            stats["sni_skipped_reason"] = str(e)
        finally:
            if own_prober and prober: prober.close()
        if stats["sni_skipped_reason"]:
            print(f"⚠️ SNI-проверка пропущена: {stats['sni_skipped_reason']}")
    prio_prefixes = ("46.17.", "48.102.", "191.217.", "196.245.", "194.85.", "80.47.", "82.40.", "209.50.", "166.0.", "43.108.", "34.80.", "109.248.", "205.186.", "8.208.", "8.209.", "8.211.", "47.81.", "47.84.", "47.85.", "2.59.", "171.22.", "216.73.", "45.136.", "27.124.", "192.99.", "185.81.", "169.197.", "145.223.", "199.232.", "151.101.", "193.233.", "47.250.", "47.254.", "147.139.", "94.183.", "48.102.", "5.104.", "195.15.", "193.106.", "193.111.", "193.163.", "166.0.", "103.119.", "189.24.", "45.88.", "66.163.", "45.43.", "156.245.", "194.76.", "191.217.", "84.235.", "196.245.", "103.252.")
    if db_rules["has_db"] and db_rules["prio_prefix"]:
        prio_prefixes = tuple(db_rules["prio_prefix"])
    def _tm_is_prio(meta_d):
        rip = (meta_d.get("resolved_ip") or "").strip().lower()
        hst = (meta_d.get("host") or "").strip().lower()
        sni = (meta_d.get("sni") or "").strip().lower()
        for px in prio_prefixes:
            p = px.strip().lower()
            if not p:
                continue
            if any(ch.isdigit() for ch in p.split(".")[0]):
                if rip.startswith(p) or hst.startswith(p):
                    return True
            else:
                if hst == p or hst.endswith("." + p) or sni == p or sni.endswith("." + p):
                    return True
        return False
    kept.sort(key=lambda item: 0 if item[1].get("is_clean_cdn") else (1 if _tm_is_prio(item[1]) else 2))
    return [k for k, _ in kept], stats
