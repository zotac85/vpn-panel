from typing import Callable, Dict, Any, Awaitable
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Message
from app.core.config import settings

class CleanChatMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        if isinstance(event, Message):
            state = data.get("state")
            cur_state = await state.get_state() if state else None
            is_adm = bool(event.from_user and event.from_user.id == settings.ADMIN_ID)
            if cur_state is not None or is_adm or event.document:
                pass
            elif event.text and (event.text.startswith("/") or "://" in event.text):
                pass
            else:
                try:
                    await event.delete()
                except Exception:
                    pass

        return await handler(event, data)
