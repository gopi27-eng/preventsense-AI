from geoalchemy2 import Geography
from sqlalchemy import Column, DateTime, Float, Integer, String
from sqlalchemy.sql import func
from .database import Base


class Facility(Base):
    __tablename__ = "facilities"

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False, index=True)
    facility_type = Column(String(50), nullable=False, index=True)  # "hospital" or "lab"
    specialty = Column(String(120), nullable=False, index=True)     # e.g., "Cardiology", "Diagnostics"
    city = Column(String(100), nullable=False, index=True)
    area = Column(String(120), nullable=True)
    address = Column(String(300), nullable=False)
    phone = Column(String(30), nullable=True)
    rating = Column(Float, nullable=False, default=0.0)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    location = Column(Geography(geometry_type="POINT", srid=4326), nullable=True)
    search_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    image_url = Column(String(500),nullable=True)
