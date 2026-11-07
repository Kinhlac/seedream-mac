"""Shared fixtures: temp config/output dirs, offline mode, a live test server."""

import atexit
import base64
import gzip
import http.client
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "src"))

TEST_ROOT = tempfile.mkdtemp(prefix="seedream-web-test-")
atexit.register(shutil.rmtree, TEST_ROOT, ignore_errors=True)
CONFIG_DIR = os.path.join(TEST_ROOT, "config")
OUT_DIR = os.path.join(TEST_ROOT, "out")
os.makedirs(CONFIG_DIR, exist_ok=True)
os.makedirs(OUT_DIR, exist_ok=True)
os.environ["SEEDREAM_CONFIG_DIR"] = CONFIG_DIR
os.environ["SEEDREAM_OUT_DIR"] = OUT_DIR
os.environ["SEEDREAM_OFFLINE"] = "1"
os.environ["SEEDREAM_CONFIG"] = os.path.join(CONFIG_DIR, "config.json")

from http.server import ThreadingHTTPServer  # noqa: E402

from seedream import core  # noqa: E402
from seedream.server import (  # noqa: E402
    catalog,
    config,
    handler,
    history,
    jobs,
    media,
    settings,
)

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def png_data_url(blob):
    return "data:image/png;base64," + base64.b64encode(blob).decode()


def make_png(width, height, alpha=False):
    from PIL import Image

    mode = "RGBA" if alpha else "RGB"
    color = (20, 120, 220, 128) if alpha else (20, 120, 220)
    image = Image.new(mode, (width, height), color)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


class ServerTestCase(unittest.TestCase):
    """Runs one real server per test class against a temp config dir."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(
            target=cls.server.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        shutil.rmtree(CONFIG_DIR, ignore_errors=True)
        os.makedirs(CONFIG_DIR, exist_ok=True)
        os.makedirs(OUT_DIR, exist_ok=True)
        config.CONFIG_CACHE.update({"value": None, "mtime_ns": None, "size": None})
        history.HISTORY_CACHE.update(
            {
                "entries": [],
                "by_id": {},
                "mtime_ns": None,
                "size": None,
                "loaded": False,
                "encoded": None,
            }
        )
        handler.STATIC_CACHE.clear()
        with jobs.JOBS_LOCK:
            jobs.JOBS.clear()

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        request_headers = {
            "Host": f"127.0.0.1:{self.port}",
            "Accept-Encoding": "gzip",
        }
        if headers:
            request_headers.update(headers)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, body=data, headers=request_headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        if response.getheader("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return response, raw

    def add_file_entry(self, blob=b"0123456789", media="image/jpeg", suffix=".jpg"):
        path = os.path.join(OUT_DIR, f"test-{time.time_ns()}{suffix}")
        with open(path, "wb") as handle:
            handle.write(blob)
        saved = history.append_history(
            [
                {
                    "kind": "image",
                    "path": path,
                    "media": media,
                    "prompt": "p" * 600,
                    "time": "now",
                    "refs": [],
                }
            ]
        )
        return saved[0]

    def add_image_entry(self, width=1600, height=1200):
        from PIL import Image

        path = os.path.join(OUT_DIR, f"upscale-{time.time_ns()}.jpg")
        Image.new("RGB", (width, height), (30, 60, 90)).save(path, "JPEG")
        saved = history.append_history(
            [
                {
                    "kind": "image",
                    "path": path,
                    "media": "image/jpeg",
                    "prompt": "source",
                    "time": "now",
                    "refs": [],
                }
            ]
        )
        return saved[0]

    # -- config / security -------------------------------------------------
