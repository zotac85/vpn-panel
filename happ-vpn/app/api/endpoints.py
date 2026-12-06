from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from app.core.database import async_session
from app.services.subscription import get_user_by_token
from datetime import datetime
import os, base64

router = APIRouter()

@router.get("/sub/{token}", response_class=PlainTextResponse)
async def get_sub(token: str):
    async with async_session() as session:
        user = await get_user_by_token(session, token)
        if not user or datetime.utcnow() > user.expires_at:
            raise HTTPException(status_code=403, detail="Expired or not found")

        keys = ""
        if os.path.exists("/root/vpn-subscription/working_keys.txt"):
            with open("/root/vpn-subscription/working_keys.txt", "r") as f:
                keys = f.read().strip()

        count = len(keys.split('\n')) if keys else 0
        
        # Название подписки (Profile-Title)
        title_text = f"ArsenKeys⚡ | {count} серверов"
        title_b64 = base64.b64encode(title_text.encode()).decode()

        # Текст объявления (Announce) - ИЗМЕНИ ЗДЕСЬ ТЕКСТ И ССЫЛКИ
        announce_text = (
            "👋 Добро пожаловать в ArsenKeys VPN!\n\n"
            "📢 Наш канал: @ArsenVipKeys\n🤖 Наш бот: @ArsenHappBot\n"
            "🆘 Поддержка: @ArsenSupportBot\n\n"
            "Нажмите на кнопки ниже, чтобы открыть ссылки."
        )
        announce_b64 = base64.b64encode(announce_text.encode()).decode()

        return PlainTextResponse(content=keys, headers={
            "profile-title": f"base64:{title_b64}",
            "subscription-userinfo": f"expire={int(user.expires_at.timestamp())}",
            "support-url": "https://t.me/ArsenSupportBot",       # Ссылка на кнопку "Поддержка"
            "profile-web-page-url": "https://t.me/ArsenVipKeys",          # Ссылка на кнопку "Страница подписки" (поставил твой канал)
            "profile-update-interval": "12",
            "announce": f"base64:{announce_b64}"
        })
