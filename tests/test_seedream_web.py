"""Integration tests for the web server (no network required)."""

import base64
import gzip
import http.client
import io
import json
import os
import socket
import threading
import time
import unittest
import urllib.parse
from unittest import mock

from support import (
    CONFIG_DIR,
    OUT_DIR,
    TINY_PNG,
    ServerTestCase,
    catalog,
    config,
    core,
    handler,
    history,
    jobs,
    make_png,
    media,
    png_data_url,
    settings,
)


class WebIntegrationTest(ServerTestCase):
    def test_public_config_never_exposes_key(self):
        config.save_config({"api_key": "sk-or-secret"})
        response, raw = self.request("GET", "/api/config")
        self.assertEqual(response.status, 200)
        public = json.loads(raw)
        self.assertNotIn("api_key", public)
        self.assertTrue(public["api_key_set"])
        self.assertGreaterEqual(len(public["models"]), 1)
        self.assertEqual(public["out_dir"], OUT_DIR)
        self.assertTrue(public["upscale_tone_match"])

    def test_config_merge_and_permissions(self):
        origin = f"http://127.0.0.1:{self.port}"
        _, raw = self.request(
            "POST",
            "/api/config",
            {"api_key": "sk-test-key", "theme": "light"},
            {"Origin": origin},
        )
        self.assertTrue(json.loads(raw)["api_key_set"])
        self.request("POST", "/api/config", {"theme": "dark"}, {"Origin": origin})
        public = json.loads(self.request("GET", "/api/config")[1])
        self.assertEqual(public["theme"], "dark")
        self.assertTrue(public["api_key_set"])
        with open(settings.CONFIG_PATH, encoding="utf-8") as handle:
            stored = json.load(handle)
        self.assertEqual(stored["api_key"], "sk-test-key")
        self.assertEqual(os.stat(settings.CONFIG_PATH).st_mode & 0o777, 0o600)

    def test_empty_api_key_does_not_erase_saved_key(self):
        origin = f"http://127.0.0.1:{self.port}"
        self.request("POST", "/api/config", {"api_key": "sk-keep"}, {"Origin": origin})
        self.request("POST", "/api/config", {"api_key": "  "}, {"Origin": origin})
        self.assertTrue(json.loads(self.request("GET", "/api/config")[1])["api_key_set"])

    def test_host_and_origin_checks(self):
        response, _ = self.request(
            "GET", "/api/config", headers={"Host": "evil.example"}
        )
        self.assertEqual(response.status, 403)
        response, _ = self.request(
            "POST",
            "/api/config",
            {"theme": "dark"},
            {"Origin": "http://evil.example"},
        )
        self.assertEqual(response.status, 403)
        # The rejected body was not allowed to poison the next request.
        response, _ = self.request("GET", "/api/config")
        self.assertEqual(response.status, 200)

    def test_oversized_body_is_rejected(self):
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            request = (
                "POST /api/generate HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {settings.MAX_BODY_BYTES + 1}\r\n"
                "Connection: close\r\n\r\n"
            )
            connection.sendall(request.encode())
            data = connection.recv(4096)
        finally:
            connection.close()
        self.assertIn(b"413", data)

    # -- history / caching -------------------------------------------------

    def test_history_and_no_id_reuse(self):
        first = self.add_file_entry()
        second = self.add_file_entry()
        self.assertGreater(second["id"], first["id"])
        items = json.loads(self.request("GET", "/api/history")[1])
        self.assertEqual([entry["id"] for entry in items], [first["id"], second["id"]])

        origin = f"http://127.0.0.1:{self.port}"
        response, raw = self.request("DELETE", "/api/history", headers={"Origin": origin})
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["removed"], 2)

        third = self.add_file_entry()
        self.assertGreater(third["id"], second["id"])

    def test_bulk_delete(self):
        first = self.add_file_entry()
        second = self.add_file_entry()
        third = self.add_file_entry()
        origin = f"http://127.0.0.1:{self.port}"
        response, raw = self.request(
            "DELETE",
            f"/api/history?ids={first['id']},{second['id']}",
            headers={"Origin": origin},
        )
        self.assertEqual(json.loads(raw)["removed"], 2)
        items = json.loads(self.request("GET", "/api/history")[1])
        self.assertEqual([entry["id"] for entry in items], [third["id"]])

    def test_range_requests(self):
        entry = self.add_file_entry(blob=b"0123456789")
        path = f"/api/files/h/{entry['id']}"

        response, raw = self.request("GET", path)
        self.assertEqual(response.status, 200)
        self.assertEqual(raw, b"0123456789")
        self.assertEqual(response.getheader("Accept-Ranges"), "bytes")
        self.assertIn("immutable", response.getheader("Cache-Control"))
        etag = response.getheader("ETag")
        self.assertTrue(etag)

        response, raw = self.request("GET", path, headers={"Range": "bytes=2-5"})
        self.assertEqual(response.status, 206)
        self.assertEqual(raw, b"2345")
        self.assertEqual(response.getheader("Content-Range"), "bytes 2-5/10")

        response, raw = self.request("GET", path, headers={"Range": "bytes=-3"})
        self.assertEqual(response.status, 206)
        self.assertEqual(raw, b"789")

        response, raw = self.request("GET", path, headers={"Range": "bytes=99-100"})
        self.assertEqual(response.status, 416)

        response, raw = self.request("HEAD", path)
        self.assertEqual(response.status, 200)
        self.assertEqual(raw, b"")
        self.assertEqual(response.getheader("Content-Length"), "10")

        response, raw = self.request("GET", path, headers={"If-None-Match": etag})
        self.assertEqual(response.status, 304)

    def test_history_migration_compacts_refs(self):
        image = make_png(64, 64)
        data_url = png_data_url(image)
        items = [
            {
                "id": "1",
                "media": "image/png",
                "path": os.path.join(OUT_DIR, "legacy.png"),
                "prompt": "legacy",
                "time": "now",
                "refs": [{"url": data_url, "name": "ref.png"}],
            }
        ]
        with open(settings.HISTORY_PATH, "w", encoding="utf-8") as handle:
            json.dump(items, handle)
        before = os.path.getsize(settings.HISTORY_PATH)
        history.migrate_history()
        after = os.path.getsize(settings.HISTORY_PATH)
        self.assertLess(after, before)
        self.assertTrue(os.path.exists(settings.HISTORY_BACKUP_PATH))

        migrated = json.loads(self.request("GET", "/api/history")[1])
        self.assertEqual(migrated[0]["id"], 1)
        self.assertEqual(migrated[0]["kind"], "image")
        ref_url = migrated[0]["refs"][0]["url"]
        self.assertTrue(ref_url.startswith("/api/refs/"))
        self.assertTrue(os.path.isfile(os.path.join(settings.REFS_DIR, ref_url.rsplit("/", 1)[1])))
        response, raw = self.request("GET", ref_url)
        self.assertEqual(response.status, 200)
        self.assertGreater(len(raw), 0)
        self.assertIn("immutable", response.getheader("Cache-Control"))

    def test_thumbnail_is_generated_cached_and_smaller(self):
        from PIL import Image

        source = os.path.join(OUT_DIR, "thumb-source.jpg")
        image = Image.effect_noise((1600, 1000), 80).convert("RGB")
        image.save(source, "JPEG", quality=95)
        source_size = os.path.getsize(source)
        entry = history.append_history(
            [
                {
                    "kind": "image",
                    "path": source,
                    "media": "image/jpeg",
                    "prompt": "thumb",
                    "time": "now",
                    "refs": [],
                }
            ]
        )[0]

        response, raw = self.request("GET", f"/api/thumbs/h/{entry['id']}")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "image/jpeg")
        self.assertIn("immutable", response.getheader("Cache-Control"))
        self.assertLess(len(raw), source_size)
        with Image.open(io.BytesIO(raw)) as thumb:
            self.assertLessEqual(max(thumb.size), settings.THUMB_MAX)
        second = self.request("GET", f"/api/thumbs/h/{entry['id']}")[1]
        self.assertEqual(raw, second)

        response, full = self.request("GET", f"/api/files/h/{entry['id']}")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(full), source_size)

    def test_upscale_endpoint_builds_4k_job(self):
        config.save_config({"api_key": "sk-test"})
        entry = self.add_image_entry(1600, 1200)
        origin = f"http://127.0.0.1:{self.port}"
        with mock.patch.object(jobs, "run_job", lambda job: None):
            response, raw = self.request(
                "POST",
                "/api/upscale",
                {"id": entry["id"], "model": "bytedance-seed/seedream-4.5"},
                {"Origin": origin},
            )
        self.assertEqual(response.status, 200, raw)
        payload = json.loads(raw)
        self.assertEqual(payload["resolution"], "4K")
        self.assertEqual(payload["aspect_ratio"], "4:3")
        with jobs.JOBS_LOCK:
            job = jobs.JOBS[payload["id"]]
        params = job["params"]
        self.assertTrue(params["upscale"])
        self.assertEqual(params["upscaled_from"], entry["id"])
        self.assertEqual(params["prompt"], core.UPSCALE_PROMPT)
        self.assertEqual(params["resolution"], "4K")
        self.assertEqual(params["aspect_ratio"], "4:3")
        self.assertEqual(params["n"], 1)
        self.assertEqual(params["source_size"], [1600, 1200])
        self.assertEqual(params["references"][0]["path"], entry["path"])
        self.assertTrue(params["tone_match"])

    def test_upscale_job_completes_and_records_history(self):
        config.save_config({"api_key": "sk-test"})
        entry = self.add_image_entry(1200, 900)
        origin = f"http://127.0.0.1:{self.port}"
        result = {
            "data": [
                {
                    "b64_json": base64.b64encode(TINY_PNG).decode(),
                    "media_type": "image/png",
                }
            ],
            "usage": {"cost": 0.25},
        }
        poll = None
        with mock.patch.object(core, "request_images", return_value=result):
            response, raw = self.request(
                "POST",
                "/api/upscale",
                {"id": entry["id"]},
                {"Origin": origin},
            )
            self.assertEqual(response.status, 200, raw)
            job_id = json.loads(raw)["id"]
            deadline = time.time() + 5
            while time.time() < deadline:
                _, raw = self.request("GET", f"/api/jobs/{job_id}?since=0")
                poll = json.loads(raw)
                if poll["status"] != "running":
                    break
                time.sleep(0.02)
        self.assertIsNotNone(poll)
        self.assertEqual(poll["status"], "done", poll)
        image = poll["images"][0]
        self.assertTrue(image.get("upscale"))
        self.assertEqual(image["upscaled_from"], entry["id"])
        self.assertEqual(image["prompt"], core.UPSCALE_PROMPT)
        self.assertEqual(image["resolution"], "4K")
        self.assertEqual(image["aspect_ratio"], "4:3")
        self.assertEqual(image["output_size"], [1, 1])
        self.assertTrue(image["tone_match"])
        self.assertEqual(image["upscale_prompt_version"], 3)
        self.assertTrue(any("tone/detail matched" in line for line in poll["log"]))
        self.assertTrue(os.path.exists(image["path"]))
        self.assertTrue(os.path.exists(entry["path"]))

    def test_upscale_upload_preserves_full_resolution(self):
        config.save_config({"api_key": "sk-test"})
        blob = make_png(2000, 1000)
        origin = f"http://127.0.0.1:{self.port}"
        with mock.patch.object(jobs, "run_job", lambda job: None):
            response, raw = self.request(
                "POST",
                "/api/upscale",
                {"source": png_data_url(blob), "name": "upload.png"},
                {"Origin": origin},
            )
        self.assertEqual(response.status, 200, raw)
        payload = json.loads(raw)
        self.assertIn(payload["aspect_ratio"], ("2:1", "16:9"))
        with jobs.JOBS_LOCK:
            params = jobs.JOBS[payload["id"]]["params"]
        self.assertIsNone(params["upscaled_from"])
        self.assertEqual(params["source_size"], [2000, 1000])
        ref = params["references"][0]
        from PIL import Image

        with Image.open(ref["path"]) as image:
            self.assertEqual(image.size, (2000, 1000))
        self.assertEqual(ref["bytes"], len(blob))
        self.assertEqual(params["prompt"], core.UPSCALE_PROMPT)

    def test_upscale_upload_rejects_invalid_image(self):
        config.save_config({"api_key": "sk-test"})
        origin = f"http://127.0.0.1:{self.port}"
        response, raw = self.request(
            "POST",
            "/api/upscale",
            {"source": "data:image/png;base64,bm90YW5pbWFnZQ==", "name": "bad.png"},
            {"Origin": origin},
        )
        self.assertEqual(response.status, 400, raw)

    def test_upscale_tone_match_can_be_disabled(self):
        config.save_config({"api_key": "sk-test", "upscale_tone_match": False})
        entry = self.add_image_entry(800, 600)
        origin = f"http://127.0.0.1:{self.port}"
        with mock.patch.object(jobs, "run_job", lambda job: None):
            response, raw = self.request(
                "POST",
                "/api/upscale",
                {"id": entry["id"]},
                {"Origin": origin},
            )
        self.assertEqual(response.status, 200, raw)
        payload = json.loads(raw)
        with jobs.JOBS_LOCK:
            params = jobs.JOBS[payload["id"]]["params"]
        self.assertFalse(params["tone_match"])

    def test_upscale_rejects_bad_sources(self):
        config.save_config({"api_key": "sk-test"})
        origin = f"http://127.0.0.1:{self.port}"
        video = self.add_file_entry(blob=b"video", media="video/mp4", suffix=".mp4")
        image = self.add_image_entry(800, 800)
        already = history.append_history(
            [
                {
                    "kind": "image",
                    "path": image["path"],
                    "media": "image/jpeg",
                    "prompt": "up",
                    "time": "now",
                    "refs": [],
                    "upscale": True,
                }
            ]
        )[0]
        missing = history.append_history(
            [
                {
                    "kind": "image",
                    "path": os.path.join(OUT_DIR, "does-not-exist.png"),
                    "media": "image/png",
                    "prompt": "missing",
                    "time": "now",
                    "refs": [],
                }
            ]
        )[0]
        for entry_id in (video["id"], already["id"], missing["id"], 99999):
            response, raw = self.request(
                "POST",
                "/api/upscale",
                {"id": entry_id},
                {"Origin": origin},
            )
            self.assertEqual(response.status, 400, (entry_id, raw))

    def test_missing_history_file_is_fine(self):
        response, raw = self.request("GET", "/api/history")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), [])

    # -- refs / static -----------------------------------------------------

    def test_reference_optimization_downscales_and_compresses(self):
        blob = make_png(3000, 1500)
        ref = media.store_reference({"url": png_data_url(blob), "name": "wide.png"})
        self.assertLess(ref["bytes"], ref["source_bytes"])
        self.assertIn(ref["url"].split(".")[-1], ("jpg", "png"))
        from PIL import Image

        with Image.open(ref["path"]) as image:
            self.assertLessEqual(max(image.size), 2048)
            self.assertEqual(image.mode, "RGB")

    def test_reference_optimization_preserves_alpha(self):
        blob = make_png(128, 128, alpha=True)
        ref = media.store_reference({"url": png_data_url(blob), "name": "alpha.png"})
        from PIL import Image

        with Image.open(ref["path"]) as image:
            self.assertTrue(media._has_alpha(image))

    def test_reference_rejects_svg(self):
        with self.assertRaises(ValueError):
            media.store_reference(
                {"url": "data:image/svg+xml;base64,PHN2Zy8+", "name": "x.svg"}
            )

    def test_reference_endpoint_rejects_traversal(self):
        response, _ = self.request("GET", "/api/refs/..%2Fconfig.json")
        self.assertEqual(response.status, 404)

    def test_static_gzip_etag_and_csp(self):
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Encoding"), "gzip")
        self.assertIn("seedream", raw.decode())
        self.assertIn("default-src", response.getheader("Content-Security-Policy"))
        etag = response.getheader("ETag")
        response, raw = self.request("GET", "/", headers={"If-None-Match": etag})
        self.assertEqual(response.status, 304)
        self.assertEqual(raw, b"")

    def test_api_config_is_compressed(self):
        response, raw = self.request("GET", "/api/config")
        self.assertEqual(response.getheader("Content-Encoding"), "gzip")
        self.assertGreater(len(raw), 1000)

    def test_history_etag_revalidates_and_changes(self):
        first = self.add_file_entry()
        self.add_file_entry()
        response, raw = self.request("GET", "/api/history")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Encoding"), "gzip")
        self.assertNotIn("no-store", response.getheader("Cache-Control"))
        etag = response.getheader("ETag")
        self.assertEqual(json.loads(raw)[0]["id"], first["id"])
        response, raw = self.request("GET", "/api/history", headers={"If-None-Match": etag})
        self.assertEqual(response.status, 304)
        self.assertEqual(raw, b"")
        self.add_file_entry()
        response, raw = self.request("GET", "/api/history", headers={"If-None-Match": etag})
        self.assertEqual(response.status, 200)
        self.assertNotEqual(response.getheader("ETag"), etag)
        self.assertEqual(len(json.loads(raw)), 3)

    def test_stale_model_list_is_served_without_blocking(self):
        cache = {"models": [{"id": "stale"}], "at": 0.0}
        lock, fetch_lock = threading.Lock(), threading.Lock()
        started = threading.Event()
        release = threading.Event()

        def slow_fallback():
            started.set()
            release.wait(5)
            return [{"id": "fresh"}]

        kwargs = dict(
            url="http://invalid.test/",
            cache_path=os.path.join(CONFIG_DIR, "models-test.json"),
            cache=cache,
            cache_lock=lock,
            fetch_lock=fetch_lock,
            curated=(),
            shape=dict,
            fallback=slow_fallback,
            log_name="test",
        )
        began = time.monotonic()
        self.assertEqual(catalog._fetch_model_list(**kwargs), [{"id": "stale"}])
        self.assertLess(time.monotonic() - began, 0.5)
        self.assertTrue(started.wait(2))
        # A second stale read while the refresh runs must not start another one.
        self.assertEqual(catalog._fetch_model_list(**kwargs), [{"id": "stale"}])
        release.set()
        deadline = time.monotonic() + 2
        while fetch_lock.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(catalog._fetch_model_list(**kwargs), [{"id": "fresh"}])

    def test_thumbnails_for_different_entries_render_in_parallel(self):
        entries = [self.add_image_entry(800, 600) for _ in range(2)]
        inside = []
        overlap = threading.Event()
        original = media._make_image_thumbnail

        def slow(path, target):
            inside.append(path)
            if len(inside) == 2:
                overlap.set()
            overlap.wait(2)
            return original(path, target)

        with mock.patch.object(media, "_make_image_thumbnail", slow):
            threads = [
                threading.Thread(target=media.ensure_thumbnail, args=(entry,))
                for entry in entries
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5)
        self.assertTrue(overlap.is_set())
        self.assertEqual(media.THUMB_LOCKS, {})
        for entry in entries:
            self.assertIsNotNone(media.ensure_thumbnail(entry))

    def test_unknown_routes(self):
        for path in ("/api/nope", "/api/refs/nope.png", "/api/files/h/999"):
            response, _ = self.request("GET", path)
            self.assertEqual(response.status, 404, path)


if __name__ == "__main__":
    unittest.main()
