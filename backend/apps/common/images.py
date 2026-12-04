import warnings
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 5 * 1024**2
MAX_EDGE = 4096
MAX_PIXELS = 16_000_000
ENCODED_EDGE = 2048
FORMATS = ("JPEG", "PNG", "WEBP")
MIME_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


class ImageTooLarge(Exception):
    pass


class InvalidImage(Exception):
    pass


def read_image(upload):
    if upload.size > MAX_IMAGE_BYTES:
        raise ImageTooLarge()
    original = upload.read(MAX_IMAGE_BYTES + 1)
    if len(original) > MAX_IMAGE_BYTES:
        raise ImageTooLarge()
    return original


def sanitize_image(original, name, content_type, *, verify=False):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(original), formats=FORMATS) as source:
                size = source.width, source.height
                if (
                    max(size) > MAX_EDGE
                    or size[0] * size[1] > MAX_PIXELS
                    or getattr(source, "n_frames", 1) != 1
                    or content_type not in (MIME_TYPES[source.format], "application/octet-stream")
                ):
                    raise InvalidImage() from None
                extension = name.rsplit(".", 1)[-1].lower()
                if extension not in (
                    ("jpg", "jpeg") if source.format == "JPEG" else (source.format.lower(),)
                ):
                    raise InvalidImage() from None
                if verify:
                    source.verify()
            with Image.open(BytesIO(original), formats=FORMATS) as source:
                source.load()
                oriented = ImageOps.exif_transpose(source)
                mode = (
                    "RGBA"
                    if "A" in oriented.getbands() or "transparency" in oriented.info
                    else "RGB"
                )
                image = oriented.convert(mode)
                image.info.clear()
                image.thumbnail((ENCODED_EDGE, ENCODED_EDGE))
                encoded = BytesIO()
                image.save(encoded, format="WEBP", quality=82, method=4)
                if encoded.tell() > MAX_IMAGE_BYTES:
                    raise InvalidImage() from None
                return encoded.getvalue(), image.size
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise InvalidImage() from None
