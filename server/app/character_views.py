"""Read the two single-subject views from our generated five-view layout."""

from io import BytesIO
from statistics import median

from PIL import Image

from server.app.character_planning import SHEET_RULE


def _split(gray, start, end):
    # Locate the actual background gutter. Image models can shift the columns
    # enough for a fixed crop to include a second person's arm or cut a shoe.
    quiet = []
    for x in range(start, end):
        col = sorted(gray.crop((x, 5, x + 1, 181)).tobytes())
        if col[-4] - col[3] < 24:
            quiet.append(x)
    if len(quiet) < 3:
        return None
    return int(median(quiet))


def _png(image, box):
    buffer = BytesIO()
    image.crop(box).save(buffer, "PNG")
    return buffer.getvalue()


def character_views(asset, data):
    """Return face and full body, or keep the source intact on uncertain layouts."""
    if not (asset.get("prompt") or "").startswith(SHEET_RULE):
        return None
    try:
        with Image.open(BytesIO(data)) as source:
            w, h = source.size
            if not (768 <= w <= 4096 and 1.48 <= w / h <= 1.52):
                return None
            gray = source.convert("L").resize((300, 200))
            first = _split(gray, 58, 91)
            second = _split(gray, 119, 151)
            third = _split(gray, 186, 211)
            if not first or not second or not third:
                return None
            # Reject an empty panel, a portrait-only upload or a broken grid.
            for x, y in ((40, 85), (105, 85), (164, 85), (250, 50), (250, 150)):
                lo, hi = gray.crop((x - 16, y - 29, x + 16, y + 29)).getextrema()
                if hi - lo < 30:
                    return None
            rgb = source.convert("RGB")
            return (
                _png(rgb, (max(w * 2 // 3, third * w // 300), 0, w, h // 2)),
                _png(rgb, (0, 0, first * w // 300, h)),
            )
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
