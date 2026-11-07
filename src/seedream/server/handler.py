"""HTTP API and static file server (localhost only)."""

import gzip
import json
import mimetypes
import os
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler

from .. import core
from . import catalog, config, history, jobs, media, presets, settings, spend
from .util import as_bool, as_int

STATIC_LOCK = threading.Lock()
STATIC_CACHE = {}


def content_disposition(filename):
    """An attachment header that survives quotes and non-ASCII file names.

    HTTP headers are Latin-1, so a raw Vietnamese name would raise while the
    response is being written and the download would die with no error shown.
    """
    fallback = "".join(
        char if 32 <= ord(char) < 127 and char not in '"\\' else "_" for char in filename
    )
    quoted = urllib.parse.quote(filename, safe="")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quoted}"


class Handler(BaseHTTPRequestHandler):
    server_version = "seedream-web"
    protocol_version = "HTTP/1.1"
    _head = False
    _response_started = False

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def send_response(self, code, message=None):
        self._response_started = True
        super().send_response(code, message)

    def _guarded(self, route):
        """Run a route; a bug becomes a JSON 500 instead of a dropped connection."""
        self._response_started = False
        try:
            route()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self.close_connection = True
            if not self._response_started:
                self.send_json({"error": "internal server error"}, 500)

    # -- low level writers -------------------------------------------------

    def _write(self, body):
        if self._head:
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_json(self, obj, code=200):
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        encoding = None
        accept = self.headers.get("Accept-Encoding", "") if self.headers else ""
        if len(body) >= 1024 and "gzip" in accept.lower():
            body = gzip.compress(body, 6)
            encoding = "gzip"
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        if encoding:
            self.send_header("Content-Encoding", encoding)
            self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        self._write(body)

    def send_cached_json(self, body, gz, etag):
        """Send pre-encoded JSON that browsers may revalidate with If-None-Match."""
        accept = self.headers.get("Accept-Encoding", "").lower() if self.headers else ""
        encoding = None
        if gz is not None and "gzip" in accept:
            body, etag, encoding = gz, etag[:-1] + '-gz"', "gzip"
        headers = {
            "ETag": etag,
            "Cache-Control": "private, no-cache",
            "Vary": "Accept-Encoding",
            "X-Content-Type-Options": "nosniff",
        }
        if self._not_modified(etag):
            self.send_response(304)
            for header, value in headers.items():
                self.send_header(header, value)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for header, value in headers.items():
            self.send_header(header, value)
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.end_headers()
        self._write(body)

    def _not_modified(self, etag):
        raw = self.headers.get("If-None-Match") if self.headers else None
        if not raw:
            return False
        return any(token.strip() == etag for token in raw.split(","))

    def send_static(self, path, ctype, csp=False):
        try:
            stat = os.stat(path)
        except OSError:
            self.send_json({"error": "not found"}, 404)
            return
        key = (stat.st_mtime_ns, stat.st_size)
        with STATIC_LOCK:
            cached = STATIC_CACHE.get(path)
        if cached is None or cached["key"] != key:
            try:
                with open(path, "rb") as handle:
                    data = handle.read()
            except OSError:
                self.send_json({"error": "not found"}, 404)
                return
            cached = {
                "key": key,
                "data": data,
                "gzip": gzip.compress(data, 6) if len(data) >= 1024 else None,
                "etag": f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"',
                "last_modified": self.date_time_string(stat.st_mtime),
            }
            with STATIC_LOCK:
                STATIC_CACHE[path] = cached

        accept = self.headers.get("Accept-Encoding", "").lower() if self.headers else ""
        body = cached["data"]
        etag = cached["etag"]
        encoding = None
        if cached["gzip"] is not None and "gzip" in accept:
            body = cached["gzip"]
            etag = cached["etag"] + "-gz"
            encoding = "gzip"

        headers = {
            "ETag": etag,
            "Last-Modified": cached["last_modified"],
            "Cache-Control": "no-cache",
            "Vary": "Accept-Encoding",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        }
        if csp:
            headers["Content-Security-Policy"] = settings.CSP
        if self._not_modified(etag):
            self.send_response(304)
            for header, value in headers.items():
                self.send_header(header, value)
            self.end_headers()
            return

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for header, value in headers.items():
            self.send_header(header, value)
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.end_headers()
        self._write(body)

    def _parse_range(self, size):
        raw = self.headers.get("Range") if self.headers else None
        if not raw:
            return None
        match = settings.RANGE_RE.match(raw.strip())
        if not match:
            return None
        start_raw, end_raw = match.groups()
        if not start_raw and not end_raw:
            return None
        try:
            if not start_raw:
                length = int(end_raw)
                if length <= 0:
                    return False
                start = max(0, size - length)
                end = size - 1
            else:
                start = int(start_raw)
                end = int(end_raw) if end_raw else size - 1
        except ValueError:
            return False
        if start >= size or end < start:
            return False
        return start, min(end, size - 1)

    def send_file(self, path, ctype, download=None, immutable=False):
        try:
            stat = os.stat(path)
        except OSError:
            self.send_json({"error": "file missing"}, 404)
            return
        size = stat.st_size
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        cache_control = (
            "private, max-age=31536000, immutable"
            if immutable
            else "private, max-age=3600"
        )
        headers = {
            "Accept-Ranges": "bytes",
            "Cache-Control": cache_control,
            "ETag": etag,
            "Last-Modified": self.date_time_string(stat.st_mtime),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }
        if download:
            headers["Content-Disposition"] = content_disposition(download)

        if self._not_modified(etag):
            self.send_response(304)
            for header, value in headers.items():
                self.send_header(header, value)
            self.end_headers()
            return

        byte_range = self._parse_range(size)
        if byte_range is False:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            return

        if byte_range is None:
            start, end = 0, size - 1
            code = 200
        else:
            start, end = byte_range
            code = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        length = max(0, end - start + 1)

        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        for header, value in headers.items():
            self.send_header(header, value)
        self.end_headers()
        if self._head or length == 0:
            return
        try:
            with open(path, "rb") as handle:
                # Zero-copy kernel sendfile (falls back to send() internally).
                self.connection.sendfile(handle, offset=start, count=length)
        except OSError:
            self.close_connection = True

    def send_download_file(self, path, ctype, download=None):
        self.send_file(path, ctype, download=download, immutable=True)

    # -- request validation ------------------------------------------------

    def _allowed_hosts(self):
        hosts = {"127.0.0.1", "localhost", "::1"}
        try:
            bound = self.server.server_address[0]
        except Exception:
            bound = None
        if bound and bound not in ("0.0.0.0", "::"):
            hosts.add(bound)
        return hosts

    def check_host(self):
        host = self.headers.get("Host") if self.headers else None
        if not host:
            return True
        try:
            parsed = urllib.parse.urlsplit("//" + host)
            port = parsed.port
            hostname = parsed.hostname
        except ValueError:
            port = None
            hostname = None
        if hostname and hostname not in self._allowed_hosts():
            self.send_json({"error": "forbidden host"}, 403)
            return False
        server_port = self.server.server_address[1]
        if port is not None and port != server_port:
            self.send_json({"error": "forbidden host"}, 403)
            return False
        return True

    def check_origin(self):
        if not self.check_host():
            return False
        origin = self.headers.get("Origin") if self.headers else None
        if not origin:
            return True
        try:
            parsed = urllib.parse.urlsplit(origin)
            port = parsed.port
            hostname = parsed.hostname
        except ValueError:
            port = None
            hostname = None
        server_port = self.server.server_address[1]
        if (
            not hostname
            or hostname not in self._allowed_hosts()
            or parsed.scheme not in ("http", "https")
            or (port is not None and port != server_port)
        ):
            self.send_json({"error": "forbidden origin"}, 403)
            return False
        return True

    def read_json_body(self):
        raw_length = self.headers.get("Content-Length") if self.headers else None
        if not raw_length:
            self.send_json({"error": "missing body"}, 400)
            return None
        try:
            length = int(raw_length)
        except ValueError:
            self.send_json({"error": "invalid Content-Length"}, 400)
            return None
        if length < 0 or length > settings.MAX_BODY_BYTES:
            self.close_connection = True
            self.send_json({"error": "request body too large"}, 413)
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.send_json({"error": "invalid JSON body"}, 400)
            return None
        if not isinstance(data, dict):
            self.send_json({"error": "JSON body must be an object"}, 400)
            return None
        return data

    # -- config / models ---------------------------------------------------

    def public_config(self):
        image_models, video_models = catalog.fetch_model_lists()
        cfg = config.load_config()

        image_ids = {entry["id"] for entry in image_models}
        model = cfg.get("model")
        if model not in image_ids:
            model = (
                settings.DEFAULT_MODEL
                if settings.DEFAULT_MODEL in image_ids
                else (image_models[0]["id"] if image_models else settings.DEFAULT_MODEL)
            )
        image_caps = catalog.image_model_caps(model)

        resolutions = image_caps.get("resolutions") or []
        resolution = cfg.get("resolution")
        if resolutions and resolution not in resolutions:
            preferred = ["2K", "1K", "1.5K", "4K", "768", "512"]
            resolution = next(
                (value for value in preferred if value in resolutions), resolutions[0]
            )
        elif not resolution:
            resolution = "1K"

        aspect = cfg.get("aspect_ratio")
        aspect_choices = image_caps.get("aspect_ratios") or []
        if aspect_choices:
            if aspect not in aspect_choices:
                aspect = aspect_choices[0]
        elif aspect not in settings.RATIO_BUTTONS:
            aspect = "3:4"

        count = max(1, min(image_caps.get("max_count") or 1, as_int(cfg.get("count"), 1)))

        video_ids = {entry["id"] for entry in video_models}
        video_model = cfg.get("video_model")
        if video_model not in video_ids:
            video_model = (
                settings.DEFAULT_VIDEO_MODEL
                if settings.DEFAULT_VIDEO_MODEL in video_ids
                else (video_models[0]["id"] if video_models else settings.DEFAULT_VIDEO_MODEL)
            )
        caps = catalog.video_model_caps(video_model)
        mode = cfg.get("mode") if cfg.get("mode") in ("image", "video") else "image"

        return {
            "api_key_set": bool(cfg.get("api_key")),
            "out_dir": cfg.get("out_dir", ""),
            "model": model,
            "models": image_models,
            "resolution": resolution,
            "aspect_ratio": aspect,
            "count": count,
            "seed": cfg.get("seed") or 0,
            "prompt": cfg.get("prompt", ""),
            "theme": cfg.get("theme") or "dark",
            "aspect_ratios": list(settings.RATIO_BUTTONS),
            "res_options": [
                {"title": "Standard", "value": "1K"},
                {"title": "High", "value": "2K"},
                {"title": "Ultra", "value": "4K"},
            ],
            "max_references": image_caps.get("max_references") or 0,
            "mode": mode,
            "video_model": video_model,
            "video_models": video_models,
            "video_duration": catalog.normalize_choice(
                as_int(cfg.get("video_duration")), caps["durations"], 5
            ),
            "video_resolution": catalog.normalize_choice(
                cfg.get("video_resolution"), caps["resolutions"], "720p"
            ),
            "video_aspect_ratio": catalog.normalize_choice(
                cfg.get("video_aspect_ratio"), caps["aspect_ratios"], "16:9"
            ),
            "video_audio": bool(cfg.get("video_audio", True)),
            "upscale_tone_match": as_bool(
                cfg.get("upscale_tone_match"), True
            ),
            "max_video_references": settings.MAX_VIDEO_REFERENCES,
        }

    # -- references / jobs -------------------------------------------------

    def parse_references(self, data):
        references = []
        for ref in data.get("references") or []:
            if isinstance(ref, str) and ref.strip():
                references.append({"url": ref.strip(), "name": ""})
            elif isinstance(ref, dict) and str(ref.get("url") or "").strip():
                references.append(
                    {"url": str(ref["url"]).strip(), "name": str(ref.get("name") or "")}
                )
        return references

    def parse_seed(self, data):
        seed_value = data.get("seed")
        try:
            return None if seed_value in (None, "", 0) else int(seed_value)
        except (TypeError, ValueError):
            return None

    def prepare_references(self, references):
        prepared = []
        for ref in references:
            try:
                prepared.append(media.store_reference(ref))
            except ValueError as error:
                self.send_json({"error": f"invalid reference: {error}"}, 400)
                return None
        return prepared

    def start_job(self, data):
        prompt = (data.get("prompt") or "").strip()
        if not prompt:
            self.send_json({"error": "prompt is required"}, 400)
            return
        if len(prompt) > settings.MAX_PROMPT_CHARS:
            self.send_json({"error": f"prompt is too long (max {settings.MAX_PROMPT_CHARS} chars)"}, 400)
            return
        model = (
            (data.get("model") or "").strip()
            or config.load_config().get("model")
            or settings.DEFAULT_MODEL
        )
        caps = catalog.image_model_caps(model)
        n = max(1, min(caps["max_count"] or 1, as_int(data.get("n"), 1)))
        api_key = config.resolve_api_key(data.get("api_key"))
        if not api_key:
            self.send_json(
                {"error": "no API key configured; add one in Settings"}, 400
            )
            return

        references = self.parse_references(data)
        max_refs = min(core.MAX_REFERENCES, caps.get("max_references") or 0)
        if max_refs <= 0:
            max_refs = core.MAX_REFERENCES
        if len(references) > max_refs:
            self.send_json({"error": f"at most {max_refs} references allowed"}, 400)
            return
        references = self.prepare_references(references)
        if references is None:
            return

        seed_value = self.parse_seed(data) if caps["seed"] else None
        resolution = data.get("resolution") or None
        if resolution and resolution not in caps["resolutions"]:
            resolution = None
        aspect_ratio = data.get("aspect_ratio") or None
        if aspect_ratio and aspect_ratio not in caps["aspect_ratios"]:
            aspect_ratio = None
        params = {
            "model": model,
            "prompt": prompt,
            "api_key": api_key,
            "out_dir": (
                (data.get("out_dir") or "").strip()
                or config.load_config().get("out_dir")
                or settings.DEFAULT_OUT_DIR
            ),
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
            "n": n,
            "seed": seed_value,
            "references": references,
        }
        job = jobs.new_job(params)
        jobs.start(job, jobs.run_job)
        self.send_json({"id": job["id"]})

    def start_upscale_job(self, data):
        upload = data.get("source")
        if upload is not None:
            if not isinstance(upload, str) or not upload.startswith("data:"):
                self.send_json({"error": "source must be an image data URL"}, 400)
                return
            try:
                reference = media.store_upscale_source(upload, data.get("name"))
            except ValueError as error:
                self.send_json({"error": f"invalid upscale source: {error}"}, 400)
                return
            entry_id = None
            source = reference["path"]
            source_size = reference["size"]
        else:
            entry_id = as_int(data.get("id"), -1)
            entry = history.history_entry(entry_id)
            if not entry:
                self.send_json({"error": "image not found"}, 400)
                return
            if (
                entry.get("kind") != "image"
                or str(entry.get("media") or "").startswith("video/")
            ):
                self.send_json({"error": "only images can be upscaled"}, 400)
                return
            if entry.get("upscale"):
                self.send_json({"error": "this image was already upscaled"}, 400)
                return
            source = entry.get("path") or ""
            if not source or not os.path.isfile(source):
                self.send_json({"error": "source image file is missing"}, 400)
                return
            source_size = core.image_dimensions(source)
            file_size = os.path.getsize(source)
            reference = {
                "url": f"/api/thumbs/h/{entry_id}",
                "name": os.path.basename(source),
                "path": source,
                "bytes": file_size,
                "source_bytes": file_size,
            }

        cfg = config.load_config()
        requested = (
            (data.get("model") or "").strip()
            or cfg.get("model")
            or core.MODEL
        )
        caps = catalog.image_model_caps(requested)
        model = requested
        if (
            "4K" not in (caps.get("resolutions") or [])
            or (caps.get("max_references") or 0) <= 0
        ):
            fallback = core.MODEL
            fallback_caps = catalog.image_model_caps(fallback)
            if (
                "4K" in (fallback_caps.get("resolutions") or [])
                and (fallback_caps.get("max_references") or 0) > 0
            ):
                model = fallback
                caps = fallback_caps
            else:
                self.send_json(
                    {
                        "error": (
                            f"{requested} cannot upscale from a reference image "
                            "at 4K"
                        )
                    },
                    400,
                )
                return

        api_key = config.resolve_api_key(data.get("api_key"))
        if not api_key:
            self.send_json(
                {"error": "no API key configured; add one in Settings"}, 400
            )
            return

        size = source_size
        aspect_ratio = (
            core.closest_aspect_ratio(
                size[0], size[1], caps.get("aspect_ratios") or ()
            )
            if size
            else None
        )
        params = {
            "model": model,
            "prompt": core.UPSCALE_PROMPT,
            "api_key": api_key,
            "out_dir": cfg.get("out_dir") or settings.DEFAULT_OUT_DIR,
            "resolution": "4K",
            "aspect_ratio": aspect_ratio,
            "n": 1,
            "seed": self.parse_seed(data),
            "references": [reference],
            "upscale": True,
            "upscaled_from": entry_id,
            "source_size": list(size) if size else None,
            "tone_match": as_bool(
                data.get("tone_match", cfg.get("upscale_tone_match")), True
            ),
        }
        label = (
            f"Upscale image #{entry_id} to 4K"
            if entry_id is not None
            else f"Upscale {reference['name']} to 4K"
        )
        job = jobs.new_job(params, label=label)
        jobs.start(job, jobs.run_job)
        self.send_json(
            {
                "id": job["id"],
                "model": model,
                "aspect_ratio": aspect_ratio,
                "resolution": "4K",
                "tone_match": params["tone_match"],
            }
        )

    def start_video_job(self, data):
        prompt = (data.get("prompt") or "").strip()
        if not prompt:
            self.send_json({"error": "prompt is required"}, 400)
            return
        if len(prompt) > settings.MAX_PROMPT_CHARS:
            self.send_json({"error": f"prompt is too long (max {settings.MAX_PROMPT_CHARS} chars)"}, 400)
            return
        cfg = config.load_config()
        model = (
            (data.get("model") or "").strip()
            or cfg.get("video_model")
            or settings.DEFAULT_VIDEO_MODEL
        )
        caps = catalog.video_model_caps(model)
        duration = catalog.normalize_choice(as_int(data.get("duration")), caps["durations"], 5)
        resolution = catalog.normalize_choice(
            data.get("resolution"), caps["resolutions"], "720p"
        )
        aspect_ratio = catalog.normalize_choice(
            data.get("aspect_ratio"), caps["aspect_ratios"], "16:9"
        )
        api_key = config.resolve_api_key(data.get("api_key"))
        if not api_key:
            self.send_json(
                {"error": "no API key configured; add one in Settings"}, 400
            )
            return
        references = self.parse_references(data)
        if len(references) > settings.MAX_VIDEO_REFERENCES:
            self.send_json(
                {"error": f"at most {settings.MAX_VIDEO_REFERENCES} references allowed"}, 400
            )
            return
        references = self.prepare_references(references)
        if references is None:
            return
        params = {
            "model": model,
            "prompt": prompt,
            "api_key": api_key,
            "out_dir": (
                (data.get("out_dir") or "").strip()
                or cfg.get("out_dir")
                or settings.DEFAULT_OUT_DIR
            ),
            "duration": duration,
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
            "generate_audio": bool(data.get("generate_audio")),
            "seed": self.parse_seed(data) if caps.get("seed") else None,
            "references": references,
        }
        job = jobs.new_job(params, kind="video")
        jobs.start(job, jobs.run_video_job)
        self.send_json({"id": job["id"]})

    def job_status(self, job_id):
        jobs.cleanup_jobs()
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        since = max(0, as_int(query.get("since"), 0))
        with jobs.JOBS_LOCK:
            job = jobs.JOBS.get(job_id)
            if job is not None:
                status = job["status"]
                payload = {
                    **jobs.public_job(job),
                    "log": list(job["log"])[since:],
                    "images": job["images"] if status == "done" else [],
                    "meta": job["meta"] if status == "done" else None,
                    "error": job["error"],
                }
        if job is None:
            self.send_json({"error": "unknown job"}, 404)
            return
        self.send_json(payload)

    def serve_history_file(self, entry_id, download):
        entry = history.history_entry(entry_id)
        if not entry:
            self.send_json({"error": "not found"}, 404)
            return
        path = entry.get("path") or ""
        if not path or not os.path.isfile(path):
            self.send_json({"error": "file missing"}, 404)
            return
        ctype = (
            entry.get("media")
            or mimetypes.guess_type(path)[0]
            or "application/octet-stream"
        )
        self.send_download_file(
            path,
            ctype,
            os.path.basename(path) if download else None,
        )

    def serve_reference(self, name):
        if not settings.REF_NAME_RE.match(name):
            self.send_json({"error": "not found"}, 404)
            return
        path = os.path.join(settings.REFS_DIR, name)
        if not os.path.isfile(path):
            self.send_json({"error": "not found"}, 404)
            return
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        self.send_download_file(path, ctype)

    def serve_thumbnail(self, entry_id):
        entry = history.history_entry(entry_id)
        if not entry:
            self.send_json({"error": "not found"}, 404)
            return
        target = media.ensure_thumbnail(entry)
        if not target:
            self.send_json({"error": "no thumbnail"}, 404)
            return
        self.send_download_file(target, "image/jpeg")

    # -- routes ------------------------------------------------------------

    def do_HEAD(self):
        self._head = True
        try:
            self.do_GET()
        finally:
            self._head = False

    def do_GET(self):
        self._guarded(self._route_get)

    def do_POST(self):
        self._guarded(self._route_post)

    def do_DELETE(self):
        self._guarded(self._route_delete)

    def _route_get(self):
        if not self.check_host():
            return
        path = urllib.parse.urlsplit(self.path)
        if path.path in settings.STATIC:
            name, ctype = settings.STATIC[path.path]
            self.send_static(
                os.path.join(settings.WEB_DIR, name), ctype, csp=name == "index.html"
            )
            return
        if path.path.startswith("/js/"):
            name = path.path[len("/js/"):]
            if not settings.SCRIPT_NAME_RE.match(name):
                self.send_json({"error": "not found"}, 404)
                return
            self.send_static(
                os.path.join(settings.WEB_DIST_DIR, name), "text/javascript; charset=utf-8"
            )
            return
        if path.path == "/healthz":
            self.send_json({"ok": True})
            return
        if path.path == "/api/config":
            self.send_json(self.public_config())
            return
        if path.path == "/api/history":
            self.send_cached_json(*history.encoded_history())
            return
        if path.path == "/api/jobs":
            self.send_json({"jobs": jobs.running_jobs()})
            return
        if path.path == "/api/stats":
            self.send_json(spend.spend_summary())
            return
        if path.path == "/api/presets":
            self.send_json({"presets": presets.load_presets()})
            return
        if path.path == "/api/videos/models":
            self.send_json(
                {"data": catalog.fetch_video_models(), "default": settings.DEFAULT_VIDEO_MODEL}
            )
            return
        parts = path.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "jobs":
            self.job_status(parts[2])
            return
        if (
            len(parts) == 4
            and parts[0] == "api"
            and parts[1] == "files"
            and parts[2] == "h"
        ):
            query = dict(urllib.parse.parse_qsl(path.query, keep_blank_values=True))
            self.serve_history_file(as_int(parts[3]), "dl" in query)
            return
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "refs":
            self.serve_reference(parts[2])
            return
        if (
            len(parts) == 4
            and parts[0] == "api"
            and parts[1] == "thumbs"
            and parts[2] == "h"
        ):
            self.serve_thumbnail(as_int(parts[3], -1))
            return
        self.send_json({"error": "not found"}, 404)

    def _route_post(self):
        if not self.check_origin():
            self.close_connection = True
            return
        data = self.read_json_body()
        if data is None:
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/config":
            update = {key: data[key] for key in settings.CONFIG_KEYS if key in data}
            if "api_key" in update and not str(update["api_key"]).strip():
                update.pop("api_key")
            if "out_dir" in update:
                update["out_dir"] = os.path.expanduser(str(update["out_dir"]).strip())
            cfg = config.save_config(update)
            self.send_json({"ok": True, "api_key_set": bool(cfg.get("api_key"))})
            return
        if path == "/api/generate":
            self.start_job(data)
            return
        if path == "/api/upscale":
            self.start_upscale_job(data)
            return
        if path == "/api/videos/generate":
            self.start_video_job(data)
            return
        if path == "/api/presets":
            try:
                preset = presets.add_preset(data.get("name"), data.get("prompt"))
            except ValueError as error:
                self.send_json({"error": str(error)}, 400)
                return
            self.send_json({"ok": True, "preset": preset})
            return
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "stop":
            error = jobs.stop_job(parts[2])
            if error:
                self.send_json({"error": error}, 404 if error == "unknown job" else 400)
                return
            self.send_json({"ok": True})
            return
        if len(parts) == 3 and parts[:2] == ["api", "history"]:
            entry = history.update_entry(as_int(parts[2], -1), data)
            if entry is None:
                self.send_json({"error": "not found"}, 404)
                return
            self.send_json({"ok": True, "entry": entry})
            return
        self.send_json({"error": "not found"}, 404)

    def _route_delete(self):
        if not self.check_origin():
            self.close_connection = True
            return
        path = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(path.query, keep_blank_values=True))
        if path.path == "/api/history":
            # Only a request with no `ids` at all clears the gallery: an empty
            # selection ("?ids=") must never mean "delete everything".
            if "ids" in query:
                ids = [as_int(value, -1) for value in query["ids"].split(",") if value.strip()]
                if not ids:
                    self.send_json({"error": "no ids given"}, 400)
                    return
                removed = history.delete_history(ids)
            else:
                removed = history.clear_history()
            self.send_json({"ok": True, "removed": removed})
            return
        parts = path.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "history":
            entry_id = as_int(parts[2], -1)
            if entry_id < 0:
                self.send_json({"error": "not found"}, 404)
                return
            removed = history.delete_history([entry_id])
            self.send_json({"ok": True, "removed": removed})
            return
        if len(parts) == 3 and parts[:2] == ["api", "presets"]:
            if not presets.delete_preset(parts[2]):
                self.send_json({"error": "not found"}, 404)
                return
            self.send_json({"ok": True})
            return
        self.send_json({"error": "not found"}, 404)
