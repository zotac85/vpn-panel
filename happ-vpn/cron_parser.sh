#!/bin/bash
cd /root/vpn-subscription

# Создаем файл блокировки
exec 200>/var/lock/parser.lock

if ! flock -n 200; then
    echo "⏳ Парсер уже выполняется."
    exit 1
fi

# Запускаем парсер (он обновит working_keys.txt свежими ключами)
./venv/bin/python parser.py force

# Заливка на Drive больше не нужна, так как бот делает это сам при запросе!
