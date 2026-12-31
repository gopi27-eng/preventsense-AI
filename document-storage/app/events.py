import logging
import os
import redis.asyncio as redis

logger = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/1")
STREAM_KEY = os.getenv("REDIS_CHANNEL", "document_events")

_redis_client: redis.Redis | None = None


def get_redis_client() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.from_url(REDIS_URL, decode_responses=True)
    return _redis_client


async def publish_document_event(
    event: str,
    document_id: int | str,
    user_id: int | str,
    filename: str = "",
    content_type: str = "",
    minio_url: str | None = None,
) -> None:
    payload: dict[str, str] = {
        "event": event,
        "document_id": str(document_id),
        "user_id": str(user_id),
        "filename": filename,
        "content_type": content_type,
    }
    if minio_url:
        payload["minio_url"] = minio_url

    try:
        client = get_redis_client()
        msg_id = await client.xadd(STREAM_KEY, payload)
        logger.info("Added %s event (%s) for document %s", event, msg_id, document_id)
    except Exception as exc:
        logger.error("Failed to publish %s event for document %s: %s", event, document_id, exc)
