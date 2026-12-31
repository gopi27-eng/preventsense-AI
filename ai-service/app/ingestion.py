import asyncio
import io
import json
import logging
import httpx
from google import genai
from google.genai import types
from pypdf import PdfReader

from .config import settings
from .database import insert_chunks

logger = logging.getLogger(__name__)
_client = genai.Client(api_key=settings.GEMINI_API_KEY)

EMBEDDING_BATCH_SIZE = 100
MIN_DIGITAL_TEXT_CHARS = 150

VISION_PROMPT = """Analyze this uploaded medical file (PDF or image) and return ONLY a valid JSON object with these keys:
{
  "doc_type": "imaging_scan" | "scanned_report" | "mixed",
  "content": "..."
}

Rules:
- Use "imaging_scan" if it is primarily an X-ray, CT, MRI, ultrasound, or other visual medical scan (even if it has minimal patient labels). In "content", write one concise, objective clinical description covering: modality/body part if visible, image quality/orientation, key visible findings or notable structures, and any visible overlay text/markers. Do NOT invent a definitive diagnosis—clearly note that a radiologist/doctor must confirm.
- Use "scanned_report" if it is primarily a printed/handwritten lab report, prescription, discharge summary, or radiology report document. In "content", accurately transcribe all readable text, lab values, units, reference ranges, dates, and clinical notes.
- Use "mixed" if it contains both a visible scan image and a substantial text report. In "content", include both the transcribed text and a concise visual description of the scan.
- Return raw JSON only (no markdown fences).
"""


def chunk_text(
    text: str,
    chunk_size: int = settings.CHUNK_SIZE,
    chunk_overlap: int = settings.CHUNK_OVERLAP,
) -> list[str]:
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    length = len(cleaned)

    while start < length:
        end = min(start + chunk_size, length)

        # Snap back to the nearest whitespace boundary when not at the end of the text
        if end < length:
            boundary = cleaned.rfind(" ", start, end)
            if boundary > start:
                end = boundary

        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(chunk)

        if end >= length:
            break

        next_start = max(start + 1, end - chunk_overlap)
        # Advance to the start of the next word if we landed mid-word
        if next_start > 0 and cleaned[next_start - 1] != " ":
            next_space = cleaned.find(" ", next_start, end)
            if next_space != -1:
                next_start = next_space + 1
        start = next_start

    return chunks


def _parse_vision_json(raw_text: str) -> tuple[str, str]:
    """Parse Gemini's JSON response safely, falling back to plain text."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        data = json.loads(text)
        doc_type = str(data.get("doc_type", "scanned_report")).lower()
        content = str(data.get("content", "")).strip()
        if doc_type not in {"imaging_scan", "scanned_report", "mixed"}:
            doc_type = "scanned_report"
        return doc_type, content
    except (json.JSONDecodeError, TypeError, AttributeError):
        return "scanned_report", text


def analyze_with_gemini_vision(file_bytes: bytes, content_type: str) -> tuple[str, str]:
    """Classify and extract text or a visual scan summary using Gemini."""
    response = _client.models.generate_content(
        model=settings.OCR_MODEL,
        contents=[
            types.Part.from_bytes(data=file_bytes, mime_type=content_type),
            VISION_PROMPT,
        ],
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
        ),
    )
    return _parse_vision_json(response.text or "")


def extract_document_chunks(file_bytes: bytes, content_type: str) -> tuple[str, list[str]]:
    """
    Return (doc_type, chunks):
    - Digital PDF with enough text (and no image-only scan layout) -> ('text_pdf', multiple chunks)
    - Scanned report / mixed PDF or image -> ('scanned_report'|'mixed', chunked)
    - X-ray / MRI / CT / ultrasound image or PDF -> ('imaging_scan', single chunk -> 1 vector)
    """
    mime = (content_type or "application/pdf").lower()

    if mime == "application/pdf":
        digital_text = ""
        has_images = False
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            pages = []
            for page in reader.pages:
                pages.append(page.extract_text() or "")
                if not has_images and len(page.images) > 0:
                    has_images = True
            digital_text = "\n".join(pages).strip()
        except Exception as exc:
            logger.warning("pypdf extraction failed, falling back to Gemini Vision: %s", exc)

        # Treat as plain digital PDF only if it has substantial text and isn't an image-heavy scan
        if len(digital_text) >= MIN_DIGITAL_TEXT_CHARS and not (
            has_images and len(digital_text) < 400
        ):
            return "text_pdf", chunk_text(digital_text)

        # Otherwise it's a scanned report PDF, X-ray PDF (even with printed headers), or mixed PDF
        doc_type, content = analyze_with_gemini_vision(file_bytes, "application/pdf")
    else:
        # JPEG / PNG medical image or photographed report
        doc_type, content = analyze_with_gemini_vision(file_bytes, mime)

    if not content:
        return doc_type, []

    if doc_type == "imaging_scan":
        # Keep X-ray / scan descriptions as ONE chunk -> ONE vector
        summary = f"[Medical Imaging Scan Summary]\n{content}"
        return doc_type, [summary]

    return doc_type, chunk_text(content)


def embed_texts(texts: list[str], batch_size: int = EMBEDDING_BATCH_SIZE) -> list[list[float]]:
    """Generate embeddings in batches to avoid API request-size limits."""
    if not texts:
        return []

    all_embeddings: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        response = _client.models.embed_content(
            model=settings.EMBEDDING_MODEL,
            contents=batch,
            config=types.EmbedContentConfig(output_dimensionality=settings.EMBEDDING_DIM),
        )
        all_embeddings.extend(list(emb.values) for emb in response.embeddings)

    return all_embeddings


async def process_document_upload(
    user_id: int,
    document_id: str,
    filename: str,
    content_type: str,
    minio_url: str,
) -> int:
    """Download, extract/chunk, embed in batches, and store vectors without blocking the event loop."""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(minio_url)
            resp.raise_for_status()
            file_bytes = resp.content
    except httpx.HTTPError:
        logger.exception(
            "Failed to download document %s (%s) from MinIO",
            document_id,
            filename,
        )
        raise

    doc_type, chunks = await asyncio.to_thread(
        extract_document_chunks,
        file_bytes,
        content_type or "application/pdf",
    )
    if not chunks:
        logger.warning("No extractable content from document %s (%s)", document_id, filename)
        return 0

    embeddings = await asyncio.to_thread(embed_texts, chunks)
    if len(embeddings) != len(chunks):
        raise ValueError(
            f"Embedding count mismatch for document {document_id}: "
            f"got {len(embeddings)} for {len(chunks)} chunks"
        )

    count = await asyncio.to_thread(
        insert_chunks,
        user_id=user_id,
        document_id=document_id,
        filename=filename or f"document-{document_id}",
        chunks=chunks,
        embeddings=embeddings,
    )
    logger.info(
        "Indexed %d chunk(s) [type=%s] for document %s (user %s)",
        count,
        doc_type,
        document_id,
        user_id,
    )
    return count
