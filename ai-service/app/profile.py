import logging
from typing import Optional
import httpx

from .config import settings

logger = logging.getLogger(__name__)

# Shared client for connection pooling across requests
_http_client: Optional[httpx.AsyncClient] = None


def get_http_client() -> httpx.AsyncClient:
    """Return a shared AsyncClient instance for connection pooling."""
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=5.0)
    return _http_client


async def close_http_client() -> None:
    """Close the shared AsyncClient cleanly on app shutdown."""
    global _http_client
    if _http_client is not None and not _http_client.is_closed:
        await _http_client.aclose()
        _http_client = None


def _safe_float(value) -> Optional[float]:
    """Safely convert a value to float, returning None if invalid."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bmi_category(bmi: float) -> str:
    if bmi < 18.5:
        return "Underweight"
    if bmi < 25.0:
        return "Normal"
    if bmi < 30.0:
        return "Overweight"
    return "Obese"


async def fetch_user_profile(bearer_token: str) -> Optional[dict]:
    """Fetch user demographics from auth-service and calculate BMI."""
    url = f"{settings.AUTH_SERVICE_URL.rstrip('/')}/{settings.AUTH_PROFILE_PATH.lstrip('/')}"
    headers = {"Authorization": f"Bearer {bearer_token}"}

    try:
        client = get_http_client()
        resp = await client.get(url, headers=headers)
        if resp.status_code != 200:
            logger.warning("auth-service %s returned status %s", url, resp.status_code)
            return None
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Could not fetch profile from auth-service: %s", exc)
        return None

    weight = _safe_float(data.get("weight"))
    height_cm = _safe_float(data.get("height"))

    bmi = None
    bmi_status = None
    if weight is not None and height_cm is not None and weight > 0 and height_cm > 0:
        height_m = height_cm / 100.0
        bmi = round(weight / (height_m ** 2), 1)
        bmi_status = _bmi_category(bmi)

    profile = {
        "name": data.get("name"),
        "age": data.get("age"),
        "gender": data.get("gender"),
        "weight_kg": weight,
        "height_cm": height_cm,
        "bmi": bmi,
        "bmi_category": bmi_status,
    }
    return profile if any(v is not None for v in profile.values()) else None


def format_profile_context(profile: Optional[dict]) -> str:
    if not profile:
        return ""
    parts = []
    if profile.get("name"):
        parts.append(f"Name: {profile['name']}")
    if profile.get("age") is not None:
        parts.append(f"Age: {profile['age']}")
    if profile.get("gender"):
        parts.append(f"Gender: {profile['gender']}")
    if profile.get("height_cm") is not None:
        parts.append(f"Height: {profile['height_cm']} cm")
    if profile.get("weight_kg") is not None:
        parts.append(f"Weight: {profile['weight_kg']} kg")
    if profile.get("bmi") is not None:
        parts.append(f"BMI: {profile['bmi']} ({profile.get('bmi_category', '')})")
    return ", ".join(parts)
