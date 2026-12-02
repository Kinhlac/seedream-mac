"""Small value and filesystem helpers."""

import json
import os
import sys
import threading
import time


def human_bytes(value):
    value = float(value or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def _tmp_path(path):
    return f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"


def replace_with_retry(src, dst):
    """os.replace, retried briefly on Windows.

    Windows refuses to replace a file that another handle (a reader thread,
    antivirus, the search indexer) has open for a moment; POSIX never does.
    """
    for attempt in range(10):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))


def _replace_atomic(path, write, mode):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = _tmp_path(path)
    try:
        write(tmp)
        if mode is not None:
            os.chmod(tmp, mode)
        replace_with_retry(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json_atomic(path, value, mode=None, compact=False):
    """Write JSON through a temp file so readers never see a partial file.

    compact=True is for large machine-only files such as the history, where
    it is several times faster than indenting and pretty-printing.
    """
    text = json.dumps(value, separators=(",", ":")) if compact else json.dumps(value, indent=2)

    def write(tmp):
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())

    _replace_atomic(path, write, mode)


def write_bytes_atomic(path, blob, mode=0o644):
    def write(tmp):
        with open(tmp, "wb") as handle:
            handle.write(blob)
            handle.flush()
            os.fsync(handle.fileno())

    _replace_atomic(path, write, mode)


def quarantine(path, reason):
    """Move a damaged file aside so the next save cannot destroy what is left."""
    target = f"{path}.corrupt-{time.strftime('%Y%m%d_%H%M%S')}"
    try:
        os.replace(path, target)
    except OSError:
        print(f"warning: {path} is damaged ({reason}) and could not be moved", file=sys.stderr)
        return None
    print(f"warning: {path} is damaged ({reason}); kept it as {target}", file=sys.stderr)
    return target


def read_json(path, default=None):
    """Read a JSON file; `default` when missing, and a damaged file is set aside."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError:
        return default
    except ValueError as error:  # Invalid JSON or invalid UTF-8.
        quarantine(path, error)
        return default
