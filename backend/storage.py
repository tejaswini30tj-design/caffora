"""
Persistent food photograph upload, validation, and safe reference-checked deletion.
Uses Cloudinary in production (when CLOUDINARY_* env vars are configured) and falls
back cleanly to `CAFFORA_UPLOAD_DIR` (`backend/uploads/`) for local development.
"""

from __future__ import annotations

import io
import os
import uuid
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from db_adapter import DBConnection

try:
    import cloudinary
    import cloudinary.uploader
except ImportError:  # pragma: no cover
    cloudinary = None  # type: ignore[assignment]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP"}
ALLOWED_MIME_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


class ImageValidationError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def upload_dir() -> str:
    target = os.environ.get("CAFFORA_UPLOAD_DIR", DEFAULT_UPLOAD_DIR).strip() or DEFAULT_UPLOAD_DIR
    os.makedirs(target, exist_ok=True)
    return target


def cloudinary_configured() -> bool:
    if cloudinary is None:
        return False
    if os.environ.get("CLOUDINARY_URL", "").strip():
        return True
    return all(
        os.environ.get(k, "").strip()
        for k in ("CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET")
    )


def _configure_cloudinary() -> None:
    if not os.environ.get("CLOUDINARY_URL", "").strip():
        cloudinary.config(
            cloud_name=os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip(),
            api_key=os.environ.get("CLOUDINARY_API_KEY", "").strip(),
            api_secret=os.environ.get("CLOUDINARY_API_SECRET", "").strip(),
            secure=True,
        )


def validate_and_process_image(file_obj: FileStorage) -> tuple[bytes, str, str]:
    """Validate extension, MIME type, byte size, and real decoded image data."""
    if not file_obj or not file_obj.filename:
        raise ImageValidationError("Please select an image file to upload.", 400)

    safe_name = secure_filename(file_obj.filename)
    if "." not in safe_name:
        raise ImageValidationError("File must have a valid image extension (.jpg, .png, .webp).", 400)

    ext = safe_name.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ImageValidationError(
            "Unsupported image format. Allowed formats: JPG, JPEG, PNG, WebP.", 400
        )

    mime = (file_obj.mimetype or "").lower().split(";")[0].strip()
    if mime and mime not in ALLOWED_MIME_TYPES:
        raise ImageValidationError("Invalid image MIME type.", 400)

    raw_bytes = file_obj.read(MAX_IMAGE_BYTES + 1)
    if not raw_bytes:
        raise ImageValidationError("Uploaded file is empty.", 400)
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise ImageValidationError("Image exceeds maximum allowed size of 5 MB.", 413)

    # Verify structural image integrity
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in ALLOWED_PIL_FORMATS:
                raise ImageValidationError("File contents are not a valid JPG, PNG, or WebP image.", 400)
            img.verify()

        # Re-open cleanly to normalize EXIF rotation and strip embedded metadata
        with Image.open(io.BytesIO(raw_bytes)) as clean_img:
            clean_img = ImageOps.exif_transpose(clean_img)
            clean_img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            out_buf = io.BytesIO()
            save_fmt = "JPEG" if ext in {"jpg", "jpeg"} else ext.upper()
            if save_fmt == "JPEG" and clean_img.mode not in ("RGB", "L"):
                clean_img = clean_img.convert("RGB")
            save_kwargs: dict[str, Any] = {"optimize": True}
            if save_fmt in {"JPEG", "WEBP"}:
                save_kwargs["quality"] = 88
            clean_img.save(out_buf, format=save_fmt, **save_kwargs)
            return out_buf.getvalue(), ext, mime or f"image/{ext}"
    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError):
        raise ImageValidationError("Corrupted or unreadable image file.", 400)


def save_menu_image(file_obj: FileStorage) -> dict[str, str]:
    """Validate and upload/store food photograph persistently."""
    data, ext, _ = validate_and_process_image(file_obj)
    unique_id = uuid.uuid4().hex

    if cloudinary_configured():
        _configure_cloudinary()
        folder = os.environ.get("CLOUDINARY_FOLDER", "caffora/menu").strip() or "caffora/menu"
        res = cloudinary.uploader.upload(
            io.BytesIO(data),
            folder=folder,
            public_id=f"dish_{unique_id}",
            resource_type="image",
            overwrite=False,
        )
        return {
            "image_url": res["secure_url"],
            "image_storage_key": f"cloudinary:{res['public_id']}",
        }

    filename = f"dish_{unique_id}.{ext}"
    dest_path = os.path.join(upload_dir(), filename)
    with open(dest_path, "wb") as f:
        f.write(data)
    return {
        "image_url": f"/uploads/{filename}",
        "image_storage_key": f"local:{filename}",
    }


def safe_delete_image(db: DBConnection, storage_key: str, exclude_item_id: int | None = None) -> None:
    """
    Remove an image asset ONLY when no other menu_items row references its storage_key.
    Prevents accidentally deleting an image shared by another dish.
    """
    key = (storage_key or "").strip()
    if not key:
        return

    if exclude_item_id is not None:
        ref = db.fetchone(
            "SELECT COUNT(*) AS c FROM menu_items WHERE image_storage_key = ? AND id != ?",
            (key, exclude_item_id),
        )
    else:
        ref = db.fetchone(
            "SELECT COUNT(*) AS c FROM menu_items WHERE image_storage_key = ?",
            (key,),
        )
    if ref and int(ref["c"]) > 0:
        return

    if key.startswith("cloudinary:") and cloudinary_configured():
        public_id = key[len("cloudinary:") :]
        try:
            _configure_cloudinary()
            cloudinary.uploader.destroy(public_id, resource_type="image", invalidate=True)
        except Exception:
            pass
    elif key.startswith("local:"):
        filename = secure_filename(key[len("local:") :])
        if filename:
            target = os.path.join(upload_dir(), filename)
            if os.path.isfile(target):
                try:
                    os.remove(target)
                except OSError:
                    pass
