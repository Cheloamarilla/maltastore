"""Receipt storage behind an interface (S9: server disk now; S3/Supabase can replace it later) and
upload validation. Validation trusts only the file's magic bytes, never the client's name/type."""
import os
import re
import secrets as _random
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app import config

CHUNK = 64 * 1024
MAX_NAME = 120
FALLBACK_NAME = "comprobante"
STORED_NAME_RE = re.compile(r"[0-9a-f]{32}\.(?:png|jpg|webp|pdf)")
IMAGE_EXTS = ("png", "jpg", "webp")
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
MAX_IMAGE_MB = 5
_STATIC_DIR = (Path(__file__).resolve().parent.parent / "static").resolve()
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


class InvalidReceipt(Exception):
    """Upload rejected; the message is safe to show to the user (Spanish)."""


class ReceiptStorage(Protocol):
    def save(self, data: bytes, ext: str) -> str: ...
    def read(self, stored_name: str) -> bytes: ...
    def delete(self, stored_name: str) -> None: ...


class LocalDiskStorage:
    def __init__(self, root: Path | str, exts: tuple[str, ...] = ("png", "jpg", "webp", "pdf")):
        self.exts = exts
        root = Path(root).resolve()
        if root == _STATIC_DIR or _STATIC_DIR in root.parents:
            raise ValueError("Los comprobantes no pueden guardarse dentro de static/")
        self.root = root

    def _ensure_dir(self) -> None:
        """Created lazily (on first save) with owner-only permissions."""
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)

    def _path(self, stored_name: str) -> Path:
        if (not isinstance(stored_name, str) or not STORED_NAME_RE.fullmatch(stored_name)
                or stored_name.rsplit(".", 1)[1] not in self.exts):
            raise FileNotFoundError(stored_name)
        return self.root / stored_name

    def save(self, data: bytes, ext: str) -> str:
        if ext not in self.exts:
            raise ValueError("extensión no permitida")
        self._ensure_dir()
        name = f"{_random.token_hex(16)}.{ext}"
        fd = os.open(self._path(name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return name

    def read(self, stored_name: str) -> bytes:
        return self._path(stored_name).read_bytes()

    def delete(self, stored_name: str) -> None:
        try:
            self._path(stored_name).unlink()
        except FileNotFoundError:
            pass


def get_storage() -> ReceiptStorage:
    """FastAPI dependency; tests override it with a tmp_path storage."""
    return LocalDiskStorage(Path(config.UPLOAD_DIR) / "receipts")


def get_product_storage() -> ReceiptStorage:
    """FastAPI dependency for public product photos (UPLOAD_DIR/products, images only)."""
    return LocalDiskStorage(Path(config.UPLOAD_DIR) / "products", exts=IMAGE_EXTS)


def get_max_image_bytes() -> int:
    """FastAPI dependency: MAX_UPLOAD_MB capped at 5 MB for product images."""
    return min(config.MAX_UPLOAD_MB, MAX_IMAGE_MB) * 1024 * 1024


def get_max_upload_bytes() -> int:
    """FastAPI dependency; MAX_UPLOAD_MB read at call time."""
    return config.MAX_UPLOAD_MB * 1024 * 1024


@dataclass(frozen=True)
class ValidReceipt:
    data: bytes
    ext: str
    content_type: str
    original_name: str
    size: int


def detect_type(data: bytes) -> tuple[str, str] | None:
    """(ext, content_type) from magic bytes: png, jpeg, webp, pdf."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    if data.startswith(b"%PDF-"):
        return "pdf", "application/pdf"
    return None


def validate_product_image(filename: str | None, content: bytes, max_bytes: int | None = None) -> ValidReceipt:
    """Images only (png, jpeg, webp); magic bytes decide, client name/type are ignored."""
    limit = MAX_IMAGE_MB * 1024 * 1024 if max_bytes is None else max_bytes
    name = sanitize_name(filename)
    if not content:
        raise InvalidReceipt(f"El archivo «{name}» está vacío")
    if len(content) > limit:
        raise InvalidReceipt(_limit_message(limit))
    detected = detect_type(content)
    if detected is None or detected[0] not in IMAGE_EXTS:
        raise InvalidReceipt(f"«{name}» no es una imagen válida: solo se aceptan PNG, JPG o WEBP")
    ext, ctype = detected
    return ValidReceipt(data=content, ext=ext, content_type=ctype, original_name=name, size=len(content))


def sanitize_name(filename: str | None) -> str:
    name = _CONTROL.sub("", filename or "")
    name = re.split(r"[\\/]", name)[-1].strip()
    if name in ("", ".", ".."):
        return FALLBACK_NAME
    return name[:MAX_NAME].strip() or FALLBACK_NAME


def _limit_message(max_bytes: int) -> str:
    mb = max_bytes / (1024 * 1024)
    shown = f"{mb:g} MB" if mb >= 1 else f"{max_bytes} bytes"
    return f"El archivo supera el tamaño máximo de {shown}"


def validate_receipt(filename: str | None, content: bytes, content_type: str | None = None,
                     max_bytes: int | None = None) -> ValidReceipt:
    """`content_type` is accepted for API symmetry but deliberately ignored."""
    limit = config.MAX_UPLOAD_MB * 1024 * 1024 if max_bytes is None else max_bytes
    name = sanitize_name(filename)
    if not content:
        raise InvalidReceipt(f"El archivo «{name}» está vacío")
    if len(content) > limit:
        raise InvalidReceipt(_limit_message(limit))
    detected = detect_type(content)
    if detected is None:
        raise InvalidReceipt(f"«{name}» no es un comprobante válido: solo se aceptan PNG, JPG, WEBP o PDF")
    ext, ctype = detected
    return ValidReceipt(data=content, ext=ext, content_type=ctype, original_name=name, size=len(content))


async def read_limited(upload, max_bytes: int) -> bytes:
    """Read an UploadFile in chunks, never holding more than max_bytes + 1 bytes."""
    buf = bytearray()
    while True:
        chunk = await upload.read(min(CHUNK, max_bytes + 1 - len(buf)))
        if not chunk:
            break
        buf += chunk
        if len(buf) > max_bytes:
            raise InvalidReceipt(_limit_message(max_bytes))
    return bytes(buf)
