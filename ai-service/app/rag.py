import logging
from typing import Optional

from google import genai
from google.genai import types

from .config import settings

logger = logging.getLogger(__name__)
_client = genai.Client(api_key=settings.GEMINI_API_KEY)

SYSTEM_INSTRUCTION = (
    "You are PreventiSense AI, a helpful preventative healthcare assistant. "
    "You may receive patient demographic details, excerpts from the patient's uploaded medical documents, "
    "both, or neither. "
    "Rules:\n"
    "1. Use all provided context naturally—never fail just because one source is missing.\n"
    "2. Never invent lab values, prescriptions, diagnoses, or document facts that are not in the provided excerpts.\n"
    "3. When using document excerpts, cite the filename(s).\n"
    "4. If only the patient profile is provided, use it to answer basic questions (like BMI, age/gender context, "
    "and general wellness) while noting no matching document was found.\n"
    "5. If neither profile nor documents are provided, answer basic general health questions helpfully.\n"
    "6. Briefly remind the user to consult a qualified doctor for medical decisions."
)


def embed_query(text: str) -> Optional[list[float]]:
    try:
        response = _client.models.embed_content(
            model=settings.EMBEDDING_MODEL,
            contents=[text],
            config=types.EmbedContentConfig(output_dimensionality=settings.EMBEDDING_DIM),
        )
        return list(response.embeddings[0].values)
    except Exception as exc:
        logger.warning("Query embedding failed: %s", exc)
        return None


def determine_context_mode(has_profile: bool, has_docs: bool) -> str:
    if has_profile and has_docs:
        return "profile_and_documents"
    if has_docs:
        return "documents_only"
    if has_profile:
        return "profile_only"
    return "general"


def generate_answer(
    question: str,
    chunks: list[dict],
    profile_context: str = "",
) -> str:
    has_profile = bool(profile_context.strip())
    has_docs = bool(chunks)

    sections: list[str] = []

    if has_profile:
        sections.append(f"Patient Demographic Profile:\n{profile_context}")
    else:
        sections.append("Patient Demographic Profile: Not available.")

    if has_docs:
        blocks = [
            f"[Excerpt {idx} | File: {ch['filename']} | Doc ID: {ch['document_id']}]\n{ch['content']}"
            for idx, ch in enumerate(chunks, start=1)
        ]
        sections.append("Relevant Medical Document Excerpts:\n" + "\n\n".join(blocks))
    else:
        sections.append("Relevant Medical Document Excerpts: None found for this query.")

    context_text = "\n\n".join(sections)
    prompt = f"{context_text}\n\nUser Question: {question}"

    response = _client.models.generate_content(
        model=settings.CHAT_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0.2,
        ),
    )
    return (response.text or "").strip()
