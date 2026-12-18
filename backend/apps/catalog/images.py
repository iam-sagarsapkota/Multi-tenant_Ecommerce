"""Resize uploaded product images (FR-CAT-04): 200/600/1200 px WebP (confirmed sizes)."""

import io
import logging

from PIL import Image, ImageOps, UnidentifiedImageError

from core.storage import get_storage

from .models import ProductImage

log = logging.getLogger(__name__)
SIZES = (200, 600, 1200)  # longest side; never upscaled
WEBP_QUALITY = 82
# Uploads are capped at 5 MB, but a small file can still decode to a huge bitmap.
Image.MAX_IMAGE_PIXELS = 40_000_000


def process(image: ProductImage) -> None:
    """Idempotent: re-running overwrites the same keys. The file type is checked from its
    bytes (magic numbers), not the name or the Content-Type the browser sent."""
    if image.status == ProductImage.Status.READY:
        return
    storage = get_storage()
    original = f"{image.storage_key}/original"
    try:
        with Image.open(io.BytesIO(storage.read(original)), formats=["JPEG", "PNG", "WEBP"]) as src:
            src.load()
            picture = ImageOps.exif_transpose(src)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        log.info("rejected product image %s: %s", image.pk, exc)
        storage.delete([original])
        image.status = ProductImage.Status.FAILED
        image.bytes = 0
        image.save(update_fields=["status", "bytes", "updated_at"])
        return

    picture = picture.convert("RGBA" if picture.mode in ("RGBA", "LA", "P") else "RGB")
    sizes, total = {}, image.bytes
    for width in SIZES:
        copy = picture.copy()
        copy.thumbnail((width, width), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        copy.save(buffer, "WEBP", quality=WEBP_QUALITY, method=4)
        key = f"{image.storage_key}/w{width}.webp"
        storage.put(key, buffer.getvalue(), content_type="image/webp")
        sizes[str(width)] = key
        total += buffer.tell()
    image.sizes = sizes
    image.width, image.height = picture.size
    image.bytes = total
    image.status = ProductImage.Status.READY
    image.save(update_fields=["sizes", "width", "height", "bytes", "status", "updated_at"])
