import sqlite3, time, os, re
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

DB_PATH = "/root/vpn-subscription/subscriptions.db"
TOKEN_FILE = "/root/vpn-subscription/token.json"
FOLDER_ID = "1cVQG5b0CP4ZF9cYNrRqtHfBnM7yvjYGo"

def get_active_users():
    active = set()
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        now = int(time.time())
        cursor.execute("SELECT telegram_id FROM users WHERE strftime('%s', expires_at) > ?", (now,))
        for row in cursor.fetchall(): active.add(str(row[0]))
        conn.close()
    except: pass
    return active

def clean_drive():
    active_users = get_active_users()
    creds = Credentials.from_authorized_user_file(TOKEN_FILE)
    drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    results = drive.files().list(
        q=f"'{FOLDER_ID}' in parents and trashed=false and name contains '.txt'",
        fields="files(id, name, createdTime)", pageSize=1000
    ).execute()
    
    now = time.time()
    
    for f in results.get('files', []):
        filename = f['name']
        file_id = f['id']
        created_time = f.get('createdTime')
        
        # 1. Удаляем публичные тесты старше 24 часов
        if filename.startswith("test_pub_"):
            try:
                from datetime import datetime
                # Формат времени Google: 2023-11-21T10:00:00.000Z
                dt = datetime.strptime(created_time, "%Y-%m-%dT%H:%M:%S.%fZ")
                if now - dt.timestamp() > 86400: # 24 часа
                    drive.files().delete(fileId=file_id).execute()
                    print(f"🗑 Удален публичный тест: {filename}")
            except: pass
            continue

        # 2. Удаляем персональные файлы истекших юзеров
        match = re.search(r'_(\d+)\.txt$', filename)
        if match:
            user_id = match.group(1)
            if user_id != "0" and user_id not in active_users:
                try:
                    drive.files().delete(fileId=file_id).execute()
                    print(f"🗑 Удален файл юзера: {filename}")
                except Exception as e: print(f"❌ {e}")

if __name__ == "__main__":
    clean_drive()
