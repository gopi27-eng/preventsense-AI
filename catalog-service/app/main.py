import hashlib
import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

import redis.asyncio as redis
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from geoalchemy2 import Geography
from sqlalchemy import cast, func, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from .auth import get_current_user, get_current_user_id, get_optional_user_id
from .database import Base, engine, get_db
from .models import Facility
from .schema import (
    FacilityCreate,
    FacilityResponse,
    NearbyFacilityResponse,
    NearbySearchParams,
)

logger = logging.getLogger(__name__)

GEOGRAPHY_POINT = Geography(geometry_type="POINT", srid=4326)
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
CACHE_TTL_SECONDS = int(os.getenv("CATALOG_CACHE_TTL", "120"))
RECENT_HISTORY_LIMIT = 10

redis_client: Optional[redis.Redis] = None


def _make_cache_key(prefix: str, params: dict) -> str:
    raw = json.dumps(params, sort_keys=True, default=str)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"catalog:{prefix}:{digest}"


async def _cache_get(key: str) -> Optional[list]:
    if not redis_client:
        return None
    try:
        cached = await redis_client.get(key)
        return json.loads(cached) if cached else None
    except Exception as exc:
        logger.warning("Redis GET failed for %s: %s", key, exc)
        return None


async def _cache_set(key: str, value: list, ttl: int = CACHE_TTL_SECONDS) -> None:
    if not redis_client:
        return
    try:
        await redis_client.setex(key, ttl, json.dumps(value, default=str))
    except Exception as exc:
        logger.warning("Redis SET failed for %s: %s", key, exc)


async def _invalidate_catalog_cache() -> None:
    if not redis_client:
        return
    try:
        for pattern in ("catalog:nearby:*", "catalog:list:*"):
            keys = [k async for k in redis_client.scan_iter(match=pattern)]
            if keys:
                await redis_client.delete(*keys)
    except Exception as exc:
        logger.warning("Redis cache invalidation failed: %s", exc)


async def _record_recent_facility(user_id: int, facility_data: dict) -> None:
    if not redis_client:
        return
    key = f"catalog:recent:{user_id}"
    payload = json.dumps(facility_data, default=str)
    try:
        # Remove duplicates of the same facility before pushing to front
        existing = await redis_client.lrange(key, 0, RECENT_HISTORY_LIMIT - 1)
        for item in existing:
            try:
                if json.loads(item).get("id") == facility_data.get("id"):
                    await redis_client.lrem(key, 0, item)
            except json.JSONDecodeError:
                continue
        await redis_client.lpush(key, payload)
        await redis_client.ltrim(key, 0, RECENT_HISTORY_LIMIT - 1)
    except Exception as exc:
        logger.warning("Redis recent history update failed for user %s: %s", user_id, exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global redis_client

    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.create_all)

    try:
        redis_client = redis.from_url(REDIS_URL, decode_responses=True)
        await redis_client.ping()
        logger.info("Connected to Redis at %s", REDIS_URL)
    except Exception as exc:
        logger.warning("Redis unavailable (%s). Continuing without cache.", exc)
        redis_client = None

    yield

    if redis_client:
        await redis_client.close()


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
    redis_ok = False
    if redis_client:
        try:
            redis_ok = bool(await redis_client.ping())
        except Exception:
            redis_ok = False
    return {
        "status": "healthy",
        "service": "catalog-service",
        "redis": "connected" if redis_ok else "unavailable",
    }


@app.get("/catalog/facilities/nearby", response_model=list[NearbyFacilityResponse])
async def get_nearby_facilities(
    params: NearbySearchParams = Depends(),
    db: AsyncSession = Depends(get_db),
):
    cache_key = _make_cache_key("nearby", params.model_dump())
    cached = await _cache_get(cache_key)
    if cached is not None:
        return cached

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

    response_items = [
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
            image_url=f.image_url,
            search_count=f.search_count,
            created_at=f.created_at,
            distance_km=round(float(dist), 2),
        )
        for f, dist in rows
    ]

    await _cache_set(cache_key, [item.model_dump(mode="json") for item in response_items])
    return response_items


@app.get("/catalog/facilities/recent", response_model=list[FacilityResponse])
async def get_recent_facilities(
    user_id: int = Depends(get_current_user_id),
):
    if not redis_client:
        return []
    key = f"catalog:recent:{user_id}"
    try:
        items = await redis_client.lrange(key, 0, RECENT_HISTORY_LIMIT - 1)
        return [json.loads(item) for item in items]
    except Exception as exc:
        logger.warning("Redis recent fetch failed for user %s: %s", user_id, exc)
        return []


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
    cache_key = _make_cache_key(
        "list",
        {
            "facility_type": facility_type,
            "specialty": specialty,
            "city": city,
            "q": q,
            "min_rating": min_rating,
            "limit": limit,
            "offset": offset,
        },
    )
    cached = await _cache_get(cache_key)
    if cached is not None:
        return cached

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
    facilities = result.scalars().all()

    serialized = [
        FacilityResponse.model_validate(f).model_dump(mode="json")
        for f in facilities
    ]
    await _cache_set(cache_key, serialized)
    return serialized


@app.get("/catalog/facilities/{facility_id}", response_model=FacilityResponse)
async def get_facility(
    facility_id: int,
    user_id: Optional[int] = Depends(get_optional_user_id),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Facility).where(Facility.id == facility_id))
    facility = result.scalars().first()
    if not facility:
        raise HTTPException(status_code=404, detail="Facility not found")

    facility.search_count += 1
    await db.commit()
    await db.refresh(facility)

    if user_id is not None:
        await _record_recent_facility(
            user_id,
            FacilityResponse.model_validate(facility).model_dump(mode="json"),
        )

    return facility


# --- Protected write endpoints (require JWT from auth-service) ---

@app.post(
    "/catalog/facilities",
    response_model=FacilityResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_facility(
    payload: FacilityCreate,
    _user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Later, swap get_current_user -> require_role("admin") when admin role is added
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

    await _invalidate_catalog_cache()
    return facility


@app.delete("/catalog/facilities/{facility_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_facility(
    facility_id: int,
    _user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Later, swap get_current_user -> require_role("admin") when admin role is added
    result = await db.execute(select(Facility).where(Facility.id == facility_id))
    facility = result.scalars().first()
    if not facility:
        raise HTTPException(status_code=404, detail="Facility not found")

    await db.delete(facility)
    await db.commit()

    await _invalidate_catalog_cache()
