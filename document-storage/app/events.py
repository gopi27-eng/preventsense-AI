import json
import logging
import os
import redis.asyncio as redis

logger = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/1")
CHANNEL = "document_events"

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
    minio_url: str | None = None,
) -> None:
    payload: dict = {
        "event": event,
        "document_id": str(document_id),
        "user_id": str(user_id),
    }
    if minio_url:
        payload["minio_url"] = minio_url

    try:
        client = get_redis_client()
        await client.publish(CHANNEL, json.dumps(payload))
        logger.info("Published %s event for document %s", event, document_id)
    except Exception as exc:
        # Don't fail the user's upload/delete HTTP request if Redis is temporarily down
        logger.error("Failed to publish %s event for document %s: %s", event, document_id, exc)
