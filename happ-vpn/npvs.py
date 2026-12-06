import json
import base64
import hashlib
from Crypto.Cipher import AES
from Crypto.Protocol.KDF import PBKDF2

def decrypt_npvs_file(file_data: bytes, activation_key: str) -> dict:
    try:
        text = file_data.decode('utf-8', errors='ignore')
        start = text.find('{')
        end = text.rfind('}') + 1
        if start == -1 or end == 0:
            return {"error": "JSON not found in the file"}
        
        json_str = text[start:end]
        data = json.loads(json_str)
        
        passphrase = data.get("passphrase", {})
        salt = base64.b64decode(passphrase.get("salt", ""))
        wrap = base64.b64decode(passphrase.get("wrap", ""))
        iters = passphrase.get("iters", 600000)
        
        if not salt or not wrap:
            return {"error": "Incomplete encryption parameters"}
        
        clean_key = activation_key.replace("-", "").strip()
        password = clean_key.encode('utf-8')
        key = PBKDF2(password, salt, dkLen=32, count=iters, hmac_hash_module=hashlib.sha256)
        
        try:
            iv = wrap[:12]
            ciphertext = wrap[12:-16]
            tag = wrap[-16:]
            cipher = AES.new(key, AES.MODE_GCM, nonce=iv)
            plaintext = cipher.decrypt_and_verify(ciphertext, tag)
            decrypted = json.loads(plaintext.decode('utf-8'))
            decrypted["_metadata"] = {
                "configId": data.get("configId"),
                "issuedAt": data.get("issuedAt"),
                "policy": data.get("policy")
            }
            return decrypted
        except Exception:
            try:
                iv = wrap[:16]
                ciphertext = wrap[16:]
                cipher = AES.new(key, AES.MODE_CBC, iv=iv)
                plaintext = cipher.decrypt(ciphertext)
                pad_len = plaintext[-1]
                if pad_len < 1 or pad_len > 16:
                    raise ValueError("Invalid padding")
                plaintext = plaintext[:-pad_len]
                decrypted = json.loads(plaintext.decode('utf-8'))
                decrypted["_metadata"] = {
                    "configId": data.get("configId"),
                    "issuedAt": data.get("issuedAt"),
                    "policy": data.get("policy")
                }
                return decrypted
            except Exception as e_cbc:
                return {"error": f"Decryption failed: {e_cbc}"}
    except Exception as e:
        return {"error": str(e)}
