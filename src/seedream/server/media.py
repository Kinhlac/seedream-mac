"""Reference image store and gallery thumbnails.

Reference images arrive as multi-megabyte data URLs.  Storing those inline
in history.json made the file (and every page load) enormous, so they are
normalized, content-addressed and written to REFS_DIR instead.

The gallery used to download every full-size 2-6 MB generation just to draw
a card.  Thumbnails are generated lazily (or right after a job), cached under
THUMBS_DIR and served with immutable caching; the detail view still uses the
original.
"""

import base64
import binascii
import hashlib
import io
import mimetypes
import os
import subprocess
import threading
import urllib.parse

from .. import core
from . import settings
from .util import as_int, human_bytes, write_bytes_atomic

REFS_LOCK = threading.Lock()
THUMB_LOCK = threading.Lock()
THUMB_LOCKS = {}


def _has_alpha(image):
    if image.mode in ("RGBA", "LA", "PA"):
        return image.getchannel("A").getextrema()[0] < 255
    if image.mode == "P" and "transparency" in image.info:
        return True
    return False


def _optimize_image(raw, media):
    """Downscale/compress a reference image. Returns (blob, media)."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return raw, media
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except Exception as error:
        raise ValueError(f"not a valid raster image: {error}") from error

    try:
        image = ImageOps.exif_transpose(image)
    except Exception:
        pass

    changed = False
    if max(image.size) > settings.MAX_REF_DIMENSION:
        image.thumbnail((settings.MAX_REF_DIMENSION, settings.MAX_REF_DIMENSION), Image.Resampling.LANCZOS)
        changed = True

    candidates = []
    try:
        if _has_alpha(image):
            image = image.convert("RGBA")
            out = io.BytesIO()
            image.save(out, "PNG", optimize=True)
            candidates.append((out.getvalue(), "image/png"))
        else:
            image = image.convert("RGB")
            out = io.BytesIO()
            # JPEG drops the color profile unless told to keep it, which would
            # desaturate wide-gamut photos (most phones) before the model sees them.
            image.save(
                out,
                "JPEG",
                quality=90,
                optimize=True,
                progressive=True,
                icc_profile=image.info.get("icc_profile"),
            )
            candidates.append((out.getvalue(), "image/jpeg"))
            # Flat/graphic PNGs often compress better as PNG even at JPEG q90.
            # Skip the expensive PNG encoder for large photographic PNGs.
            try:
                graphic = image.getcolors(maxcolors=4096) is not None
            except Exception:
                graphic = False
            if media == "image/png" and graphic:
                out = io.BytesIO()
                image.save(out, "PNG", optimize=True)
                candidates.append((out.getvalue(), "image/png"))
    except Exception:
        return raw, media

    candidates = [(blob, kind) for blob, kind in candidates if blob]
    if not candidates:
        return raw, media
    optimized, out_media = min(candidates, key=lambda item: len(item[0]))
    if not changed and len(optimized) >= len(raw):
        return raw, media
    return optimized, out_media


def decode_data_url(url):
    header, separator, payload = url.partition(",")
    if not separator or not header.startswith("data:"):
        raise ValueError("invalid data URL")
    meta = header[len("data:"):]
    parts = meta.split(";")
    media = (parts[0] or "application/octet-stream").lower()
    is_base64 = any(part.strip().lower() == "base64" for part in parts[1:])
    try:
        if is_base64:
            raw = base64.b64decode(payload, validate=False)
        else:
            raw = urllib.parse.unquote_to_bytes(payload)
    except (binascii.Error, ValueError) as error:
        raise ValueError(f"invalid base64 data: {error}") from error
    if not raw:
        raise ValueError("empty reference image")
    if len(raw) > settings.MAX_REF_SOURCE_BYTES:
        raise ValueError(
            f"reference image is too large ({human_bytes(len(raw))}); "
            "maximum is 40 MB"
        )
    return raw, media


def store_reference(ref):
    """Normalize a reference and return a compact internal representation."""
    if not isinstance(ref, dict):
        raise ValueError("reference must be an object")
    url = str(ref.get("url") or "").strip()
    name = str(ref.get("name") or "")
    if not url:
        raise ValueError("reference image is missing a URL")

    if url.startswith("data:"):
        raw, media = decode_data_url(url)
        if media == "image/svg+xml":
            raise ValueError("SVG references are not supported; use PNG/JPEG/WebP")
        if media not in ("image/png", "image/jpeg", "image/jpg", "image/webp"):
            raise ValueError(f"unsupported reference type: {media}")
        optimized, media = _optimize_image(raw, media)
        if media == "image/jpg":
            media = "image/jpeg"
        ext = core.EXT_BY_MEDIA.get(media, "png")
        digest = hashlib.sha256(optimized).hexdigest()[:32]
        filename = f"{digest}.{ext}"
        path = os.path.join(settings.REFS_DIR, filename)
        with REFS_LOCK:
            if not os.path.exists(path):
                write_bytes_atomic(path, optimized, mode=0o644)
        return {
            "url": f"/api/refs/{filename}",
            "name": name or "reference",
            "path": path,
            "bytes": len(optimized),
            "source_bytes": len(raw),
        }

    stored = settings.REF_URL_RE.match(url)
    if stored:
        # A reference reused from history: already normalized on disk.
        path = os.path.join(settings.REFS_DIR, stored.group(1))
        if not os.path.isfile(path):
            raise ValueError("stored reference no longer exists")
        size = os.path.getsize(path)
        return {
            "url": url,
            "name": name or "reference",
            "path": path,
            "bytes": size,
            "source_bytes": size,
        }

    if url.startswith(("http://", "https://")):
        return {"url": url, "name": name or "reference"}
    raise ValueError("reference must be a data URL, a stored /api/refs URL or an http(s) URL")


def store_upscale_source(url, name=""):
    """Store an uploaded upscale source at full resolution (no downscaling)."""
    raw, media = decode_data_url(url)
    if media == "image/jpg":
        media = "image/jpeg"
    if media not in ("image/png", "image/jpeg", "image/webp"):
        raise ValueError(f"unsupported upscale source type: {media}")
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            image = ImageOps.exif_transpose(image)
            size = list(image.size)
    except Exception as error:
        raise ValueError(f"not a valid image: {error}") from error

    ext = core.EXT_BY_MEDIA.get(media, "png")
    digest = hashlib.sha256(raw).hexdigest()[:32]
    filename = f"{digest}.{ext}"
    path = os.path.join(settings.REFS_DIR, filename)
    with REFS_LOCK:
        if not os.path.exists(path):
            write_bytes_atomic(path, raw, mode=0o644)
    return {
        "url": f"/api/refs/{filename}",
        "name": os.path.basename(str(name or "").strip()) or "upload",
        "path": path,
        "bytes": len(raw),
        "source_bytes": len(raw),
        "size": size,
    }


def public_ref(ref):
    """Strip server-side fields before exposing a reference to the browser."""
    return {"url": ref.get("url", ""), "name": ref.get("name", "")}


def _thumbnail_target(entry):
    path = entry.get("path") or ""
    stat = os.stat(path)
    name = f"{as_int(entry.get('id'))}-{stat.st_mtime_ns:x}-{stat.st_size:x}.jpg"
    return os.path.join(settings.THUMBS_DIR, name)


def _save_thumbnail(image, target):
    from PIL import Image

    image.thumbnail((settings.THUMB_MAX, settings.THUMB_MAX), Image.Resampling.LANCZOS)
    if _has_alpha(image):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (16, 16, 20, 255))
        background.alpha_composite(rgba)
        image = background.convert("RGB")
    else:
        image = image.convert("RGB")
    tmp = f"{target}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        image.save(tmp, "JPEG", quality=settings.THUMB_QUALITY, optimize=True, progressive=True)
        os.replace(tmp, target)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def _make_image_thumbnail(path, target):
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return False
    try:
        with Image.open(path) as image:
            # JPEG sources decode at 1/2-1/8 scale via DCT; much faster for 4K.
            image.draft("RGB", (settings.THUMB_MAX, settings.THUMB_MAX))
            image.load()
            image = ImageOps.exif_transpose(image)
            _save_thumbnail(image, target)
        return True
    except Exception:
        return False


def _make_video_thumbnail(path, target):
    if not settings.FFMPEG:
        return False
    tmp = f"{target}.tmp.{os.getpid()}.{threading.get_ident()}.jpg"
    try:
        for seek in ("0.5", "0"):
            try:
                subprocess.run(
                    [
                        settings.FFMPEG,
                        "-v",
                        "error",
                        "-ss",
                        seek,
                        "-i",
                        path,
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=640:-2:flags=lanczos",
                        "-q:v",
                        "4",
                        "-y",
                        tmp,
                    ],
                    timeout=30,
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            if os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                os.replace(tmp, target)
                return True
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def ensure_thumbnail(entry):
    """Return a cached thumbnail path for a history entry, or None."""
    path = entry.get("path") or ""
    if not os.path.isfile(path):
        return None
    try:
        target = _thumbnail_target(entry)
    except OSError:
        return None
    if os.path.isfile(target) and os.path.getsize(target) > 0:
        return target
    # One lock per thumbnail: a gallery's thumbnails render in parallel, while
    # concurrent requests for the same one still wait instead of duplicating.
    with THUMB_LOCK:
        lock = THUMB_LOCKS.setdefault(target, threading.Lock())
    try:
        with lock:
            if os.path.isfile(target) and os.path.getsize(target) > 0:
                return target
            try:
                os.makedirs(settings.THUMBS_DIR, exist_ok=True)
            except OSError:
                return None
            media = entry.get("media") or mimetypes.guess_type(path)[0] or ""
            if media.startswith("video/"):
                ok = _make_video_thumbnail(path, target)
            else:
                ok = _make_image_thumbnail(path, target)
            return target if ok else None
    finally:
        with THUMB_LOCK:
            if THUMB_LOCKS.get(target) is lock and not lock.locked():
                THUMB_LOCKS.pop(target, None)


def prewarm_thumbnails(entries):
    """Render thumbnails/posters right after a job, before the gallery asks."""
    for entry in entries:
        try:
            ensure_thumbnail(entry)
        except Exception:  # pragma: no cover - best effort
            pass
