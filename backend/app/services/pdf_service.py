import re
import shutil
import uuid
from io import BytesIO
from pathlib import Path

from docx import Document
from PyPDF2 import PdfReader

from app.core.config import get_settings

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}
TEXT_SUFFIXES = {".txt", ".md"}
ALLOWED_SUFFIXES = {".pdf", ".docx", *IMAGE_SUFFIXES}
INTERVIEW_ALLOWED_SUFFIXES = {".pdf", ".docx", *IMAGE_SUFFIXES, *TEXT_SUFFIXES}
MIN_PDF_TEXT_CHARS = 80
DEFAULT_TESSERACT_PATHS = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
]

# Hex/blob garbage patterns that leak from PDF extraction
_GARBAGE_RE = re.compile(r'\b[a-f0-9]{30,}\b', re.IGNORECASE)
_LONG_ALNUM_RE = re.compile(r'\b[a-zA-Z0-9]{35,}\b')
_LONG_NUMBER_RE = re.compile(r'\b\d{20,}\b')


def extract_pdf_text(file_path: str) -> str:
    reader = PdfReader(file_path)
    pages = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        # Strip hex blobs and long alphanumeric/number strings (PDF artifacts)
        page_text = _GARBAGE_RE.sub("", page_text)
        page_text = _LONG_ALNUM_RE.sub("", page_text)
        page_text = _LONG_NUMBER_RE.sub("", page_text)
        pages.append(page_text)
    text = "\n".join(pages).strip()
    if len(text) >= MIN_PDF_TEXT_CHARS:
        return text

    try:
        ocr_text = extract_pdf_ocr_text(file_path)
    except RuntimeError:
        if text:
            return text
        raise
    return ocr_text or text


def extract_docx_text(file_path: str) -> str:
    document = Document(file_path)
    parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts).strip()


def extract_plain_text(file_path: str) -> str:
    data = Path(file_path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore").strip()


def extract_image_text(file_path: str) -> str:
    try:
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("图片 OCR 依赖未安装，请先安装 Pillow、pytesseract 和本机 Tesseract OCR。") from exc
    _configure_tesseract(pytesseract)
    try:
        settings = get_settings()
        with Image.open(file_path) as image:
            return (pytesseract.image_to_string(image, lang=settings.tesseract_lang) or "").strip()
    except Exception as exc:
        raise RuntimeError(_ocr_error_message()) from exc


def extract_pdf_ocr_text(file_path: str) -> str:
    try:
        import fitz
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("扫描 PDF OCR 依赖未安装，请先安装 PyMuPDF、Pillow、pytesseract 和本机 Tesseract OCR。") from exc

    _configure_tesseract(pytesseract)
    settings = get_settings()
    parts = []
    try:
        with fitz.open(file_path) as document:
            page_count = min(len(document), max(settings.pdf_ocr_max_pages, 1))
            for page_index in range(page_count):
                page = document.load_page(page_index)
                pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                with Image.open(BytesIO(pixmap.tobytes("png"))) as image:
                    text = pytesseract.image_to_string(image, lang=settings.tesseract_lang) or ""
                    if text.strip():
                        parts.append(text.strip())
    except Exception as exc:
        raise RuntimeError(_ocr_error_message()) from exc
    return "\n\n".join(parts).strip()


def _configure_tesseract(pytesseract_module) -> None:
    settings = get_settings()
    candidates = [
        settings.tesseract_cmd,
        shutil.which("tesseract") or "",
        *DEFAULT_TESSERACT_PATHS,
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            pytesseract_module.pytesseract.tesseract_cmd = candidate
            return


def _ocr_error_message() -> str:
    settings = get_settings()
    return (
        "OCR 执行失败，请确认 Tesseract OCR 已安装、TESSERACT_CMD 路径正确，"
        f"并已安装语言包：{settings.tesseract_lang}。"
    )


def extract_document_text(file_path: str) -> str:
    suffix = Path(file_path).suffix.lower()
    if suffix == ".pdf":
        return extract_pdf_text(file_path)
    if suffix == ".docx":
        return extract_docx_text(file_path)
    if suffix in TEXT_SUFFIXES:
        return extract_plain_text(file_path)
    if suffix in IMAGE_SUFFIXES:
        return extract_image_text(file_path)
    raise ValueError("Unsupported file type")


def save_upload_to_temp(filename: str, content: bytes, allowed_suffixes: set[str] | None = None) -> str:
    if not filename:
        raise ValueError("Missing filename")
    suffix = Path(filename).suffix.lower()
    allowed = allowed_suffixes or ALLOWED_SUFFIXES
    if suffix not in allowed:
        raise ValueError(f"Only {', '.join(sorted(allowed))} files are supported")
    if not content:
        raise ValueError("Uploaded file is empty")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("Uploaded file is too large")

    temp_dir = Path("backend_uploads")
    temp_dir.mkdir(exist_ok=True)
    path = temp_dir / f"{uuid.uuid4().hex}{suffix}"
    path.write_bytes(content)
    return str(path)
