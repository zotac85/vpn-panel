from fastapi import FastAPI
from contextlib import asynccontextmanager
from app.api.endpoints import router
from app.core.database import init_db

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db() # Создаем таблицы при старте
    yield

app = FastAPI(lifespan=lifespan)
app.include_router(router)
