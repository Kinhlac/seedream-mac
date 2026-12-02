"""Model capability lists (resolutions, ratios, durations ...) from OpenRouter.

Curated ids/labels live in settings; capabilities are fetched live, cached in
memory and on disk, and served stale-while-revalidate.
"""

import http.client
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

from . import settings
from .config import load_config
from .util import read_json, write_json_atomic

VIDEO_CACHE = {"models": None, "at": 0.0}
VIDEO_CACHE_LOCK = threading.Lock()
VIDEO_FETCH_LOCK = threading.Lock()


def _shape_video_model(entry):
    return {
        "id": entry.get("id", ""),
        "label": entry.get("name") or entry.get("id", "").split("/")[-1],
        "durations": entry.get("supported_durations") or [],
        "resolutions": entry.get("supported_resolutions") or [],
        "aspect_ratios": entry.get("supported_aspect_ratios") or [],
        "frame_images": entry.get("supported_frame_images") or [],
        "audio": bool(entry.get("generate_audio")),
        "seed": bool(entry.get("seed")),
        "pricing": entry.get("pricing_skus") or {},
    }


def _fallback_video_models():
    models = []
    for entry in settings.VIDEO_MODELS:
        model = _shape_video_model({"id": entry["id"], "name": entry["label"]})
        model.update(settings.VIDEO_FALLBACK_CAPS)
        models.append(model)
    return models


def _read_model_cache(path):
    value = read_json(path)
    return (value.get("models") or None) if isinstance(value, dict) else None


def _write_model_cache(path, models):
    try:
        write_json_atomic(path, {"models": models})
    except OSError:
        pass


def _fetch_model_list(*, cache_path, cache, cache_lock, fetch_lock, **spec):
    """Return model capabilities, never blocking on the network if any copy exists.

    A stale in-memory or on-disk list is served immediately and refreshed in
    a background thread (stale-while-revalidate), so a cold start no longer
    waits up to 10 s per model API before the UI can load.
    """
    with cache_lock:
        cached, at = cache["models"], cache["at"]
    if cached is None:
        disk = _read_model_cache(cache_path)
        if disk:
            try:
                disk_at = os.path.getmtime(cache_path)
            except OSError:
                disk_at = 0.0
            with cache_lock:
                if cache["models"] is None:
                    cache["models"], cache["at"] = disk, disk_at
                cached, at = cache["models"], cache["at"]
    if cached and time.time() - at < settings.MODEL_CACHE_TTL:
        return cached

    refresh = dict(cache_path=cache_path, cache=cache, cache_lock=cache_lock, **spec)
    if cached:
        if fetch_lock.acquire(blocking=False):

            def background():
                try:
                    _refresh_model_list(**refresh)
                finally:
                    fetch_lock.release()

            threading.Thread(target=background, daemon=True).start()
        return cached

    with fetch_lock:
        with cache_lock:
            cached = cache["models"]
            if cached and time.time() - cache["at"] < settings.MODEL_CACHE_TTL:
                return cached
        return _refresh_model_list(**refresh)


def _refresh_model_list(
    *, url, cache_path, cache, cache_lock, curated, shape, fallback, log_name
):
    """Fetch the model list (caller holds the fetch lock) and update caches.

    Only a real answer from the API counts as fresh.  After a failure the old
    or fallback list is served and retried soon, rather than being saved to
    disk and trusted for a full hour after one network blip.
    """
    fetched = None
    if not settings.OFFLINE:
        try:
            headers = {"User-Agent": "seedream-web"}
            api_key = load_config().get("api_key")
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = (json.load(response).get("data")) or []
            by_id = {entry.get("id"): entry for entry in raw}
            fetched = [
                shape({**by_id[entry["id"]], "name": entry["label"]})
                for entry in curated
                if entry["id"] in by_id
            ] or None
        except (
            OSError,
            ValueError,
            AttributeError,
            TypeError,
            http.client.HTTPException,
        ) as error:
            print(f"warning: could not refresh {log_name} models: {error}", file=sys.stderr)

    models = fetched or _read_model_cache(cache_path) or fallback()
    now = time.time()
    with cache_lock:
        cache["models"] = models
        cache["at"] = now if fetched else now - settings.MODEL_CACHE_TTL + settings.MODEL_RETRY_SECONDS
    if fetched:
        _write_model_cache(cache_path, fetched)
    return models


def fetch_video_models():
    return _fetch_model_list(
        url=settings.VIDEO_MODELS_URL,
        cache_path=settings.VIDEO_CACHE_PATH,
        cache=VIDEO_CACHE,
        cache_lock=VIDEO_CACHE_LOCK,
        fetch_lock=VIDEO_FETCH_LOCK,
        curated=settings.VIDEO_MODELS,
        shape=_shape_video_model,
        fallback=_fallback_video_models,
        log_name="video",
    )


def video_model_caps(model):
    for entry in fetch_video_models():
        if entry["id"] == model:
            return entry
    fallback = _shape_video_model({"id": model, "name": model})
    fallback.update(settings.VIDEO_FALLBACK_CAPS)
    return fallback


def normalize_choice(value, choices, fallback):
    if choices and value in choices:
        return value
    if choices:
        return choices[0]
    return fallback
