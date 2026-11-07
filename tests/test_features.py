"""Video job lifecycle (mocked OpenRouter), resume, stop, and UI feature APIs."""

import base64
import http.server
import io
import json
import os
import threading
import time
import unittest
import urllib.error
from unittest import mock

from support import (
    CONFIG_DIR,
    OUT_DIR,
    TINY_PNG,
    ServerTestCase,
    config,
    history,
    jobs,
    media,
    png_data_url,
    settings,
)

from seedream.server import openrouter  # noqa: E402  (support sets sys.path)

VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"0" * 2048


class FakeOpenRouter:
    """Stands in for jobs.open_authorized: submit -> poll -> download."""

    CONTENT_URL = "https://openrouter.ai/api/v1/videos/vid-1/content?index=0"

    def __init__(self, polls_until_done=1, cost=0.42):
        self.calls = []
        self.polls_until_done = polls_until_done
        self.cost = cost
        self.polls = 0
        self.download_errors = []

    def __call__(self, url, api_key, method="GET", payload=None, timeout=120):
        self.calls.append({"url": url, "api_key": api_key, "method": method, "payload": payload})
        if method == "POST":
            return self._json(
                {
                    "id": "vid-1",
                    "status": "pending",
                    "polling_url": "https://openrouter.ai/api/v1/videos/vid-1",
                }
            )
        if url.endswith("/vid-1"):
            self.polls += 1
            if self.polls_until_done is None or self.polls < self.polls_until_done:
                return self._json({"status": "in_progress"})
            return self._json(
                {
                    "status": "completed",
                    "usage": {"cost": self.cost},
                    "unsigned_urls": [self.CONTENT_URL],
                }
            )
        if url == self.CONTENT_URL:
            if self.download_errors:
                code = self.download_errors.pop(0)
                raise urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(b"{}"))
            return io.BytesIO(VIDEO_BYTES)
        raise AssertionError(f"unexpected request {method} {url}")

    @staticmethod
    def _json(value):
        return io.BytesIO(json.dumps(value).encode("utf-8"))


class FeatureTest(ServerTestCase):
    origin = property(lambda self: f"http://127.0.0.1:{self.port}")

    def setUp(self):
        super().setUp()
        self.fast_poll = mock.patch.multiple(
            settings, VIDEO_POLL_INITIAL=0.01, VIDEO_POLL_MAX=0.02, VIDEO_DOWNLOAD_RETRY_DELAY=0.01
        )
        self.fast_poll.start()

    def tearDown(self):
        self.fast_poll.stop()

    def post(self, path, body=None):
        response, raw = self.request("POST", path, body or {}, {"Origin": self.origin})
        return response, json.loads(raw or b"null")

    def wait_job(self, job_id, timeout=5):
        deadline = time.time() + timeout
        poll = None
        while time.time() < deadline:
            _, raw = self.request("GET", f"/api/jobs/{job_id}?since=0")
            poll = json.loads(raw)
            if poll["status"] != "running":
                return poll
            time.sleep(0.02)
        return poll

    def persisted(self):
        try:
            with open(settings.JOBS_PATH, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return {}

    # -- videos --------------------------------------------------------------

    def test_video_job_end_to_end(self):
        config.save_config({"api_key": "sk-test"})
        fake = FakeOpenRouter(polls_until_done=2)
        with mock.patch.object(jobs, "open_authorized", fake):
            response, body = self.post("/api/videos/generate", {"prompt": "a fox", "duration": 5})
            self.assertEqual(response.status, 200, body)
            poll = self.wait_job(body["id"])
        self.assertEqual(poll["status"], "done", poll)
        entry = poll["images"][0]
        self.assertEqual(entry["kind"], "video")
        self.assertEqual(entry["job"], body["id"])
        self.assertAlmostEqual(entry["cost"], 0.42)
        with open(entry["path"], "rb") as handle:
            self.assertEqual(handle.read(), VIDEO_BYTES)
        # unsigned_urls are not presigned: the download must carry the key.
        by_url = {call["url"]: call for call in fake.calls}
        self.assertEqual(by_url[settings.VIDEO_API_URL]["api_key"], "sk-test")
        self.assertEqual(by_url[FakeOpenRouter.CONTENT_URL]["api_key"], "sk-test")
        self.assertEqual(self.persisted(), {})

    def test_failed_download_keeps_job_and_retry_does_not_double_bill(self):
        config.save_config({"api_key": "sk-test"})
        fake = FakeOpenRouter(polls_until_done=1)
        fake.download_errors = [401]
        with mock.patch.object(jobs, "open_authorized", fake):
            _, body = self.post("/api/videos/generate", {"prompt": "paid fox", "duration": 5})
            poll = self.wait_job(body["id"])
            self.assertEqual(poll["status"], "error")
            self.assertIn("download error 401", poll["error"])
            self.assertIn("restart the server", poll["error"])
            self.assertIn(body["id"], self.persisted())
            self.assertEqual(history.load_history(), [])
            stats = json.loads(self.request("GET", "/api/stats")[1])
            self.assertAlmostEqual(stats["totals"]["all"]["cost"], 0.42)

            # Simulated restart, long past the job's polling deadline.
            record = self.persisted()
            record[body["id"]]["started"] = time.time() - settings.VIDEO_TIMEOUT_SECONDS - 60
            with open(settings.JOBS_PATH, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            with jobs.JOBS_LOCK:
                jobs.JOBS.clear()
            self.assertEqual(jobs.resume_video_jobs(), 1)
            poll = self.wait_job(body["id"])
        self.assertEqual(poll["status"], "done", poll)
        self.assertEqual(self.persisted(), {})
        stats = json.loads(self.request("GET", "/api/stats")[1])
        self.assertAlmostEqual(stats["totals"]["all"]["cost"], 0.42)
        self.assertEqual(stats["totals"]["all"]["count"], 1)

    def test_transient_download_errors_are_retried(self):
        config.save_config({"api_key": "sk-test"})
        fake = FakeOpenRouter(polls_until_done=1)
        fake.download_errors = [503, 503]
        with mock.patch.object(jobs, "open_authorized", fake):
            _, body = self.post("/api/videos/generate", {"prompt": "flaky"})
            poll = self.wait_job(body["id"])
        self.assertEqual(poll["status"], "done", poll)

    def test_old_saved_jobs_are_dropped(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        old = time.time() - settings.VIDEO_RESUME_MAX_AGE - 60
        with open(settings.JOBS_PATH, "w", encoding="utf-8") as handle:
            json.dump({"old": {"video_id": "v", "started": old, "params": {}}}, handle)
        self.assertEqual(jobs.resume_video_jobs(), 0)
        self.assertEqual(self.persisted(), {})

    def test_key_only_goes_to_openrouter_and_never_follows_redirects(self):
        seen = {}

        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen[self.path] = self.headers.get("Authorization")
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", "/cdn")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Target)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with openrouter.open_authorized(f"{base}/other", "sk-x") as response:
                response.read()
            with mock.patch.object(openrouter, "is_openrouter_host", return_value=True):
                with openrouter.open_authorized(f"{base}/start", "sk-x") as response:
                    self.assertEqual(response.read(), b"ok")
        finally:
            server.shutdown()
            server.server_close()
        self.assertIsNone(seen["/other"])
        self.assertEqual(seen["/start"], "Bearer sk-x")
        self.assertIsNone(seen["/cdn"])

    def test_accepted_video_job_is_persisted_without_key(self):
        config.save_config({"api_key": "sk-secret"})
        fake = FakeOpenRouter(polls_until_done=None)
        with mock.patch.object(jobs, "open_authorized", fake):
            _, body = self.post("/api/videos/generate", {"prompt": "slow"})
            deadline = time.time() + 2
            while body["id"] not in self.persisted() and time.time() < deadline:
                time.sleep(0.01)
            record = self.persisted()[body["id"]]
            self.assertEqual(record["video_id"], "vid-1")
            self.assertNotIn("sk-secret", json.dumps(record))
            self.assertEqual(os.stat(settings.JOBS_PATH).st_mode & 0o777, 0o600)
            _, listing = self.request("GET", "/api/jobs")
            running = json.loads(listing)["jobs"]
            self.assertEqual([job["id"] for job in running], [body["id"]])
            self.assertTrue(running[0]["can_stop"])
            self.post(f"/api/jobs/{body['id']}/stop")
            poll = self.wait_job(body["id"])
        self.assertEqual(poll["status"], "stopped")
        self.assertIn("may still finish", poll["error"])
        self.assertEqual(self.persisted(), {})

    def test_resume_after_restart_downloads_video(self):
        config.save_config({"api_key": "sk-resume"})
        record = {
            "video_id": "vid-1",
            "polling_url": "https://openrouter.ai/api/v1/videos/vid-1",
            "started": time.time() - 30,
            "created": time.time() - 30,
            "label": "resumed fox",
            "params": {
                "model": settings.DEFAULT_VIDEO_MODEL,
                "prompt": "resumed fox",
                "out_dir": OUT_DIR,
                "duration": 5,
                "refs": [],
            },
        }
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(settings.JOBS_PATH, "w", encoding="utf-8") as handle:
            json.dump({"job-from-before": record}, handle)
        fake = FakeOpenRouter(polls_until_done=1)
        with mock.patch.object(jobs, "open_authorized", fake):
            self.assertEqual(jobs.resume_video_jobs(), 1)
            poll = self.wait_job("job-from-before")
        self.assertEqual(poll["status"], "done", poll)
        self.assertEqual(poll["images"][0]["prompt"], "resumed fox")
        self.assertTrue(all(call["method"] == "GET" for call in fake.calls))
        self.assertEqual(fake.calls[0]["api_key"], "sk-resume")
        self.assertEqual(self.persisted(), {})

    def test_resume_without_key_keeps_record(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(settings.JOBS_PATH, "w", encoding="utf-8") as handle:
            json.dump(
                {"j": {"video_id": "v", "polling_url": "https://openrouter.ai/x", "params": {}}},
                handle,
            )
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            config.CONFIG_CACHE.update({"value": None})
            self.assertEqual(jobs.resume_video_jobs(), 0)
        self.assertIn("j", self.persisted())
        self.assertEqual(jobs.JOBS["j"]["status"], "error")

    def test_image_jobs_cannot_be_stopped(self):
        job = jobs.new_job({"prompt": "x"})
        response, body = self.post(f"/api/jobs/{job['id']}/stop")
        self.assertEqual(response.status, 400)
        response, _ = self.post("/api/jobs/nope/stop")
        self.assertEqual(response.status, 404)

    def test_failed_video_is_forgotten(self):
        config.save_config({"api_key": "sk-test"})

        def failing(url, api_key, method="GET", payload=None, timeout=120):
            if method == "POST":
                return FakeOpenRouter._json({"id": "vid-1", "status": "pending"})
            return FakeOpenRouter._json({"status": "failed", "error": "content policy"})

        with mock.patch.object(jobs, "open_authorized", failing):
            _, body = self.post("/api/videos/generate", {"prompt": "x"})
            poll = self.wait_job(body["id"])
        self.assertEqual(poll["status"], "error")
        self.assertIn("content policy", poll["error"])
        self.assertEqual(self.persisted(), {})

    # -- images: per-image cost ---------------------------------------------

    def test_multi_image_job_splits_cost(self):
        config.save_config({"api_key": "sk-test"})
        result = {
            "data": [{"b64_json": base64.b64encode(TINY_PNG).decode()}] * 2,
            "usage": {"cost": 0.5},
        }
        with mock.patch.object(jobs.core, "request_images", return_value=result):
            _, body = self.post("/api/generate", {"prompt": "two", "n": 2})
            poll = self.wait_job(body["id"])
        self.assertEqual([image["cost"] for image in poll["images"]], [0.25, 0.25])
        self.assertAlmostEqual(poll["meta"]["cost"], 0.5)

    # -- favorites / spend / presets / reuse ---------------------------------

    def test_favorite_toggle(self):
        entry = self.add_file_entry()
        response, body = self.post(f"/api/history/{entry['id']}", {"favorite": True, "path": "/etc"})
        self.assertEqual(response.status, 200)
        self.assertTrue(body["entry"]["favorite"])
        self.assertEqual(body["entry"]["path"], entry["path"])
        _, body = self.post(f"/api/history/{entry['id']}", {"favorite": False})
        self.assertNotIn("favorite", body["entry"])
        response, _ = self.post("/api/history/99999", {"favorite": True})
        self.assertEqual(response.status, 404)

    def test_spend_summary_dedupes_legacy_batches(self):
        today = time.strftime("%Y-%m-%d 10:00:00")
        base = {"kind": "image", "path": "/x", "media": "image/png", "refs": []}
        history.append_history(
            [
                # Legacy two-image run: job cost repeated on both entries.
                {**base, "prompt": "a", "time": today, "elapsed": 3.0, "cost": 0.5, "model": "m", "resolution": "2K"},
                {**base, "prompt": "a", "time": today, "elapsed": 3.0, "cost": 0.5, "model": "m", "resolution": "2K"},
                # New-style entries carry a job id and per-image cost.
                {**base, "prompt": "b", "time": today, "elapsed": 1.0, "cost": 0.1, "model": "m", "resolution": "2K", "job": "j1"},
                {**base, "kind": "video", "prompt": "v", "time": "2020-01-01 00:00:00", "cost": 1.0, "duration": 5, "model": "vm", "resolution": "720p", "job": "j2"},
            ]
        )
        _, raw = self.request("GET", "/api/stats")
        stats = json.loads(raw)
        self.assertAlmostEqual(stats["totals"]["today"]["cost"], 0.6)
        self.assertAlmostEqual(stats["totals"]["all"]["cost"], 1.6)
        self.assertEqual(stats["totals"]["all"]["count"], 3)
        self.assertAlmostEqual(stats["estimates"]["image|m|2K|"]["avg"], (0.25 + 0.1) / 2)
        self.assertAlmostEqual(stats["estimates"]["video|vm|720p"]["avg"], 0.2)
        self.assertEqual(stats["by_model"][0]["model"], "vm")

    def test_spend_survives_gallery_deletion(self):
        config.save_config({"api_key": "sk-test"})
        result = {"data": [{"b64_json": base64.b64encode(TINY_PNG).decode()}], "usage": {"cost": 0.3}}
        with mock.patch.object(jobs.core, "request_images", return_value=result):
            _, body = self.post("/api/generate", {"prompt": "paid"})
            poll = self.wait_job(body["id"])
        self.request("DELETE", "/api/history", headers={"Origin": self.origin})
        _, raw = self.request("GET", "/api/stats")
        stats = json.loads(raw)
        self.assertAlmostEqual(stats["totals"]["all"]["cost"], 0.3)
        self.assertEqual(stats["totals"]["today"]["count"], 1)
        self.assertEqual(poll["status"], "done")

    def test_presets_crud(self):
        response, body = self.post("/api/presets", {"name": "Studio", "prompt": "studio light"})
        self.assertEqual(response.status, 200)
        preset_id = body["preset"]["id"]
        self.post("/api/presets", {"name": "Studio", "prompt": "replaced"})
        _, raw = self.request("GET", "/api/presets")
        presets = json.loads(raw)["presets"]
        self.assertEqual([(p["name"], p["prompt"]) for p in presets], [("Studio", "replaced")])
        response, _ = self.post("/api/presets", {"name": "x", "prompt": "  "})
        self.assertEqual(response.status, 400)
        response, _ = self.request(
            "DELETE", f"/api/presets/{presets[0]['id']}", headers={"Origin": self.origin}
        )
        self.assertEqual(response.status, 200)
        response, _ = self.request(
            "DELETE", f"/api/presets/{preset_id}", headers={"Origin": self.origin}
        )
        self.assertEqual(response.status, 404)

    def test_stored_reference_can_be_reused(self):
        stored = media.public_ref(
            media.store_reference({"url": png_data_url(TINY_PNG), "name": "a.png"})
        )
        reused = media.store_reference(stored)
        self.assertTrue(os.path.isfile(reused["path"]))
        with self.assertRaises(ValueError):
            media.store_reference({"url": "/api/refs/" + "0" * 32 + ".png"})
        with self.assertRaises(ValueError):
            media.store_reference({"url": "/api/refs/../../config.json"})

    def test_js_modules_are_served_safely(self):
        response, _ = self.request("GET", "/js/main.js")
        self.assertIn(response.status, (200, 404))
        if response.status == 200:
            self.assertIn("javascript", response.getheader("Content-Type"))
        for bad in ("/js/../app.py", "/js/Main.JS", "/js/x.ts"):
            response, _ = self.request("GET", bad)
            self.assertEqual(response.status, 404, bad)


if __name__ == "__main__":
    unittest.main()
