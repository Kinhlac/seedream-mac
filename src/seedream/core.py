"""OpenRouter image API helpers shared by the CLI and the web server.

CLI usage (see seedream.cli):
    export OPENROUTER_API_KEY=sk-or-...
    ./seedream.py "a red panda astronaut floating in space, studio lighting"
    ./seedream.py --resolution 2K --aspect-ratio 16:9 --count 4 --out-dir shots "cat on a hoverboard"
    ./seedream.py --upscale photo.jpg --out-dir upscaled
    ./seedream.py --subject me.png --outfit jacket.png --background nyc.png \
        "the person from the first image wearing the outfit from the second image, standing in the scene from the third image"

The API key is read from --api-key, $OPENROUTER_API_KEY, or the local
seedream-web settings file (in that order).  It is never embedded in the
source tree.
"""

import base64
import http.client
import json
import math
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API_URL = "https://openrouter.ai/api/v1/images"
MODEL = "bytedance-seed/seedream-4.5"

# Fixed prompt for image-to-image 4K upscaling.  Keeping it in one place makes
# the CLI and web UI produce consistent results.
UPSCALE_PROMPT_VERSION = 3

UPSCALE_PROMPT = (
    "Treat the reference image as the ground truth and the only source. Produce a "
    "faithful 4K upscale, not a new generation, restyle, or retouch. The output "
    "must look identical to the reference when viewed at the same size, only more "
    "resolved.\n\n"
    "Preserve exactly: framing, crop, aspect ratio, perspective, composition, "
    "subject identity and body shape, pose, expression, background, and art style. "
    "Preserve exactly: exposure, brightness, white balance, color temperature, "
    "saturation, global contrast, shadow softness, highlight detail, depth of field, "
    "and overall color grade, including skin tones.\n\n"
    "Resolve natural 4K detail from the source: hair strands, eyelashes, skin pores, "
    "fabric weave, and surface texture. Keep faces, hands, and hair shapes accurate; "
    "do not redraw or repair them. The result should look crisp and photographic, "
    "not smoothed, plastic, or AI-enhanced.\n\n"
    "Do not add, remove, move, crop, zoom, beautify, retouch, restyle, or reinterpret "
    "anything. Do not over-sharpen or add crunchy micro-contrast, HDR clarity, edge "
    "halos, ringing, new grain, or a color filter; do not change the lighting or "
    "mood.\n\n"
    "No text, watermark, logo, border, or signature."
)

SEEDREAM_ASPECT_RATIOS = (
    "1:1", "1:2", "2:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4",
    "9:16", "16:9", "9:19.5", "19.5:9", "9:20", "20:9", "9:21", "21:9",
)

EXT_BY_MEDIA = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}

EXIF_ORIENTATION = 0x0112

MAX_REFERENCES = 14
MAX_COUNT = 10
API_TIMEOUT = 600
API_RETRIES = 2  # only used for HTTP 429, which is safe to retry

USER_AGENT = "seedream.py"
HTTP_REFERER = "https://localhost/seedream.py"
OPENROUTER_TITLE = "seedream.py"


class SeedreamError(RuntimeError):
    """A user-facing API/transport error."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def web_config_paths():
    """Return the local config files written by seedream-web.py."""
    override = os.environ.get("SEEDREAM_CONFIG")
    if override:
        return [os.path.expanduser(override)]
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return [
        os.path.join(base, "seedream-gui", "config.json"),
        os.path.join(base, "seedream-web", "config.json"),
    ]


def read_web_config():
    """Read the merged local UI config (legacy file first, current last)."""
    config = {}
    for path in web_config_paths():
        try:
            with open(path, "r", encoding="utf-8") as handle:
                value = json.load(handle)
        except (OSError, ValueError):  # ValueError: invalid JSON or invalid UTF-8
            continue
        if isinstance(value, dict):
            config.update(value)
    return config


def resolve_api_key(explicit=None):
    """Resolve an API key from an explicit value, the environment, or settings."""
    for candidate in (explicit, os.environ.get("OPENROUTER_API_KEY")):
        if candidate and candidate.strip():
            return candidate.strip()
    value = read_web_config().get("api_key")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def load_references(paths):
    """Turn local paths, URLs, and data URLs into OpenRouter image references."""
    references = []
    for path in paths:
        if path.startswith(("http://", "https://", "data:")):
            references.append({"type": "image_url", "image_url": {"url": path}})
            continue
        try:
            with open(path, "rb") as handle:
                blob = handle.read()
        except OSError as error:
            raise SeedreamError(f"cannot read reference {path!r}: {error}") from error
        if not blob:
            raise SeedreamError(f"reference {path!r} is empty")
        media = mimetypes.guess_type(path)[0] or "image/png"
        encoded = base64.b64encode(blob).decode("ascii")
        url = f"data:{media};base64,{encoded}"
        references.append({"type": "image_url", "image_url": {"url": url}})
    return references


def build_payload(
    prompt,
    *,
    model=MODEL,
    resolution=None,
    aspect_ratio=None,
    count=None,
    seed=None,
    references=None,
):
    """Build an OpenRouter image request body."""
    payload = {"model": model or MODEL, "prompt": prompt}
    for key, value in (
        ("resolution", resolution),
        ("aspect_ratio", aspect_ratio),
        ("n", count),
        ("seed", seed),
    ):
        if value is not None:
            payload[key] = value
    if references:
        payload["input_references"] = references
    return payload


def _ratio_value(value):
    left, separator, right = str(value).partition(":")
    if not separator:
        return None
    try:
        width = float(left)
        height = float(right)
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    return width / height


def closest_aspect_ratio(width, height, ratios=SEEDREAM_ASPECT_RATIOS):
    """Pick the closest supported aspect ratio for a width x height image."""
    try:
        target = float(width) / float(height)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if target <= 0:
        return None
    best = None
    best_score = None
    for ratio in ratios or ():
        if ratio == "auto":
            continue
        value = _ratio_value(ratio)
        if value is None:
            continue
        if abs(value - target) <= target * 0.005:
            return ratio
        score = abs(math.log(value / target))
        if best_score is None or score < best_score:
            best = ratio
            best_score = score
    return best


def image_dimensions(path):
    """Return the displayed (width, height) of a local image, or None if unknown."""
    if str(path).startswith(("http://", "https://", "data:")):
        return None
    try:
        from PIL import Image

        with Image.open(path) as image:
            width, height = image.size
            # EXIF orientations 5-8 are rotated 90 degrees: a portrait phone
            # photo is stored landscape, so its width and height swap.
            if image.getexif().get(EXIF_ORIENTATION) in (5, 6, 7, 8):
                return height, width
            return width, height
    except Exception:
        return None


def build_upscale_payload(references, aspect_ratio=None, model=MODEL, seed=None):
    """Build the fixed-prompt image-to-image 4K upscale request."""
    return build_payload(
        UPSCALE_PROMPT,
        model=model,
        resolution="4K",
        aspect_ratio=aspect_ratio,
        count=1,
        seed=seed,
        references=references,
    )


def _laplacian_variance(pixels):
    """A small, dependency-free local-sharpness metric."""
    if pixels.ndim != 3 or pixels.shape[0] < 3 or pixels.shape[1] < 3:
        return 0.0
    gray = (
        0.299 * pixels[:, :, 0]
        + 0.587 * pixels[:, :, 1]
        + 0.114 * pixels[:, :, 2]
    )
    laplacian = (
        -4.0 * gray[1:-1, 1:-1]
        + gray[:-2, 1:-1]
        + gray[2:, 1:-1]
        + gray[1:-1, :-2]
        + gray[1:-1, 2:]
    )
    return float(laplacian.var())


def _channel_stats(pixels):
    """Per-channel (mean, std) of an HxWx3 array.

    One channel at a time is about 5x faster than axis=(0, 1) on a 4K image, and
    exact: that form adds float32 values in one long running total, which drifted
    by about 7 brightness levels (the source and output errors mostly cancelled).
    """
    import numpy as np

    channels = [pixels[:, :, index] for index in range(3)]
    means = np.array([channel.mean() for channel in channels], dtype=np.float32)
    stds = np.array([channel.std() for channel in channels], dtype=np.float32)
    return means, stds


def match_image_tone(
    source_path,
    output_path,
    contrast_strength=0.35,
    detail_target=1.15,
    max_detail_gain=0.45,
):
    """Match an output's color, brightness and detail level to the source.

    Generative upscalers swing between over-sharpened (harsh micro-contrast)
    and over-smoothed.  This restores the source's per-channel color/brightness,
    pulls back part of any extra global contrast, then scales the high-frequency
    band so local sharpness lands near the source's own level. Returns stats.
    """
    if str(source_path).startswith(("http://", "https://", "data:")):
        return None
    tmp = None
    try:
        import numpy as np
        from PIL import Image, ImageFilter, ImageOps

        with Image.open(source_path) as source_image, Image.open(output_path) as output_image:
            fmt = (output_image.format or "").upper()
            icc_profile = output_image.info.get("icc_profile")
            # The model sees the photo upright, so compare against it upright:
            # otherwise a phone photo is stretched sideways into the output.
            source = ImageOps.exif_transpose(source_image).convert("RGB").resize(
                output_image.size, Image.Resampling.LANCZOS
            )
            output = output_image.convert("RGB")
        source_pixels = np.asarray(source, dtype=np.float32)
        output_pixels = np.asarray(output, dtype=np.float32)
        source_mean, source_std = _channel_stats(source_pixels)
        output_mean, output_std = _channel_stats(output_pixels)
        std_ratio = source_std / np.maximum(output_std, 1.0)
        scale = 1.0 + float(contrast_strength) * (std_ratio - 1.0)
        scale = np.clip(scale, 0.75, 1.15)
        adjusted = (output_pixels - output_mean) * scale + source_mean
        adjusted = np.clip(adjusted, 0, 255).astype(np.uint8)
        adjusted_float = adjusted.astype(np.float32)

        source_lap = _laplacian_variance(source_pixels)
        output_lap = _laplacian_variance(adjusted_float)
        output_lap_after = output_lap
        detail_gain = 1.0
        if source_lap > 0.5 and output_lap > 0.5:
            wanted = source_lap * float(detail_target)
            gain = math.sqrt(wanted / output_lap)
            gain = max(1.0 - max_detail_gain, min(1.0 + max_detail_gain, gain))
            if abs(gain - 1.0) > 0.03:
                low = np.asarray(
                    Image.fromarray(adjusted).filter(ImageFilter.GaussianBlur(1.2)),
                    dtype=np.float32,
                )
                high = adjusted_float - low
                adjusted = np.clip(low + high * gain, 0, 255).astype(np.uint8)
                detail_gain = gain
                output_lap_after = _laplacian_variance(adjusted.astype(np.float32))
        result = Image.fromarray(adjusted)

        extension = os.path.splitext(output_path)[1].lower()
        if fmt in ("JPG", "JPEG") or extension in (".jpg", ".jpeg"):
            fmt, options = "JPEG", {"quality": 97, "subsampling": 0}
        elif fmt == "PNG" or extension == ".png":
            # Full PNG optimization can take tens of seconds on 4K images.
            fmt, options = "PNG", {"compress_level": 3}
        elif fmt == "WEBP" or extension == ".webp":
            fmt, options = "WEBP", {"quality": 95, "method": 4}
        else:
            fmt, options = "PNG", {"compress_level": 3}
        if icc_profile:  # Dropping a wide-gamut profile would shift every color.
            options["icc_profile"] = icc_profile

        tmp = f"{output_path}.tone.{os.getpid()}"
        result.save(tmp, fmt, **options)
        os.replace(tmp, output_path)
        return {
            "source_mean": [round(float(value), 2) for value in source_mean],
            "output_mean_before": [round(float(value), 2) for value in output_mean],
            "scale": [round(float(value), 3) for value in scale],
            "source_lap": round(source_lap, 2),
            "output_lap_before": round(output_lap, 2),
            "output_lap_after": round(output_lap_after, 2),
            "detail_gain": round(float(detail_gain), 3),
        }
    except Exception:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return None


def upscale_image(
    source,
    api_key,
    out_dir,
    aspect_ratio=None,
    model=MODEL,
    seed=None,
    tone_match=True,
):
    """Upscale one local/remote image to 4K with the embedded prompt."""
    references = load_references([source])
    payload = build_upscale_payload(
        references, aspect_ratio=aspect_ratio, model=model, seed=seed
    )
    result = request_images(payload, api_key)
    saved = save_images(result.get("data") or [], out_dir)
    if tone_match:
        for path, _media in saved:
            if match_image_tone(source, path) is None and not str(source).startswith(
                ("http://", "https://", "data:")
            ):
                print(
                    "warning: tone match skipped (needs Pillow and numpy, see "
                    f"requirements.txt); keeping the model output for {path}",
                    file=sys.stderr,
                )
    return saved, result.get("usage") or {}


def _retry_delay(error):
    raw = error.headers.get("Retry-After") if error.headers else None
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        delay = 5.0
    return max(0.5, min(delay, 30.0))


def _checked_response(value):
    """Surface errors the API reports with an HTTP 200 status."""
    if not isinstance(value, dict):
        raise SeedreamError("unexpected API response: not a JSON object")
    error = value.get("error")
    if error and not value.get("data"):
        message = error.get("message") if isinstance(error, dict) else error
        raise SeedreamError(f"API error: {message or error}")
    return value


def request_images(payload, api_key, timeout=API_TIMEOUT):
    """POST an image request and return the decoded JSON response."""
    if not api_key:
        raise SeedreamError(
            "no API key: pass --api-key, set OPENROUTER_API_KEY, "
            "or save one in the seedream-web settings"
        )
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "HTTP-Referer": HTTP_REFERER,
        "X-OpenRouter-Title": OPENROUTER_TITLE,
    }
    for attempt in range(1, API_RETRIES + 1):
        request = urllib.request.Request(
            API_URL, data=body, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return _checked_response(json.load(response))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:4000]
            if error.code == 429 and attempt < API_RETRIES:
                time.sleep(_retry_delay(error))
                continue
            raise SeedreamError(f"API error {error.code}: {detail}", error.code) from error
        except urllib.error.URLError as error:
            raise SeedreamError(f"request failed: {error.reason}") from error
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise SeedreamError(f"request failed: {error}") from error
    raise SeedreamError("request failed after retries")


def _download(url, timeout=300):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def unique_path(out_dir, stem, ext):
    """Claim a new file name by creating it empty, and return its path.

    Creating the file is what makes this safe: jobs run in parallel and names
    only have one-second resolution, so a "does it exist yet?" check would let
    two jobs pick the same name and one paid image would overwrite the other.
    """
    candidate = os.path.join(out_dir, f"{stem}.{ext}")
    index = 2
    while True:
        try:
            with open(candidate, "xb"):
                return candidate
        except FileExistsError:
            candidate = os.path.join(out_dir, f"{stem}_{index}.{ext}")
            index += 1


def _image_blob(image):
    """Return (bytes, media_type) for one API image object."""
    if not isinstance(image, dict):
        raise SeedreamError("API image entry is not an object")
    media = image.get("media_type") or "image/png"
    try:
        if image.get("b64_json"):
            return base64.b64decode(image["b64_json"], validate=False), media
        if image.get("url"):
            blob = _download(image["url"])
            return blob, image.get("media_type") or mimetypes.guess_type(image["url"])[0] or media
    except ValueError as error:
        raise SeedreamError(f"invalid image payload: {error}") from error
    except (OSError, http.client.HTTPException) as error:
        raise SeedreamError(f"could not download the generated image: {error}") from error
    raise SeedreamError("API image entry has neither b64_json nor url")


def _write_image(blob, media, out_dir, stem):
    ext = EXT_BY_MEDIA.get(media)
    if not ext:
        guessed = mimetypes.guess_extension(media or "")
        ext = (guessed or ".png").lstrip(".").replace("jpeg", "jpg")
    path = None
    try:
        path = unique_path(out_dir, stem, ext)
        with open(path, "wb") as handle:
            handle.write(blob)
    except OSError as error:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
        raise SeedreamError(f"cannot write {path or out_dir!r}: {error}") from error
    return path


def save_images(images, out_dir):
    """Write API image objects to disk and return [(path, media_type), ...].

    Every image has been paid for by now, so one failing does not discard the
    others; an error is only raised when nothing at all could be saved.
    """
    if not images:
        raise SeedreamError("no images returned by the API")
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as error:
        raise SeedreamError(f"cannot create output directory {out_dir!r}: {error}") from error

    stamp = time.strftime("%Y%m%d_%H%M%S")
    saved = []
    failures = []
    for index, image in enumerate(images, start=1):
        suffix = f"_{index}" if len(images) > 1 else ""
        try:
            blob, media = _image_blob(image)
            saved.append((_write_image(blob, media, out_dir, f"seedream_{stamp}{suffix}"), media))
        except SeedreamError as error:
            failures.append(error)
    if not saved:
        raise failures[0]
    for error in failures:
        print(f"warning: one of {len(images)} images was not saved: {error}", file=sys.stderr)
    return saved


def generate(
    prompt, api_key, out_dir, resolution, aspect_ratio, count, seed, references, model=MODEL
):
    """Generate and save images; returns (saved, usage)."""
    payload = build_payload(
        prompt,
        model=model,
        resolution=resolution,
        aspect_ratio=aspect_ratio,
        count=count,
        seed=seed,
        references=references,
    )
    result = request_images(payload, api_key)
    saved = save_images(result.get("data") or [], out_dir)
    return saved, result.get("usage") or {}
