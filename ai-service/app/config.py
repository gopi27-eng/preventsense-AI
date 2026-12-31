from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Vector Database (pgvector)
    VECTOR_DATABASE_URL: str = "postgresql+asyncpg://user:password@vector-db:5432/genai_vectors"

    # Internal Services
    AUTH_SERVICE_URL: str = "http://auth-service:8000"
    AUTH_PROFILE_PATH: str = "/auth/me"
    DOCUMENT_SERVICE_URL: str = "http://document-storage:8001"

    # Redis Streams (must match document-storage/app/events.py)
    REDIS_URL: str = "redis://redis:6379/1"
    REDIS_CHANNEL: str = "document_events"
    CACHE_TTL_SECONDS: int = 300
    REDIS_GROUP: str = "ai_workers"
    REDIS_CONSUMER: str = "worker-1"

    # JWT (must match auth-service)
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"

    # MinIO / S3
    MINIO_ENDPOINT: str = "minio:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET: str = "healthcare-docs"
    MINIO_SECURE: bool = False

    # Gemini
    GEMINI_API_KEY: str
    EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIM: int = 768
    OCR_MODEL: str = "gemini-2.5-flash"
    CHAT_MODEL: str = "gemini-2.5-flash"

    # DB Pool
    DB_POOL_MIN: int = 1
    DB_POOL_MAX: int = 10

    # Chunking
    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150

    # Retrieval defaults
    TOP_K: int = 5
    MIN_SCORE: float = 0.25


settings = Settings()
