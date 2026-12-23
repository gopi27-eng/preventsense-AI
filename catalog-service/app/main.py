from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from geoalchemy2 import Geography
from sqlalchemy import cast, func, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from .auth import get_current_user_id
from .database import Base, engine, get_db
from .models import Facility
from .schema import (
    FacilityCreate,
    FacilityResponse,
    NearbyFacilityResponse,
    NearbySearchParams,
)

GEOGRAPHY_POINT = Geography(geometry_type="POINT", srid=4326)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.create_all)
    yield


app = FastAPI(title="Health catalog service", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "catalog-service"}


@app.get("/catalog/facilities/nearby", response_model=list[NearbyFacilityResponse])
async def get_nearby_facilities(
    params: NearbySearchParams = Depends(),
    db: AsyncSession = Depends(get_db),
):
    user_point = cast(
        func.ST_SetSRID(func.ST_MakePoint(params.longitude, params.latitude), 4326),
        GEOGRAPHY_POINT,
    )
    distance_meters = func.ST_Distance(Facility.location, user_point)
    distance_km_expr = (distance_meters / 1000.0).label("distance_km")

    stmt = select(Facility, distance_km_expr).where(
        Facility.location.is_not(None),
        func.ST_DWithin(Facility.location, user_point, params.radius_km * 1000.0),
    )

    if params.facility_type:
        stmt = stmt.where(Facility.facility_type == params.facility_type.lower())
    if params.specialty:
        stmt = stmt.where(
            or_(
                Facility.specialty.ilike(f"%{params.specialty}%"),
                func.similarity(Facility.specialty, params.specialty) > 0.3,
            )
        )

    stmt = stmt.order_by(distance_meters.asc(), Facility.rating.desc())

    result = await db.execute(stmt)
    rows = result.all()

    return [
        NearbyFacilityResponse(
            id=f.id,
            name=f.name,
            facility_type=f.facility_type,
            specialty=f.specialty,
            city=f.city,
            area=f.area,
            address=f.address,
            phone=f.phone,
            rating=f.rating,
            latitude=f.latitude,
            longitude=f.longitude,
            search_count=f.search_count,
            created_at=f.created_at,
            distance_km=round(float(dist), 2),
        )
        for f, dist in rows
    ]


@app.get("/catalog/facilities", response_model=list[FacilityResponse])
async def list_catalog(
    facility_type: Optional[str] = Query(None, description="hospital or lab"),
    specialty: Optional[str] = Query(None),
    city: Optional[str] = Query(None),
    q: Optional[str] = Query(None, description="Search by name, specialty, or area"),
    min_rating: Optional[float] = Query(None, ge=0.0, le=5.0),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Facility)

    if facility_type:
        stmt = stmt.where(Facility.facility_type == facility_type.lower())
    if specialty:
        stmt = stmt.where(
            or_(
                Facility.specialty.ilike(f"%{specialty}%"),
                func.similarity(Facility.specialty, specialty) > 0.3,
            )
        )
    if city:
        stmt = stmt.where(
            or_(
                Facility.city.ilike(f"%{city}%"),
                func.similarity(Facility.city, city) > 0.3,
            )
        )
    if min_rating is not None:
        stmt = stmt.where(Facility.rating >= min_rating)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(
            or_(
                Facility.name.ilike(pattern),
                Facility.specialty.ilike(pattern),
                Facility.area.ilike(pattern),
                func.similarity(Facility.name, q) > 0.3,
                func.similarity(Facility.specialty, q) > 0.3,
                func.similarity(Facility.area, q) > 0.3,
            )
        )

    stmt = (
        stmt.order_by(Facility.rating.desc(), Facility.search_count.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@app.get("/catalog/facilities/{facility_id}", response_model=FacilityResponse)
async def get_facility(
    facility_id: int,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Facility).where(Facility.id == facility_id))
    facility = result.scalars().first()
    if not facility:
        raise HTTPException(status_code=404, detail="Facility not found")

    facility.search_count += 1
    await db.commit()
    await db.refresh(facility)
    return facility


# --- Protected write endpoints (require JWT from auth-service) ---

@app.post(
    "/catalog/facilities",
    response_model=FacilityResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_facility(
    payload: FacilityCreate,
    _user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    data = payload.model_dump()
    if data.get("latitude") is not None and data.get("longitude") is not None:
        data["location"] = cast(
            func.ST_SetSRID(func.ST_MakePoint(data["longitude"], data["latitude"]), 4326),
            GEOGRAPHY_POINT,
        )

    facility = Facility(**data)
    db.add(facility)
    await db.commit()
    await db.refresh(facility)
    return facility


@app.delete("/catalog/facilities/{facility_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_facility(
    facility_id: int,
    _user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Facility).where(Facility.id == facility_id))
    facility = result.scalars().first()
    if not facility:
        raise HTTPException(status_code=404, detail="Facility not found")

    await db.delete(facility)
    await db.commit()
