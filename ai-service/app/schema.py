from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    document_id: Optional[str] = Field(
        None, description="Optional: restrict search to a single document"
    )
    top_k: int = Field(5, ge=1, le=20)


class SourceChunk(BaseModel):
    document_id: str
    filename: str
    chunk_index: int
    content: str
    score: float


class UserProfileSummary(BaseModel):
    name: Optional[str] = None
    age: Optional[int] = None
    gender: Optional[str] = None
    weight_kg: Optional[float] = None
    height_cm: Optional[float] = None
    bmi: Optional[float] = None
    bmi_category: Optional[str] = None


class QueryResponse(BaseModel):
    question: str
    answer: str
    context_mode: Literal[
        "profile_and_documents",
        "documents_only",
        "profile_only",
        "general",
    ]
    used_profile: bool = False
    used_documents: bool = False
    profile: Optional[UserProfileSummary] = None
    sources: list[SourceChunk] = []
    cached: bool = False


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=1000)
    document_id: Optional[str] = None
    top_k: int = Field(5, ge=1, le=20)


class IndexedDocument(BaseModel):
    document_id: str
    filename: str
    chunk_count: int
    indexed_at: Optional[datetime] = None
