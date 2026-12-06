#!/bin/bash
set -e

BACKUP_ROOT="/root/daily_backups"
SUPPORT_CONF="/etc/UDPCustom/support_bot.conf"
DATE=$(date +%Y-%m-%d_%H-%M)
DEST="$BACKUP_ROOT/$DATE"
ARCHIVE="$BACKUP_ROOT/full_backup_${DATE}.tar.gz"
mkdir -p "$DEST"
chmod 700 "$BACKUP_ROOT"

read -r OK_CNT ERR_CNT < <(python3 - "$DEST" << 'PY'
import sys, os, shutil, sqlite3

dest = sys.argv[1]
dbs = [
    "/etc/UDPCustom/vpn.db",
    "/etc/UDPCustom/support.db",
    "/etc/UDPCustom/bot_issued.db",
    "/etc/UDPCustom/verified_users.db",
    "/etc/UDPCustom/user_tg_map.db",
    "/etc/UDPCustom/users.db",
    "/etc/UDPCustom/referrals.db",
    "/etc/UDPCustom/referral_bonus.db",
    "/opt/happ-vpn/vpn.db",
    "/opt/happ-vpn/subscriptions.db",
    "/opt/happ-vpn/guides_history.db",
    "/opt/happ-vpn/news_history.db",
]

ok = err = 0
for path in dbs:
    if not (os.path.isfile(path) and os.path.getsize(path) > 0):
        continue
    name = path.lstrip("/").replace("/", "_")
    out_path = os.path.join(dest, name)
    try:
        with open(path, "rb") as f:
            hdr = f.read(16)
        if hdr.startswith(b"SQLite format 3"):
            src = sqlite3.connect(path, timeout=30.0)
            dst = sqlite3.connect(out_path)
            src.backup(dst)
            dst.close()
            src.close()
        else:
            shutil.copy2(path, out_path)
        ok += 1
    except Exception:
        err += 1
print(ok, err)
PY
)

# Только текстовые конфиги и JSON из /etc/UDPCustom (без бинарников xray и geo-баз)
tar -czf "$DEST/udpcustom_configs.tar.gz" -C /etc/UDPCustom \
    --include='*.conf' --include='*.txt' --include='*.json' --include='*.sh' \
    --exclude='*.db*' --exclude='*.bak*' --exclude='*.corrupt*' \
    . 2>/dev/null || \
find /etc/UDPCustom -maxdepth 2 -type f \( -name "*.conf" -o -name "*.txt" -o -name "*.json" \) \
    -tar -czf "$DEST/udpcustom_configs.tar.gz" -T - 2>/dev/null || true

# Конфиги и .env второго бота (/opt/happ-vpn)
find /opt/happ-vpn -maxdepth 2 -type f \( -name ".env*" -o -name "*.conf" -o -name "*.json" -o -name "*.txt" \) \
    | tar -czf "$DEST/happ_vpn_configs.tar.gz" -T - 2>/dev/null || true

tar -czf "$ARCHIVE" -C "$BACKUP_ROOT" "$DATE"
rm -rf "$DEST"

find "$BACKUP_ROOT" -maxdepth 1 -name "full_backup_*.tar.gz" -mtime +14 -delete 2>/dev/null || true

SIZE=$(du -h "$ARCHIVE" | cut -f1)
HOSTNAME=$(hostname)
MSG="💾 Ежедневный автобэкап (оба бота): ${HOSTNAME}
📦 full_backup_${DATE}.tar.gz (${SIZE})
🗄 Баз сохранено: ${OK_CNT}, ошибок: ${ERR_CNT}"

if [ -f "$SUPPORT_CONF" ]; then
    TG_TOKEN=$(grep -oP '(?<=BOT_TOKEN=")[^"]+' "$SUPPORT_CONF" | head -1)
    TG_ADMIN=$(grep -oP '(?<=ADMIN_ID=")[^"]+' "$SUPPORT_CONF" | head -1)
    if [ -n "$TG_TOKEN" ] && [ -n "$TG_ADMIN" ] && [ -f "$ARCHIVE" ]; then
        curl -s -F "chat_id=${TG_ADMIN}" \
             -F "caption=${MSG}" \
             -F "document=@${ARCHIVE}" \
             "https://api.telegram.org/bot${TG_TOKEN}/sendDocument"
        echo ""
    fi
fi
