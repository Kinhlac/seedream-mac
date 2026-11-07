"""Paths, limits and curated model lists for the web server.

Paths are resolved once at import time from the environment, so tests (and
alternate installs) set SEEDREAM_CONFIG_DIR / SEEDREAM_OUT_DIR before import.
"""

import os
import re
import shutil

from .. import core

PROJECT_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
WEB_DIR = os.path.join(PROJECT_DIR, "web")
WEB_SRC_DIR = os.path.join(WEB_DIR, "src")
WEB_DIST_DIR = os.path.join(WEB_DIR, "dist")

CONFIG_DIR = os.environ.get("SEEDREAM_CONFIG_DIR") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    "seedream-web",
)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
LEGACY_CONFIG_PATH = os.path.join(
    os.path.dirname(CONFIG_DIR), "seedream-gui", "config.json"
)
HISTORY_PATH = os.path.join(CONFIG_DIR, "history.json")
HISTORY_BACKUP_PATH = HISTORY_PATH + ".bak"
SEQUENCE_PATH = os.path.join(CONFIG_DIR, "sequence.json")
JOBS_PATH = os.path.join(CONFIG_DIR, "jobs.json")
PRESETS_PATH = os.path.join(CONFIG_DIR, "presets.json")
SPEND_PATH = os.path.join(CONFIG_DIR, "spend.jsonl")
REFS_DIR = os.path.join(CONFIG_DIR, "refs")
THUMBS_DIR = os.path.join(CONFIG_DIR, "thumbs")
VIDEO_CACHE_PATH = os.path.join(CONFIG_DIR, "video_models.json")
IMAGE_CACHE_PATH = os.path.join(CONFIG_DIR, "image_models.json")

FFMPEG = shutil.which("ffmpeg")
THUMB_MAX = 640
THUMB_QUALITY = 82



def _default_out_dir():
    """$SEEDREAM_OUT_DIR, else a Production folder inside or next to the project."""
    override = os.environ.get("SEEDREAM_OUT_DIR")
    if override:
        return override
    inside = os.path.join(PROJECT_DIR, "Production")
    beside = os.path.join(os.path.dirname(PROJECT_DIR), "Production")
    return beside if not os.path.isdir(inside) and os.path.isdir(beside) else inside


DEFAULT_OUT_DIR = _default_out_dir()
OFFLINE = os.environ.get("SEEDREAM_OFFLINE") == "1"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8754

MAX_BODY_BYTES = 64 * 1024 * 1024
MAX_PROMPT_CHARS = 20000
MAX_REF_SOURCE_BYTES = 40 * 1024 * 1024
MAX_REF_DIMENSION = 2048
MAX_JOBS = 200
JOB_TTL_SECONDS = 3600
MAX_PRESETS = 200
MAX_PRESET_NAME = 80

CONFIG_KEYS = (
    "api_key", "out_dir", "resolution", "aspect_ratio", "count", "seed",
    "prompt", "theme", "model", "mode", "video_model", "video_duration",
    "video_resolution", "video_aspect_ratio", "video_audio",
    "upscale_tone_match",
)

RATIO_BUTTONS = ("1:1", "16:9", "9:16", "4:3", "3:4", "21:9")

MODELS = (
    {"id": "bytedance-seed/seedream-4.5", "label": "Seedream 4.5"},
    {"id": "bytedance-seed/seedream-5-0-pro", "label": "Seedream 5.0 Pro"},
    {"id": "bytedance-seed/seedream-5-0-lite", "label": "Seedream 5.0 Lite"},
    {"id": "bytedance-seed/seedream-5-0-flash", "label": "Seedream 5.0 Flash"},
    {"id": "google/gemini-3-pro-image", "label": "Nano Banana Pro (Gemini 3 Pro)"},
    {"id": "google/gemini-3.1-flash-image", "label": "Nano Banana 2 (Gemini 3.1 Flash)"},
    {"id": "black-forest-labs/flux.2-max", "label": "FLUX.2 Max"},
    {"id": "black-forest-labs/flux.2-pro", "label": "FLUX.2 Pro"},
    {"id": "black-forest-labs/flux.2-flex", "label": "FLUX.2 Flex"},
    {"id": "openai/gpt-image-2", "label": "GPT Image 2"},
    {"id": "openai/gpt-image-1", "label": "GPT Image 1"},
    {"id": "qwen/qwen-image-3-pro", "label": "Qwen Image 3 Pro"},
    {"id": "qwen/qwen-image-3", "label": "Qwen Image 3"},
    {"id": "x-ai/grok-imagine-image-2.0", "label": "Grok Imagine Image 2.0"},
)
DEFAULT_MODEL = MODELS[0]["id"]

# Curated video models, best-first for illustrated / non-human subjects.
# Capabilities (durations, resolutions, ratios, frame images) are fetched
# live from OpenRouter and cached; these are only the ordering + labels.
VIDEO_MODELS = (
    {"id": "bytedance/seedance-2.0-fast", "label": "Seedance 2.0 Fast"},
    {"id": "bytedance/seedance-2.0", "label": "Seedance 2.0"},
    {"id": "bytedance/seedance-1-5-pro", "label": "Seedance 1.5 Pro"},
    {"id": "alibaba/wan-3.0", "label": "Wan 3.0"},
    {"id": "alibaba/wan-2.7", "label": "Wan 2.7"},
    {"id": "kwaivgi/kling-v3.0-pro", "label": "Kling v3.0 Pro"},
    {"id": "kwaivgi/kling-v3.0-std", "label": "Kling v3.0 Std"},
    {"id": "minimax/hailuo-3", "label": "Hailuo 3"},
    {"id": "google/veo-3.1-lite", "label": "Veo 3.1 Lite"},
    {"id": "x-ai/grok-imagine-video", "label": "Grok Imagine Video"},
)
DEFAULT_VIDEO_MODEL = VIDEO_MODELS[0]["id"]

IMAGE_MODELS_URL = "https://openrouter.ai/api/v1/images/models"
VIDEO_API_URL = "https://openrouter.ai/api/v1/videos"
VIDEO_MODELS_URL = "https://openrouter.ai/api/v1/videos/models"
MODEL_CACHE_TTL = 3600
MODEL_RETRY_SECONDS = 60
VIDEO_POLL_INITIAL = 2.0
VIDEO_POLL_MAX = 10.0
VIDEO_TIMEOUT_SECONDS = 45 * 60
MAX_VIDEO_REFERENCES = 4
VIDEO_DOWNLOAD_ATTEMPTS = 3
VIDEO_DOWNLOAD_RETRY_DELAY = 3.0
VIDEO_RESUME_MAX_AGE = 7 * 24 * 3600

VIDEO_FALLBACK_CAPS = {
    "durations": [5, 10],
    "resolutions": ["720p"],
    "aspect_ratios": ["16:9", "9:16", "1:1"],
    "frame_images": ["first_frame"],
    "audio": True,
    "seed": True,
}

IMAGE_FALLBACK_CAPS = {
    "resolutions": ["1K", "2K", "4K"],
    "aspect_ratios": ["1:1", "16:9", "9:16", "4:3", "3:4", "21:9"],
    "max_count": 10,
    "max_references": core.MAX_REFERENCES,
    "seed": True,
}

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}

CSP = (
    "default-src 'self'; "
    "img-src 'self' data: http: https:; "
    "media-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'"
)

REF_NAME_RE = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp)$")
REF_URL_RE = re.compile(r"^/api/refs/([0-9a-f]{32}\.(?:png|jpg|webp))$")
SCRIPT_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*\.js$")
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
