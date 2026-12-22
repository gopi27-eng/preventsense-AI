import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestingSessionLocal = sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def override_get_db():
    async with TestingSessionLocal() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def setup_test_db():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.clear()
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.mark.asyncio
async def test_health_check(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"


@pytest.mark.asyncio
async def test_register_login_and_me_flow(client: AsyncClient):
    user_payload = {
        "email": "alice@example.com",
        "password": "StrongPassword123",
        "name": "Alice",
        "age": 30,
        "weight": 62.5,
        "height": 165.0,
        "gender": "Female",
    }

    # 1. Register new user
    reg_resp = await client.post("/auth/register", json=user_payload)
    assert reg_resp.status_code == 201
    assert reg_resp.json()["email"] == "alice@example.com"

    # 2. Duplicate registration should fail
    dup_resp = await client.post("/auth/register", json=user_payload)
    assert dup_resp.status_code == 400

    # 3. Login with wrong password should fail
    bad_login = await client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401

    # 4. Login with valid credentials
    login_resp = await client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword123"},
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]

    # 5. Access protected /auth/me endpoint
    me_resp = await client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "alice@example.com"

    # 6. Access /auth/me without token should fail
    unauth_resp = await client.get("/auth/me")
    assert unauth_resp.status_code == 401
