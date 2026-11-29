import os
import re
import json
import base64
import binascii
import importlib.util

try:
    import msgpack
except ImportError:
    msgpack = None

try:
    from Crypto.Cipher import AES
except ImportError:
    AES = None

# Ключи DarkTunnel (из libgojni.so)
DT_KEY256 = b"$B&E)H@McQfThWmZq4t7w!z%C*F-JaNd"
DT_KEY192 = b"F)J@NcRfUjXn2r4u7x!A%D*G"
DT_IV = bytes.fromhex("232e39185523184a5723586242200e05")


def _b64u_decode(s: str) -> bytes:
    s = s.strip()
    s += "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s)


def _dt_dec192(val) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    if isinstance(val, (int, float)):
        return str(val)
    if not isinstance(val, (bytes, bytearray)) or not val:
        return ""
    raw = AES.new(DT_KEY192, AES.MODE_CFB, iv=DT_IV, segment_size=128).decrypt(bytes(val))
    return raw.decode("utf-8", errors="ignore").strip("\x00").strip()



def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _dt_enc192(val: str) -> bytes:
    if not val:
        return b""
    return AES.new(DT_KEY192, AES.MODE_CFB, iv=DT_IV, segment_size=128).encrypt(val.encode("utf-8"))


EMPTY_PASS_BLOB = (
    b"b766445beb8f36e546364de9bb05db5c5d94a80941ac50e323ed3cf0469e2a73"
    b"\xe3\xb0\xc4B\x98\xfc\x1c\x14\x9a\xfb\xf4\xc8\x99o\xb9$'\xaeA\xe4d\x9b\x93L\xa4\x95\x99\x1bxR\xb8U"
)


def encrypt_dark_locked(
    name: str,
    host: str,
    port: int,
    user: str,
    password: str,
    proxy_host: str,
    proxy_port: int,
    payload: str,
    message: str = "",
    connected_message: str = "",
) -> str:
    """Генерирует закрытый (Locked) darktunnel:// конфиг 1.0.26 (VersionCode 32)."""
    locked_payload = {
        "InjectConfig": {
            "IsEncrypted": True,
            "EncryptedMode": _dt_enc192("PROXY"),
            "EncryptedProxyHost": _dt_enc192(str(proxy_host)),
            "EncryptedProxyPort": _dt_enc192(str(proxy_port)),
            "EncryptedServerNameIndication": b"",
            "EncryptedPayload": _dt_enc192(str(payload)),
            "EncryptedDnsttDnsHost": _dt_enc192("1.1.1.1"),
            "EncryptedDnsttDnsPort": _dt_enc192("53"),
            "EncryptedDnsttServerName": b"",
            "EncryptedDnsttPubkey": b"",
        },
        "SshConfig": {
            "IsEncrypted": True,
            "IsLocked": True,
            "EncryptedHost": _dt_enc192(str(host)),
            "EncryptedPort": _dt_enc192(str(port)),
            "EncryptedUsername": _dt_enc192(str(user)),
            "EncryptedPassword": _dt_enc192(str(password)),
        },
        "V2RayConfig": {
            "IsEncrypted": True,
            "IsInjectModeEnabled": False,
            "EncryptedConfig": b"",
        },
    }
    locked_packed = msgpack.packb(locked_payload, use_bin_type=True)
    enc_inner = AES.new(DT_KEY192, AES.MODE_CFB, iv=DT_IV, segment_size=128).encrypt(locked_packed)

    inner_payload = {
        "LockedAppConfig": {
            "VersionCode": 32,
            "VersionName": b"1.0.26",
            "Message": message.encode("utf-8"),
            "ConnectedMessage": connected_message.encode("utf-8"),
            "Password": EMPTY_PASS_BLOB,
            "ExpiredAtTimestamp": 0,
            "HardwareIdList": [],
            "TunnelType": "SSH",
            "IsSshLocked": True,
        },
        "EncryptedLockedConfig": enc_inner,
    }
    inner_packed = msgpack.packb(inner_payload, use_bin_type=True)
    enc_outer = AES.new(DT_KEY256, AES.MODE_CFB, iv=DT_IV, segment_size=128).encrypt(inner_packed)

    outer_json = {
        "type": "SSH",
        "name": name,
        "sshTunnelConfig": {
            "injectConfig": {
                "enabled": True,
                "mode": "PROXY",
            }
        },
        "encryptedLockedConfig": _b64u_encode(enc_outer),
    }
    raw_json = json.dumps(outer_json, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "darktunnel://" + _b64u_encode(raw_json)


def decrypt_dark_content(raw_bytes: bytes) -> list:
    """
    Расшифровывает .dark файл (как открытый, так и заблокированный encryptedLockedConfig).
    Возвращает список словарей:
    {'host', 'port', 'user', 'password', 'proxy_host', 'proxy_port', 'payload'}
    """
    results = []
    text = raw_bytes.decode("utf-8", errors="ignore").strip()
    if not text.lower().startswith("darktunnel://"):
        return results

    try:
        outer = json.loads(_b64u_decode(text.split("://", 1)[1]).decode("utf-8"))
    except Exception:
        return results

    # 1. Открытый SSH-конфиг
    if outer.get("type") == "SSH" and "sshTunnelConfig" in outer:
        stc = outer["sshTunnelConfig"]
        ssh = stc.get("sshConfig") or {}
        inj = stc.get("injectConfig") or {}
        if ssh.get("host") and ssh.get("username") and ssh.get("password"):
            results.append({
                "host": str(ssh["host"]).strip(),
                "port": str(ssh.get("port") or 80).strip(),
                "user": str(ssh["username"]).strip(),
                "password": str(ssh["password"]).strip(),
                "proxy_host": str(inj.get("proxyHost") or "").strip(),
                "proxy_port": str(inj.get("proxyPort") or "").strip(),
                "payload": str(inj.get("payload") or "").strip(),
            })

    # 2. Залоченный конфиг (encryptedLockedConfig)
    enc_outer_b64 = outer.get("encryptedLockedConfig")
    if enc_outer_b64 and AES is not None and msgpack is not None:
        try:
            enc_outer = _b64u_decode(enc_outer_b64)
            inner_packed = AES.new(DT_KEY256, AES.MODE_CFB, iv=DT_IV, segment_size=128).decrypt(enc_outer)
            inner = msgpack.unpackb(inner_packed, raw=False, strict_map_key=False)

            enc_inner = inner.get("EncryptedLockedConfig")
            if isinstance(enc_inner, str):
                enc_inner = _b64u_decode(enc_inner)
            if isinstance(enc_inner, (bytes, bytearray)) and enc_inner:
                locked_packed = AES.new(DT_KEY192, AES.MODE_CFB, iv=DT_IV, segment_size=128).decrypt(bytes(enc_inner))
                locked = msgpack.unpackb(locked_packed, raw=False, strict_map_key=False)

                ssh_cfg = locked.get("SshConfig") or {}
                inj_cfg = locked.get("InjectConfig") or {}

                host = _dt_dec192(ssh_cfg.get("EncryptedHost")) or str(ssh_cfg.get("Host") or "")
                port = _dt_dec192(ssh_cfg.get("EncryptedPort")) or str(ssh_cfg.get("Port") or "80")
                user = _dt_dec192(ssh_cfg.get("EncryptedUsername")) or str(ssh_cfg.get("Username") or "")
                pw = _dt_dec192(ssh_cfg.get("EncryptedPassword")) or str(ssh_cfg.get("Password") or "")

                p_host = _dt_dec192(inj_cfg.get("EncryptedProxyHost")) or str(inj_cfg.get("ProxyHost") or "")
                p_port = _dt_dec192(inj_cfg.get("EncryptedProxyPort")) or str(inj_cfg.get("ProxyPort") or "")
                payload = _dt_dec192(inj_cfg.get("EncryptedPayload")) or str(inj_cfg.get("Payload") or "")

                if host and user and pw:
                    results.append({
                        "host": host.strip(),
                        "port": str(port).strip(),
                        "user": user.strip(),
                        "password": pw.strip(),
                        "proxy_host": p_host.strip(),
                        "proxy_port": str(p_port).strip(),
                        "payload": payload.strip(),
                    })
        except Exception:
            pass

    return results

try:
    from http_custom_dec import unpack_hc_any
except ImportError:
    unpack_hc_any = None

def decrypt_hc_content(raw_bytes: bytes) -> list:
    results = []
    if unpack_hc_any is None: return results
    unpacked = unpack_hc_any(raw_bytes)
    if not unpacked: return results
    for prof in unpacked.get("config", []):
        if not isinstance(prof, dict): continue
        host = str(prof.get("host") or "").strip()
        port = str(prof.get("port") or "").strip()
        user = str(prof.get("username") or "").strip()
        pw = str(prof.get("password") or "").strip()
        ssh_field = str(prof.get("sshField") or "").strip()
        if (not host or not user or not pw) and "@" in ssh_field:
            try:
                hp, up = ssh_field.rsplit("@", 1)
                h_p, u_p = hp.split(":", 1), up.split(":", 1)
                host, port = h_p[0].strip(), (h_p[1].strip() if len(h_p) > 1 else "22")
                user, pw = u_p[0].strip(), (u_p[1].strip() if len(u_p) > 1 else "")
            except Exception: pass
        proxy_raw = str(prof.get("proxy") or prof.get("proxyHost") or "").strip()
        p_host, p_port = proxy_raw.split(":", 1) if ":" in proxy_raw else (proxy_raw, "")
        payload = str(prof.get("payload") or prof.get("custom_payload_sidecar") or "").strip()
        if host and user and pw:
            results.append({"host": host, "port": port or "22", "user": user, "password": pw, "proxy_host": p_host.strip(), "proxy_port": p_port.strip(), "payload": payload})
    return results

try:
    from http_custom_dec import unpack_hc_any
except ImportError:
    unpack_hc_any = None

def decrypt_hc_content(raw_bytes: bytes) -> list:
    results = []
    if unpack_hc_any is None: return results
    unpacked = unpack_hc_any(raw_bytes)
    if not unpacked: return results
    for prof in unpacked.get("config", []):
        if not isinstance(prof, dict): continue
        host = str(prof.get("host") or "").strip()
        port = str(prof.get("port") or "").strip()
        user = str(prof.get("username") or "").strip()
        pw = str(prof.get("password") or "").strip()
        ssh_field = str(prof.get("sshField") or "").strip()
        if (not host or not user or not pw) and "@" in ssh_field:
            try:
                hp, up = ssh_field.rsplit("@", 1)
                h_p, u_p = hp.split(":", 1), up.split(":", 1)
                host, port = h_p[0].strip(), (h_p[1].strip() if len(h_p) > 1 else "22")
                user, pw = u_p[0].strip(), (u_p[1].strip() if len(u_p) > 1 else "")
            except Exception: pass
        proxy_raw = str(prof.get("proxy") or prof.get("proxyHost") or "").strip()
        p_host, p_port = proxy_raw.split(":", 1) if ":" in proxy_raw else (proxy_raw, "")
        payload = str(prof.get("payload") or prof.get("custom_payload_sidecar") or "").strip()
        if host and user and pw:
            results.append({"host": host, "port": port or "22", "user": user, "password": pw, "proxy_host": p_host.strip(), "proxy_port": p_port.strip(), "payload": payload})
    return results
