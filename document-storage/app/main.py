import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from .auth import get_current_user_id
from .database import Base, engine, get_db
from .events import publish_document_event
from .models import Document, Folder
from .schema import DocumentResponse, FolderCreate, FolderResponse
from .storage import (
    delete_object,
    ensure_bucket_exists,
    generate_internal_presigned_url,
    generate_presigned_url,
    upload_fileobj,
)

logger = logging.getLogger(__name__)

ALLOWED_CONTENT_TYPES = {"application/pdf", "image/jpeg", "image/png"}
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await asyncio.to_thread(ensure_bucket_exists)
    yield


app = FastAPI(title="Healthcare Document Storage Service", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "document-storage"}


# --- Folders (user-created only, none prebuilt) ---


@app.post("/storage/folders", response_model=FolderResponse, status_code=status.HTTP_201_CREATED)
async def create_folder(
    payload: FolderCreate,
    user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    folder = Folder(owner_id=user_id, name=payload.name.strip())
    db.add(folder)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Folder with this name already exists")
    await db.refresh(folder)
    return folder


@app.get("/storage/folders", response_model=list[FolderResponse])
async def list_folders(
    user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Folder).where(Folder.owner_id == user_id).order_by(Folder.created_at.desc())
    )
    return result.scalars().all()


@app.delete("/storage/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_folder(
    folder_id: int,
    user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Folder).where(Folder.id == folder_id, Folder.owner_id == user_id)
    )
    folder = result.scalars().first()
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    docs_res = await db.execute(
        select(Document).where(Document.folder_id == folder_id, Document.owner_id == user_id)
    )
    docs_to_delete = [(doc.id, doc.s3_key) for doc in docs_res.scalars().all()]

    # Commit DB deletion first (cascades to Document rows)
    await db.delete(folder)
    await db.commit()

    # Then delete objects from MinIO and publish deleted events to Redis Streams
    for doc_id, s3_key in docs_to_delete:
        try:
            await asyncio.to_thread(delete_object, s3_key)
        except Exception as exc:
            logger.error("Failed to delete MinIO object %s (doc %s): %s", s3_key, doc_id, exc)

        await publish_document_event(event="deleted", document_id=doc_id, user_id=user_id)


# --- Documents ---


@app.post("/storage/upload", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    folder_id: Optional[int] = Form(None),
    user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    if file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {file.content_type}. Allowed: PDF, JPEG, PNG.",
        )

    if folder_id is not None:
        folder_res = await db.execute(
            select(Folder).where(Folder.id == folder_id, Folder.owner_id == user_id)
        )
        if not folder_res.scalars().first():
            raise HTTPException(status_code=404, detail="Folder not found")

    file.file.seek(0, 2)
    size_bytes = file.file.tell()
    file.file.seek(0)

    if size_bytes > MAX_FILE_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 10 MB limit")

    prefix = f"users/{user_id}/folders/{folder_id}" if folder_id else f"users/{user_id}/root"
    s3_key = f"{prefix}/{uuid.uuid4()}-{file.filename}"

    await asyncio.to_thread(upload_fileobj, file.file, s3_key, file.content_type)

    doc = Document(
        owner_id=user_id,
        folder_id=folder_id,
        filename=file.filename,
        content_type=file.content_type,
        size_bytes=size_bytes,
        s3_key=s3_key,
    )
    db.add(doc)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        try:
            await asyncio.to_thread(delete_object, s3_key)
        except Exception as cleanup_exc:
            logger.error("Failed to clean up orphaned MinIO object %s: %s", s3_key, cleanup_exc)
        raise

    await db.refresh(doc)

    await publish_document_event(
        event="uploaded",
        document_id=doc.id,
        user_id=user_id,
        filename=doc.filename,
        content_type=doc.content_type,
        minio_url=generate_internal_presigned_url(doc.s3_key),
    )

    return DocumentResponse(
        id=doc.id,
        folder_id=doc.folder_id,
        filename=doc.filename,
        content_type=doc.content_type,
        size_bytes=doc.size_bytes,
        uploaded_at=doc.uploaded_at,
        view_url=generate_presigned_url(doc.s3_key),
    )


@app.get("/storage/documents", response_model=list[DocumentResponse])
async def list_documents(
    folder_id: Optional[int] = Query(None),
    user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Document).where(Document.owner_id == user_id)
    if folder_id is not None:
        stmt = stmt.where(Document.folder_id == folder_id)
    stmt = stmt.order_by(Document.uploaded_at.desc())

    result = await db.execute(stmt)
    docs = result.scalars().all()
    return [
        DocumentResponse(
            id=d.id,
            folder_id=d.folder_id,
            filename=d.filename,
            content_type=d.content_type,
            size_bytes=d.size_bytes,
            uploaded_at=d.uploaded_at,
            view_url=generate_presigned_url(d.s3_key),
        )
        for d in docs
    ]


@app.delete("/storage/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    doc_id: int,
    user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Document).where(Document.id == doc_id, Document.owner_id == user_id)
    )
    doc = result.scalars().first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    s3_key = doc.s3_key
    doc_id_to_emit = doc.id

    # Commit DB deletion first
    await db.delete(doc)
    await db.commit()

    # Then delete from MinIO
    try:
        await asyncio.to_thread(delete_object, s3_key)
    except Exception as exc:
        logger.error("Failed to delete MinIO object %s (doc %s): %s", s3_key, doc_id_to_emit, exc)

    # Finally notify ai-worker to remove embeddings from pgvector
    await publish_document_event(
        event="deleted",
        document_id=doc_id_to_emit,
        user_id=user_id,
    )
