import base64
import json
import re
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_AES_KEY = bytes.fromhex("f6d40ea0c8a8899d7c682d09ba0d4165dfe2b3dd45e6bb3e25cb233cf00c2462")
INCY_REGEX = re.compile(r"(incy://crypt1\s*/\s*(?:[A-Za-z0-9+/=_\-]+\s*)+)", re.IGNORECASE)


def decode_incy_crypt1(link: str) -> tuple[str, str]:
    """
    Расшифровывает ссылку формата incy://crypt1/<base64url>.
    Возвращает кортеж (url, name). При ошибке выбрасывает ValueError.
    """
    if not isinstance(link, str):
        raise ValueError("link must be str")
    s = link.strip()
    if not s.lower().startswith("incy://crypt1/"):
        raise ValueError("not an incy://crypt1/ URL")

    payload = re.sub(r"\s+", "", s[len("incy://crypt1/"):]).rstrip(".,;:!?")
    if not payload:
        raise ValueError("empty payload")

    padded = payload + ("=" * (-len(payload) % 4))
    raw = base64.urlsafe_b64decode(padded)
    if len(raw) < 12 + 16:
        raise ValueError("payload too short")

    nonce = raw[:12]
    ciphertext = raw[12:]
    plaintext = AESGCM(_AES_KEY).decrypt(nonce, ciphertext, None).decode("utf-8")
    data = json.loads(plaintext)
    url = (data.get("url") or "").strip()
    name = (data.get("n") or "").strip()
    if not url:
        raise ValueError("missing url field in decrypted payload")
    return url, name


def extract_and_decode_incy(text: str) -> list[tuple[str, str]]:
    """Находит все incy://crypt1/ ссылки в тексте и возвращает список (url, name)."""
    results = []
    if not text:
        return results
    for raw_m in INCY_REGEX.findall(text):
        try:
            url, name = decode_incy_crypt1(raw_m)
            results.append((url, name))
        except Exception:
            pass
    return results
