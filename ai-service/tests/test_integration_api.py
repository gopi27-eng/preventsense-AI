from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client():
    with (
        patch.object(main, "init_db_pool"),
        patch.object(main, "init_vector_table"),
        patch.object(main, "close_db_pool"),
        patch.object(main, "close_http_client", new=AsyncMock()),
    ):
        with TestClient(main.app) as c:
            yield c


def test_health_endpoint_healthy(client):
    with patch.object(main, "check_db_health", return_value=True):
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "healthy",
        "service": "ai-service",
        "vector_db": True,
    }


def test_query_requires_auth(client):
    resp = client.post("/ai/query", json={"question": "What is my BMI?"})
    assert resp.status_code in (401, 403)


def test_query_profile_and_documents(client, make_token):
    token = make_token(user_id=7)
    fake_profile = {
        "name": "Test User",
        "age": 30,
        "gender": "Male",
        "weight_kg": 70.0,
        "height_cm": 175.0,
        "bmi": 22.9,
        "bmi_category": "Normal",
    }
    fake_chunks = [
        {
            "document_id": "10",
            "filename": "cbc_report.pdf",
            "chunk_index": 0,
            "content": "Hemoglobin: 14.2 g/dL",
            "score": 0.91,
        }
    ]

    with (
        patch.object(main, "fetch_user_profile", new=AsyncMock(return_value=fake_profile)),
        patch.object(main, "embed_query", return_value=[0.1] * 768),
        patch.object(main, "search_similar_chunks", return_value=fake_chunks),
        patch.object(main, "generate_answer", return_value="Your hemoglobin is 14.2 g/dL."),
    ):
        resp = client.post(
            "/ai/query",
            json={"question": "What is my hemoglobin?", "top_k": 3},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["context_mode"] == "profile_and_documents"
    assert body["used_profile"] is True
    assert body["used_documents"] is True
    assert len(body["sources"]) == 1
    assert body["sources"][0]["filename"] == "cbc_report.pdf"


def test_search_chunks_endpoint(client, make_token):
    token = make_token(user_id=7)
    fake_chunks = [
        {
            "document_id": "10",
            "filename": "xray.png",
            "chunk_index": 0,
            "content": "[Medical Imaging Scan Summary]\nClear lungs.",
            "score": 0.85,
        }
    ]

    with (
        patch.object(main, "embed_query", return_value=[0.1] * 768),
        patch.object(main, "search_similar_chunks", return_value=fake_chunks),
    ):
        resp = client.post(
            "/ai/search",
            json={"query": "chest x-ray", "top_k": 5},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert resp.status_code == 200
    assert resp.json()[0]["document_id"] == "10"


def test_list_indexed_documents(client, make_token):
    token = make_token(user_id=7)
    fake_docs = [
        {
            "document_id": "10",
            "filename": "xray.png",
            "chunk_count": 1,
            "indexed_at": datetime.now(timezone.utc),
        }
    ]

    with patch.object(main, "list_indexed_documents", return_value=fake_docs):
        resp = client.get(
            "/ai/documents",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["chunk_count"] == 1
