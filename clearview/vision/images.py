"""Image preparation for Claude's vision input.

Floor plans are resized to exactly the size Claude processes them at, so the pixel coordinates
Claude returns map 1:1 onto the image we sent (no silent server-side downscale to undo).
"""

from __future__ import annotations

import base64
import io
import math

from PIL import Image, ImageOps

# Claude 4.7 and later process images at up to 2576 px on the long edge / 4784 visual tokens.
HIRES_MAX_EDGE = 2576
HIRES_MAX_TOKENS = 4784
# Ordinary listing photos don't need full resolution to recognise a room.
PHOTO_MAX_TOKENS = 1200


def resized_size(width: int, height: int, max_edge: int, max_tokens: int) -> tuple[int, int]:
    """The size Claude resizes an image to (before padding). Keeps Python's round()."""

    def fits(w: int, h: int) -> bool:
        return (
            math.ceil(w / 28) * 28 <= max_edge
            and math.ceil(h / 28) * 28 <= max_edge
            and math.ceil(w / 28) * math.ceil(h / 28) <= max_tokens
        )

    if fits(width, height):
        return width, height
    if height > width:
        h, w = resized_size(height, width, max_edge, max_tokens)
        return w, h
    aspect = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def open_image(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    return img


def encode(img: Image.Image, *, max_edge: int, max_tokens: int, fmt: str) -> tuple[dict, tuple[int, int]]:
    """Resize to the processed size and return (Claude image block, (width, height))."""
    w, h = resized_size(img.width, img.height, max_edge, max_tokens)
    if (w, h) != (img.width, img.height):
        img = img.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    if fmt == "png":
        img.save(buf, format="PNG", optimize=True)
        media_type = "image/png"
    else:
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        media_type = "image/jpeg"
    block = {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": base64.standard_b64encode(buf.getvalue()).decode()},
    }
    return block, (w, h)


def photo_block(data: bytes) -> dict:
    block, _ = encode(open_image(data), max_edge=HIRES_MAX_EDGE, max_tokens=PHOTO_MAX_TOKENS, fmt="jpeg")
    return block


def plan_block(data: bytes) -> tuple[dict, tuple[int, int]]:
    """Floor plans: line art with small text, so PNG at the highest resolution Claude reads."""
    return encode(open_image(data), max_edge=HIRES_MAX_EDGE, max_tokens=HIRES_MAX_TOKENS, fmt="png")
