from io import BytesIO

from PIL import Image, ImageOps


THUMBNAIL_FIELD = 'thumbnail_webp_v1'
THUMBNAIL_SOURCE_LIMIT = 16 * 1024 * 1024
THUMBNAIL_SIZE = (96, 96)
MAX_SOURCE_PIXELS = 32_000_000


def make_thumbnail(source):
    """Encode the first frame as a small WebP and preserve the source position."""
    position = source.tell()
    try:
        source.seek(0)
        with Image.open(source) as image:
            if image.width * image.height > MAX_SOURCE_PIXELS:
                return None
            image.draft('RGB', THUMBNAIL_SIZE)
            oriented = ImageOps.exif_transpose(image)
            oriented.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
            has_alpha = 'A' in oriented.getbands() or 'transparency' in oriented.info
            with oriented.convert('RGBA' if has_alpha else 'RGB') as preview, BytesIO() as output:
                preview.save(output, 'WEBP', quality=46, method=3)
                return output.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    finally:
        source.seek(position)
