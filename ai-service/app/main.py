import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import get_current_user_id
from .config import settings
from .database import (
    check_db_health,
    close_db_pool,
    init_db_pool,
    init_vector_table,
    list_indexed_documents,
    search_similar_chunks,
)
from .profile import close_http_client, fetch_user_profile, format_profile_context
from .rag import determine_context_mode, embed_query, generate_answer
from .schema import (
    IndexedDocument,
    QueryRequest,
    QueryResponse,
    SearchRequest,
    SourceChunk,
    UserProfileSummary,
)

logger = logging.getLogger(__name__)
security = HTTPBearer()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(init_db_pool)
    await asyncio.to_thread(init_vector_table)
    yield
    await close_http_client()
    await asyncio.to_thread(close_db_pool)


app = FastAPI(title="PreventiSense AI Service", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    db_ok = await asyncio.to_thread(check_db_health)
    return {
        "status": "healthy" if db_ok else "degraded",
        "service": "ai-service",
        "vector_db": db_ok,
    }


@app.post("/ai/query", response_model=QueryResponse)
async def query_rag(
    payload: QueryRequest,
    user_id: int = Depends(get_current_user_id),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    # Run profile lookup and query embedding concurrently
    profile_result, embedding_result = await asyncio.gather(
        fetch_user_profile(credentials.credentials),
        asyncio.to_thread(embed_query, payload.question),
        return_exceptions=True,
    )

    if isinstance(profile_result, Exception):
        logger.warning("Profile fetch failed for user %s: %s", user_id, profile_result)
        profile = None
    else:
        profile = profile_result

    if isinstance(embedding_result, Exception):
        logger.warning("Embedding failed for user %s: %s", user_id, embedding_result)
        query_embedding = None
    else:
        query_embedding = embedding_result

    profile_context = format_profile_context(profile)

    chunks = []
    if query_embedding is not None:
        try:
            chunks = await asyncio.to_thread(
                search_similar_chunks,
                user_id=user_id,
                query_embedding=query_embedding,
                top_k=payload.top_k,
                document_id=payload.document_id,
                min_score=settings.MIN_SCORE,
            )
        except Exception as exc:
            logger.warning("Vector search failed for user %s: %s", user_id, exc)
            chunks = []

    has_profile = bool(profile_context.strip())
    has_docs = bool(chunks)
    mode = determine_context_mode(has_profile=has_profile, has_docs=has_docs)

    try:
        answer = await asyncio.to_thread(
            generate_answer,
            question=payload.question,
            chunks=chunks,
            profile_context=profile_context,
        )
    except Exception:
        logger.exception("Failed to generate answer for user %s", user_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to generate answer",
        )

    return QueryResponse(
        question=payload.question,
        answer=answer,
        context_mode=mode,
        used_profile=has_profile,
        used_documents=has_docs,
        profile=UserProfileSummary(**profile) if profile else None,
        sources=[SourceChunk(**ch) for ch in chunks],
        cached=False,
    )


@app.post("/ai/search", response_model=list[SourceChunk])
async def search_chunks(
    payload: SearchRequest,
    user_id: int = Depends(get_current_user_id),
):
    try:
        query_embedding = await asyncio.to_thread(embed_query, payload.query)
    except Exception:
        logger.exception("Embedding failed during search for user %s", user_id)
        query_embedding = None

    if query_embedding is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to generate query embedding",
        )

    chunks = await asyncio.to_thread(
        search_similar_chunks,
        user_id=user_id,
        query_embedding=query_embedding,
        top_k=payload.top_k,
        document_id=payload.document_id,
        min_score=settings.MIN_SCORE,
    )
    return [SourceChunk(**ch) for ch in chunks]


@app.get("/ai/documents", response_model=list[IndexedDocument])
async def get_indexed_documents(
    user_id: int = Depends(get_current_user_id),
):
    docs = await asyncio.to_thread(list_indexed_documents, user_id=user_id)
    return [IndexedDocument(**d) for d in docs]
