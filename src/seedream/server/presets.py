"""Saved prompt presets (CONFIG_DIR/presets.json)."""

import threading
import time

from . import settings
from .util import read_json, write_json_atomic

PRESETS_LOCK = threading.Lock()


def load_presets():
    value = read_json(settings.PRESETS_PATH, [])
    if not isinstance(value, list):
        return []
    return [
        item
        for item in value
        if isinstance(item, dict) and item.get("id") and isinstance(item.get("prompt"), str)
    ]


def add_preset(name, prompt):
    """Save a preset, replacing one with the same name.  Raises ValueError."""
    prompt = str(prompt or "").strip()
    name = " ".join(str(name or "").split())[: settings.MAX_PRESET_NAME]
    if not prompt:
        raise ValueError("prompt is required")
    if len(prompt) > settings.MAX_PROMPT_CHARS:
        raise ValueError(f"prompt is too long (max {settings.MAX_PROMPT_CHARS} chars)")
    if not name:
        name = prompt[:48] + ("…" if len(prompt) > 48 else "")
    with PRESETS_LOCK:
        presets = [item for item in load_presets() if item.get("name") != name]
        if len(presets) >= settings.MAX_PRESETS:
            raise ValueError(f"at most {settings.MAX_PRESETS} presets")
        preset = {"id": str(time.time_ns()), "name": name, "prompt": prompt}
        presets.insert(0, preset)
        write_json_atomic(settings.PRESETS_PATH, presets, mode=0o600)
    return preset


def delete_preset(preset_id):
    with PRESETS_LOCK:
        presets = load_presets()
        remaining = [item for item in presets if item.get("id") != preset_id]
        if len(remaining) == len(presets):
            return False
        write_json_atomic(settings.PRESETS_PATH, remaining, mode=0o600)
    return True
