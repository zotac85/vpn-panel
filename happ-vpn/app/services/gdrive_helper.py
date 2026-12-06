import os
import tempfile
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

TOKEN_FILE = "/root/vpn-subscription/token.json"
FOLDER_ID = "1cVQG5b0CP4ZF9cYNrRqtHfBnM7yvjYGo"
API_KEY = "AIzaSyABWhGqO0OH1RvKe-wzyZE1fNvT1kOreGA"

def upload_subscription(user_id, prefix, text_content):
    """
    prefix - это название тарифа (test, vip7, vip30 и т.д.)
    """
    filename = f"{prefix}_{user_id}.txt"
    
    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE)
        drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        
        query = f"name='{filename}' and '{FOLDER_ID}' in parents and trashed=false"
        res = drive.files().list(q=query, fields="files(id)").execute()
        files = res.get('files', [])
        
        fd, tmp_path = tempfile.mkstemp(suffix=".txt")
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text_content)
            
        media = MediaFileUpload(tmp_path, mimetype="text/plain; charset=utf-8")
        
        if files:
            file_id = files[0]['id']
            drive.files().update(fileId=file_id, media_body=media).execute()
            try:
                drive.permissions().create(fileId=file_id, body={'type': 'anyone', 'role': 'reader'}).execute()
            except Exception:
                pass
        else:
            file_metadata = {'name': filename, 'parents': [FOLDER_ID]}
            file = drive.files().create(body=file_metadata, media_body=media, fields="id").execute()
            file_id = file.get("id")
            drive.permissions().create(fileId=file_id, body={'type': 'anyone', 'role': 'reader'}).execute()
            
        return f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&key={API_KEY}"
    except Exception as e:
        print(f"[GDrive] Ошибка API: {e}")
        return None
    finally:
        if os.path.exists(tmp_path): 
            os.remove(tmp_path)

def delete_subscription_file(user_id, prefix):
    filename = f"{prefix}_{user_id}.txt"
    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE)
        drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        query = f"name='{filename}' and '{FOLDER_ID}' in parents and trashed=false"
        res = drive.files().list(q=query, fields="files(id)").execute()
        files = res.get("files", [])
        for f in files:
            drive.files().delete(fileId=f["id"]).execute()
        return len(files)
    except Exception as e:
        print(f"[GDrive] Ошибка удаления {filename}: {e}")
        return 0

def update_active_test_posts(top20_keys_text: str) -> int:
    """Обновляет содержимое (первые 20 ключей) во всех активных канальных тестовых файлах post_*_0.txt на Google Drive."""
    import time, re, base64, urllib.request
    if not top20_keys_text.strip():
        return 0
    lines_20 = [l.strip() for l in top20_keys_text.splitlines() if l.strip() and not l.startswith("#")][:15]
    if not lines_20:
        return 0
    body_20 = "\n".join(lines_20)
    srv_cnt = len(lines_20)
    now_ts = int(time.time())
    updated = 0
    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE)
        drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        query = f"name contains 'post_' and name contains '_0.txt' and '{FOLDER_ID}' in parents and trashed=false"
        res = drive.files().list(q=query, fields="files(id, name)", orderBy="createdTime desc", pageSize=10).execute()
        files = res.get("files", [])
        for fobj in files:
            fid = fobj["id"]
            fname = fobj["name"]
            m_ts = re.match(r"^post_(\d+)_0\.txt$", fname)
            if not m_ts:
                continue
            created_ts = int(m_ts.group(1))
            if now_ts - created_ts > 48 * 3600:
                continue
            # Читаем старую шапку файла, чтобы сохранить точный expire_ts и часы теста
            old_header = ""
            try:
                url = f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media&key={API_KEY}"
                raw = urllib.request.urlopen(url, timeout=6).read().decode("utf-8", errors="ignore")
                hdr_lines = [ln for ln in raw.splitlines() if ln.startswith("#")]
                if hdr_lines:
                    new_hdr = []
                    for ln in hdr_lines:
                        if ln.startswith("#profile-title: base64:"):
                            try:
                                old_t = base64.b64decode(ln.split("base64:", 1)[1].strip()).decode("utf-8", errors="ignore")
                                new_t = re.sub(r"\(\d+\s+серверов\)", f"({srv_cnt} серверов)", old_t)
                                ln = "#profile-title: base64:" + base64.b64encode(new_t.encode("utf-8")).decode("utf-8")
                            except Exception:
                                pass
                        new_hdr.append(ln)
                    old_header = "\n".join(new_hdr) + "\n\n"
            except Exception:
                pass
            if not old_header:
                title_b64 = base64.b64encode(f"ArsenKeys⚡ | Тест ({srv_cnt} серверов)".encode("utf-8")).decode("utf-8")
                announce_b64 = base64.b64encode("🎁 Бесплатный тест!\n🤖 Бот: @ArsenHappBot".encode("utf-8")).decode("utf-8")
                old_header = (
                    f"#providerid eKcdssxi\n"
                    f"#profile-title: base64:{title_b64}\n"
                    f"#profile-update-interval: 1\n"
                    f"#support-url: https://t.me/ArsenSupportBot\n"
                    f"#profile-web-page-url: https://t.me/ArsenVipKeys\n"
                    f"#announce: base64:{announce_b64}\n"
                    f"#subscription-userinfo: upload=0; download=0; total=0; expire={created_ts + 7200}\n\n"
                )
            fd, tmp_path = tempfile.mkstemp(suffix=".txt")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tf:
                    tf.write(old_header + body_20)
                media = MediaFileUpload(tmp_path, mimetype="text/plain; charset=utf-8")
                drive.files().update(fileId=fid, media_body=media).execute()
                updated += 1
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
    except Exception as e:
        print(f"[GDrive] Ошибка обновления тестовых постов: {e}")
    return updated
