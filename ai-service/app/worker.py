import asyncio
import logging
import redis.asyncio as redis
from redis.exceptions import ResponseError

from .config import settings
from .database import (
    close_db_pool,
    delete_document_chunks,
    init_db_pool,
    init_vector_table,
)
from .ingestion import process_document_upload

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def ensure_consumer_group(client: redis.Redis) -> None:
    try:
        await client.xgroup_create(
            name=settings.REDIS_CHANNEL,
            groupname=settings.REDIS_GROUP,
            id="0",
            mkstream=True,
        )
        logger.info("Created Redis consumer group %s", settings.REDIS_GROUP)
    except ResponseError as exc:
        if "BUSYGROUP" in str(exc):
            logger.info("Consumer group %s already exists", settings.REDIS_GROUP)
        else:
            raise


async def run_worker() -> None:
    init_db_pool()
    init_vector_table()

    client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    await ensure_consumer_group(client)

    logger.info(
        "AI Worker started on stream '%s' (group='%s', consumer='%s')",
        settings.REDIS_CHANNEL,
        settings.REDIS_GROUP,
        settings.REDIS_CONSUMER,
    )

    try:
        while True:
            entries = await client.xreadgroup(
                groupname=settings.REDIS_GROUP,
                consumername=settings.REDIS_CONSUMER,
                streams={settings.REDIS_CHANNEL: ">"},
                count=5,
                block=5000,
            )
            if not entries:
                continue

            for stream_name, messages in entries:
                for msg_id, data in messages:
                    event = data.get("event")
                    doc_id = data.get("document_id", "")

                    try:
                        user_id = int(data.get("user_id", 0))
                        if not doc_id or user_id <= 0:
                            logger.warning(
                                "Skipping malformed event %s (%s): %s",
                                msg_id,
                                event,
                                data,
                            )
                            await client.xack(stream_name, settings.REDIS_GROUP, msg_id)
                            continue

                        if event == "uploaded":
                            minio_url = data.get("minio_url")
                            if not minio_url:
                                logger.warning(
                                    "Skipping uploaded event %s without minio_url (doc %s)",
                                    msg_id,
                                    doc_id,
                                )
                                await client.xack(stream_name, settings.REDIS_GROUP, msg_id)
                                continue

                            await process_document_upload(
                                user_id=user_id,
                                document_id=doc_id,
                                filename=data.get("filename", f"doc-{doc_id}"),
                                content_type=data.get("content_type", "application/pdf"),
                                minio_url=minio_url,
                            )

                        elif event == "deleted":
                            deleted = await asyncio.to_thread(
                                delete_document_chunks,
                                user_id=user_id,
                                document_id=doc_id,
                            )
                            logger.info(
                                "Deleted %d chunk(s) for document %s (user %s)",
                                deleted,
                                doc_id,
                                user_id,
                            )

                        else:
                            logger.warning("Ignoring unknown event '%s' (%s)", event, msg_id)

                        await client.xack(stream_name, settings.REDIS_GROUP, msg_id)
                    except Exception as exc:
                        logger.exception("Failed processing message %s: %s", msg_id, exc)
    finally:
        await client.aclose()
        close_db_pool()


if __name__ == "__main__":
    asyncio.run(run_worker())
