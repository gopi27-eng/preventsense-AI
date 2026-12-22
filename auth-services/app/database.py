import os
from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

load_dotenv()

# 1. Quote the env variable name; ensure the URL uses an async driver (e.g., postgresql+asyncpg)
DATABASE_URL = os.getenv("DATABASE_URL","postgresql+asyncpg://user:password@db:5432/healthcare")
if not DATABASE_URL:
    raise ValueError("DATABASE_URL environment variable is not set")

engine = create_async_engine(DATABASE_URL, echo=False)

# async_sessionmaker is the standard SQLAlchemy 2.0 factory for async sessions
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

class Base(DeclarativeBase):
    pass

async def get_db():
    # 2. Use the configured factory (AsyncSessionLocal) instead of raw AsyncSession
    async with AsyncSessionLocal() as session:
        yield session
