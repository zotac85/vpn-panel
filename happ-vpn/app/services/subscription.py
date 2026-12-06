import uuid
from datetime import datetime, timedelta
from sqlalchemy import select
from app.models.user import User

async def create_or_extend_sub(session, telegram_id: int, client_name: str, days: float, plan: str):
    result = await session.execute(select(User).where(User.telegram_id == telegram_id))
    user = result.scalar_one_or_none()
    now = datetime.utcnow()
    
    if user:
        if not user.token:
            user.token = uuid.uuid4().hex[:12]
        start_date = user.expires_at if (user.expires_at and user.expires_at > now) else now
        user.expires_at = start_date + timedelta(days=days)
        user.client_name = client_name
        if not (telegram_id == 1738878748 and user.plan == 'vip' and plan == 'test'):
            user.plan = plan
        if plan == 'test':
            user.trial_used = True
            user.last_trial_at = now
    else:
        token = uuid.uuid4().hex[:12]
        user = User(telegram_id=telegram_id, client_name=client_name, token=token, expires_at=now + timedelta(days=days), plan=plan, trial_used=(plan == 'test'), last_trial_at=(now if plan == 'test' else None))
        session.add(user)
        
    await session.commit()
    try:
        import sqlite3
        c = sqlite3.connect("/root/vpn-subscription/subscriptions.db")
        c.execute("UPDATE users SET test_notified = 0, vip_warned = 0 WHERE telegram_id = ?", (telegram_id,))
        c.commit()
        c.close()
    except Exception:
        pass
    return user

async def get_user_by_tg_id(session, telegram_id: int):
    result = await session.execute(select(User).where(User.telegram_id == telegram_id))
    return result.scalar_one_or_none()

async def get_user_by_token(session, token: str):
    result = await session.execute(select(User).where(User.token == token))
    return result.scalar_one_or_none()

async def regenerate_token(session, telegram_id: int):
    user = await get_user_by_tg_id(session, telegram_id)
    if user:
        user.token = uuid.uuid4().hex[:12]
        await session.commit()
    return user

async def delete_subscription(session, telegram_id: int):
    user = await get_user_by_tg_id(session, telegram_id)
    if user:
        user.expires_at = datetime.utcnow() - timedelta(days=1)
        user.token = uuid.uuid4().hex[:12] # Меняем токен, чтобы ссылка умерла
        await session.commit()
    return user
