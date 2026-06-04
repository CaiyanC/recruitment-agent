from pathlib import Path

import pytest

from app.services import pdf_service
from app.services.pdf_service import INTERVIEW_ALLOWED_SUFFIXES, MAX_UPLOAD_BYTES, save_upload_to_temp


def test_save_upload_to_temp_rejects_non_pdf():
    with pytest.raises(ValueError):
        save_upload_to_temp("resume.txt", b"hello")


def test_save_upload_to_temp_rejects_large_file():
    with pytest.raises(ValueError):
        save_upload_to_temp("resume.pdf", b"x" * (MAX_UPLOAD_BYTES + 1))


def test_interview_materials_allow_images():
    assert {".png", ".jpg", ".jpeg"}.issubset(INTERVIEW_ALLOWED_SUFFIXES)


def test_interview_materials_allow_plain_text():
    assert {".txt", ".md"}.issubset(INTERVIEW_ALLOWED_SUFFIXES)


def test_configure_tesseract_uses_default_windows_install(monkeypatch):
    class FakePytesseract:
        class pytesseract:
            tesseract_cmd = ""

    def fake_exists(self):
        return str(self) == r"C:\Program Files\Tesseract-OCR\tesseract.exe"

    monkeypatch.setattr(pdf_service.shutil, "which", lambda _: None)
    monkeypatch.setattr(Path, "exists", fake_exists)

    pdf_service._configure_tesseract(FakePytesseract)

    assert FakePytesseract.pytesseract.tesseract_cmd == r"C:\Program Files\Tesseract-OCR\tesseract.exe"
