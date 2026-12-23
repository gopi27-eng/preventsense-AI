from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class FacilityBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    facility_type: Literal["hospital", "lab"]
    specialty: str = Field(..., min_length=1, max_length=120)
    city: str = Field(..., min_length=1, max_length=100)
    area: Optional[str] = Field(None, max_length=120)
    address: str = Field(..., min_length=1, max_length=300)
    phone: Optional[str] = Field(None, max_length=30)
    rating: float = Field(0.0, ge=0.0, le=5.0)
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0)
    image_url: Optional[str] = None
    


class FacilityCreate(FacilityBase):
    pass


class FacilityResponse(FacilityBase):
    id: int
    search_count: int = 0
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class NearbyFacilityResponse(FacilityResponse):
    distance_km: float = Field(..., ge=0.0)


class NearbySearchParams(BaseModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    radius_km: float = Field(5.0, gt=0.0, le=100.0)
    facility_type: Optional[Literal["hospital", "lab"]] = None
    specialty: Optional[str] = None
