"""One test per bug found while recovering the project."""

import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from PIL import Image
from support import OUT_DIR, ROOT, ServerTestCase, catalog, config, history, jobs, settings
from test_features import VIDEO_BYTES, FakeOpenRouter

from seedream import cli, core
from seedream.server import app, spend, util

ORIENTATION_TAG = 0x0112
ORIENTATION_ROTATED_90 = 6


class UniqueFileTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_unique_path_claims_the_name_immediately(self):
        first = core.unique_path(self.temp.name, "shot", "jpg")
        second = core.unique_path(self.temp.name, "shot", "jpg")
        self.assertNotEqual(first, second)

    def test_parallel_jobs_in_the_same_second_keep_every_image(self):
        results = []
        barrier = threading.Barrier(8)
        fixed_time = "20260101_000000"

        def worker(index):
            barrier.wait()
            image = {"b64_json": "QUJD", "media_type": "image/png"}
            results.extend(core.save_images([image], self.temp.name))

        with mock.patch.object(core.time, "strftime", return_value=fixed_time):
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len({path for path, _media in results}), 8)


class ApiFailureTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_failed_image_download_is_a_user_facing_error(self):
        failure = urllib.error.URLError("cdn down")
        with mock.patch.object(core, "_download", side_effect=failure):
            with self.assertRaises(core.SeedreamError):
                core.save_images([{"url": "https://cdn.example/a.png"}], self.temp.name)

    def test_one_failed_image_does_not_discard_the_paid_others(self):
        images = [{"url": "https://cdn.example/a.png"}, {"b64_json": "QUJD"}]
        failure = urllib.error.URLError("cdn down")
        with mock.patch.object(core, "_download", side_effect=failure):
            with mock.patch("sys.stderr", io.StringIO()):
                saved = core.save_images(images, self.temp.name)
        self.assertEqual(len(saved), 1)
        self.assertTrue(os.path.getsize(saved[0][0]) > 0)

    def test_error_reported_with_http_200_is_surfaced(self):
        body = io.BytesIO(json.dumps({"error": {"message": "no credits"}}).encode())
        with mock.patch.object(core.urllib.request, "urlopen", return_value=body):
            with self.assertRaisesRegex(core.SeedreamError, "no credits"):
                core.request_images({"prompt": "x"}, "sk-test")

    def test_cut_off_response_is_a_user_facing_error(self):
        class CutOff(io.BytesIO):
            def read(self, *args):
                raise http.client.IncompleteRead(b"{")

        with mock.patch.object(core.urllib.request, "urlopen", return_value=CutOff()):
            with self.assertRaises(core.SeedreamError):
                core.request_images({"prompt": "x"}, "sk-test")


class ImageOrientationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def phone_photo(self):
        """A portrait photo stored landscape, as phones do: 40x30 + rotate 90."""
        path = os.path.join(self.temp.name, "phone.jpg")
        exif = Image.Exif()
        exif[ORIENTATION_TAG] = ORIENTATION_ROTATED_90
        Image.new("RGB", (40, 30), (200, 100, 50)).save(path, exif=exif)
        return path

    def test_dimensions_follow_exif_rotation(self):
        self.assertEqual(core.image_dimensions(self.phone_photo()), (30, 40))

    def test_tone_match_compares_against_the_upright_source(self):
        path = os.path.join(self.temp.name, "phone.jpg")
        exif = Image.Exif()
        exif[ORIENTATION_TAG] = ORIENTATION_ROTATED_90
        source = Image.new("RGB", (40, 30), (0, 0, 0))
        source.paste((255, 255, 255), (0, 0, 40, 15))  # Top half of the stored image.
        source.save(path, exif=exif, quality=100)
        # Displayed upright, that bright half is the RIGHT side.
        output = os.path.join(self.temp.name, "output.png")
        Image.new("RGB", (30, 40), (128, 128, 128)).save(output)
        seen = []
        original_resize = Image.Image.resize

        def spy(image, size, *args, **kwargs):
            resized = original_resize(image, size, *args, **kwargs)
            seen.append(resized.convert("L"))
            return resized

        with mock.patch.object(Image.Image, "resize", spy):
            self.assertIsNotNone(core.match_image_tone(path, output))
        left = seen[0].getpixel((2, 20))
        right = seen[0].getpixel((27, 20))
        self.assertLess(left, 60)
        self.assertGreater(right, 195)

    def test_tone_match_keeps_the_color_profile(self):
        source = os.path.join(self.temp.name, "source.png")
        output = os.path.join(self.temp.name, "output.jpg")
        Image.new("RGB", (32, 32), (90, 120, 150)).save(source)
        profile = b"fake-wide-gamut-profile"
        Image.new("RGB", (32, 32), (100, 100, 100)).save(output, icc_profile=profile)
        self.assertIsNotNone(core.match_image_tone(source, output))
        with Image.open(output) as image:
            self.assertEqual(image.info.get("icc_profile"), profile)


class CorruptionTest(ServerTestCase):
    def quarantined(self, path):
        folder, name = os.path.split(path)
        return [item for item in os.listdir(folder) if item.startswith(f"{name}.corrupt-")]

    def setUp(self):
        super().setUp()
        stderr = mock.patch("sys.stderr", io.StringIO())
        stderr.start()
        self.addCleanup(stderr.stop)

    def test_damaged_history_is_kept_rather_than_overwritten(self):
        damaged = b'[{"id": 1, "prompt": "years of work"'
        with open(settings.HISTORY_PATH, "wb") as handle:
            handle.write(damaged)
        history.append_history([{"kind": "image", "path": "/x.jpg", "refs": []}])
        names = self.quarantined(settings.HISTORY_PATH)
        self.assertEqual(len(names), 1)
        with open(os.path.join(os.path.dirname(settings.HISTORY_PATH), names[0]), "rb") as handle:
            self.assertEqual(handle.read(), damaged)

    def test_invalid_utf8_history_is_kept_rather_than_crashing(self):
        with open(settings.HISTORY_PATH, "wb") as handle:
            handle.write(b"\xff\xfe\x00garbage")
        self.assertEqual(history.load_history(force=True), [])
        self.assertEqual(len(self.quarantined(settings.HISTORY_PATH)), 1)

    def test_invalid_utf8_config_does_not_stop_the_server(self):
        with open(settings.CONFIG_PATH, "wb") as handle:
            handle.write(b"\xff\xfe\x00garbage")
        response, _ = self.request("GET", "/api/config")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(self.quarantined(settings.CONFIG_PATH)), 1)

    def test_invalid_utf8_sequence_file_is_tolerated(self):
        with open(settings.SEQUENCE_PATH, "wb") as handle:
            handle.write(b"\xff\xfe\x00garbage")
        saved = history.append_history([{"kind": "image", "path": "/x.jpg", "refs": []}])
        self.assertEqual(saved[0]["id"], 1)

    def test_damaged_spend_ledger_keeps_the_spending_view_alive(self):
        with open(settings.SPEND_PATH, "wb") as handle:
            handle.write(b'{"job":"a","cost":1.5,"model":"m","time":"t"}\n\xff\xfe garbage\n')
        response, raw = self.request("GET", "/api/stats")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["totals"]["all"]["cost"], 1.5)

    def test_row_appended_after_a_torn_write_survives(self):
        with open(settings.SPEND_PATH, "wb") as handle:
            handle.write(b'{"job":"a","cost":1.5')  # Power cut mid-line.
        spend.record_job([{"job": "b", "kind": "image", "model": "m"}], 2.0)
        rows = spend.read_ledger()
        self.assertEqual([row["job"] for row in rows], ["b"])
        self.assertEqual(rows[0]["cost"], 2.0)


class GalleryApiTest(ServerTestCase):
    def test_empty_ids_does_not_clear_the_gallery(self):
        self.add_file_entry()
        response, _ = self.request("DELETE", "/api/history?ids=")
        self.assertEqual(response.status, 400)
        self.assertEqual(len(history.load_history()), 1)

    def test_garbage_ids_do_not_clear_the_gallery(self):
        self.add_file_entry()
        self.request("DELETE", "/api/history?ids=abc")
        self.assertEqual(len(history.load_history()), 1)

    def test_clearing_on_purpose_still_works(self):
        self.add_file_entry()
        response, raw = self.request("DELETE", "/api/history")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["removed"], 1)
        self.assertEqual(history.load_history(), [])

    def test_non_ascii_file_name_can_be_downloaded(self):
        name = 'ảnh "mới".jpg'
        path = os.path.join(OUT_DIR, name)
        with open(path, "wb") as handle:
            handle.write(b"0123456789")
        saved = history.append_history(
            [{"kind": "image", "path": path, "media": "image/jpeg", "refs": []}]
        )
        response, raw = self.request("GET", f"/api/files/h/{saved[0]['id']}?dl")
        self.assertEqual(response.status, 200)
        self.assertEqual(raw, b"0123456789")
        header = response.getheader("Content-Disposition")
        self.assertIn(urllib.parse.quote(name, safe=""), header)

    def test_unexpected_error_returns_json_not_a_dropped_connection(self):
        with mock.patch("sys.stderr", io.StringIO()):
            response, raw = self.request("POST", "/api/generate", {"prompt": 123})
        self.assertEqual(response.status, 500)
        self.assertEqual(json.loads(raw), {"error": "internal server error"})


class ConfigTest(ServerTestCase):
    def test_environment_key_is_not_copied_to_disk(self):
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-from-env"}):
            config.save_config({"theme": "light"})
            self.assertEqual(config.load_config()["api_key"], "sk-from-env")
        with open(settings.CONFIG_PATH, encoding="utf-8") as handle:
            self.assertNotIn("sk-from-env", handle.read())

    def test_saved_key_is_kept_when_other_settings_change(self):
        config.save_config({"api_key": "sk-saved"})
        config.save_config({"theme": "light"})
        with open(settings.CONFIG_PATH, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["api_key"], "sk-saved")

    def test_output_folder_next_to_the_project_is_found(self):
        with tempfile.TemporaryDirectory() as temp:
            project = os.path.join(temp, "seedream")
            os.makedirs(project)
            os.makedirs(os.path.join(temp, "Production"))
            with mock.patch.object(settings, "PROJECT_DIR", project):
                with mock.patch.dict(os.environ):
                    os.environ.pop("SEEDREAM_OUT_DIR", None)
                    self.assertEqual(
                        settings._default_out_dir(), os.path.join(temp, "Production")
                    )


class PaidWorkTest(ServerTestCase):
    def setUp(self):
        super().setUp()
        config.save_config({"api_key": "sk-test"})
        fast = mock.patch.multiple(
            settings,
            VIDEO_POLL_INITIAL=0.01,
            VIDEO_POLL_MAX=0.02,
            VIDEO_DOWNLOAD_RETRY_DELAY=0.01,
        )
        fast.start()
        self.addCleanup(fast.stop)

    def start_video(self):
        _, raw = self.request("POST", "/api/videos/generate", {"prompt": "fox"})
        return json.loads(raw)["id"]

    def wait_job(self, job_id, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            _, raw = self.request("GET", f"/api/jobs/{job_id}")
            poll = json.loads(raw)
            if poll["status"] != "running":
                return poll
            time.sleep(0.01)
        self.fail("job did not finish")

    def persisted(self):
        return util.read_json(settings.JOBS_PATH, {})

    def test_finished_job_has_already_forgotten_its_record(self):
        with mock.patch.object(jobs, "open_authorized", FakeOpenRouter()):
            job_id = self.start_video()
            self.assertEqual(self.wait_job(job_id)["status"], "done")
            self.assertEqual(self.persisted(), {})

    def test_timed_out_video_stays_collectable_after_a_restart(self):
        fake = FakeOpenRouter(polls_until_done=None)
        with mock.patch.object(jobs, "open_authorized", fake):
            with mock.patch.object(settings, "VIDEO_TIMEOUT_SECONDS", 0.05):
                job_id = self.start_video()
                poll = self.wait_job(job_id)
        self.assertEqual(poll["status"], "error")
        self.assertIn("job kept", poll["error"])
        self.assertIn(job_id, self.persisted())

    def test_truncated_video_download_is_retried(self):
        class Truncating(FakeOpenRouter):
            attempts = 0

            def __call__(self, url, api_key, method="GET", payload=None, timeout=120):
                if url == self.CONTENT_URL and Truncating.attempts == 0:
                    Truncating.attempts += 1
                    short = io.BytesIO(VIDEO_BYTES[:100])
                    short.headers = {"Content-Length": str(len(VIDEO_BYTES))}
                    return short
                return super().__call__(url, api_key, method, payload, timeout)

        with mock.patch.object(jobs, "open_authorized", Truncating()):
            poll = self.wait_job(self.start_video())
        self.assertEqual(poll["status"], "done")
        self.assertEqual(os.path.getsize(poll["images"][0]["path"]), len(VIDEO_BYTES))

    def test_failed_video_download_leaves_no_empty_file_behind(self):
        fake = FakeOpenRouter()
        fake.download_errors = [404]
        before = set(os.listdir(OUT_DIR))
        with mock.patch.object(jobs, "open_authorized", fake):
            poll = self.wait_job(self.start_video())
        self.assertEqual(poll["status"], "error")
        self.assertEqual(set(os.listdir(OUT_DIR)) - before, set())

    def test_image_cost_is_recorded_even_if_saving_fails(self):
        result = {"data": [{"b64_json": "QUJD"}], "usage": {"cost": 0.25}}
        failure = core.SeedreamError("disk full")
        with mock.patch.object(jobs.core, "request_images", return_value=result):
            with mock.patch.object(jobs.core, "save_images", side_effect=failure):
                _, raw = self.request("POST", "/api/generate", {"prompt": "fox"})
                poll = self.wait_job(json.loads(raw)["id"])
        self.assertEqual(poll["status"], "error")
        self.assertEqual(spend.spend_summary()["totals"]["all"]["cost"], 0.25)

    def test_multi_image_cost_is_counted_once(self):
        images = [{"b64_json": "QUJD"}, {"b64_json": "QUJD"}]
        result = {"data": images, "usage": {"cost": 0.5}}
        with mock.patch.object(jobs.core, "request_images", return_value=result):
            _, raw = self.request("POST", "/api/generate", {"prompt": "fox", "n": 2})
            self.assertEqual(self.wait_job(json.loads(raw)["id"])["status"], "done")
        rows = spend.read_ledger()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["images"], 2)
        self.assertEqual(rows[0]["cost"], 0.5)


class ModelCacheTest(unittest.TestCase):
    def refresh(self, path, cache):
        return catalog._refresh_model_list(
            url="https://openrouter.ai/x",
            cache_path=path,
            cache=cache,
            cache_lock=threading.Lock(),
            curated=settings.VIDEO_MODELS,
            shape=catalog._shape_video_model,
            fallback=catalog._fallback_video_models,
            log_name="test",
        )

    def test_network_failure_is_not_saved_or_trusted_for_an_hour(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "models.json")
            cache = {"models": None, "at": 0.0}
            with mock.patch.object(settings, "OFFLINE", True):
                models = self.refresh(path, cache)
            self.assertTrue(models)
            self.assertFalse(os.path.exists(path))
            remaining = settings.MODEL_CACHE_TTL - (time.time() - cache["at"])
            self.assertLessEqual(remaining, settings.MODEL_RETRY_SECONDS + 1)

    def test_malformed_api_answer_falls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "models.json")
            body = io.BytesIO(b"[1, 2, 3]")
            cache = {"models": None, "at": 0.0}
            with mock.patch.object(settings, "OFFLINE", False):
                with mock.patch.object(catalog.urllib.request, "urlopen", return_value=body):
                    with mock.patch("sys.stderr", io.StringIO()):
                        self.assertTrue(self.refresh(path, cache))


class StartupTest(unittest.TestCase):
    def test_unrunnable_tsc_does_not_stop_the_server(self):
        with mock.patch.object(app, "_frontend_stale", return_value=True):
            with mock.patch.object(app.os.path, "exists", return_value=True):
                with mock.patch.object(app.subprocess, "run", side_effect=PermissionError("tsc")):
                    with mock.patch("sys.stdout", io.StringIO()):
                        app.ensure_frontend_built()

    def test_wildcard_host_opens_a_visitable_url(self):
        self.assertEqual(app.browser_url("0.0.0.0", 8754), "http://127.0.0.1:8754/")
        self.assertEqual(app.browser_url("127.0.0.1", 9000), "http://127.0.0.1:9000/")

    def test_missing_dependency_is_reported(self):
        out = io.StringIO()
        with mock.patch.object(app.importlib.util, "find_spec", return_value=None):
            with mock.patch("sys.stdout", out):
                app.warn_missing_dependencies()
        self.assertIn("PIL", out.getvalue())
        self.assertIn("numpy", out.getvalue())

    def test_launchers_start(self):
        for name in ("seedream.py", "seedream-web.py"):
            result = subprocess.run(
                [sys.executable, os.path.join(ROOT, name), "--help"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("usage:", result.stdout)


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        result = ([("/tmp/a.png", "image/png")], {"cost": "0.5"})
        out = io.StringIO()
        with mock.patch.object(cli, "generate", return_value=result) as generate:
            with mock.patch("sys.stdout", out):
                cli.main(["--api-key", "sk-test", *args])
        return generate, out.getvalue()

    def test_model_option_reaches_the_request(self):
        generate, _ = self.run_cli("--model", "openai/gpt-image-2", "a fox")
        self.assertEqual(generate.call_args.kwargs["model"], "openai/gpt-image-2")

    def test_cost_sent_as_a_string_is_printed(self):
        _, output = self.run_cli("a fox")
        self.assertIn("cost: $0.5000", output)

    def test_bad_arguments_are_reported_before_the_missing_key(self):
        err = io.StringIO()
        with mock.patch.object(core, "resolve_api_key", return_value=""):
            with mock.patch.object(cli, "resolve_api_key", return_value=""):
                with mock.patch("sys.stderr", err), self.assertRaises(SystemExit):
                    cli.main(["--count", "99", "a fox"])
        self.assertIn("--count", err.getvalue())


if __name__ == "__main__":
    unittest.main()
