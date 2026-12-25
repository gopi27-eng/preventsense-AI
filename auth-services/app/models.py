from sqlalchemy import Column, DateTime, Float, Integer, String
from sqlalchemy.sql import func

try:
    from .database import Base
except ImportError:
    from database import Base  # Allows running `python models.py` directly


class User(Base):
    __tablename__ = "users"

    userid = Column(Integer, primary_key=True, index=True)
    email_id = Column(String(255), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default="user", server_default="user")
    name = Column(String(100), nullable=True)
    age = Column(Integer, nullable=True)
    weight = Column(Float, nullable=True)
    height = Column(Float, nullable=True)
    gender = Column(String(20), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

