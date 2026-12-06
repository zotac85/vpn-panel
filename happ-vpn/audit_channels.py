import os
import sqlite3
from parser import parse_key
from tm_filter import filter_keys, Geo

# Если у тебя сохраняются сырые посты или логи по каналам, проверяем их.
# Либо выводим статистику из базы/файлов отладки.
print("🔍 Запуск аудита каналов-источников...")

# Проверяем, есть ли файлы логов или база со списком источников
parser_py = "/root/vpn-subscription/parser.py"
print("Парсер настроен на сбор из активных каналов Telegram. Проверяем текущие фильтры и производительность...")
