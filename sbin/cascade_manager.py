import html
#!/usr/bin/env python3
import base64, json, os, re, sqlite3, subprocess, sys

CFG_PATH = "/etc/UDPCustom/cascade_config.json"
DB_PATH = "/etc/UDPCustom/vpn.db"
SSH_KEY = "/root/.ssh/id_ed25519"
DEFAULT_CFG = {"sub_url": "", "top_n": 30, "enabled_nodes": ["178.83.122.217"]}

def load_cfg():
    if os.path.exists(CFG_PATH):
        try:
            d = json.load(open(CFG_PATH, "r", encoding="utf-8"))
            for k, v in DEFAULT_CFG.items():
                d.setdefault(k, v)
            return d
        except Exception:
            pass
    return dict(DEFAULT_CFG)

def save_cfg(cfg):
    os.makedirs(os.path.dirname(CFG_PATH), exist_ok=True)
    json.dump(cfg, open(CFG_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

def get_nodes(include_master=True):
    if not os.path.exists(DB_PATH):
        return []
    db = sqlite3.connect(DB_PATH)
    rows = db.execute("SELECT id, name, host, ip, ssh_port, is_master, status FROM nodes ORDER BY is_master DESC, id").fetchall()
    return [
        {"id": r[0], "name": r[1], "host": r[2], "ip": r[3], "ssh_port": r[4] or 22, "is_master": r[5], "status": r[6] or "unknown"}
        for r in rows if include_master or r[5] != 1
    ]

def ssh_run(ip, port, cmd, timeout=45):
    if ip in ("31.76.27.54", "127.0.0.1", "localhost"):
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + "\n" + p.stderr).strip()
    full = ["ssh", "-i", SSH_KEY, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=7", "-p", str(port), f"root@{ip}", cmd]
    p = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + "\n" + p.stderr).strip()

REMOTE_SYNC = '''#!/usr/bin/env python3
import base64, json, os, socket, subprocess, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

SUB_URL = __SUB_URL__
TOP_N = __TOP_N__
XRAY_CFG = "/usr/local/etc/xray/config.json"

def local_ips():
    ips = {"127.0.0.1", "0.0.0.0"}
    try:
        ips.update(subprocess.check_output(["hostname", "-I"], text=True).split())
    except Exception:
        pass
    return ips

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "v2rayNG/1.9.5"})
    raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", errors="ignore").strip()
    if "vless://" not in raw:
        try:
            raw = base64.b64decode(raw + "=" * ((4 - len(raw) % 4) % 4)).decode("utf-8", errors="ignore")
        except Exception:
            pass
    return [l.strip() for l in raw.splitlines() if l.strip().startswith("vless://")]

def parse(uri):
    try:
        u = urllib.parse.urlsplit(uri)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.scheme != "vless" or not u.username or not u.hostname or q.get("security") != "reality":
            return None
        if q.get("type", "tcp") not in ("tcp", "raw"):
            return None
        return {"uuid": u.username, "host": u.hostname, "port": u.port or 443, "sni": q.get("sni", ""), "pbk": q.get("pbk", ""), "sid": q.get("sid", ""), "fp": q.get("fp", "chrome"), "flow": q.get("flow", ""), "spx": q.get("spx", "/")}
    except Exception:
        return None

def probe(n):
    t0 = time.time()
    try:
        with socket.create_connection((n["host"], n["port"]), timeout=2.5):
            return (int((time.time() - t0) * 1000), n)
    except Exception:
        return None

def main():
    if not SUB_URL:
        return 1
    loc, parsed, seen = local_ips(), [], set()
    for ln in fetch(SUB_URL):
        p = parse(ln)
        if p and p["host"] not in loc and (p["host"], p["port"], p["uuid"]) not in seen:
            seen.add((p["host"], p["port"], p["uuid"]))
            parsed.append(p)
    with ThreadPoolExecutor(max_workers=24) as ex:
        _all_ok = sorted([r for r in ex.map(probe, parsed) if r], key=lambda x: x[0])
        _node_cc = {
            "31.76.27.54": "DE",
            "144.31.28.219": "FI",
            "217.60.98.158": "NL",
            "31.77.59.118": "PL",
            "178.83.122.217": "GB",
        }
        _my_ips = sorted(local_ips() - {"127.0.0.1", "0.0.0.0"})
        _cur_ip = next((x for x in _my_ips if x in _node_cc), (_my_ips[0] if _my_ips else ""))
        _target_cc = _node_cc.get(_cur_ip, "")

        # Определяем реальный countryCode по GeoIP с локальным кэшем
        _cache_p = "/var/tmp/cascade_geoip.json"
        try:
            _gcache = json.load(open(_cache_p, "r", encoding="utf-8"))
        except Exception:
            _gcache = {}

        _resolved = {}
        for _, item in _all_ok:
            h = item["host"]
            if h not in _resolved:
                try:
                    _resolved[h] = socket.gethostbyname(h)
                except Exception:
                    _resolved[h] = h

        _need = [ip for ip in set(_resolved.values()) if ip not in _gcache]
        for i in range(0, len(_need), 90):
            _chunk = _need[i:i+90]
            try:
                _req = urllib.request.Request(
                    "http://ip-api.com/batch?fields=query,countryCode",
                    data=json.dumps(_chunk).encode("utf-8"),
                    headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
                )
                _resp = json.loads(urllib.request.urlopen(_req, timeout=8).read().decode("utf-8"))
                for row in _resp:
                    if row.get("query") and row.get("countryCode"):
                        _gcache[row["query"]] = row["countryCode"]
            except Exception:
                pass
        try:
            json.dump(_gcache, open(_cache_p, "w", encoding="utf-8"))
        except Exception:
            pass

        _local_match = [r for r in _all_ok if _target_cc and _gcache.get(_resolved.get(r[1]["host"], "")) == _target_cc]
        _rest = [r for r in _all_ok if r not in _local_match][:max(TOP_N * 3, 60)]
        if len(_rest) > TOP_N:
            import hashlib
            _seed = int(hashlib.md5((_cur_ip or "node").encode()).hexdigest(), 16)
            _step = max(1, len(_rest) // 5)
            _off = (_seed % 5) * _step
            _rest = _rest[_off:] + _rest[:_off]
        res = _local_match[:TOP_N] if _local_match else _rest[:TOP_N]
    if not res:
        print("ERR: нет рабочих узлов")
        return 1
    cfg = json.load(open(XRAY_CFG, "r", encoding="utf-8"))
    base_in = []
    for x in cfg.get("inbounds", []):
        if x.get("tag") == "tproxy-ssh-in":
            continue
        if x.get("protocol") == "trojan" and not x.get("tag"):
            x["tag"] = "trojan-ws-in"
        base_in.append(x)
    cfg["inbounds"] = base_in + [{"tag": "tproxy-ssh-in", "listen": "127.0.0.1", "port": 12345, "protocol": "dokodemo-door", "settings": {"network": "tcp,udp", "followRedirect": True}, "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]}, "streamSettings": {"sockopt": {"tproxy": "tproxy"}}}]
    base_out = [o for o in cfg.get("outbounds", []) if not str(o.get("tag", "")).startswith("gd-")]
    if not any(o.get("tag") == "direct" for o in base_out):
        base_out.insert(0, {"tag": "direct", "protocol": "freedom", "settings": {}})
    gd_outs = []
    for i, (ms, n) in enumerate(res, 1):
        usr = {"id": n["uuid"], "encryption": "none"}
        if n["flow"]:
            usr["flow"] = n["flow"]
        gd_outs.append({"tag": f"gd-{i}", "protocol": "vless", "settings": {"vnext": [{"address": n["host"], "port": n["port"], "users": [usr]}]}, "streamSettings": {"network": "tcp", "security": "reality", "realitySettings": {"serverName": n["sni"], "fingerprint": n["fp"] or "chrome", "publicKey": n["pbk"], "shortId": n["sid"], "spiderX": n["spx"] or "/"}}})
    cfg["outbounds"] = base_out + gd_outs
    cfg["observatory"] = {"subjectSelector": ["gd-"], "probeURL": "https://www.gstatic.com/generate_204", "probeInterval": "30s", "enableConcurrency": True}
    rt = cfg.setdefault("routing", {})
    rt["domainStrategy"] = "AsIs"
    rt["balancers"] = [{"tag": "auto-gd", "selector": ["gd-"], "strategy": {"type": "leastLoad"}}]
    rules = [r for r in rt.get("rules", []) if r.get("balancerTag") != "auto-gd"]
    rules.insert(0, {"type": "field", "inboundTag": ["tproxy-ssh-in", "trojan-ws-in"], "balancerTag": "auto-gd"})
    rt["rules"] = rules
    tmp = "/usr/local/etc/xray/config.test.json"
    json.dump(cfg, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    r_t = subprocess.run(["xray", "run", "-test", "-c", tmp], capture_output=True, text=True)
    if r_t.returncode != 0: raise RuntimeError((r_t.stderr or r_t.stdout)[-400:])
    os.replace(tmp, XRAY_CFG)
    subprocess.run(["systemctl", "restart", "xray"], check=True)
    print(f"OK: активных в балансировщике = {len(res)}, лучший пинг = {res[0][0]} мс")
    return 0

if __name__ == "__main__":
    sys.exit(main())
'''

FW_SH = '''#!/bin/bash
set -e
modprobe xt_TPROXY 2>/dev/null || true
modprobe nf_tproxy_ipv4 2>/dev/null || true
sysctl -w net.ipv4.conf.all.route_localnet=1 net.ipv4.conf.all.rp_filter=0 net.ipv4.conf.default.rp_filter=0 >/dev/null
ip rule del fwmark 1 lookup 100 2>/dev/null || true
ip route del local 0.0.0.0/0 dev lo table 100 2>/dev/null || true
ip rule add fwmark 1 lookup 100
ip route add local 0.0.0.0/0 dev lo table 100
iptables -t mangle -F OUTPUT 2>/dev/null || true
iptables -t mangle -F PREROUTING 2>/dev/null || true
for net in 0.0.0.0/8 10.0.0.0/8 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 224.0.0.0/4 240.0.0.0/4; do
    iptables -t mangle -A OUTPUT -d "$net" -j RETURN
    iptables -t mangle -A PREROUTING -d "$net" -j RETURN
done
iptables -t mangle -A OUTPUT -p tcp -m owner --uid-owner 1000:60000 -j MARK --set-mark 1
iptables -t mangle -A OUTPUT -p udp -m owner --uid-owner 1000:60000 -j MARK --set-mark 1
iptables -t mangle -A PREROUTING -p tcp -m mark --mark 1 -j TPROXY --on-port 12345 --on-ip 127.0.0.1 --tproxy-mark 1
iptables -t mangle -A PREROUTING -p udp -m mark --mark 1 -j TPROXY --on-port 12345 --on-ip 127.0.0.1 --tproxy-mark 1
'''

UNIT = "[Unit]\nDescription=SSH WS TPROXY Cascade\nAfter=network-online.target xray.service\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/ssh-cascade-fw.sh\nRemainAfterExit=yes\n[Install]\nWantedBy=multi-user.target\n"

def enable_node(ip):
    cfg = load_cfg()
    if not cfg.get("sub_url", "").strip():
        return False, "❌ Не задана ссылка подписки."
    nodes = [n for n in get_nodes() if n["ip"] == ip]
    if not nodes:
        return False, f"❌ Нода {ip} не найдена в базе."
    node = nodes[0]
    b_sync = base64.b64encode(REMOTE_SYNC.replace("__SUB_URL__", json.dumps(cfg["sub_url"])).replace("__TOP_N__", str(cfg.get("top_n", 12))).encode()).decode()
    b_fw = base64.b64encode(FW_SH.encode()).decode()
    b_un = base64.b64encode(UNIT.encode()).decode()
    cmd = f"""set -e
echo '{b_sync}' | base64 -d > /usr/local/sbin/sync-gdrive-cascade.py && chmod +x /usr/local/sbin/sync-gdrive-cascade.py
echo '{b_fw}' | base64 -d > /usr/local/sbin/ssh-cascade-fw.sh && chmod +x /usr/local/sbin/ssh-cascade-fw.sh
echo '{b_un}' | base64 -d > /etc/systemd/system/ssh-cascade-fw.service
printf 'net.ipv4.conf.all.route_localnet=1\nnet.ipv4.conf.all.rp_filter=0\nnet.ipv4.conf.default.rp_filter=0\n' > /etc/sysctl.d/99-ssh-cascade.conf
sysctl -p /etc/sysctl.d/99-ssh-cascade.conf >/dev/null 2>&1 || true
systemctl daemon-reload && systemctl enable ssh-cascade-fw.service >/dev/null 2>&1
/usr/local/sbin/ssh-cascade-fw.sh
python3 /usr/local/sbin/sync-gdrive-cascade.py
(crontab -l 2>/dev/null | grep -v "sync-gdrive-cascade.py"; echo "0 */3 * * * /usr/bin/python3 /usr/local/sbin/sync-gdrive-cascade.py >/var/log/gdrive-cascade.log 2>&1") | crontab -
"""
    try:
        rc, out = ssh_run(ip, node["ssh_port"], cmd, timeout=90)
        if rc != 0:
            return False, f"❌ Ошибка на {node['name']} ({ip}):\n{out[-500:]}"
        if ip not in cfg["enabled_nodes"]:
            cfg["enabled_nodes"].append(ip)
            save_cfg(cfg)
        ok_ln = [l for l in out.splitlines() if "OK:" in l]
        # Считываем актуальный размер пула и доминирующую страну каскада с ноды
        try:
            _qb = base64.b64encode('import json\nfrom collections import Counter\nc = json.load(open(\'/usr/local/etc/xray/config.json\'))\ng = json.load(open(\'/var/tmp/cascade_geoip.json\'))\nips = [o[\'settings\'][\'vnext\'][0][\'address\'] for o in c.get(\'outbounds\', []) if str(o.get(\'tag\', \'\')).startswith(\'gd-\')]\ntop = Counter([g.get(i, \'?\') for i in ips if g.get(i)]).most_common(1)\nprint(f"{len(ips)}|{top[0][0] if top else \'auto\'}")\n'.encode()).decode()
            q_cmd = f"echo '{_qb}' | base64 -d | python3"
            rc_q, out_q = ssh_run(ip, node["ssh_port"], q_cmd, timeout=8)
            if rc_q == 0 and "|" in out_q:
                p_cnt, p_cc = out_q.splitlines()[-1].split("|", 1)
                cfg = load_cfg()
                sc = cfg.setdefault("status_cache", {})
                sc[ip] = {"pool": p_cnt, "active_out": p_cc}
                save_cfg(cfg)
        except Exception:
            pass
        return True, f"✅ <b>{node['name']}</b>: {ok_ln[-1] if ok_ln else 'Каскад включён'}"
    except Exception as e:
        return False, f"❌ Сбой SSH на {node['name']} ({ip}): {e}"

def disable_node(ip):
    cfg = load_cfg()
    nodes = [n for n in get_nodes() if n["ip"] == ip]
    if not nodes:
        return False, f"❌ Нода {ip} не найдена."
    node = nodes[0]
    cmd = r"""set -e
systemctl disable --now ssh-cascade-fw.service 2>/dev/null || true
iptables -t mangle -F OUTPUT 2>/dev/null || true
iptables -t mangle -F PREROUTING 2>/dev/null || true
ip rule del fwmark 1 lookup 100 2>/dev/null || true
ip route del local 0.0.0.0/0 dev lo table 100 2>/dev/null || true
crontab -l 2>/dev/null | grep -v "sync-gdrive-cascade.py" | crontab - || true
python3 -c '
import json, os, subprocess
p = "/usr/local/etc/xray/config.json"
if os.path.exists(p):
    c = json.load(open(p))
    c["inbounds"] = [x for x in c.get("inbounds", []) if x.get("tag") != "tproxy-ssh-in"]
    c["outbounds"] = [o for o in c.get("outbounds", []) if not str(o.get("tag", "")).startswith("gd-")]
    c.pop("observatory", None)
    rt = c.get("routing", {})
    rt["balancers"] = [b for b in rt.get("balancers", []) if b.get("tag") != "auto-gd"]
    rt["rules"] = [r for r in rt.get("rules", []) if r.get("balancerTag") != "auto-gd"]
    json.dump(c, open(p, "w"), ensure_ascii=False, indent=2)
    subprocess.run(["systemctl", "restart", "xray"], check=True)
'
"""
    try:
        rc, out = ssh_run(ip, node["ssh_port"], cmd, timeout=45)
        if ip in cfg["enabled_nodes"]:
            cfg["enabled_nodes"].remove(ip)
            save_cfg(cfg)
        return (True, f"⚪ <b>{node['name']} ({ip})</b>: каскад отключён.") if rc == 0 else (False, f"⚠️ Ошибка Xray: {out[-300:]}")
    except Exception as e:
        return False, f"❌ Сбой SSH на {node['name']} ({ip}): {e}"

def sync_all():
    cfg = load_cfg()
    targets = [n for n in get_nodes() if n["ip"] in set(cfg.get("enabled_nodes", []))]
    if not targets:
        return "ℹ️ Нет нод с включённым каскадом."
    return "\n".join(enable_node(n["ip"])[1] for n in targets)

def status_all(fast=True):
    cfg = load_cfg()
    enabled = set(cfg.get("enabled_nodes", []))
    cache = cfg.get("status_cache", {})
    nodes = get_nodes()
    if fast:
        res = []
        for n in nodes:
            ip = n["ip"]
            is_on = ip in enabled
            c_info = cache.get(ip, {})
            res.append({
                "id": n["id"], "name": n["name"], "ip": ip,
                "online": n["status"] == "online",
                "cascade": is_on,
                "pool": c_info.get("pool", str(cfg.get("top_n", 30)) if is_on else "0"),
                "active_out": c_info.get("active_out", "auto" if is_on else "—")
            })
        return cfg, res

    from concurrent.futures import ThreadPoolExecutor
    def _probe_one(n):
        ip, port = n["ip"], n["ssh_port"]
        is_on = ip in enabled
        pool, ext = ("12" if is_on else "0"), ("auto" if is_on else "—")
        if n["status"] == "online":
            try:
                cmd = r"""python3 -c 'import json, subprocess
a = subprocess.run("iptables -t mangle -S PREROUTING 2>/dev/null | grep -c 12345", shell=True, capture_output=True, text=True).stdout.strip() or "0"
try:
    cfg = json.load(open("/usr/local/etc/xray/config.json"))
    gds = [o for o in cfg.get("outbounds", []) if str(o.get("tag", "")).startswith("gd-")]
    c = str(len(gds))
    e = gds[0]["settings"]["vnext"][0]["address"] if gds else "-"
except Exception:
    c, e = "0", "-"
print(f"{a}|{c}|{e}")'"""
                rc, out = ssh_run(ip, port, cmd, timeout=5)
                if rc == 0 and "|" in out:
                    a, c, e = out.splitlines()[-1].split("|", 2)
                    is_on, pool, ext = int(a) > 0, c, e
            except Exception:
                pass
        return {"id": n["id"], "name": n["name"], "ip": ip, "online": n["status"] == "online", "cascade": is_on, "pool": pool, "active_out": ext}

    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(_probe_one, nodes))
    cfg["status_cache"] = {r["ip"]: {"pool": r["pool"], "active_out": r["active_out"]} for r in res}
    save_cfg(cfg)
    return cfg, res

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        c, rows = status_all()
        print(f"URL: {c.get('sub_url') or '(не задан)'}")
        for r in rows:
            print(f"{r['id']}|{r['name']}|{r['ip']}|{'ON' if r['cascade'] else 'OFF'}|{r['pool']}|{r['active_out']}")
    elif cmd == "enable" and len(sys.argv) > 2:
        ok, m = enable_node(sys.argv[2]); print(re.sub(r"<[^>]+>", "", m)); sys.exit(0 if ok else 1)
    elif cmd == "disable" and len(sys.argv) > 2:
        ok, m = disable_node(sys.argv[2]); print(re.sub(r"<[^>]+>", "", m)); sys.exit(0 if ok else 1)
    elif cmd == "set_url" and len(sys.argv) > 2:
        c = load_cfg(); c["sub_url"] = sys.argv[2].strip(); save_cfg(c); print("OK: URL сохранён")
    elif cmd == "sync":
        print(re.sub(r"<[^>]+>", "", sync_all()))
