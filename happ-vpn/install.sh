#!/bin/bash
set -e

# Проверка на root
if [ "$EUID" -ne 0 ]; then
  echo "Пожалуйста, запустите скрипт от имени root (sudo bash install.sh)"
  exit 1
fi

echo "=== Добро пожаловать в установщик ArsenKeys VPN ==="
echo "Пожалуйста, ответьте на несколько вопросов для настройки."

read -p "Введите ваш домен (например, sub.mydomain.com): " DOMAIN
read -p "Введите ваш Email (для SSL сертификата): " EMAIL
read -p "Введите BOT_TOKEN (от BotFather): " BOT_TOKEN
read -p "Введите ваш Telegram ID (только цифры): " ADMIN_ID
read -p "Введите Telegram API_ID: " API_ID
read -p "Введите Telegram API_HASH: " API_HASH

echo "⏳ Обновление системы и установка зависимостей (это займет пару минут)..."
apt update && apt upgrade -y
apt install -y python3 python3-pip python3-venv git nginx certbot python3-certbot-nginx sqlite3 unzip curl wget build-essential

echo "⏳ Настройка Python окружения..."
cd /root/vpn-subscription
python3 -m venv venv
source venv/bin/activate
pip install fastapi uvicorn sqlalchemy aiogram python-dotenv aiosqlite telethon requests cryptography greenlet

echo "📝 Создание файлов конфигурации..."
cat << ENV_END > .env
BOT_TOKEN=$BOT_TOKEN
ADMIN_ID=$ADMIN_ID
DB_URL=sqlite+aiosqlite:///./subscriptions.db
ENV_END

cat << ENV_PARSER > .env.parser
API_ID=$API_ID
API_HASH=$API_HASH
ENV_PARSER

echo "🗄️ Инициализация базы данных..."
sqlite3 /root/vpn-subscription/subscriptions.db "CREATE TABLE IF NOT EXISTS settings (key VARCHAR PRIMARY KEY, value VARCHAR); INSERT OR IGNORE INTO settings (key, value) VALUES ('cdn_ip', '104.18.0.16');"

echo "🌐 Настройка Nginx..."
cat << NGINX_END > /etc/nginx/sites-available/happ-sub
server {
    listen 80;
    server_name $DOMAIN;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
    }
}
NGINX_END
ln -sf /etc/nginx/sites-available/happ-sub /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default
systemctl restart nginx

echo "🔒 Получение SSL сертификата..."
certbot --nginx -d $DOMAIN --non-interactive --agree-tos -m $EMAIL --redirect

echo "⚙️ Создание служб Systemd..."
cat << SYSTEMD_API > /etc/systemd/system/vpn-api.service
[Unit]
Description=VPN API
After=network.target
[Service]
User=root
WorkingDirectory=/root/vpn-subscription
Environment="PYTHONPATH=/root/vpn-subscription"
ExecStart=/root/vpn-subscription/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
[Install]
WantedBy=multi-user.target
SYSTEMD_API

cat << SYSTEMD_BOT > /etc/systemd/system/vpn-bot.service
[Unit]
Description=VPN Bot
After=network.target
[Service]
User=root
WorkingDirectory=/root/vpn-subscription
Environment="PYTHONPATH=/root/vpn-subscription"
ExecStart=/root/vpn-subscription/venv/bin/python app/bot/main.py
Restart=always
[Install]
WantedBy=multi-user.target
SYSTEMD_BOT

systemctl daemon-reload
systemctl enable vpn-api vpn-bot
systemctl start vpn-api vpn-bot

echo "🛠 Установка Xray-knife..."
cd /tmp
wget -q https://github.com/lilendian0x00/xray-knife/releases/latest/download/Xray-knife-linux-64.zip
unzip -o -q Xray-knife-linux-64.zip
cp xray-knife /usr/local/bin/
chmod +x /usr/local/bin/xray-knife

echo "🦀 Установка Rust и hpwnr (займет 2-3 минуты)..."
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
source $HOME/.cargo/env
cargo install --git https://github.com/Omegaplexx/hpwnr.git

echo "⏰ Настройка авто-парсинга (каждый час)..."
(crontab -l 2>/dev/null; echo "0 * * * * cd /root/vpn-subscription && /root/vpn-subscription/venv/bin/python parser.py >> /root/vpn-subscription/parser.log 2>&1") | crontab -

echo "====================================================="
echo "✅ УСТАНОВКА УСПЕШНО ЗАВЕРШЕНА!"
echo "Ваш бот готов к работе. Зайдите в Telegram и напишите /start."
echo "Домен для подписок: https://$DOMAIN/sub/TOKEN"
echo "====================================================="
