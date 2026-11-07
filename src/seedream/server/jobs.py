"""Background generation jobs: images, 4K upscales and videos.

Image jobs are one synchronous API call and live only in memory.  Video jobs
are asynchronous at OpenRouter and can run for up to 45 minutes, so once a
job is accepted its id and polling URL are written to JOBS_PATH.  A server
restart resumes polling them instead of losing a video that is already paid
for.  The API key is never persisted; it is re-read from settings on resume.
"""

import http.client
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
from collections import deque

from .. import core
from . import settings
from .catalog import video_model_caps
from .config import resolve_api_key
from .history import append_history
from .media import prewarm_thumbnails, public_ref
from .openrouter import open_authorized
from .spend import record_job
from .util import as_float, human_bytes, read_json, write_json_atomic

JOBS = {}
JOBS_LOCK = threading.Lock()
PERSIST_LOCK = threading.Lock()

FINISHED = ("done", "error", "stopped")
STOP_MESSAGE = (
    "Stopped waiting for this video. OpenRouter has no cancel API, so the "
    "generation may still finish and be billed."
)


class JobStopped(Exception):
    """Raised inside a job thread when the user stopped waiting for it."""


class ResumableError(core.SeedreamError):
    """The video may still be retrievable, so its saved job record is kept."""


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def cleanup_jobs():
    now = time.time()
    with JOBS_LOCK:
        for job_id, job in list(JOBS.items()):
            if (
                job["status"] in FINISHED
                and now - job.get("created", now) > settings.JOB_TTL_SECONDS
            ):
                JOBS.pop(job_id, None)
        if len(JOBS) > settings.MAX_JOBS:
            finished = sorted(
                (job.get("created", 0), job_id)
                for job_id, job in JOBS.items()
                if job["status"] in FINISHED
            )
            for _, job_id in finished[: len(JOBS) - settings.MAX_JOBS]:
                JOBS.pop(job_id, None)


def new_job(params, kind="image", label=None, job_id=None, created=None):
    cleanup_jobs()
    job = {
        "id": job_id or str(time.time_ns()),
        "kind": kind,
        "label": label or params.get("prompt") or "",
        "status": "running",
        "log": deque(maxlen=500),
        "images": [],
        "error": None,
        "meta": None,
        "params": params,
        "created": created or time.time(),
        "stop": threading.Event(),
    }
    with JOBS_LOCK:
        JOBS[job["id"]] = job
    return job


def public_job(job):
    return {
        "id": job["id"],
        "kind": job["kind"],
        "label": job["label"],
        "status": job["status"],
        "created": job["created"],
        "can_stop": job["kind"] == "video" and job["status"] == "running",
        "upscale": bool((job.get("params") or {}).get("upscale")),
    }


def running_jobs():
    with JOBS_LOCK:
        jobs = [public_job(job) for job in JOBS.values() if job["status"] == "running"]
    return sorted(jobs, key=lambda job: job["created"])


def stop_job(job_id):
    """Stop waiting for a running video job.  Returns an error string or None."""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if job is None:
        return "unknown job"
    if job["kind"] != "video":
        return "only video jobs can be stopped; image requests finish in one call"
    if job["status"] != "running":
        return "job is not running"
    job["log"].append("stop requested")
    job["stop"].set()
    return None


def _scrub_job(job):
    params = job.get("params") or {}
    params.pop("api_key", None)
    params.pop("references", None)


def _finish_with_errors(job, runner):
    # The status is what pollers wait on, so it changes last: once a job reads
    # as finished, its saved record is already gone.
    try:
        runner(job)
    except JobStopped:
        _forget_persisted(job["id"])
        job["error"] = STOP_MESSAGE
        job["log"].append("stopped")
        job["status"] = "stopped"
    except ResumableError as error:
        job["error"] = f"{error} (job kept: restart the server to retry without paying again)"
        job["status"] = "error"
    except core.SeedreamError as error:
        _forget_persisted(job["id"])
        job["error"] = str(error)
        job["status"] = "error"
    except Exception as error:  # pragma: no cover - defensive
        _forget_persisted(job["id"])
        job["error"] = f"Internal error: {error}"
        job["status"] = "error"
    finally:
        _scrub_job(job)


def start(job, runner):
    threading.Thread(target=runner, args=(job,), daemon=True).start()


# ---------------------------------------------------------------------------
# Images and upscales
# ---------------------------------------------------------------------------


def run_job(job):
    _finish_with_errors(job, _run_image_job)


def _run_image_job(job):
    p = job["params"]
    refs = [ref.get("path") or ref["url"] for ref in p.get("references") or []]
    references = core.load_references(refs)

    payload = core.build_payload(
        p["prompt"],
        model=p.get("model") or core.MODEL,
        resolution=p.get("resolution"),
        aspect_ratio=p.get("aspect_ratio"),
        count=p.get("n"),
        seed=p.get("seed"),
        references=references,
    )

    if references:
        job["log"].append(f"using {len(references)} reference image(s)")
        _log_reference_savings(job, p["references"])
    if p.get("upscale"):
        size = p.get("source_size")
        size_label = f" ({size[0]}x{size[1]})" if size else ""
        origin = (
            f"image #{p['upscaled_from']}"
            if p.get("upscaled_from") is not None
            else "uploaded image"
        )
        job["log"].append(f"upscaling {origin}{size_label} to 4K ...")
    started = time.time()
    job["log"].append(f"POST {core.API_URL} (model={payload['model']}) ...")
    result = core.request_images(payload, p["api_key"])

    images = result.get("data") or []
    usage = result.get("usage") or {}
    cost = as_float(usage.get("cost"))
    # Billed from here on, so record it even if saving the images then fails.
    record_job(
        [
            {
                "kind": "image",
                "job": job["id"],
                "model": payload["model"],
                "resolution": p.get("resolution"),
                "upscale": bool(p.get("upscale")),
            }
        ]
        * max(1, len(images)),
        cost,
    )
    saved = core.save_images(images, p["out_dir"])
    for path, _media in saved:
        job["log"].append(f"saved: {path}")

    tone_stats = None
    if p.get("upscale") and p.get("tone_match", True) and saved:
        source_path = (p.get("references") or [{}])[0].get("path")
        if source_path:
            job["log"].append("matching color/brightness to the source ...")
            tone_stats = core.match_image_tone(source_path, saved[0][0])
            if tone_stats:
                job["log"].append(
                    "tone/detail matched: brightness/color preserved, "
                    f"contrast scale {tone_stats['scale']}, "
                    f"detail gain {tone_stats.get('detail_gain', 1.0)}"
                )
            else:
                job["log"].append("tone/detail match unavailable; keeping model output")

    if cost:
        job["log"].append(f"cost: ${cost:.4f}")
    elapsed = time.time() - started
    job["log"].append(f"done in {elapsed:.1f}s")

    meta = {
        "aspect_ratio": p.get("aspect_ratio"),
        "resolution": p.get("resolution"),
        "seed": p.get("seed"),
        "refs": [public_ref(ref) for ref in p.get("references") or []],
        "cost": cost,
        "elapsed": elapsed,
        "model": payload["model"],
    }
    if p.get("upscale"):
        meta["upscale"] = True
        meta["upscaled_from"] = p.get("upscaled_from")
        meta["source_size"] = p.get("source_size")
        meta["tone_match"] = bool(tone_stats)
        meta["tone_stats"] = tone_stats
        meta["upscale_prompt_version"] = core.UPSCALE_PROMPT_VERSION
        output_size = core.image_dimensions(saved[0][0]) if saved else None
        meta["output_size"] = list(output_size) if output_size else None
        if output_size:
            job["log"].append(f"output: {output_size[0]}x{output_size[1]}")
        source_size = p.get("source_size")
        if source_size and output_size:
            if output_size[0] * output_size[1] <= source_size[0] * source_size[1]:
                job["log"].append(
                    "note: output is not larger than the source "
                    "(the source is already 4K-class)"
                )

    # The API reports one cost per request; store it per image so totals
    # are not multiplied by n.
    per_image = cost / len(saved) if saved else 0.0
    entries = [
        {
            "kind": "image",
            "job": job["id"],
            "path": path,
            "media": media,
            "prompt": p["prompt"],
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "aspect_ratio": meta["aspect_ratio"],
            "resolution": meta["resolution"],
            "seed": meta["seed"],
            "refs": meta["refs"],
            "cost": per_image,
            "elapsed": meta["elapsed"],
            "model": meta["model"],
        }
        for path, media in saved
    ]
    if p.get("upscale"):
        for entry in entries:
            entry["upscale"] = True
            entry["upscaled_from"] = p.get("upscaled_from")
            entry["source_size"] = p.get("source_size")
            entry["output_size"] = meta.get("output_size")
            entry["tone_match"] = bool(tone_stats)
            entry["upscale_prompt_version"] = core.UPSCALE_PROMPT_VERSION
    job["images"] = append_history(entries)
    job["meta"] = meta
    job["status"] = "done"
    prewarm_thumbnails(job["images"])


def _log_reference_savings(job, references):
    source_bytes = sum(ref.get("source_bytes") or 0 for ref in references)
    stored_bytes = sum(ref.get("bytes") or 0 for ref in references)
    if source_bytes and stored_bytes < source_bytes:
        job["log"].append(
            f"references optimized: {human_bytes(source_bytes)} -> {human_bytes(stored_bytes)}"
        )


# ---------------------------------------------------------------------------
# Videos
# ---------------------------------------------------------------------------


def run_video_job(job):
    _finish_with_errors(job, _run_video_job)


def _run_video_job(job):
    p = job["params"]
    caps = video_model_caps(p["model"])
    payload = {"model": p["model"], "prompt": p["prompt"]}
    for key in ("duration", "resolution", "aspect_ratio", "seed"):
        if p.get(key) is not None:
            payload[key] = p[key]
    if p.get("generate_audio") is not None:
        payload["generate_audio"] = bool(p["generate_audio"])

    frames = []
    references = []
    supported_frames = caps.get("frame_images") or []
    for index, ref in enumerate(p.get("references") or []):
        image = core.load_references([ref.get("path") or ref["url"]])[0]
        wanted = ("first_frame", "last_frame")[index] if index < 2 else None
        if wanted and wanted in supported_frames:
            image["frame_type"] = wanted
            frames.append(image)
        else:
            references.append(image)
    if frames:
        payload["frame_images"] = frames
        job["log"].append(f"using {len(frames)} frame image(s)")
    if references:
        payload["input_references"] = references
        job["log"].append(f"using {len(references)} reference image(s)")
    _log_reference_savings(job, p.get("references") or [])

    if job["stop"].is_set():
        raise JobStopped()
    started = time.time()
    job["log"].append(f"POST {settings.VIDEO_API_URL} (model={p['model']}) ...")
    try:
        with open_authorized(
            settings.VIDEO_API_URL, p["api_key"], method="POST", payload=payload, timeout=120
        ) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")[:4000]
        raise core.SeedreamError(f"API error {error.code}: {body}", error.code) from error
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise core.SeedreamError(f"request failed: {error}") from error

    video_id = result.get("id")
    if not video_id:
        raise core.SeedreamError(f"video API returned no job id: {result}")
    polling_url = urllib.parse.urljoin(
        settings.VIDEO_API_URL + "/",
        str(result.get("polling_url") or f"{settings.VIDEO_API_URL}/{video_id}"),
    )
    _persist_video(job, video_id, polling_url, started)
    _await_video(job, video_id, polling_url, started, result)


def _await_video(job, video_id, polling_url, started, poll):
    """Poll an accepted video job to completion, download it, record history."""
    p = job["params"]
    status = poll.get("status") or "pending"
    job["log"].append(f"job {video_id}: {status}")
    deadline = started + settings.VIDEO_TIMEOUT_SECONDS
    delay = settings.VIDEO_POLL_INITIAL
    while status != "completed":
        if status in ("failed", "cancelled", "expired"):
            reason = poll.get("error") or f"generation {status}"
            raise core.SeedreamError(f"video generation failed: {reason}")
        if job["stop"].wait(delay):
            raise JobStopped()
        delay = min(settings.VIDEO_POLL_MAX, delay * 1.5)
        # Poll before checking the deadline: a job resumed long after it was
        # submitted may already be complete.
        try:
            with open_authorized(polling_url, p["api_key"], timeout=60) as response:
                poll = json.load(response)
        except Exception as error:
            job["log"].append(f"poll failed, retrying: {error}")
            if time.time() > deadline:
                raise ResumableError(f"could not reach the video job: {error}") from error
            continue
        new_status = poll.get("status") or status
        if new_status != status:
            job["log"].append(f"status: {new_status} ({time.time() - started:.0f}s)")
        status = new_status
        if status not in ("completed", "failed", "cancelled", "expired") and time.time() > deadline:
            # Still running upstream and possibly billed, so keep the record:
            # a later restart can still collect it (up to VIDEO_RESUME_MAX_AGE).
            raise ResumableError("timed out waiting for the video generation job")

    usage = poll.get("usage") or {}
    cost = as_float(usage.get("cost"))
    # Billed once generated, so record it even if the download then fails.
    record_job(
        [
            {
                "kind": "video",
                "job": job["id"],
                "model": p["model"],
                "resolution": p.get("resolution"),
                "duration": p.get("duration"),
            }
        ],
        cost,
    )

    # Despite the name, unsigned_urls need the API key; open_authorized only
    # sends it to OpenRouter hosts.
    urls = poll.get("unsigned_urls") or []
    if urls:
        content_url = urllib.parse.urljoin(settings.VIDEO_API_URL + "/", str(urls[0]))
    else:
        content_url = f"{settings.VIDEO_API_URL}/{video_id}/content?index=0"

    job["log"].append("downloading video ...")
    os.makedirs(p["out_dir"], exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    slug = p["model"].split("/")[-1].replace(".", "-")
    path = core.unique_path(p["out_dir"], f"video_{slug}_{stamp}", "mp4")
    try:
        _download_video(job, content_url, path)
    except Exception:
        _remove_quietly(path)  # The empty file that claimed the name.
        raise

    size = os.path.getsize(path)
    job["log"].append(f"saved: {path} ({human_bytes(size)})")

    if cost:
        job["log"].append(f"cost: ${cost:.4f}")
    elapsed = time.time() - started
    meta = {
        "aspect_ratio": p.get("aspect_ratio"),
        "resolution": p.get("resolution"),
        "seed": p.get("seed"),
        "refs": [public_ref(ref) for ref in p.get("references") or p.get("refs") or []],
        "cost": cost,
        "elapsed": elapsed,
        "model": p["model"],
        "duration": p.get("duration"),
        "audio": bool(p.get("generate_audio")),
    }
    entry = {
        "kind": "video",
        "job": job["id"],
        "path": path,
        "media": "video/mp4",
        "prompt": p["prompt"],
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        **{key: meta[key] for key in (
            "aspect_ratio", "resolution", "seed", "refs", "cost", "elapsed",
            "model", "duration", "audio",
        )},
    }
    job["images"] = append_history([entry])
    job["meta"] = meta
    _forget_persisted(job["id"])
    job["status"] = "done"
    prewarm_thumbnails(job["images"])


def _remove_quietly(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _stream_to_file(response, tmp_path):
    """Write a response body to tmp_path; a cut-off transfer raises OSError."""
    written = 0
    with open(tmp_path, "wb") as handle:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            handle.write(chunk)
            written += len(chunk)
    headers = getattr(response, "headers", None)
    expected = headers.get("Content-Length") if headers else None
    if written == 0 or (expected and expected.isdigit() and written != int(expected)):
        raise OSError(f"incomplete download: got {written} of {expected or 'unknown'} bytes")


def _download_video(job, content_url, path):
    """Stream a finished video to path, retrying transient failures."""
    tmp_path = f"{path}.part.{os.getpid()}"
    attempts = settings.VIDEO_DOWNLOAD_ATTEMPTS
    try:
        for attempt in range(1, attempts + 1):
            try:
                with open_authorized(
                    content_url, job["params"]["api_key"], timeout=900
                ) as response:
                    _stream_to_file(response, tmp_path)
                os.replace(tmp_path, path)
                return
            except urllib.error.HTTPError as error:
                body = error.read().decode("utf-8", errors="replace")[:4000]
                failure = ResumableError(f"download error {error.code}: {body}", error.code)
                transient = error.code >= 500 or error.code in (408, 429)
            except (OSError, http.client.HTTPException) as error:
                failure = ResumableError(f"download failed: {error}")
                transient = True
            if not transient or attempt == attempts:
                raise failure
            job["log"].append(f"{failure}; retrying ({attempt}/{attempts - 1})")
            if job["stop"].wait(settings.VIDEO_DOWNLOAD_RETRY_DELAY):
                raise JobStopped()
    finally:
        _remove_quietly(tmp_path)


# ---------------------------------------------------------------------------
# Persistence of accepted video jobs
# ---------------------------------------------------------------------------


def _read_persisted():
    value = read_json(settings.JOBS_PATH, {})
    return value if isinstance(value, dict) else {}


def _persist_video(job, video_id, polling_url, started):
    p = job["params"]
    params = {key: value for key, value in p.items() if key not in ("api_key", "references")}
    params["refs"] = [public_ref(ref) for ref in p.get("references") or []]
    record = {
        "video_id": video_id,
        "polling_url": polling_url,
        "started": started,
        "created": job["created"],
        "label": job["label"],
        "params": params,
    }
    with PERSIST_LOCK:
        jobs = _read_persisted()
        jobs[job["id"]] = record
        try:
            write_json_atomic(settings.JOBS_PATH, jobs, mode=0o600)
        except OSError as error:
            job["log"].append(f"warning: could not save job for resume: {error}")


def _forget_persisted(job_id):
    with PERSIST_LOCK:
        jobs = _read_persisted()
        if jobs.pop(job_id, None) is None:
            return
        try:
            write_json_atomic(settings.JOBS_PATH, jobs, mode=0o600)
        except OSError:
            pass


def resume_video_jobs():
    """Restart polling for video jobs accepted before the last shutdown."""
    resumed = 0
    for job_id, record in _read_persisted().items():
        with JOBS_LOCK:
            if job_id in JOBS:
                continue
        if not isinstance(record, dict) or not record.get("video_id"):
            _forget_persisted(job_id)
            continue
        started = record.get("started")
        if started and time.time() - started > settings.VIDEO_RESUME_MAX_AGE:
            print(f"giving up on old video job {record['video_id']}", file=sys.stderr)
            _forget_persisted(job_id)
            continue
        params = dict(record.get("params") or {})
        params["api_key"] = resolve_api_key()
        job = new_job(
            params,
            kind="video",
            label=record.get("label"),
            job_id=job_id,
            created=record.get("created"),
        )
        job["log"].append(
            f"resumed video job {record['video_id']} after a server restart"
        )
        if not params["api_key"]:
            job["error"] = "cannot resume: no API key configured"
            job["status"] = "error"
            continue

        def runner(job, record=record):
            _await_video(
                job,
                record["video_id"],
                record["polling_url"],
                record.get("started") or time.time(),
                {"status": "pending"},
            )

        start(job, lambda job, runner=runner: _finish_with_errors(job, runner))
        resumed += 1
    if resumed:
        print(f"resumed {resumed} video job(s)", file=sys.stderr)
    return resumed
