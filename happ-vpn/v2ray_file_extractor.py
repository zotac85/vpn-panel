import os
import sys
import re
import json
import base64
import urllib.parse
import importlib.util
import hashlib
from Crypto.Cipher import AES
from Crypto.Protocol.KDF import PBKDF2
from Crypto.Util.Padding import unpad

if "/root/vpn-subscription" not in sys.path:
    sys.path.insert(0, "/root/vpn-subscription")
if "/root" not in sys.path:
    sys.path.insert(0, "/root")

_hc_spec = importlib.util.spec_from_file_location("HttpCustom", "/root/vpn-subscription/HttpCustom.py")
hc = importlib.util.module_from_spec(_hc_spec)
_hc_spec.loader.exec_module(hc)

NM_KEYS = [
    b"<n3t5yn4^n3tm0d>",
    b"_netsyna_netmod_",
    b"nicetrybuddygoon",
]
NM_PREFIXES = (
    "nm-vmess://", "nm-vless://", "nm-dns://",
    "nm-trojan://", "nm-ssh://", "nm-ssr://",
    "nm-ss://", "nm-xray-json://"
)
NM_LINK_RE = re.compile(r"nm-(?:vmess|vless|dns|trojan|ssh|ssr|ss|xray-json)://[^\s\"'<>]+", re.I)
URI_RE = re.compile(r"(?:vless|trojan|vmess|ss|ssr|hy2|hysteria2|tuic)://[^\s\"'<>]+", re.I)


def _nm_aes_decrypt_b64(b64_str):
    s = "".join(b64_str.strip().strip('"').strip("'").split())
    if not s:
        return ""
    s += "=" * (-len(s) % 4)
    ct = base64.b64decode(s)
    if len(ct) == 0 or len(ct) % AES.block_size != 0:
        return ""
    for key in NM_KEYS:
        try:
            pt = unpad(AES.new(key, AES.MODE_ECB).decrypt(ct), AES.block_size)
            return pt.decode("utf-8")
        except Exception:
            continue
    return ""


def outbounds_to_uris(outbounds, default_name="Imported"):
    uris = []
    if not isinstance(outbounds, list):
        return uris

    for ob in outbounds:
        if not isinstance(ob, dict):
            continue
        proto = (ob.get("protocol") or "").lower().strip()
        if proto not in ("vless", "vmess", "trojan", "hysteria", "hysteria2", "hy2", "shadowsocks", "ss"):
            continue

        sett = ob.get("settings") or {}
        st = ob.get("streamSettings") or {}
        net = (st.get("network") or "tcp").lower()
        sec = (st.get("security") or "none").lower()

        tls = st.get("tlsSettings") or {}
        real = st.get("realitySettings") or {}
        sec_obj = real if sec == "reality" else tls

        tag_name = ob.get("remark") or ob.get("name") or default_name or "Imported"
        rem = urllib.parse.quote(str(tag_name))

        if proto in ("hysteria", "hysteria2", "hy2"):
            hy_sett = st.get("hysteriaSettings") or sett
            ver = hy_sett.get("version") or sett.get("version") or 2
            if int(ver) != 2 and proto == "hysteria":
                continue
            addr = sett.get("address") or hy_sett.get("address")
            port = sett.get("port") or hy_sett.get("port")
            auth = hy_sett.get("auth") or sett.get("auth") or sett.get("password") or ""
            if not addr or not port:
                continue
            prm = {}
            sni = tls.get("serverName") or hy_sett.get("serverName")
            if sni:
                prm["sni"] = sni
            if tls.get("allowInsecure"):
                prm["insecure"] = "1"
            obfs = hy_sett.get("obfs") or {}
            if isinstance(obfs, dict) and obfs.get("type"):
                prm["obfs"] = obfs["type"]
                if obfs.get("password"):
                    prm["obfs-password"] = obfs["password"]
            q = urllib.parse.urlencode(prm)
            uris.append(f"hysteria2://{urllib.parse.quote(str(auth), safe='')}@{addr}:{port}" + (f"?{q}" if q else "") + f"#{rem}")
            continue

        prm = {"type": net, "security": sec}
        if sec_obj.get("serverName"):
            prm["sni"] = sec_obj["serverName"]
        if sec_obj.get("fingerprint"):
            prm["fp"] = sec_obj["fingerprint"]
        if sec_obj.get("publicKey"):
            prm["pbk"] = sec_obj["publicKey"]
        if sec_obj.get("shortId"):
            prm["sid"] = sec_obj["shortId"]
        if sec_obj.get("spiderX"):
            prm["spx"] = sec_obj["spiderX"]
        if tls.get("allowInsecure"):
            prm["allowInsecure"] = "1"
        alpn = tls.get("alpn")
        if isinstance(alpn, list) and alpn:
            prm["alpn"] = ",".join(str(x) for x in alpn)

        if net == "ws":
            ws = st.get("wsSettings") or {}
            if ws.get("path"):
                prm["path"] = ws["path"]
            host_h = (ws.get("headers") or {}).get("Host") or ws.get("host")
            if host_h:
                prm["host"] = host_h
        elif net == "grpc":
            grpc = st.get("grpcSettings") or {}
            if grpc.get("serviceName"):
                prm["serviceName"] = grpc["serviceName"]
            if grpc.get("authority"):
                prm["authority"] = grpc["authority"]
            if grpc.get("multiMode"):
                prm["mode"] = "multi"
        elif net in ("httpupgrade", "xhttp", "splithttp"):
            hu = st.get(f"{net}Settings") or st.get("httpupgradeSettings") or st.get("xhttpSettings") or {}
            if hu.get("path"):
                prm["path"] = hu["path"]
            if hu.get("host"):
                prm["host"] = hu["host"]
        elif net == "tcp":
            hdr = ((st.get("tcpSettings") or {}).get("header") or {})
            if hdr.get("type") == "http":
                prm["headerType"] = "http"
                req = hdr.get("request") or {}
                paths = req.get("path")
                if isinstance(paths, list) and paths:
                    prm["path"] = paths[0]
                hosts = (req.get("headers") or {}).get("Host")
                if isinstance(hosts, list) and hosts:
                    prm["host"] = hosts[0]

        if proto == "vless":
            if sett.get("address") and sett.get("id"):
                cp = dict(prm)
                if sett.get("flow"):
                    cp["flow"] = sett["flow"]
                if sett.get("encryption") and sett["encryption"] != "none":
                    cp["encryption"] = sett["encryption"]
                uris.append(f"vless://{sett['id']}@{sett['address']}:{sett['port']}?{urllib.parse.urlencode(cp)}#{rem}")
            for v in sett.get("vnext", []):
                for u in v.get("users", []):
                    cp = dict(prm)
                    if u.get("flow"):
                        cp["flow"] = u["flow"]
                    uris.append(f"vless://{u['id']}@{v['address']}:{v['port']}?{urllib.parse.urlencode(cp)}#{rem}")

        elif proto == "trojan":
            q = urllib.parse.urlencode(prm)
            if sett.get("address") and sett.get("password"):
                uris.append(f"trojan://{urllib.parse.quote(str(sett['password']), safe='')}@{sett['address']}:{sett['port']}?{q}#{rem}")
            for s in sett.get("servers", []):
                uris.append(f"trojan://{urllib.parse.quote(str(s['password']), safe='')}@{s['address']}:{s['port']}?{q}#{rem}")

        elif proto == "vmess":
            targets = []
            if sett.get("address") and sett.get("id"):
                targets.append((sett["address"], sett["port"], sett["id"], sett.get("alterId", 0), sett.get("security", "auto")))
            for v in sett.get("vnext", []):
                for u in v.get("users", []):
                    targets.append((v["address"], v["port"], u["id"], u.get("alterId", 0), u.get("security", "auto")))
            for addr, port, uid, aid, scy in targets:
                vm_obj = {
                    "v": "2",
                    "ps": str(tag_name),
                    "add": addr,
                    "port": str(port),
                    "id": uid,
                    "aid": str(aid),
                    "scy": scy,
                    "net": net,
                    "type": prm.get("headerType", "none"),
                    "host": prm.get("host", ""),
                    "path": prm.get("path", prm.get("serviceName", "")),
                    "tls": "tls" if sec == "tls" else "",
                    "sni": prm.get("sni", ""),
                    "alpn": prm.get("alpn", ""),
                    "fp": prm.get("fp", ""),
                }
                b64 = base64.b64encode(json.dumps(vm_obj, ensure_ascii=False).encode("utf-8")).decode("ascii")
                uris.append(f"vmess://{b64}")

        elif proto in ("shadowsocks", "ss"):
            targets = []
            if sett.get("address") and sett.get("password") and sett.get("method"):
                targets.append((sett["address"], sett["port"], sett["method"], sett["password"]))
            for s in sett.get("servers", []):
                if s.get("method") and s.get("password"):
                    targets.append((s["address"], s["port"], s["method"], s["password"]))
            for addr, port, method, pwd in targets:
                cred = base64.urlsafe_b64encode(f"{method}:{pwd}".encode("utf-8")).decode("ascii").rstrip("=")
                uris.append(f"ss://{cred}@{addr}:{port}#{rem}")

    return list(dict.fromkeys(uris))


def _nm_json_obj_to_uri(obj, proto_hint="", default_name="NetMod"):
    if not isinstance(obj, dict):
        return []
    if isinstance(obj.get("Common"), list):
        res = []
        for item in obj["Common"]:
            if not isinstance(item, dict):
                continue
            rem_name = item.get("Remark") or default_name
            alpn_val = item.get("Alpn")
            if isinstance(alpn_val, str) and alpn_val.strip():
                res.extend(parse_text_or_json(alpn_val, rem_name))
                continue
            elif isinstance(alpn_val, dict) and "outbounds" in alpn_val:
                res.extend(outbounds_to_uris(alpn_val["outbounds"], rem_name))
                continue

            # Прямой формат полей NetMod Syna (Hostname, Port, UserID/Password, TLSType, TransferProtocol...)
            c_proto = (item.get("Protocol") or "").lower().strip()
            c_host = item.get("Hostname") or item.get("Host") or item.get("Address")
            c_port = item.get("Port")
            c_uid_raw = str(item.get("UserID") or item.get("ID") or "").strip()
            c_pwd_raw = str(item.get("Password") or "").strip()
            if not c_proto and c_host and c_port and (c_uid_raw or c_pwd_raw):
                cand_id = c_uid_raw or c_pwd_raw
                if re.match(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", cand_id, re.I):
                    c_proto = "vmess" if int(item.get("AlterID") or 0) > 0 else "vless"
                else:
                    c_proto = "trojan"
            if c_proto in ("vless", "vmess", "trojan", "ss", "shadowsocks") and c_host and c_port:
                c_net = (item.get("TransferProtocol") or "").lower().strip()
                if not c_net:
                    c_net = "grpc" if str(item.get("FakeType") or "").lower() == "gun" else "tcp"
                c_sec = (item.get("TLSType") or "").lower().strip()
                if not c_sec:
                    c_sec = "reality" if item.get("PubKey") else ("tls" if item.get("SNI") or int(c_port) == 443 else "none")
                c_path = item.get("Path") or ""
                c_sni = item.get("SNI") or ""
                c_fp = item.get("FingerPrint") or ""
                c_pbk = item.get("PubKey") or ""
                c_sid = item.get("ShortId") or ""
                c_spx = item.get("SpiderX") or ""
                c_flow = item.get("Flow") or ""
                if c_flow.lower() == "none":
                    c_flow = ""
                c_uid = c_uid_raw or c_pwd_raw
                c_pwd = c_pwd_raw or c_uid_raw
                c_rem = urllib.parse.quote(str(rem_name))

                if c_proto == "vmess":
                    vm_obj = {
                        "v": "2",
                        "ps": str(rem_name),
                        "add": c_host,
                        "port": str(c_port),
                        "id": c_uid,
                        "aid": str(item.get("AlterID", 0)),
                        "scy": item.get("EncryptMethod") or "auto",
                        "net": c_net,
                        "type": item.get("FakeType") or "none",
                        "host": item.get("Host") if item.get("Hostname") else "",
                        "path": c_path,
                        "tls": "tls" if c_sec == "tls" else "",
                        "sni": c_sni,
                        "fp": c_fp,
                    }
                    b64 = base64.b64encode(json.dumps(vm_obj, ensure_ascii=False).encode("utf-8")).decode("ascii")
                    res.append(f"vmess://{b64}")
                elif c_proto in ("vless", "trojan"):
                    prm = {"type": c_net, "security": c_sec}
                    if c_sni:
                        prm["sni"] = c_sni
                    if c_fp:
                        prm["fp"] = c_fp
                    if c_pbk:
                        prm["pbk"] = c_pbk
                    if c_sid:
                        prm["sid"] = c_sid
                    if c_spx:
                        prm["spx"] = c_spx
                    if c_flow and c_proto == "vless":
                        prm["flow"] = c_flow
                    if c_net == "grpc" and c_path:
                        prm["serviceName"] = c_path
                    elif c_path:
                        prm["path"] = c_path
                    if item.get("Host") and item.get("Hostname"):
                        prm["host"] = item["Host"]
                    q = urllib.parse.urlencode(prm)
                    if c_proto == "vless" and c_uid:
                        res.append(f"vless://{c_uid}@{c_host}:{c_port}?{q}#{c_rem}")
                    elif c_proto == "trojan" and c_pwd:
                        res.append(f"trojan://{urllib.parse.quote(str(c_pwd), safe="")}@{c_host}:{c_port}?{q}#{c_rem}")
                elif c_proto in ("ss", "shadowsocks"):
                    method = item.get("EncryptMethod") or "aes-256-gcm"
                    if c_pwd:
                        cred = base64.urlsafe_b64encode(f"{method}:{c_pwd}".encode("utf-8")).decode("ascii").rstrip("=")
                        res.append(f"ss://{cred}@{c_host}:{c_port}#{c_rem}")
        return list(dict.fromkeys(res))

    if "outbounds" in obj:
        return outbounds_to_uris(obj["outbounds"], obj.get("remarks") or obj.get("ps") or default_name)

    rem_raw = obj.get("ps") or obj.get("remarks") or obj.get("name") or default_name
    rem = urllib.parse.quote(str(rem_raw))
    p = proto_hint.lower()

    if p == "vmess" or ("add" in obj and "id" in obj and "port" in obj):
        vm_obj = {
            "v": str(obj.get("v", "2")),
            "ps": str(rem_raw),
            "add": obj.get("add") or obj.get("address") or "",
            "port": str(obj.get("port", "")),
            "id": obj.get("id") or obj.get("uuid") or "",
            "aid": str(obj.get("aid", obj.get("alterId", 0))),
            "scy": obj.get("scy") or obj.get("security") or "auto",
            "net": obj.get("net") or obj.get("network") or "tcp",
            "type": obj.get("type") or "none",
            "host": obj.get("host") or "",
            "path": obj.get("path") or "",
            "tls": obj.get("tls") or "",
            "sni": obj.get("sni") or "",
            "alpn": obj.get("alpn") or "",
            "fp": obj.get("fp") or "",
        }
        if vm_obj["add"] and vm_obj["port"] and vm_obj["id"]:
            b64 = base64.b64encode(json.dumps(vm_obj, ensure_ascii=False).encode("utf-8")).decode("ascii")
            return [f"vmess://{b64}"]

    addr = obj.get("address") or obj.get("add") or obj.get("host") or obj.get("server")
    port = obj.get("port")
    if not addr or not port:
        return []

    net = (obj.get("net") or obj.get("network") or obj.get("type") or "tcp").lower()
    sec = (obj.get("security") or obj.get("tls") or "none").lower()
    if sec in ("1", "true"):
        sec = "tls"
    elif sec in ("0", "false", ""):
        sec = "none"

    prm = {"type": net, "security": sec}
    for src_k, dst_k in (("sni", "sni"), ("serverName", "sni"), ("fp", "fp"), ("fingerprint", "fp"),
                         ("pbk", "pbk"), ("publicKey", "pbk"), ("sid", "sid"), ("shortId", "sid"),
                         ("spx", "spx"), ("path", "path"), ("host", "host"), ("serviceName", "serviceName"),
                         ("alpn", "alpn"), ("flow", "flow")):
        if obj.get(src_k):
            prm[dst_k] = obj[src_k]

    uid = obj.get("id") or obj.get("uuid")
    pwd = obj.get("password") or obj.get("pass")
    method = obj.get("method") or obj.get("cipher")

    if p == "vless" or (uid and p != "trojan"):
        return [f"vless://{uid}@{addr}:{port}?{urllib.parse.urlencode(prm)}#{rem}"]
    if p == "trojan" or (pwd and not method):
        return [f"trojan://{urllib.parse.quote(str(pwd), safe='')}@{addr}:{port}?{urllib.parse.urlencode(prm)}#{rem}"]
    if p == "ss" or (pwd and method):
        cred = base64.urlsafe_b64encode(f"{method}:{pwd}".encode("utf-8")).decode("ascii").rstrip("=")
        return [f"ss://{cred}@{addr}:{port}#{rem}"]

    return []


def _parse_nm_outer_plaintext(pt, proto_hint=""):
    pt = pt.strip()
    if not pt:
        return []

    # 1. Прямые готовые ссылки внутри расшифровки
    found = URI_RE.findall(pt)
    if found:
        return list(dict.fromkeys(found))

    # 2. JSON (включая {"Common": [{"Alpn": "..."}]} и outbounds)
    try:
        clean = re.sub(r":\s*\$[A-Z0-9_]+", ": 0", pt)
        data = json.loads(clean)
        if isinstance(data, dict):
            res = _nm_json_obj_to_uri(data, proto_hint=proto_hint)
            if res:
                return res
        elif isinstance(data, list):
            res = []
            for item in data:
                if isinstance(item, dict):
                    res.extend(_nm_json_obj_to_uri(item, proto_hint=proto_hint))
            if res:
                return list(dict.fromkeys(res))
    except Exception:
        pass

    # 3. Двухслойный URI формата user@host:port?BASE64_ENCRYPTED_QUERY#tag
    rest = pt
    tag = "NetMod"
    if "#" in rest:
        rest, tag_raw = rest.rsplit("#", 1)
        if tag_raw:
            tag = urllib.parse.unquote(tag_raw)
    if "?" in rest:
        head_part, query_enc = rest.split("?", 1)
        inner_plain = _nm_aes_decrypt_b64(query_enc)
        if inner_plain:
            inner_uris = _parse_nm_outer_plaintext(inner_plain, proto_hint=proto_hint)
            if inner_uris:
                return inner_uris
            # Если во внутреннем query лежат параметры Xray/V2Ray (sni, path, host, net, id и т.д.)
            qs = urllib.parse.parse_qs(inner_plain)
            flat = {}
            for k, v in qs.items():
                val = urllib.parse.unquote(v[0])
                try:
                    parsed_v = json.loads(val)
                    if isinstance(parsed_v, dict):
                        res = _nm_json_obj_to_uri(parsed_v, proto_hint=proto_hint, default_name=tag)
                        if res:
                            return res
                except Exception:
                    pass
                flat[k] = val
            if "@" in head_part:
                creds, hp = head_part.rsplit("@", 1)
                if ":" in hp:
                    h, p = hp.rsplit(":", 1)
                    flat.setdefault("address", h)
                    flat.setdefault("port", p)
                    if ":" in creds:
                        u, pw = creds.split(":", 1)
                        flat.setdefault("id", u)
                        flat.setdefault("password", pw)
                    else:
                        flat.setdefault("id", creds)
                        flat.setdefault("password", creds)
                    flat.setdefault("remarks", tag)
                    res = _nm_json_obj_to_uri(flat, proto_hint=proto_hint, default_name=tag)
                    if res:
                        return res

    return []


def decrypt_netmod(raw_or_txt):
    txt = raw_or_txt.decode("utf-8", errors="ignore") if isinstance(raw_or_txt, bytes) else str(raw_or_txt)
    uris = []

    # 1. Ищем все nm-*:// ссылки в тексте
    links = NM_LINK_RE.findall(txt)
    for link in links:
        s = link.strip()
        proto_hint = ""
        for prefix in NM_PREFIXES:
            if s.lower().startswith(prefix):
                proto_hint = prefix[3:-3]
                s = s[len(prefix):]
                break
        if proto_hint in ("dns", "ssh"):
            continue
        pt = _nm_aes_decrypt_b64(s.split("#", 1)[0])
        if pt:
            uris.extend(_parse_nm_outer_plaintext(pt, proto_hint=proto_hint))

    # 2. Сам файл .nm — это Base64-строка, зашифрованная одним из NM_KEYS
    if not uris:
        pt = _nm_aes_decrypt_b64(txt)
        if pt:
            uris.extend(_parse_nm_outer_plaintext(pt))

    if not uris:
        uris.extend(parse_text_or_json(txt, "NetMod"))

    return list(dict.fromkeys(uris))


def parse_text_or_json(txt, default_name="Imported"):
    if not txt:
        return []
    txt = txt.strip()
    found = URI_RE.findall(txt)
    if found:
        return list(dict.fromkeys(found))
    try:
        raw = base64.b64decode(txt + "=" * (-len(txt) % 4)).decode("utf-8", "ignore")
        found_b64 = URI_RE.findall(raw)
        if found_b64:
            return list(dict.fromkeys(found_b64))
    except Exception:
        pass
    try:
        clean = re.sub(r":\s*\$[A-Z0-9_]+", ": 0", txt)
        cfg = json.loads(clean)
        if isinstance(cfg, dict):
            if isinstance(cfg.get("Common"), list):
                return _nm_json_obj_to_uri(cfg, default_name=default_name)
            if "outbounds" in cfg:
                return outbounds_to_uris(cfg["outbounds"], default_name)
    except Exception:
        pass
    return []


def decrypt_darktunnel(raw_or_txt):
    try:
        import dark_decrypt
        res = dark_decrypt.decrypt_dark(raw_or_txt)
        return res.get("uris") or []
    except Exception:
        txt = raw_or_txt.decode("utf-8", "ignore") if isinstance(raw_or_txt, bytes) else str(raw_or_txt)
        return parse_text_or_json(txt, "DarkTunnel")


def decrypt_hc(raw_bytes):
    if isinstance(raw_bytes, str):
        raw_bytes = raw_bytes.encode("utf-8", errors="ignore")
    uris = []
    try:
        res = hc.decrypt_any_hc(raw_bytes)
        if res and isinstance(res.get("config"), list):
            for prof in res["config"]:
                pname = prof.get("name") or prof.get("host") or "HTTPCustom"
                if isinstance(prof.get("outbounds"), list):
                    uris.extend(outbounds_to_uris(prof["outbounds"], pname))
                for field in ("v2rayConfig", "payload", "custom_payload_sidecar"):
                    val = prof.get(field)
                    if isinstance(val, str) and val.strip():
                        uris.extend(parse_text_or_json(val, pname))
                    elif isinstance(val, dict) and "outbounds" in val:
                        uris.extend(outbounds_to_uris(val["outbounds"], pname))
    except Exception:
        pass

    if not uris:
        uris.extend(parse_text_or_json(raw_bytes.decode("utf-8", "ignore"), "HTTPCustom"))
    return list(dict.fromkeys(uris))


NPV_DEFAULT_KEYS = [
    "BET6-FVPQ-5ZNN-KYD1-6RCN-1KQJ-5C",
]
NPV_KEY_RE = re.compile(r"\b[A-Z0-9]{4}(?:-[A-Z0-9]{2,6}){3,8}\b")


def _load_npv_keys(extra_keys=None):
    keys = []
    if extra_keys:
        if isinstance(extra_keys, str):
            keys.append(extra_keys.strip())
        else:
            keys.extend(str(k).strip() for k in extra_keys if k)
    keys_file = "/root/vpn-subscription/npv_keys.txt"
    if os.path.isfile(keys_file):
        with open(keys_file, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                k = line.strip()
                if k and not k.startswith("#"):
                    keys.append(k)
    keys.extend(NPV_DEFAULT_KEYS)
    return list(dict.fromkeys(keys))


def _decrypt_npvs_payload(data, activation_key):
    passphrase = data.get("passphrase") or {}
    salt_b64 = passphrase.get("salt", "")
    wrap_b64 = passphrase.get("wrap", "")
    iters = int(passphrase.get("iters", 600000))
    if not salt_b64 or not wrap_b64:
        return None
    salt = base64.b64decode(salt_b64)
    wrap = base64.b64decode(wrap_b64)
    clean_key = activation_key.replace("-", "").strip()
    if not clean_key:
        return None
    key = PBKDF2(clean_key.encode("utf-8"), salt, dkLen=32, count=iters, hmac_hash_module=hashlib.sha256)
    try:
        iv = wrap[:12]
        ciphertext = wrap[12:-16]
        tag = wrap[-16:]
        cipher = AES.new(key, AES.MODE_GCM, nonce=iv)
        plaintext = cipher.decrypt_and_verify(ciphertext, tag)
        return json.loads(plaintext.decode("utf-8"))
    except Exception:
        try:
            iv = wrap[:16]
            ciphertext = wrap[16:]
            cipher = AES.new(key, AES.MODE_CBC, iv=iv)
            plaintext = unpad(cipher.decrypt(ciphertext), AES.block_size)
            return json.loads(plaintext.decode("utf-8"))
        except Exception:
            return None


def _extract_from_npv_dict(obj, default_name="NapsternetV"):
    if not isinstance(obj, dict):
        return []
    uris = []
    if "outbounds" in obj:
        uris.extend(outbounds_to_uris(obj["outbounds"], obj.get("remarks") or obj.get("ps") or default_name))
    if isinstance(obj.get("Common"), list):
        uris.extend(_nm_json_obj_to_uri(obj, default_name=default_name))
    for k in ("v2rayConfig", "xrayConfig", "config", "payload", "data"):
        val = obj.get(k)
        if isinstance(val, str) and val.strip():
            uris.extend(parse_text_or_json(val, default_name))
        elif isinstance(val, dict):
            uris.extend(_extract_from_npv_dict(val, default_name))
    if not uris:
        uris.extend(_nm_json_obj_to_uri(obj, default_name=default_name))
    return list(dict.fromkeys(uris))


def decrypt_npv(raw_bytes, activation_keys=None):
    if isinstance(raw_bytes, str):
        raw_bytes = raw_bytes.encode("utf-8", errors="ignore")
    text = raw_bytes.decode("utf-8", errors="ignore")
    start = text.find("{")
    end = text.rfind("}") + 1
    if start != -1 and end > start:
        try:
            data = json.loads(text[start:end])
            if isinstance(data, dict):
                if "passphrase" in data:
                    for akey in _load_npv_keys(activation_keys):
                        dec = _decrypt_npvs_payload(data, akey)
                        if dec:
                            res = _extract_from_npv_dict(dec, "NapsternetV")
                            if res:
                                return res
                else:
                    res = _extract_from_npv_dict(data, "NapsternetV")
                    if res:
                        return res
        except Exception:
            pass
    return parse_text_or_json(text, "NapsternetV")


def extract_v2ray_uris(source, file_ext=None, extra_keys=None):
    res = []
    if isinstance(source, str) and len(source) < 512 and os.path.isfile(source):
        file_ext = file_ext or os.path.splitext(source)[1].lower()
        with open(source, "rb") as f:
            raw = f.read()
        txt = raw.decode("utf-8", "ignore")
    elif isinstance(source, bytes):
        raw = source
        txt = source.decode("utf-8", "ignore")
    else:
        txt = str(source)
        raw = txt.encode("utf-8")

    ext = (file_ext or "").lower().lstrip(".")
    if ext == "nm":
        res.extend(decrypt_netmod(raw))
    elif ext == "dark":
        res.extend(decrypt_darktunnel(raw))
    elif ext == "hc":
        res.extend(decrypt_hc(raw))
    elif ext in ("npv", "npvs"):
        res.extend(decrypt_npv(raw, activation_keys=extra_keys))
    else:
        for line in txt.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("darktunnel://"):
                res.extend(decrypt_darktunnel(line))
            elif NM_LINK_RE.search(line):
                res.extend(decrypt_netmod(line))
            else:
                res.extend(parse_text_or_json(line))
    return list(dict.fromkeys(res))
