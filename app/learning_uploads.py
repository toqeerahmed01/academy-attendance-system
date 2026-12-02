"""Private learning-material file validation and storage."""

import os
import uuid
import zipfile

from flask import current_app
from werkzeug.utils import secure_filename

ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".docx", ".pptx", ".xlsx"}
MAX_FILE_SIZE = 20 * 1024 * 1024
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def save_learning_upload(upload, folder):
    if upload is None:
        raise ValueError("Choose a learning material file to upload.")
    original_name = secure_filename(upload.filename or "")
    extension = os.path.splitext(original_name)[1].lower()
    if not original_name or extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Upload a PDF, PNG, JPG, WebP, DOCX, PPTX, or XLSX file.")

    upload.stream.seek(0, os.SEEK_END)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size == 0 or size > MAX_FILE_SIZE:
        raise ValueError("Learning materials must be between 1 byte and 20 MB.")

    signature = upload.stream.read(12)
    upload.stream.seek(0)
    valid_signature = {
        ".pdf": signature.startswith(b"%PDF-"),
        ".png": signature.startswith(b"\x89PNG\r\n\x1a\n"),
        ".jpg": signature.startswith(b"\xff\xd8\xff"),
        ".jpeg": signature.startswith(b"\xff\xd8\xff"),
        ".webp": signature[:4] == b"RIFF" and signature[8:12] == b"WEBP",
    }
    if extension in valid_signature and not valid_signature[extension]:
        raise ValueError("The file contents do not match the selected file type.")
    if extension in {".docx", ".pptx", ".xlsx"}:
        try:
            with zipfile.ZipFile(upload.stream) as archive:
                files = set(archive.namelist())
                main_parts = {
                    ".docx": "word/document.xml",
                    ".pptx": "ppt/presentation.xml",
                    ".xlsx": "xl/workbook.xml",
                }
                if "[Content_Types].xml" not in files or main_parts[extension] not in files:
                    raise ValueError("The Office file is not a valid document.")
        except zipfile.BadZipFile:
            raise ValueError("The Office file is not a valid document archive.") from None
        finally:
            upload.stream.seek(0)

    storage_name = f"learning-{uuid.uuid4().hex}{extension}"
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, storage_name)
    try:
        upload.save(path)
    except OSError:
        remove_learning_upload(folder, storage_name)
        raise
    return storage_name, original_name[:200], CONTENT_TYPES[extension], size


def remove_learning_upload(folder, storage_name):
    if not isinstance(storage_name, str) or not storage_name.startswith("learning-"):
        return
    if os.path.basename(storage_name) != storage_name:
        return
    path = os.path.join(folder, storage_name)
    if os.path.exists(path):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            current_app.logger.exception("Could not remove a learning-material upload.")
