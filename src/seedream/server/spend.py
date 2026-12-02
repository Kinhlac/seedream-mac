"""Spend ledger: one JSON line per paid job, independent of the gallery.

Deleting an image must not make money already spent disappear, so costs are
appended to CONFIG_DIR/spend.jsonl when a job finishes.  On first use the
ledger is seeded from existing history.
"""

import json
import os
import threading
import time
from collections import Counter

from . import history, settings
from .util import as_float, as_int, replace_with_retry

SPEND_LOCK = threading.Lock()
ESTIMATE_WINDOW = 20


def _row(entry, cost, images=1):
    return {
        "time": entry.get("time") or time.strftime("%Y-%m-%d %H:%M:%S"),
        "job": entry.get("job"),
        "kind": entry.get("kind") or "image",
        "model": entry.get("model") or "unknown",
        "resolution": entry.get("resolution") or "",
        "upscale": bool(entry.get("upscale")),
        "seconds": as_float(entry.get("duration")) if entry.get("kind") == "video" else 0.0,
        "images": max(1, as_int(images, 1)),
        "cost": round(as_float(cost), 6),
    }


def _seed_locked(skip_job=None):
    """Create the ledger from history once (skipping the job being recorded)."""
    if os.path.exists(settings.SPEND_PATH):
        return
    with history.HISTORY_LOCK:
        entries = [
            entry
            for entry in history._history_locked()
            if skip_job is None or entry.get("job") != skip_job
        ]
    # Legacy multi-image runs repeated the job cost on each image.
    sizes = Counter(history.legacy_key(entry) for entry in entries if not entry.get("job"))
    rows = [
        _row(entry, cost, 1 if entry.get("job") else sizes[history.legacy_key(entry)])
        for entry, cost in history.cost_groups(entries)
    ]
    os.makedirs(os.path.dirname(settings.SPEND_PATH), exist_ok=True)
    tmp = f"{settings.SPEND_PATH}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")
    os.chmod(tmp, 0o600)
    replace_with_retry(tmp, settings.SPEND_PATH)


def record_job(entries, total_cost):
    """Append one ledger row per job; a resumed job is never counted twice."""
    if not entries:
        return
    row = _row(entries[0], total_cost, len(entries))
    with SPEND_LOCK:
        _seed_locked(skip_job=row["job"])
        if row["job"] and any(item.get("job") == row["job"] for item in _rows_locked()):
            return
        separator = "\n" if _missing_final_newline() else ""
        with open(settings.SPEND_PATH, "a", encoding="utf-8") as handle:
            handle.write(separator + json.dumps(row, separators=(",", ":")) + "\n")


def _missing_final_newline():
    """True after a torn write; appending then would also ruin the new row."""
    with open(settings.SPEND_PATH, "rb") as handle:
        if handle.seek(0, os.SEEK_END) == 0:
            return False
        handle.seek(-1, os.SEEK_END)
        return handle.read(1) != b"\n"


def _rows_locked():
    rows = []
    # errors="replace": a damaged line fails to parse and is skipped, instead
    # of a decoding error taking down the whole spending view.
    with open(settings.SPEND_PATH, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def read_ledger():
    with SPEND_LOCK:
        _seed_locked()
        return _rows_locked()


def spend_summary(now=None):
    """Totals for today / this month / all time, by model, plus estimates."""
    now = time.localtime(now if now is not None else time.time())
    today = time.strftime("%Y-%m-%d", now)
    month = time.strftime("%Y-%m", now)
    totals = {name: {"cost": 0.0, "count": 0} for name in ("today", "month", "all")}
    by_model = {}
    samples = {}
    for row in read_ledger():
        cost = as_float(row.get("cost"))
        stamp = str(row.get("time") or "")
        for bucket, applies in (
            ("all", True),
            ("month", stamp.startswith(month)),
            ("today", stamp.startswith(today)),
        ):
            if applies:
                totals[bucket]["cost"] += cost
                totals[bucket]["count"] += 1
        model = row.get("model") or "unknown"
        kind = row.get("kind") or "image"
        summary = by_model.setdefault(
            model, {"model": model, "kind": kind, "cost": 0.0, "count": 0}
        )
        summary["cost"] += cost
        summary["count"] += 1
        if cost <= 0:
            continue
        # Estimate per image (images) or per second (videos).
        if kind == "video":
            seconds = as_float(row.get("seconds"))
            if seconds > 0:
                key = f"video|{model}|{row.get('resolution') or ''}"
                samples.setdefault(key, []).append(cost / seconds)
        else:
            key = "image|{}|{}|{}".format(
                model, row.get("resolution") or "", "upscale" if row.get("upscale") else ""
            )
            samples.setdefault(key, []).append(cost / max(1, as_int(row.get("images"), 1)))
    for bucket in totals.values():
        bucket["cost"] = round(bucket["cost"], 6)
    for summary in by_model.values():
        summary["cost"] = round(summary["cost"], 6)
    estimates = {}
    for key, values in samples.items():
        recent = values[-ESTIMATE_WINDOW:]
        estimates[key] = {"avg": round(sum(recent) / len(recent), 6), "samples": len(values)}
    return {
        "totals": totals,
        "by_model": sorted(by_model.values(), key=lambda row: -row["cost"]),
        "estimates": estimates,
    }
