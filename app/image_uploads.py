"""Validated image uploads shared by account profiles and academy branding."""

import os
import re
import uuid

from flask import current_app

MAX_IMAGE_SIZE = 2 * 1024 * 1024
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")


def image_extension(upload):
    extension = os.path.splitext(upload.filename or "")[1].lower()
    if extension not in IMAGE_EXTENSIONS:
        raise ValueError("Upload a PNG, JPG, or WebP image.")

    upload.stream.seek(0, os.SEEK_END)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size == 0 or size > MAX_IMAGE_SIZE:
        raise ValueError("The image must be no larger than 2 MB.")

    header = upload.stream.read(12)
    upload.stream.seek(0)
    signatures = {
        ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
        ".jpg": header.startswith(b"\xff\xd8\xff"),
        ".jpeg": header.startswith(b"\xff\xd8\xff"),
        ".webp": header[:4] == b"RIFF" and header[8:12] == b"WEBP",
    }
    if not signatures[extension]:
        raise ValueError("The file contents do not match the selected image type.")
    return extension


def image_path(folder, filename, prefix=""):
    if not isinstance(filename, str):
        return None
    pattern = rf"{re.escape(prefix)}[a-f0-9]{{32}}\.(?:png|jpe?g|webp)"
    if not re.fullmatch(pattern, filename):
        return None
    return os.path.join(folder, filename)


def save_image_upload(upload, folder, prefix=""):
    extension = image_extension(upload)
    filename = f"{prefix}{uuid.uuid4().hex}{extension}"
    path = image_path(folder, filename, prefix)
    os.makedirs(folder, exist_ok=True)
    try:
        upload.save(path)
    except OSError:
        remove_image(folder, filename, prefix)
        raise
    return filename


def remove_image(folder, filename, prefix=""):
    path = image_path(folder, filename, prefix)
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            current_app.logger.exception("Could not remove an uploaded image.")
