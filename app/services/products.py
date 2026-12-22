"""Catalog models: normalization helpers and create/update rules (admin only)."""
import re
from urllib.parse import urlparse

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import AuditLog, Product, ProductColor, User

MAX_IMAGE_URL = 500
MAX_PRICE = 1_000_000_000
MAX_NAME = 128
MAX_COLOR = 64

PRICE_ERROR = "El precio de lista debe ser un número entero de Gs mayor a 0"
IMAGE_ERROR = "La imagen debe ser una URL http(s) de hasta 500 caracteres"
MEDIA_PREFIX = "/media/products/"
MEDIA_URL_RE = re.compile(r"/media/products/([0-9a-f]{32}\.(?:png|jpg|webp))")
_DRIVE_ID_RE = re.compile(r"(?:file/d/|[?&]id=)([a-zA-Z0-9_-]+)")


class ProductRuleError(Exception):
    """A business rule rejected the operation. `status` is the HTTP status to use."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def normalize_color(raw: str | None) -> str:
    """Strip; upper-case unless it is a hex code ('#...'), so 'Beige' and 'BEIGE' are one color."""
    color = (raw or "").strip()
    return color if color.startswith("#") else color.upper()


def normalize_image_url(raw: str | None) -> str | None:
    """Empty -> None. Drive share links become direct links. Only http(s), max 500 chars."""
    url = (raw or "").strip()
    if not url:
        return None
    if len(url) > MAX_IMAGE_URL or re.search(r"\s", url):
        raise ProductRuleError(IMAGE_ERROR)
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ProductRuleError(IMAGE_ERROR)
    if parts.hostname == "drive.google.com":
        match = _DRIVE_ID_RE.search(url)
        if match:
            return f"https://drive.google.com/uc?id={match.group(1)}"
    return url


def media_name(image_url: str | None) -> str | None:
    """Stored file name when image_url is one of our own uploaded photos; None for anything else."""
    match = MEDIA_URL_RE.fullmatch(image_url or "")
    return match.group(1) if match else None


def parse_price(raw: str | None) -> int:
    text = (raw or "").strip()
    if not text.isascii() or not text.isdigit() or not 0 < int(text) <= MAX_PRICE:
        raise ProductRuleError(PRICE_ERROR)
    return int(text)


def _audit(db: Session, actor: User, action: str, detail: str) -> None:
    db.add(AuditLog(user_id=actor.id, action=action, detail=detail))


def ensure_color(db: Session, product: Product, color: str, image_url: str | None = None) -> ProductColor:
    """Return the product's color row, creating it when missing. Does not commit."""
    row = db.query(ProductColor).filter_by(product_id=product.id, color=color).one_or_none()
    if row is None:
        row = ProductColor(product_id=product.id, color=color, image_url=image_url)
        db.add(row)
    return row


def _clean_colors(colors: list[tuple[str, str]], photos: list[str | None] | None = None
                  ) -> list[tuple[str, str | None]]:
    """`photos[i]` is the stored file name uploaded for row i; it wins over the URL."""
    cleaned: list[tuple[str, str | None]] = []
    photos = (photos or []) + [None] * (len(colors) - len(photos or []))
    for (color, image), photo in zip(colors, photos):
        name = normalize_color(color)
        if not name:
            if (image or "").strip() or photo:
                raise ProductRuleError("Indicá el color para cada imagen")
            continue
        if len(name) > MAX_COLOR:
            raise ProductRuleError("El color es demasiado largo")
        cleaned.append((name, MEDIA_PREFIX + photo if photo else normalize_image_url(image)))
    if not cleaned:
        raise ProductRuleError("Agregá al menos un color")
    if len({c for c, _ in cleaned}) != len(cleaned):
        raise ProductRuleError("Hay colores repetidos")
    return cleaned


def create_product(db: Session, actor: User, marca: str, prenda: str, precio_raw: str, published: bool,
                   colors: list[tuple[str, str]], photos: list[str | None] | None = None) -> Product:
    marca, prenda = (marca or "").strip(), (prenda or "").strip()
    if not marca or not prenda:
        raise ProductRuleError("Marca y prenda son obligatorias")
    if len(marca) > MAX_NAME or len(prenda) > MAX_NAME:
        raise ProductRuleError("Marca o prenda demasiado largas")
    precio = parse_price(precio_raw)
    cleaned = _clean_colors(colors, photos)
    duplicate = db.query(Product).filter(
        func.lower(Product.marca) == marca.lower(), func.lower(Product.prenda) == prenda.lower()).first()
    if duplicate:
        raise ProductRuleError("Ya existe un modelo con esa marca y prenda", 409)
    product = Product(marca=marca, prenda=prenda, precio_lista=precio, published=published)
    db.add(product)
    db.flush()
    for color, image in cleaned:
        db.add(ProductColor(product_id=product.id, color=color, image_url=image))
    _audit(db, actor, "product.create",
           f"product_id={product.id} {marca} {prenda} precio_lista={precio} published={published} "
           f"colors={','.join(c for c, _ in cleaned)}"
           + "".join(f" foto {c}={i}" for c, i in cleaned if media_name(i)))
    db.commit()
    return product


def update_product(db: Session, actor: User, product: Product, precio_raw: str, published: bool,
                   images: dict[int, str], new_color: str = "", new_image: str = "",
                   photos: dict[int, str] | None = None, clear: set[int] | None = None,
                   new_photo: str | None = None, released: list[str] | None = None) -> list[str]:
    """Edit price, visibility, per-color images and optionally add a color. Returns the change list.

    `photos` maps color id -> stored file name already saved by the caller; `clear` lists color ids whose
    photo must be removed. Names of our own files no longer referenced are appended to `released`
    (the caller deletes them after this commit succeeded)."""
    photos, clear = photos or {}, clear or set()
    precio = parse_price(precio_raw)
    by_id = {c.id: c for c in product.colors}
    new_images = {cid: normalize_image_url(raw) for cid, raw in images.items() if cid in by_id}
    name = normalize_color(new_color)
    image = normalize_image_url(new_image)
    if name and len(name) > MAX_COLOR:
        raise ProductRuleError("El color es demasiado largo")
    if name and name in {c.color for c in product.colors}:
        raise ProductRuleError("Ese color ya existe")
    if (image or new_photo) and not name:
        raise ProductRuleError("Indicá el color para la imagen nueva")

    changes: list[str] = []
    freed: list[str] = []
    if precio != product.precio_lista:
        changes.append(f"precio_lista {product.precio_lista}->{precio}")
        product.precio_lista = precio
    if published != product.published:
        changes.append(f"published {product.published}->{published}")
        product.published = published
    for cid, color in by_id.items():
        old = color.image_url
        if cid in photos:
            target, label = MEDIA_PREFIX + photos[cid], f"foto {color.color}"
        elif cid in clear:
            target, label = None, f"foto quitada {color.color}"
        elif cid in new_images:
            target, label = new_images[cid], f"imagen {color.color}"
            if target is None and media_name(old):
                continue  # empty URL box next to an uploaded photo: keep the photo
        else:
            continue
        if target != old:
            changes.append(label)
            color.image_url = target
            if media_name(old):
                freed.append(media_name(old))
    if name:
        db.add(ProductColor(product_id=product.id, color=name,
                            image_url=MEDIA_PREFIX + new_photo if new_photo else image))
        changes.append(f"color nuevo {name}" + (" foto" if new_photo else ""))
    if changes:
        _audit(db, actor, "product.update", f"product_id={product.id} " + "; ".join(changes))
    db.commit()
    if released is not None:
        released.extend(freed)
    return changes
