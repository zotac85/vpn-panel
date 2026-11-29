#!/usr/bin/env python3
import os
import sys
import json
import base64
import urllib.parse

try:
    import msgpack
except ImportError:
    print("❌ Не установлен msgpack. Установи: pip install msgpack pycryptodome")
    sys.exit(1)

try:
    from Crypto.Cipher import AES
except ImportError:
    print("❌ Не установлен pycryptodome. Установи: pip install pycryptodome")
    sys.exit(1)

# Ключи DarkTunnel (AES-CFB, segment_size=128)
DT_KEY256 = b"$B&E)H@McQfThWmZq4t7w!z%C*F-JaNd"
DT_KEY192 = b"F)J@NcRfUjXn2r4u7x!A%D*G"
DT_IV = bytes.fromhex("232e39185523184a5723586242200e05")


def _b64u_decode(s: str) -> bytes:
    s = s.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s)


def _dec192(data) -> str:
    if not data:
        return ""
    if isinstance(data, str):
        return data.strip()
    if isinstance(data, (int, float)):
        return str(data)
    raw = AES.new(DT_KEY192, AES.MODE_CFB, iv=DT_IV, segment_size=128).decrypt(bytes(data))
    return raw.decode("utf-8", errors="ignore").strip("\x00").strip()


def _xray_json_to_uris(raw_v2_str: str, default_name: str = "DarkTunnel") -> list[str]:
    raw_v2_str = raw_v2_str.strip()
    if not raw_v2_str:
        return []

    if any(raw_v2_str.startswith(p) for p in ("vless://", "trojan://", "vmess://", "ss://", "hy2://", "hysteria2://")):
        return [raw_v2_str]

    try:
        cfg = json.loads(raw_v2_str)
    except Exception:
        return [raw_v2_str]

    uris = []
    remark = urllib.parse.quote(default_name or "DarkTunnel")

    for ob in cfg.get("outbounds", []):
        proto = (ob.get("protocol") or "").lower()
        if proto not in ("trojan", "vless", "vmess", "shadowsocks"):
            continue

        stream = ob.get("streamSettings") or {}
        net = stream.get("network") or "tcp"
        sec = stream.get("security") or "none"
        tls_obj = stream.get("tlsSettings") or stream.get("realitySettings") or {}
        sni = tls_obj.get("serverName") or ""

        params = {"type": net, "security": sec}
        if sni:
            params["sni"] = sni
        if tls_obj.get("fingerprint"):
            params["fp"] = tls_obj["fingerprint"]
        if tls_obj.get("publicKey"):
            params["pbk"] = tls_obj["publicKey"]
        if tls_obj.get("shortId"):
            params["sid"] = tls_obj["shortId"]

        if net == "ws":
            ws = stream.get("wsSettings") or {}
            if ws.get("path"):
                params["path"] = ws["path"]
            host_h = (ws.get("headers") or {}).get("Host")
            if host_h:
                params["host"] = host_h
        elif net == "grpc":
            grpc = stream.get("grpcSettings") or {}
            if grpc.get("serviceName"):
                params["serviceName"] = grpc["serviceName"]
        elif net == "httpupgrade":
            hu = stream.get("httpupgradeSettings") or {}
            if hu.get("path"):
                params["path"] = hu["path"]
            if hu.get("host"):
                params["host"] = hu["host"]

        if proto == "trojan":
            q = urllib.parse.urlencode(params)
            for srv in (ob.get("settings") or {}).get("servers", []):
                uris.append(f"trojan://{srv['password']}@{srv['address']}:{srv['port']}?{q}#{remark}")

        elif proto == "vless":
            for vnext in (ob.get("settings") or {}).get("vnext", []):
                for u in vnext.get("users", []):
                    p_copy = dict(params)
                    if u.get("flow"):
                        p_copy["flow"] = u["flow"]
                    q = urllib.parse.urlencode(p_copy)
                    uris.append(f"vless://{u['id']}@{vnext['address']}:{vnext['port']}?{q}#{remark}")

        elif proto == "vmess":
            for vnext in (ob.get("settings") or {}).get("vnext", []):
                for u in vnext.get("users", []):
                    vm_obj = {
                        "v": "2",
                        "ps": default_name or "DarkTunnel",
                        "add": vnext["address"],
                        "port": str(vnext["port"]),
                        "id": u["id"],
                        "aid": str(u.get("alterId", 0)),
                        "scy": u.get("security", "auto"),
                        "net": net,
                        "type": "none",
                        "host": params.get("host", ""),
                        "path": params.get("path", "") or params.get("serviceName", ""),
                        "tls": "tls" if sec in ("tls", "reality") else "",
                        "sni": sni,
                    }
                    b64_vm = base64.b64encode(json.dumps(vm_obj, separators=(",", ":")).encode()).decode()
                    uris.append(f"vmess://{b64_vm}")

    return uris if uris else [raw_v2_str]


def decrypt_dark_string(raw_str: str) -> dict:
    """Расшифровывает одну ссылку darktunnel://... или содержимое .dark файла."""
    text = raw_str.strip()
    if text.startswith("darktunnel://"):
        text = text.split("://", 1)[1]

    outer = json.loads(_b64u_decode(text))
    name = outer.get("name") or "DarkTunnel"
    t_type = outer.get("type") or "UNKNOWN"

    result = {
        "name": name,
        "type": t_type,
        "uris": [],
        "ssh": None,
        "raw_v2ray_json": None,
    }

    for key in ("v2rayTunnelConfig", "trojanTunnelConfig", "vlessTunnelConfig", "vmessTunnelConfig"):
        blk = outer.get(key)
        if isinstance(blk, dict):
            v2_sub = blk.get("v2rayConfig")
            if isinstance(v2_sub, dict) and v2_sub.get("config"):
                raw_v2 = str(v2_sub["config"]).strip()
                result["raw_v2ray_json"] = raw_v2
                result["uris"].extend(_xray_json_to_uris(raw_v2, name))

    ssh_open = outer.get("sshTunnelConfig")
    if isinstance(ssh_open, dict) and ssh_open.get("host"):
        inj = ssh_open.get("injectConfig") or {}
        result["ssh"] = {
            "host": ssh_open.get("host"),
            "port": ssh_open.get("port"),
            "user": ssh_open.get("username"),
            "password": ssh_open.get("password"),
            "proxy_host": inj.get("proxyHost"),
            "proxy_port": inj.get("proxyPort"),
            "payload": inj.get("payload"),
        }

    if outer.get("encryptedLockedConfig"):
        enc_outer = _b64u_decode(outer["encryptedLockedConfig"])
        inner_packed = AES.new(DT_KEY256, AES.MODE_CFB, iv=DT_IV, segment_size=128).decrypt(enc_outer)
        inner = msgpack.unpackb(inner_packed, raw=False)

        locked_packed = AES.new(DT_KEY192, AES.MODE_CFB, iv=DT_IV, segment_size=128).decrypt(inner["EncryptedLockedConfig"])
        locked = msgpack.unpackb(locked_packed, raw=False)

        v2_blk = locked.get("V2RayConfig") or {}
        enc_v2 = v2_blk.get("EncryptedConfig")
        if enc_v2:
            raw_v2 = _dec192(enc_v2)
            if raw_v2:
                result["raw_v2ray_json"] = raw_v2
                result["uris"].extend(_xray_json_to_uris(raw_v2, name))

        ssh_blk = locked.get("SshConfig") or {}
        inj_blk = locked.get("InjectConfig") or {}
        ssh_host = _dec192(ssh_blk.get("EncryptedHost"))
        if ssh_host:
            result["ssh"] = {
                "host": ssh_host,
                "port": _dec192(ssh_blk.get("EncryptedPort")),
                "user": _dec192(ssh_blk.get("EncryptedUsername")),
                "password": _dec192(ssh_blk.get("EncryptedPassword")),
                "proxy_host": _dec192(inj_blk.get("EncryptedProxyHost")),
                "proxy_port": _dec192(inj_blk.get("EncryptedProxyPort")),
                "sni": _dec192(inj_blk.get("EncryptedServerNameIndication")),
                "payload": _dec192(inj_blk.get("EncryptedPayload")),
            }

    return result


def process_target(target: str):
    if target.startswith("darktunnel://"):
        items = [target]
    elif os.path.isdir(target):
        items = [os.path.join(target, f) for f in sorted(os.listdir(target)) if f.endswith(".dark")]
    elif os.path.isfile(target):
        items = [target]
    else:
        print(f"❌ Не найден файл или ссылка: {target}")
        return

    for item in items:
        label = item if not item.startswith("darktunnel://") else "inline darktunnel://"
        try:
            content = item if item.startswith("darktunnel://") else open(item, "r", encoding="utf-8", errors="ignore").read()
            links = [line.strip() for line in content.splitlines() if "darktunnel://" in line] or [content.strip()]
            for lk in links:
                if "darktunnel://" in lk and not lk.startswith("darktunnel://"):
                    lk = "darktunnel://" + lk.split("darktunnel://", 1)[1].split()[0]
                res = decrypt_dark_string(lk)
                print(f"\n=== 📄 {label} | Тип: {res['type']} | Имя: {res['name']} ===")
                if res["uris"]:
                    print("🔑 Готовые V2Ray ссылки:")
                    for u in res["uris"]:
                        print(u)
                if res["ssh"]:
                    print("🔐 SSH-аккаунт:")
                    print(json.dumps(res["ssh"], indent=2, ensure_ascii=False))
                if not res["uris"] and not res["ssh"]:
                    print("⚠️ Конфиг пустой или неизвестного формата.")
        except Exception as e:
            print(f"❌ Ошибка при разборе {label}: {e}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Использование:")
        print("  python3 /root/dark_decrypt.py /путь/к/файлу.dark")
        print("  python3 /root/dark_decrypt.py /путь/к/папке_с_dark/")
        print("  python3 /root/dark_decrypt.py 'darktunnel://eyJ...'")
        sys.exit(0)
    for arg in sys.argv[1:]:
        process_target(arg)
