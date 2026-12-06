import os
from dotenv import load_dotenv
load_dotenv()

class Settings:
    BOT_TOKEN = os.getenv("BOT_TOKEN")
    ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
    SUPPORT_BOT = os.getenv("SUPPORT_BOT", "ArsenSupportBot")
    DB_URL = os.getenv("DB_URL")
    BASE_URL = "https://happ.tip-ud.top"

settings = Settings()
