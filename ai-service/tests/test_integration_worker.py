import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app import worker


@pytest.mark.asyncio
async def test_worker_handles_upload_and_delete_events():
    fake_messages = [
        (
            "document_events",
            [
                (
                    "1-0",
                    {
                        "event": "uploaded",
                        "document_id": "42",
                        "user_id": "7",
                        "filename": "chest_xray.png",
                        "content_type": "image/png",
                        "minio_url": "http://minio:9000/healthcare-docs/xray.png",
                    },
                ),
                (
                    "2-0",
                    {
                        "event": "deleted",
                        "document_id": "42",
                        "user_id": "7",
                    },
                ),
            ],
        )
    ]

    fake_redis = MagicMock()
    fake_redis.xgroup_create = AsyncMock()
    # Return one batch, then raise CancelledError to exit the infinite loop cleanly
    fake_redis.xreadgroup = AsyncMock(side_effect=[fake_messages, asyncio.CancelledError()])
    fake_redis.xack = AsyncMock()
    fake_redis.aclose = AsyncMock()

    with (
        patch.object(worker, "init_db_pool"),
        patch.object(worker, "init_vector_table"),
        patch.object(worker, "close_db_pool"),
        patch.object(worker.redis, "from_url", return_value=fake_redis),
        patch.object(worker, "process_document_upload", new=AsyncMock(return_value=1)) as mock_upload,
        patch.object(worker, "delete_document_chunks", return_value=1) as mock_delete,
    ):
        with pytest.raises(asyncio.CancelledError):
            await worker.run_worker()

    mock_upload.assert_awaited_once_with(
        user_id=7,
        document_id="42",
        filename="chest_xray.png",
        content_type="image/png",
        minio_url="http://minio:9000/healthcare-docs/xray.png",
    )
    mock_delete.assert_called_once_with(user_id=7, document_id="42")
    assert fake_redis.xack.await_count == 2
