import logging
from contextlib import contextmanager
from typing import Optional

from psycopg2 import pool
from psycopg2.extras import RealDictCursor, execute_values
from pgvector.psycopg2 import register_vector

from .config import settings

logger = logging.getLogger(__name__)

_db_pool: Optional[pool.ThreadedConnectionPool] = None


def _sync_db_url() -> str:
    """Convert an asyncpg SQLAlchemy URL to a standard psycopg2 URL."""
    return settings.VECTOR_DATABASE_URL.replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )


def init_db_pool(
    minconn: int = settings.DB_POOL_MIN,
    maxconn: int = settings.DB_POOL_MAX,
) -> None:
    """Initialize the global PostgreSQL connection pool."""
    global _db_pool
    if _db_pool is None:
        _db_pool = pool.ThreadedConnectionPool(
            minconn=minconn,
            maxconn=maxconn,
            dsn=_sync_db_url(),
        )
        logger.info("Vector DB connection pool initialized.")


def close_db_pool() -> None:
    """Close all connections in the global pool on shutdown."""
    global _db_pool
    if _db_pool is not None:
        _db_pool.closeall()
        _db_pool = None
        logger.info("Vector DB connection pool closed.")


def _get_pool() -> pool.ThreadedConnectionPool:
    if _db_pool is None:
        init_db_pool()
    return _db_pool


@contextmanager
def get_connection():
    """Borrow a pooled connection, register pgvector, and always return it."""
    db_pool = _get_pool()
    conn = db_pool.getconn()
    try:
        conn.autocommit = True
        register_vector(conn)
        yield conn
    finally:
        db_pool.putconn(conn)


def init_vector_table() -> None:
    """Create pgvector extension, document_chunks table, and HNSW index."""
    dim = int(settings.EMBEDDING_DIM)
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS document_chunks (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    document_id VARCHAR(128) NOT NULL,
                    filename VARCHAR(255) NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding vector({dim}) NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS ix_document_chunks_user_doc
                ON document_chunks (user_id, document_id);
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS ix_document_chunks_hnsw
                ON document_chunks
                USING hnsw (embedding vector_cosine_ops)
                WITH (m = 16, ef_construction = 64);
                """
            )
    logger.info("Vector table document_chunks verified (dim=%d).", dim)


def insert_chunks(
    user_id: int,
    document_id: str,
    filename: str,
    chunks: list[str],
    embeddings: list[list[float]],
) -> int:
    """Replace existing chunks for a document and insert the new batch."""
    if not chunks or len(chunks) != len(embeddings):
        return 0

    rows = [
        (int(user_id), str(document_id), filename, idx, content, emb)
        for idx, (content, emb) in enumerate(zip(chunks, embeddings))
    ]

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM document_chunks WHERE user_id = %s AND document_id = %s;",
                (int(user_id), str(document_id)),
            )
            execute_values(
                cur,
                """
                INSERT INTO document_chunks
                    (user_id, document_id, filename, chunk_index, content, embedding)
                VALUES %s;
                """,
                rows,
            )
    return len(rows)


def delete_document_chunks(user_id: int, document_id: str) -> int:
    """Delete all vector chunks belonging to a user's document."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM document_chunks WHERE user_id = %s AND document_id = %s;",
                (int(user_id), str(document_id)),
            )
            return cur.rowcount


def check_db_health() -> bool:
    """Verify database connectivity without leaking connections."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
        return True
    except Exception as exc:
        logger.warning("Vector DB health check failed: %s", exc)
        return False


def search_similar_chunks(
    user_id: int,
    query_embedding: list[float],
    top_k: int = 5,
    document_id: Optional[str] = None,
    min_score: Optional[float] = None,
) -> list[dict]:
    """Retrieve user-scoped chunks from pgvector ordered by cosine similarity."""
    where_clauses = ["user_id = %s"]
    params: list = [query_embedding, int(user_id)]

    if document_id:
        where_clauses.append("document_id = %s")
        params.append(str(document_id))

    if min_score is not None:
        where_clauses.append("1 - (embedding <=> %s::vector) >= %s")
        params.extend([query_embedding, float(min_score)])

    where_sql = " AND ".join(where_clauses)
    params.extend([query_embedding, top_k])

    query = f"""
        SELECT
            document_id,
            filename,
            chunk_index,
            content,
            1 - (embedding <=> %s::vector) AS score
        FROM document_chunks
        WHERE {where_sql}
        ORDER BY embedding <=> %s::vector
        LIMIT %s;
    """

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            return [dict(row) for row in cur.fetchall()]


def list_indexed_documents(user_id: int) -> list[dict]:
    """List documents indexed for a specific user, newest first."""
    query = """
        SELECT
            document_id,
            filename,
            COUNT(*) AS chunk_count,
            MAX(created_at) AS indexed_at
        FROM document_chunks
        WHERE user_id = %s
        GROUP BY document_id, filename
        ORDER BY indexed_at DESC;
    """

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (int(user_id),))
            return [dict(row) for row in cur.fetchall()]
