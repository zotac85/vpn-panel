import json, base64, msgpack
from Crypto.Cipher import AES
K256 = b"$B&E)H@McQfThWmZq4t7w!z%C*F-JaNd"
K192 = b"F)J@NcRfUjXn2r4u7x!A%D*G"
IV = bytes.fromhex("232e39185523184a5723586242200e05")
b64u = lambda s: base64.urlsafe_b64decode(s.strip() + "=" * (-len(s.strip()) % 4))
aes192 = lambda b: AES.new(K192, AES.MODE_CFB, iv=IV, segment_size=128).decrypt(bytes(b))
def dec_dt(raw):
    t = (raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else raw).strip().split("://", 1)[-1]
    o = json.loads(b64u(t))
    v2 = ""
    for k in ("v2rayTunnelConfig", "trojanTunnelConfig", "vlessTunnelConfig", "vmessTunnelConfig"):
        b = o.get(k)
        if isinstance(b, dict) and isinstance(b.get("v2rayConfig"), dict):
            v2 = str(b["v2rayConfig"].get("config") or "").strip()
            if v2: break
    if not v2 and o.get("encryptedLockedConfig"):
        c256 = AES.new(K256, AES.MODE_CFB, iv=IV, segment_size=128)
        in1 = msgpack.unpackb(c256.decrypt(b64u(o["encryptedLockedConfig"])), raw=False)
        in2 = msgpack.unpackb(aes192(in1["EncryptedLockedConfig"]), raw=False)
        enc = in2.get("V2RayConfig", {}).get("EncryptedConfig", b"")
        v2 = aes192(enc).decode("utf-8", "ignore").strip("\x00").strip()
    return v2, (o.get("name") or "DarkTunnel")
