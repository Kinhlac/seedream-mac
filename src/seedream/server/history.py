"""History store: an mtime-cached JSON list with monotonic ids.

Entries are small metadata records; media lives in the output folder,
references in REFS_DIR.  Every write is atomic (tmp + fsync + rename).
"""

import gzip
import hashlib
import json
import os
import shutil
import sys
import threading

from . import settings
from .media import public_ref, store_reference
from .util import as_float, as_int, human_bytes, quarantine, write_json_atomic

HISTORY_LOCK = threading.RLock()
SEQUENCE_LOCK = threading.RLock()
HISTORY_CACHE = {
    "entries": [],
    "by_id": {},
    "mtime_ns": None,
    "size": None,
    "loaded": False,
    "encoded": None,
}

# Fields the browser may change on an existing entry.
EDITABLE_FIELDS = {"favorite": bool}


def _read_history_file():
    """Read the history; a damaged file is set aside, not overwritten.

    Returning [] on its own would be destructive: the next finished job would
    save a one-entry history over the whole gallery.
    """
    try:
        with open(settings.HISTORY_PATH, "r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as error:  # ValueError: invalid JSON or UTF-8.
        quarantine(settings.HISTORY_PATH, error)
        return []
    if not isinstance(value, list):
        quarantine(settings.HISTORY_PATH, "not a list")
        return []
    return value


def _normalize_history(entries):
    """Coerce legacy ids/kinds and move inline reference data into REFS_DIR."""
    changed = False
    used = set()
    max_id = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            value = int(entry.get("id"))
        except (TypeError, ValueError):
            continue
        if value > 0:
            max_id = max(max_id, value)
    next_id = max_id + 1

    normalized = []
    for raw in entries:
        if not isinstance(raw, dict):
            changed = True
            continue
        entry = dict(raw)

        entry_id = as_int(entry.get("id"))
        if entry_id <= 0 or entry_id in used:
            entry_id = next_id
            next_id += 1
            changed = True
        if entry.get("id") != entry_id:
            entry["id"] = entry_id
            changed = True
        used.add(entry_id)

        kind = entry.get("kind")
        if kind not in ("image", "video"):
            kind = "video" if str(entry.get("media", "")).startswith("video/") else "image"
            entry["kind"] = kind
            changed = True

        refs = entry.get("refs")
        if isinstance(refs, list):
            cleaned = []
            for ref in refs:
                if isinstance(ref, str):
                    ref = {"url": ref, "name": ""}
                    changed = True
                if not isinstance(ref, dict):
                    changed = True
                    continue
                ref_url = str(ref.get("url") or "")
                if ref_url.startswith("data:"):
                    try:
                        ref = store_reference(ref)
                        changed = True
                    except ValueError as error:
                        print(f"warning: keeping un-migrated reference: {error}", file=sys.stderr)
                cleaned.append(public_ref(ref))
            if entry.get("refs") != cleaned:
                entry["refs"] = cleaned
                changed = True
        normalized.append(entry)
    return normalized, changed


def _set_history_cache(entries, stat):
    HISTORY_CACHE.update(
        {
            "entries": entries,
            "by_id": {entry["id"]: entry for entry in entries},
            "mtime_ns": stat.st_mtime_ns if stat else None,
            "size": stat.st_size if stat else None,
            "loaded": True,
            "encoded": None,
        }
    )


def _write_history_locked(entries):
    write_json_atomic(settings.HISTORY_PATH, entries, mode=0o600, compact=True)
    _set_history_cache(entries, os.stat(settings.HISTORY_PATH))


def _history_locked(force=False):
    """Return the cached entry list itself (callers must not mutate it)."""
    try:
        stat = os.stat(settings.HISTORY_PATH)
    except OSError:
        stat = None
    if (
        not force
        and HISTORY_CACHE["loaded"]
        and (
            (stat is None and HISTORY_CACHE["mtime_ns"] is None)
            or (
                stat is not None
                and HISTORY_CACHE["mtime_ns"] == stat.st_mtime_ns
                and HISTORY_CACHE["size"] == stat.st_size
            )
        )
    ):
        return HISTORY_CACHE["entries"]

    entries = _read_history_file()
    entries, changed = _normalize_history(entries)
    if changed or stat is None:
        try:
            _write_history_locked(entries)
        except OSError as error:
            print(f"warning: could not migrate history: {error}", file=sys.stderr)
            _set_history_cache(entries, stat)
    else:
        _set_history_cache(entries, stat)
    return entries


def load_history(force=False):
    """Return history entries, reloading only when the file changed."""
    with HISTORY_LOCK:
        return list(_history_locked(force))


def history_entry(entry_id):
    with HISTORY_LOCK:
        _history_locked()
        return HISTORY_CACHE["by_id"].get(entry_id)


def encoded_history():
    """Return (json, gzip-or-None, etag) for /api/history, built once per change."""
    with HISTORY_LOCK:
        entries = _history_locked()
        encoded = HISTORY_CACHE["encoded"]
        if encoded is None:
            body = json.dumps(entries, separators=(",", ":")).encode("utf-8")
            encoded = (
                body,
                gzip.compress(body, 6) if len(body) >= 1024 else None,
                '"h-%s"' % hashlib.blake2b(body, digest_size=8).hexdigest(),
            )
            HISTORY_CACHE["encoded"] = encoded
        return encoded


def _read_sequence():
    try:
        with SEQUENCE_LOCK, open(settings.SEQUENCE_PATH, "r", encoding="utf-8") as handle:
            return as_int(json.load(handle).get("next_id"))
    except (OSError, ValueError, AttributeError):
        return 0


def _next_history_id():
    """Never reuse ids, even after "clear gallery" (cached URLs stay valid)."""
    value = _read_sequence()
    with HISTORY_LOCK:
        history = load_history()
    for entry in history:
        value = max(value, as_int(entry.get("id")))
    return value + 1


def _save_sequence(next_id):
    """Persist an id floor, never lowering an existing value."""
    try:
        with SEQUENCE_LOCK:
            current = 0
            try:
                with open(settings.SEQUENCE_PATH, "r", encoding="utf-8") as handle:
                    current = as_int(json.load(handle).get("next_id"))
            except (OSError, ValueError, AttributeError):
                current = 0
            if next_id <= current:
                return
            write_json_atomic(settings.SEQUENCE_PATH, {"next_id": next_id}, mode=0o600)
    except OSError:
        pass


def append_history(entries):
    """Append entries, assigning monotonic ids; returns the saved entries."""
    with HISTORY_LOCK:
        history = load_history()
        next_id = _next_history_id()
        saved = []
        for entry in entries:
            item = dict(entry)
            item["id"] = next_id
            next_id += 1
            history.append(item)
            saved.append(item)
        _write_history_locked(history)
    _save_sequence(next_id)
    return saved


def delete_history(ids):
    targets = {int(value) for value in ids}
    with HISTORY_LOCK:
        history = load_history()
        next_id = _next_history_id()
        remaining = [entry for entry in history if entry.get("id") not in targets]
        removed = len(history) - len(remaining)
        if removed:
            _write_history_locked(remaining)
            _save_sequence(next_id)
    return removed


def clear_history():
    with HISTORY_LOCK:
        history = load_history()
        count = len(history)
        next_id = _next_history_id()
        _write_history_locked([])
        _save_sequence(next_id)
    return count


def migrate_history():
    """One-time migration: back up inline data URLs, then compact history."""
    if not os.path.exists(settings.HISTORY_PATH):
        return
    before = os.path.getsize(settings.HISTORY_PATH)
    if not os.path.exists(settings.HISTORY_BACKUP_PATH):
        try:
            with open(settings.HISTORY_PATH, "rb") as handle:
                tail = b""
                found = False
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    if b"data:image" in (tail + chunk):
                        found = True
                        break
                    tail = chunk[-32:]
            if found:
                shutil.copy2(settings.HISTORY_PATH, settings.HISTORY_BACKUP_PATH)
        except OSError:
            pass
    entries = load_history(force=True)
    if entries:
        _save_sequence(max(as_int(entry.get("id")) for entry in entries) + 1)
    after = os.path.getsize(settings.HISTORY_PATH) if os.path.exists(settings.HISTORY_PATH) else 0
    if after < before:
        print(
            f"history compacted: {human_bytes(before)} -> {human_bytes(after)} "
            f"({len(entries)} entries)"
        )


def update_entry(entry_id, changes):
    """Apply whitelisted field changes to one entry; returns it or None."""
    clean = {}
    for key, value in (changes or {}).items():
        kind = EDITABLE_FIELDS.get(key)
        if kind is not None:
            clean[key] = kind(value)
    with HISTORY_LOCK:
        history = load_history()
        for index, entry in enumerate(history):
            if entry.get("id") == entry_id:
                updated = {**entry, **clean}
                if not updated.get("favorite"):
                    updated.pop("favorite", None)
                history[index] = updated
                _write_history_locked(history)
                return updated
    return None


def legacy_key(entry):
    return (
        entry.get("time"),
        entry.get("prompt"),
        entry.get("elapsed"),
        as_float(entry.get("cost")),
    )


def cost_groups(entries):
    """Yield (entry, cost) once per paid job.

    Older multi-image runs stored the whole job's cost on every image; those
    share time/prompt/elapsed/cost, so they are counted once.  New entries
    carry a `job` id and a per-image cost.
    """
    seen = set()
    for entry in entries:
        cost = as_float(entry.get("cost"))
        if entry.get("job"):
            yield entry, cost
            continue
        key = legacy_key(entry)
        if key in seen:
            continue
        seen.add(key)
        yield entry, cost

