"""UI settings stored in CONFIG_DIR/config.json (atomic, mode 0600)."""

import os
import threading

from . import settings
from .util import read_json, write_json_atomic

CONFIG_LOCK = threading.RLock()
CONFIG_CACHE = {"value": None, "mtime_ns": None, "size": None}


def _config_defaults(config):
    config = dict(config)
    if not config.get("api_key"):
        config["api_key"] = os.environ.get("OPENROUTER_API_KEY") or ""
    if not config.get("out_dir"):
        config["out_dir"] = settings.DEFAULT_OUT_DIR
    if not config.get("model"):
        config["model"] = settings.DEFAULT_MODEL
    if config.get("mode") not in ("image", "video"):
        config["mode"] = "image"
    if not config.get("video_model"):
        config["video_model"] = settings.DEFAULT_VIDEO_MODEL
    config.setdefault("video_duration", 5)
    config.setdefault("video_resolution", "720p")
    config.setdefault("video_aspect_ratio", "16:9")
    config.setdefault("video_audio", True)
    config.setdefault("upscale_tone_match", True)
    config.setdefault("theme", "dark")
    return config


def _read_stored():
    """What is actually saved on disk (legacy file first, current last)."""
    stored = {}
    for path in (settings.LEGACY_CONFIG_PATH, settings.CONFIG_PATH):
        value = read_json(path)
        if isinstance(value, dict):
            stored.update(value)
    return stored


def load_config(force=False):
    """Load the merged UI config with an mtime-based cache."""
    with CONFIG_LOCK:
        try:
            stat = os.stat(settings.CONFIG_PATH)
        except OSError:
            stat = None
        cached = CONFIG_CACHE["value"]
        if (
            not force
            and cached is not None
            and (
                (stat is None and CONFIG_CACHE["mtime_ns"] is None)
                or (
                    stat is not None
                    and CONFIG_CACHE["mtime_ns"] == stat.st_mtime_ns
                    and CONFIG_CACHE["size"] == stat.st_size
                )
            )
        ):
            return dict(cached)

        config = _config_defaults(_read_stored())
        CONFIG_CACHE.update(
            {
                "value": config,
                "mtime_ns": stat.st_mtime_ns if stat else None,
                "size": stat.st_size if stat else None,
            }
        )
        return dict(config)


def save_config(update):
    """Merge selected keys into the config file (atomic, mode 0600).

    Only stored values are written, never computed defaults: otherwise saving
    any setting would copy $OPENROUTER_API_KEY into the file, where it would
    keep overriding the variable after the key was rotated.
    """
    with CONFIG_LOCK:
        stored = _read_stored()
        for key, value in (update or {}).items():
            if key in settings.CONFIG_KEYS:
                stored[key] = value
        payload = {key: stored[key] for key in settings.CONFIG_KEYS if key in stored}
        write_json_atomic(settings.CONFIG_PATH, payload, mode=0o600)
        config = _config_defaults(stored)
        stat = os.stat(settings.CONFIG_PATH)
        CONFIG_CACHE.update(
            {"value": config, "mtime_ns": stat.st_mtime_ns, "size": stat.st_size}
        )
        return dict(config)


def resolve_api_key(explicit=None):
    """Request value, then saved settings, then $OPENROUTER_API_KEY."""
    return (
        (explicit or "").strip()
        or load_config().get("api_key")
        or os.environ.get("OPENROUTER_API_KEY")
        or ""
    )
