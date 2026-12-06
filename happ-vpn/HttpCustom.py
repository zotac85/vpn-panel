import hashlib
import hmac
import json
import struct
import os
import base64
import binascii
import re
import math
from typing import Any, Dict, Iterable, List, Optional, Tuple
try:
    from Crypto.Cipher import ChaCha20, AES
    from Crypto.Util.Padding import unpad
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False

PACKAGE = b"xyz.easypro.httpcustom"
OUTER_AAD = b"HCX1|xyz.easypro.httpcustom|1"
OUTER_SEED = b"hc-envelope-seal-v1 xyz.easypro.httpcustom"
OUTER_HKDF_SALT = b"hc-envelope-seal-salt-v1"
OUTER_HKDF_INFO = b"hc-envelope-seal-info-v1"
OUTER_KEY_V3 = bytes.fromhex(
    "88702df6ae8c089c9478b8cd2bd3f30961b3574a58063d024bdc50f6b779e26f"
)
N7_HMAC_KEY = bytes.fromhex(
    "9ba7ff3baf33db7aad807a86574b7ca55bef2f048ead51f3a1fe0cff389db3b3"
)
C0_SHA256_PREFIX = bytes.fromhex(
    "95dd433d7e4a0be02d55cc62553edcfc8f077fe780be5a7da7f861c2558dc181"
    "38cabb40b2f81a5a30b11a97cbcf0fed755aa8c2b5495e9bc0c1902077a4cd92"
)

class HCDecryptError(ValueError):
    pass

def _c0_digest(data: bytes) -> bytes:
    return hashlib.sha256(C0_SHA256_PREFIX + data).digest()

def _hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    if length < 0 or length > 255 * hashlib.sha256().digest_size:
        raise ValueError("invalid HKDF output length")
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    output = bytearray()
    previous = b""
    counter = 1
    while len(output) < length:
        previous = hmac.new(prk, previous + info + bytes([counter]), hashlib.sha256).digest()
        output.extend(previous)
        counter += 1
    return bytes(output[:length])

def _rol32(value: int, bits: int) -> int:
    return ((value << bits) & 0xFFFFFFFF) | (value >> (32 - bits))

def _quarter_round(state: List[int], a: int, b: int, c: int, d: int) -> None:
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rol32(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rol32(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rol32(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rol32(state[b] ^ state[c], 7)

def _rounds(state: List[int]) -> None:
    for _ in range(10):
        _quarter_round(state, 0, 4, 8, 12)
        _quarter_round(state, 1, 5, 9, 13)
        _quarter_round(state, 2, 6, 10, 14)
        _quarter_round(state, 3, 7, 11, 15)
        _quarter_round(state, 0, 5, 10, 15)
        _quarter_round(state, 1, 6, 11, 12)
        _quarter_round(state, 2, 7, 8, 13)
        _quarter_round(state, 3, 4, 9, 14)

def _hchacha20(key: bytes, nonce16: bytes) -> bytes:
    if len(key) != 32 or len(nonce16) != 16:
        raise HCDecryptError("invalid HChaCha20 input length")
    state = list(
        struct.unpack("<4I", b"expand 32-byte k")
        + struct.unpack("<8I", key)
        + struct.unpack("<4I", nonce16)
    )
    _rounds(state)
    return struct.pack(
        "<8I",
        state[0], state[1], state[2], state[3],
        state[12], state[13], state[14], state[15],
    )

def _chacha20_block(key: bytes, nonce12: bytes, counter: int) -> bytes:
    if len(key) != 32 or len(nonce12) != 12:
        raise HCDecryptError("invalid ChaCha20 input length")
    initial = list(
        struct.unpack("<4I", b"expand 32-byte k")
        + struct.unpack("<8I", key)
        + (counter & 0xFFFFFFFF,)
        + struct.unpack("<3I", nonce12)
    )
    state = initial.copy()
    _rounds(state)
    return struct.pack(
        "<16I", *((state[i] + initial[i]) & 0xFFFFFFFF for i in range(16))
    )

def _stream_xor(data: bytes, key: bytes, nonce12: bytes, counter: int = 1) -> bytes:
    output = bytearray(len(data))
    for block_number, offset in enumerate(range(0, len(data), 64)):
        stream = _chacha20_block(key, nonce12, counter + block_number)
        chunk = data[offset:offset + 64]
        for i, value in enumerate(chunk):
            output[offset + i] = value ^ stream[i]
    return bytes(output)

def _poly1305(message: bytes, one_time_key: bytes) -> bytes:
    if len(one_time_key) != 32:
        raise HCDecryptError("invalid Poly1305 one-time key")
    r = int.from_bytes(one_time_key[:16], "little")
    r &= 0x0FFFFFFC0FFFFFFC0FFFFFFC0FFFFFFF
    pad = int.from_bytes(one_time_key[16:], "little")
    accumulator = 0
    modulus = (1 << 130) - 5
    for offset in range(0, len(message), 16):
        block = message[offset:offset + 16]
        accumulator = (
            (accumulator + int.from_bytes(block + b"\x01", "little")) * r
        ) % modulus
    return ((accumulator + pad) & ((1 << 128) - 1)).to_bytes(16, "little")

def _pad16(data: bytes) -> bytes:
    return b"" if len(data) % 16 == 0 else b"\x00" * (16 - len(data) % 16)

def _xchacha20poly1305_decrypt_pure(
    key: bytes, nonce: bytes, aad: bytes, ciphertext_and_tag: bytes
) -> bytes:
    subkey = _hchacha20(key, nonce[:16])
    nonce12 = b"\x00\x00\x00\x00" + nonce[16:]
    ciphertext = ciphertext_and_tag[:-16]
    supplied_tag = ciphertext_and_tag[-16:]
    one_time_key = _chacha20_block(subkey, nonce12, 0)[:32]
    mac_input = (
        aad + _pad16(aad)
        + ciphertext + _pad16(ciphertext)
        + struct.pack("<Q", len(aad))
        + struct.pack("<Q", len(ciphertext))
    )
    expected_tag = _poly1305(mac_input, one_time_key)
    if not hmac.compare_digest(expected_tag, supplied_tag):
        raise HCDecryptError("XChaCha20-Poly1305 authentication failed")
    return _stream_xor(ciphertext, subkey, nonce12, 1)

def _xchacha20poly1305_decrypt(
    key: bytes, nonce: bytes, aad: bytes, ciphertext_and_tag: bytes
) -> bytes:
    if len(key) != 32:
        raise HCDecryptError(f"invalid XChaCha20 key length: {len(key)}")
    if len(nonce) != 24:
        raise HCDecryptError(f"invalid XChaCha20 nonce length: {len(nonce)}")
    if len(ciphertext_and_tag) < 16:
        raise HCDecryptError("ciphertext is shorter than its Poly1305 tag")
    try:
        from Crypto.Cipher import ChaCha20_Poly1305
        cipher = ChaCha20_Poly1305.new(key=key, nonce=nonce)
        cipher.update(aad)
        return cipher.decrypt_and_verify(ciphertext_and_tag[:-16], ciphertext_and_tag[-16:])
    except ImportError:
        pass
    except ValueError as exc:
        raise HCDecryptError("XChaCha20-Poly1305 authentication failed") from exc
    return _xchacha20poly1305_decrypt_pure(key, nonce, aad, ciphertext_and_tag)

def _outer_key() -> bytes:
    ikm = _c0_digest(OUTER_SEED)
    return _hkdf_sha256(ikm, OUTER_HKDF_SALT, OUTER_HKDF_INFO)

def _carrier_candidates(file_bytes: bytes) -> Iterable[bytes]:
    seen = set()
    current = file_bytes
    for _ in range(6):
        if current in seen:
            break
        seen.add(current)
        if len(current) >= 24 + 16:
            yield current
        try:
            text = current.decode("utf-8")
        except UnicodeDecodeError:
            break
        if not all(ord(char) <= 0xFF for char in text):
            break
        logical = bytes(ord(char) for char in text)
        if logical == current:
            break
        current = logical

def _open_outer_envelope(file_bytes: bytes) -> Dict[str, Any]:
    key = _outer_key()
    last_error: Optional[Exception] = None
    for logical in _carrier_candidates(file_bytes):
        if len(logical) < 24 + 16:
            continue
        try:
            plaintext = _xchacha20poly1305_decrypt(
                key, logical[:24], OUTER_AAD, logical[24:]
            )
            value = json.loads(plaintext.decode("utf-8"))
            if not isinstance(value, dict):
                raise HCDecryptError("outer plaintext is not a JSON object")
            return value
        except (HCDecryptError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            last_error = exc
        try:
            nonce = logical[:24]
            ciphertext = logical[24:-16]
            subkey = _hchacha20(OUTER_KEY_V3, nonce[:16])
            nonce12 = b"\x00\x00\x00\x00" + nonce[16:]
            plaintext = _stream_xor(ciphertext, subkey, nonce12, 1)
            value = json.loads(plaintext.decode("utf-8"))
            if isinstance(value, dict) and value.get("a") == "HCCFG":
                return value
        except (HCDecryptError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            last_error = exc
    raise HCDecryptError(
        "not an authentic supported HTTP Custom configuration envelope"
    ) from last_error

def _validate_envelope(envelope: Dict[str, Any]) -> int:
    if envelope.get("a") != "HCCFG":
        raise HCDecryptError(f"unsupported envelope magic {envelope.get('a')!r}")
    try:
        schema = int(envelope.get("b"))
    except (TypeError, ValueError) as exc:
        raise HCDecryptError("invalid envelope schema") from exc
    if schema == 1:
        expected_cipher = "XCHACHA20P1305"
        expected_kdf = "NATIVE-HKDF-SHA256"
    elif schema in (2, 5, 7):
        expected_cipher = "s1"
        expected_kdf = "h1"
    else:
        raise HCDecryptError(f"unsupported envelope schema b={schema!r}")
    for field, wanted in {"c": expected_cipher, "d": expected_kdf}.items():
        actual = envelope.get(field)
        if actual != wanted:
            raise HCDecryptError(f"unsupported envelope field {field!r}: {actual!r}")
    schedule = envelope.get("e")
    if schedule not in ("n1", "n2", "n7", "n8"):
        raise HCDecryptError(f"unsupported envelope field 'e': {schedule!r}")
    return schema

def inspect_hc(file_bytes: bytes) -> Dict[str, Any]:
    envelope = _open_outer_envelope(file_bytes)
    schedule = envelope.get("e")
    password_protected = bool(envelope.get("h", 0))
    slots = envelope.get("o", [])
    slot_count = len(slots) if isinstance(slots, list) else 0
    if schedule in ("n2", "n8") and password_protected:
        protection = "hwid+password"
    elif schedule in ("n2", "n8"):
        protection = "hwid"
    elif password_protected:
        protection = "password"
    else:
        protection = "none"
    return {
        "magic": envelope.get("a"),
        "schema": envelope.get("b"),
        "key_schedule": schedule,
        "protection": protection,
        "hwid_slot_count": slot_count,
    }

def _feature_string(envelope: Dict[str, Any]) -> str:
    features = envelope.get("f")
    if not isinstance(features, list) or not all(isinstance(item, str) for item in features):
        raise HCDecryptError("envelope feature list is invalid")
    return ",".join(features)

def _n7_section_material(envelope: Dict[str, Any]) -> Tuple[bytes, bytes]:
    schema = _validate_envelope(envelope)
    envelope_key = bytes.fromhex(envelope["g"])
    version_bytes = b"1"
    features = _feature_string(envelope).encode("ascii")
    n_value = envelope.get("n")
    n_bytes = str(int(n_value)).encode("ascii") if n_value is not None else None
    transcript = b"HCCFG\x00" + PACKAGE + b"\x00" + version_bytes + b"\x00" + features + b"\x00"
    if n_bytes is not None:
        transcript += n_bytes + b"\x00"
    transcript += envelope_key
    inner_data = b"\xd3" + C0_SHA256_PREFIX[:32] + transcript
    ikm = hmac.new(N7_HMAC_KEY, inner_data, hashlib.sha256).digest()
    if bool(envelope.get("h", 0)):
        raise HCDecryptError("password-protected .hc file")
    section_info = b"app-config|n7|" + PACKAGE + b"|" + version_bytes + b"|" + features
    if n_bytes is not None:
        section_info += b"|" + n_bytes
    section_key = _hkdf_sha256(ikm, envelope_key, section_info)
    aad_base = (
        b"HCCFG|" + str(schema).encode("ascii")
        + b"|XCHACHA20P1305|NATIVE-HKDF-SHA256|n7|"
        + PACKAGE + b"|" + version_bytes + b"|" + features + b"|0"
    )
    if n_bytes is not None:
        aad_base += b"|" + n_bytes
    return section_key, aad_base

def _section_material(envelope: Dict[str, Any]) -> Tuple[bytes, bytes]:
    if envelope.get("e") in ("n2", "n8"):
        raise HCDecryptError("HWID-protected .hc file")
    if envelope.get("e") == "n7":
        return _n7_section_material(envelope)
    schema = _validate_envelope(envelope)
    envelope_key = bytes.fromhex(envelope["g"])
    version_bytes = b"1"
    features = _feature_string(envelope).encode("utf-8")
    n_value = envelope.get("n")
    n_bytes = str(int(n_value)).encode("ascii") if n_value is not None else None
    transcript = b"HCCFG\x00" + PACKAGE + b"\x00" + version_bytes + b"\x00" + features + b"\x00"
    if n_bytes is not None:
        transcript += n_bytes + b"\x00"
    transcript += envelope_key
    transcript_digest = _c0_digest(transcript)
    if bool(envelope.get("h", 0)):
        raise HCDecryptError("password-protected .hc file")
    section_info = b"app-config|n1|" + PACKAGE + b"|" + version_bytes + b"|" + features
    if n_bytes is not None:
        section_info += b"|" + n_bytes
    section_key = _hkdf_sha256(transcript_digest, envelope_key, section_info)
    aad_base = (
        b"HCCFG|" + str(schema).encode("ascii")
        + b"|XCHACHA20P1305|NATIVE-HKDF-SHA256|n1|"
        + PACKAGE + b"|" + version_bytes + b"|" + features + b"|0"
    )
    if n_bytes is not None:
        aad_base += b"|" + n_bytes
    return section_key, aad_base

def _decrypt_section(section: Dict[str, Any], key: bytes, aad_base: bytes) -> bytes:
    label = section["a"]
    nonce = bytes.fromhex(section["b"])
    ciphertext_and_tag = bytes.fromhex(section["c"])
    aad = aad_base + b"\x00" + label.encode("utf-8")
    return _xchacha20poly1305_decrypt(key, nonce, aad, ciphertext_and_tag)

def _decrypt_profile_sidecar(section: Dict[str, Any], key: bytes, aad_base: bytes) -> Optional[bytes]:
    nested = section.get("d")
    if nested is None:
        return None
    label = section["a"]
    nonce = bytes.fromhex(nested["a"])
    ciphertext_and_tag = bytes.fromhex(nested["b"])
    aad = aad_base + b"\x00" + label.encode("utf-8") + b":x"
    return _xchacha20poly1305_decrypt(key, nonce, aad, ciphertext_and_tag)

def _decrypt_hpr1(container: bytes, key: bytes, aad_base: bytes, label: Optional[str]) -> bytes:
    if not container.startswith(b"HPR1") or len(container) < 44:
        return container
    nonce = container[4:28]
    ciphertext_and_tag = container[28:]
    tag = label if label else "s0"
    aad = aad_base + b"\x00" + tag.encode("utf-8") + b":r"
    try:
        return _xchacha20poly1305_decrypt(key, nonce, aad, ciphertext_and_tag)
    except Exception:
        subkey = _hchacha20(key, nonce[:16])
        nonce12 = b"\x00\x00\x00\x00" + nonce[16:]
        return _stream_xor(ciphertext_and_tag[:-16], subkey, nonce12, 1)

class _HPC1Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0
    def take(self, size: int) -> bytes:
        if size < 0 or self.offset + size > len(self.data):
            raise HCDecryptError("truncated HPC1 record")
        value = self.data[self.offset : self.offset + size]
        self.offset += size
        return value
    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]
    def u64(self) -> int:
        return struct.unpack(">Q", self.take(8))[0]
    def text(self) -> str:
        size = self.u32()
        return self.take(size).decode("utf-8")

def parse_hpc1(data: bytes, label: Optional[str] = None) -> Dict[str, Any]:
    reader = _HPC1Reader(data)
    if reader.take(4) != b"HPC1":
        raise HCDecryptError("section is not an HPC1 record")
    field_count = reader.u32()
    if field_count != 11:
        raise HCDecryptError(f"unsupported HPC1 field count: {field_count}")
    name = reader.text()
    protocol = reader.text()
    host = reader.text()
    port = reader.u32()
    username = reader.text()
    password = reader.text()
    payload = reader.text()
    options_text = reader.text()
    flags = reader.u32()
    updated_at_ms = reader.u64()
    mode = reader.text()
    try:
        options: Any = json.loads(options_text) if options_text else {}
    except json.JSONDecodeError:
        options = options_text
    return {
        "name": name,
        "protocol": protocol,
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "payload": payload,
        "options": options,
        "mode": mode,
    }

def decrypt_hc_v79(file_bytes: bytes) -> Dict[str, Any]:
    envelope = _open_outer_envelope(file_bytes)
    section_key, aad_base = _section_material(envelope)
    main_plaintext = _decrypt_section(envelope["i"], section_key, aad_base)
    main_config = json.loads(main_plaintext.decode("utf-8"))
    raw_sections = envelope.get("j", [])
    if isinstance(raw_sections, dict):
        raw_sections = list(raw_sections.values())
    clean_config = []
    for section in raw_sections:
        plaintext = _decrypt_section(section, section_key, aad_base)
        label = section.get("a")
        if plaintext.startswith(b"HPR1"):
            plaintext = _decrypt_hpr1(plaintext, section_key, aad_base, label)
        sidecar = _decrypt_profile_sidecar(section, section_key, aad_base)
        if plaintext.startswith(b"HPC1"):
            parsed = parse_hpc1(plaintext, label=label)
            p = {
                "name": parsed.get("name", ""),
                "protocol": parsed.get("protocol", ""),
                "host": parsed.get("host", ""),
                "port": parsed.get("port", 0),
                "username": parsed.get("username", ""),
                "password": parsed.get("password", ""),
                "mode": parsed.get("mode", ""),
            }
            if isinstance(parsed.get("options"), dict):
                p.update(parsed["options"])
            if parsed.get("payload"):
                p["payload"] = parsed["payload"]
            if sidecar is not None:
                try:
                    p["custom_payload_sidecar"] = sidecar.decode("utf-8")
                except UnicodeDecodeError:
                    pass
            clean_config.append(p)
    return {"config": clean_config, "main_config": main_config}

V4_PACKAGE = b"xyz.easypro.httpcustom"
V4_OUTER_SEED = b"hc-envelope-seal-v4 xyz.easypro.httpcustom"
V4_OUTER_SALT = b"hc-envelope-seal-salt-v4"
V4_OUTER_INFO = b"hc-envelope-seal-info-v4"
V4_OUTER_AAD = b"HCX4|xyz.easypro.httpcustom|1"
V4_CERT_DIGEST = bytes.fromhex("95dd433d7e4a0be02d55cc62553edcfc8f077fe780be5a7da7f861c2558dc181")
V4_IPAD_STATE = [0x82515A9A, 0xF6EC05FC, 0xF650B6CD, 0x523F8CE6, 0xEDF419EC, 0x1D6D6573, 0x66FF1B89, 0xF40A0181]
V4_OPAD_STATE = [0x82185B01, 0x35CB48BE, 0xDB6C3846, 0xBD714EC5, 0x627728AF, 0xDBAAE4DB, 0x463FBF8D, 0x88A24381]
N15_IPAD_STATE = [0xAABD3A1E, 0x3D63A211, 0xE615B378, 0x46A07517, 0x11F5CAB4, 0xA7AEF829, 0x83C7543B, 0x2D971AB7]
N15_OPAD_STATE = [0x423FCB79, 0xC4DD3DC8, 0x57D814AC, 0x1660ED59, 0xDBB328B7, 0xCC389261, 0x06F1803E, 0xE3130C6B]
V4_SHA256_K = [
    0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
    0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3, 0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174,
    0xE49B69C1, 0xEFBE4786, 0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
    0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147, 0x06CA6351, 0x14292967,
    0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13, 0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85,
    0xA2BFE8A1, 0xA81A664B, 0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
    0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A, 0x5B9CCA4F, 0x682E6FF3,
    0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208, 0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2,
]

def _ror32_v4(x: int, n: int) -> int:
    return ((x >> n) | (x << (32 - n))) & 0xFFFFFFFF

def _sha256_compress_v4(state, block: bytes):
    w = list(struct.unpack(">16I", block)) + [0] * 48
    for i in range(16, 64):
        x, y = w[i - 15], w[i - 2]
        s0 = _ror32_v4(x, 7) ^ _ror32_v4(x, 18) ^ (x >> 3)
        s1 = _ror32_v4(y, 17) ^ _ror32_v4(y, 19) ^ (y >> 10)
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & 0xFFFFFFFF
    a, b, c, d, e, f, g, h = state
    for i in range(64):
        s1 = _ror32_v4(e, 6) ^ _ror32_v4(e, 11) ^ _ror32_v4(e, 25)
        ch = (e & f) ^ ((~e) & g)
        t1 = (h + s1 + ch + V4_SHA256_K[i] + w[i]) & 0xFFFFFFFF
        s0 = _ror32_v4(a, 2) ^ _ror32_v4(a, 13) ^ _ror32_v4(a, 22)
        maj = (a & b) ^ (a & c) ^ (b & c)
        t2 = (s0 + maj) & 0xFFFFFFFF
        h, g, f, e, d, c, b, a = g, f, e, (d + t1) & 0xFFFFFFFF, c, b, a, (t1 + t2) & 0xFFFFFFFF
    return [(x + y) & 0xFFFFFFFF for x, y in zip(state, [a, b, c, d, e, f, g, h])]

def _finish_hmac_state_v4(state, data: bytes) -> bytes:
    padded = bytearray(data)
    padded.append(0x80)
    while len(padded) % 64 != 56:
        padded.append(0)
    padded.extend(((64 + len(data)) * 8).to_bytes(8, "big"))
    st = list(state)
    for off in range(0, len(padded), 64):
        st = _sha256_compress_v4(st, padded[off:off + 64])
    return b"".join(x.to_bytes(4, "big") for x in st)

def _c0_v4(prefix: bytes) -> bytes:
    inner = _finish_hmac_state_v4(V4_IPAD_STATE, b"\xe9" + V4_CERT_DIGEST + prefix)
    return _finish_hmac_state_v4(V4_OPAD_STATE, inner)

def _derive_n15(salt: bytes, aad: bytes) -> bytes:
    inner = _finish_hmac_state_v4(N15_IPAD_STATE, b"\xf1" + V4_CERT_DIGEST + aad)
    outer = _finish_hmac_state_v4(N15_OPAD_STATE, inner)
    return _hkdf_sha256(outer, salt, b"hc-config-content-v12")

def _v4_outer_key() -> bytes:
    return _hkdf_sha256(_c0_v4(V4_OUTER_SEED), V4_OUTER_SALT, V4_OUTER_INFO)

def decrypt_hc_v4(file_bytes: bytes) -> Dict[str, Any]:
    key = _v4_outer_key()
    env = None
    for logical in _carrier_candidates(file_bytes):
        try:
            pt = _xchacha20poly1305_decrypt(key, logical[:24], V4_OUTER_AAD, logical[24:])
            cand = json.loads(pt.decode("utf-8"))
            if isinstance(cand, dict) and cand.get("a") == "HCCFG":
                env = cand
                break
        except Exception:
            continue
    if not env:
        raise HCDecryptError("not V4")
    schema = int(env.get("b", 0))
    sched = env.get("e")
    if bool(env.get("h", 0)) or sched not in ("n11", "n15"):
        raise HCDecryptError("V4 protected/unsupported schedule")
    ekey = bytes.fromhex(env["g"])
    features = ",".join(env.get("f", [])).encode()
    aad_base = (
        b"HCCFG|" + str(schema).encode()
        + b"|XCHACHA20P1305|NATIVE-HKDF-SHA256|"
        + str(sched).encode() + b"|" + V4_PACKAGE + b"|1|" + features + b"|0"
    )
    if env.get("n") is not None:
        aad_base += b"|" + str(int(env["n"])).encode()
    if schema == 12:
        contact_key = _derive_n15(ekey, aad_base)
    else:
        transcript = b"HCCFG\x00" + V4_PACKAGE + b"\x001\x00" + features + b"\x00"
        if env.get("n") is not None:
            transcript += str(int(env["n"])).encode() + b"\x00"
        transcript += ekey
        info = b"app-config|" + str(sched).encode() + b"|" + V4_PACKAGE + b"|1|" + features
        if env.get("n") is not None:
            info += b"|" + str(int(env["n"])).encode()
        contact_key = _hkdf_sha256(_c0_v4(transcript), ekey, info)

    def open_sec(label: str, nonce_hex: str, ct_hex: str) -> bytes:
        sec_aad = aad_base + b"\x00" + label.encode("utf-8")
        k = _hkdf_sha256(contact_key, b"hc-config-part-v12", sec_aad) if schema == 12 else contact_key
        return _xchacha20poly1305_decrypt(k, bytes.fromhex(nonce_hex), sec_aad, bytes.fromhex(ct_hex))

    main_sec = env["i"]
    main_config = json.loads(open_sec("m", main_sec["b"], main_sec["c"]).decode("utf-8"))
    raw_sections = env.get("j", [])
    if isinstance(raw_sections, dict):
        raw_sections = list(raw_sections.values())
    clean_config = []
    for sec in raw_sections:
        label = sec["a"]
        pt = open_sec(label, sec["b"], sec["c"])
        if pt.startswith(b"HPR1") and len(pt) >= 44:
            reg_aad = aad_base + b"\x00" + label.encode("utf-8") + b":r"
            rk = _hkdf_sha256(contact_key, b"hc-config-part-v12", reg_aad) if schema == 12 else contact_key
            pt = _xchacha20poly1305_decrypt(rk, pt[4:28], reg_aad, pt[28:])
        if pt.startswith(b"HPC1"):
            parsed = parse_hpc1(pt, label=label)
            p = {
                "name": parsed.get("name", ""),
                "protocol": parsed.get("protocol", ""),
                "host": parsed.get("host", ""),
                "port": parsed.get("port", 0),
                "username": parsed.get("username", ""),
                "password": parsed.get("password", ""),
                "mode": parsed.get("mode", ""),
            }
            if isinstance(parsed.get("options"), dict):
                p.update(parsed["options"])
            if parsed.get("payload"):
                p["payload"] = parsed["payload"]
            clean_config.append(p)
    return {"config": clean_config, "main_config": main_config}

def decrypt_any_hc(file_bytes: bytes) -> Optional[Dict[str, Any]]:
    for fn in (decrypt_hc_v79, decrypt_hc_v4):
        try:
            res = fn(file_bytes)
            if res and res.get("config"):
                return res
        except Exception:
            pass
    return None
