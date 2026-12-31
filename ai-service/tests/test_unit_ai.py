import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app import ingestion
from app.profile import _bmi_category, format_profile_context
from app.rag import determine_context_mode


# --- chunk_text ---


def test_chunk_text_empty_and_whitespace():
    assert ingestion.chunk_text("") == []
    assert ingestion.chunk_text("   \n\t  ") == []


def test_chunk_text_shorter_than_chunk_size():
    text = "Patient hemoglobin is 13.8 g/dL."
    assert ingestion.chunk_text(text, chunk_size=100, chunk_overlap=20) == [text]


def test_chunk_text_snaps_to_word_boundary():
    words = [f"word{i}" for i in range(60)]
    text = " ".join(words)
    chunks = ingestion.chunk_text(text, chunk_size=60, chunk_overlap=15)

    assert len(chunks) > 1
    for ch in chunks:
        assert len(ch) <= 60
        # Ensure chunks start and end on complete tokens
        assert ch.split()[0] in words
        assert ch.split()[-1] in words


# --- _parse_vision_json ---


def test_parse_vision_json_valid():
    raw = json.dumps({"doc_type": "imaging_scan", "content": "Chest X-ray AP view."})
    doc_type, content = ingestion._parse_vision_json(raw)
    assert doc_type == "imaging_scan"
    assert content == "Chest X-ray AP view."


def test_parse_vision_json_strips_markdown_fences():
    raw = '```json\n{"doc_type": "scanned_report", "content": "WBC: 7.2"}\n```'
    doc_type, content = ingestion._parse_vision_json(raw)
    assert doc_type == "scanned_report"
    assert content == "WBC: 7.2"


def test_parse_vision_json_fallback_on_invalid_json():
    doc_type, content = ingestion._parse_vision_json("Plain OCR text only")
    assert doc_type == "scanned_report"
    assert content == "Plain OCR text only"


def test_parse_vision_json_unknown_doc_type_defaults_to_scanned_report():
    raw = json.dumps({"doc_type": "unknown_type", "content": "Notes here"})
    doc_type, content = ingestion._parse_vision_json(raw)
    assert doc_type == "scanned_report"
    assert content == "Notes here"


# --- extract_document_chunks ---


def test_extract_xray_image_returns_single_chunk():
    with patch.object(
        ingestion,
        "analyze_with_gemini_vision",
        return_value=("imaging_scan", "Clear lung fields, no focal consolidation."),
    ):
        doc_type, chunks = ingestion.extract_document_chunks(b"fake-img", "image/jpeg")

    assert doc_type == "imaging_scan"
    assert len(chunks) == 1
    assert chunks[0].startswith("[Medical Imaging Scan Summary]")


def test_extract_scanned_report_image_chunks_text():
    long_text = " ".join(["labvalue"] * 200)
    with patch.object(
        ingestion,
        "analyze_with_gemini_vision",
        return_value=("scanned_report", long_text),
    ):
        doc_type, chunks = ingestion.extract_document_chunks(b"fake-img", "image/png")

    assert doc_type == "scanned_report"
    assert len(chunks) > 1


def test_extract_digital_pdf_skips_gemini_vision():
    fake_page = SimpleNamespace(extract_text=lambda: "Report line. " * 25, images=[])
    fake_reader = SimpleNamespace(pages=[fake_page])

    with (
        patch.object(ingestion, "PdfReader", return_value=fake_reader),
        patch.object(ingestion, "analyze_with_gemini_vision") as mock_vision,
    ):
        doc_type, chunks = ingestion.extract_document_chunks(b"%PDF-fake", "application/pdf")

    assert doc_type == "text_pdf"
    assert len(chunks) >= 1
    mock_vision.assert_not_called()


def test_extract_xray_pdf_with_header_text_uses_gemini_vision():
    # Minimal printed header (< 400 chars) + embedded image -> should route to Vision
    fake_page = SimpleNamespace(
        extract_text=lambda: "Hospital Name - Patient: John Doe - Date: 2026-12-30 " * 3,
        images=[object()],
    )
    fake_reader = SimpleNamespace(pages=[fake_page])

    with (
        patch.object(ingestion, "PdfReader", return_value=fake_reader),
        patch.object(
            ingestion,
            "analyze_with_gemini_vision",
            return_value=("imaging_scan", "PA chest radiograph summary."),
        ) as mock_vision,
    ):
        doc_type, chunks = ingestion.extract_document_chunks(b"%PDF-xray", "application/pdf")

    mock_vision.assert_called_once()
    assert doc_type == "imaging_scan"
    assert len(chunks) == 1


# --- embed_texts batching ---


def test_embed_texts_batches_requests():
    texts = [f"chunk {i}" for i in range(5)]

    def fake_embed_content(model, contents, config):
        return SimpleNamespace(
            embeddings=[SimpleNamespace(values=[0.1, 0.2]) for _ in contents]
        )

    with patch.object(ingestion._client.models, "embed_content", side_effect=fake_embed_content) as mock_embed:
        vectors = ingestion.embed_texts(texts, batch_size=2)

    assert len(vectors) == 5
    assert mock_embed.call_count == 3  # batches of 2, 2, 1


# --- RAG & Profile helpers ---


@pytest.mark.parametrize(
    "has_profile,has_docs,expected",
    [
        (True, True, "profile_and_documents"),
        (False, True, "documents_only"),
        (True, False, "profile_only"),
        (False, False, "general"),
    ],
)
def test_determine_context_mode(has_profile, has_docs, expected):
    assert determine_context_mode(has_profile, has_docs) == expected


@pytest.mark.parametrize(
    "bmi,category",
    [
        (17.5, "Underweight"),
        (22.0, "Normal"),
        (27.0, "Overweight"),
        (32.5, "Obese"),
    ],
)
def test_bmi_category(bmi, category):
    assert _bmi_category(bmi) == category


def test_format_profile_context():
    profile = {
        "name": "Gopi",
        "age": 31,
        "gender": "Male",
        "height_cm": 175.0,
        "weight_kg": 70.0,
        "bmi": 22.9,
        "bmi_category": "Normal",
    }
    formatted = format_profile_context(profile)
    assert "Name: Gopi" in formatted
    assert "Age: 31" in formatted
    assert "BMI: 22.9 (Normal)" in formatted
    assert format_profile_context(None) == ""
