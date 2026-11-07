"""Unit tests for the seedream CLI helpers."""

import base64
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from seedream import cli  # noqa: E402
from seedream import core as seedream  # noqa: E402

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class SeedreamHelpersTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config_path = os.path.join(self.temp.name, "config.json")
        self.env = mock.patch.dict(
            os.environ,
            {"SEEDREAM_CONFIG": self.config_path},
            clear=False,
        )
        self.env.start()
        os.environ.pop("OPENROUTER_API_KEY", None)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_resolve_api_key_precedence(self):
        with open(self.config_path, "w", encoding="utf-8") as handle:
            json.dump({"api_key": "from-config"}, handle)
        self.assertEqual(seedream.resolve_api_key("explicit"), "explicit")
        self.assertEqual(seedream.resolve_api_key(), "from-config")
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "from-env"}):
            self.assertEqual(seedream.resolve_api_key(), "from-env")

    def test_no_hardcoded_key(self):
        self.assertFalse(hasattr(seedream, "DEFAULT_API_KEY"))
        self.assertEqual(seedream.resolve_api_key(), "")

    def test_build_payload_omits_none(self):
        payload = seedream.build_payload("hello", resolution="2K", count=3)
        self.assertEqual(payload["model"], seedream.MODEL)
        self.assertEqual(payload["resolution"], "2K")
        self.assertEqual(payload["n"], 3)
        self.assertNotIn("seed", payload)
        self.assertNotIn("input_references", payload)

    def test_load_references_local_and_remote(self):
        path = os.path.join(self.temp.name, "ref.png")
        with open(path, "wb") as handle:
            handle.write(TINY_PNG)
        refs = seedream.load_references([path, "https://example.com/a.png"])
        self.assertEqual(len(refs), 2)
        self.assertTrue(refs[0]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(refs[1]["image_url"]["url"], "https://example.com/a.png")

    def test_save_images_unique_names(self):
        images = [{"b64_json": base64.b64encode(TINY_PNG).decode(), "media_type": "image/png"}]
        first = seedream.save_images(images, self.temp.name)
        second = seedream.save_images(images, self.temp.name)
        self.assertNotEqual(first[0][0], second[0][0])
        self.assertTrue(os.path.exists(first[0][0]))
        self.assertTrue(os.path.exists(second[0][0]))

    def test_save_images_rejects_empty(self):
        with self.assertRaises(seedream.SeedreamError):
            seedream.save_images([], self.temp.name)

    def test_unique_path_avoids_collisions(self):
        base = seedream.unique_path(self.temp.name, "shot", "jpg")
        open(base, "wb").close()
        second = seedream.unique_path(self.temp.name, "shot", "jpg")
        self.assertNotEqual(base, second)
        self.assertTrue(second.endswith("_2.jpg"))

    def test_closest_aspect_ratio(self):
        ratios = ("3:4", "4:3", "16:9", "1:1")
        self.assertEqual(seedream.closest_aspect_ratio(1600, 1200, ratios), "4:3")
        self.assertEqual(seedream.closest_aspect_ratio(1920, 1080, ratios), "16:9")
        self.assertEqual(seedream.closest_aspect_ratio(1000, 1000, ratios), "1:1")
        self.assertEqual(seedream.closest_aspect_ratio(800, 1200, ratios), "3:4")
        self.assertIsNone(seedream.closest_aspect_ratio(100, 100, ("auto",)))

    def test_build_upscale_payload(self):
        payload = seedream.build_upscale_payload(
            [{"type": "image_url", "image_url": {"url": "data:x"}}],
            aspect_ratio="1:1",
        )
        self.assertEqual(payload["prompt"], seedream.UPSCALE_PROMPT)
        self.assertEqual(payload["resolution"], "4K")
        self.assertEqual(payload["n"], 1)
        self.assertEqual(payload["aspect_ratio"], "1:1")
        self.assertEqual(len(payload["input_references"]), 1)

    def test_upscale_image_uses_embedded_prompt(self):
        source = os.path.join(self.temp.name, "source.png")
        with open(source, "wb") as handle:
            handle.write(TINY_PNG)
        result = {
            "data": [
                {
                    "b64_json": base64.b64encode(TINY_PNG).decode(),
                    "media_type": "image/png",
                }
            ],
            "usage": {"cost": 0.12},
        }
        with mock.patch.object(seedream, "request_images", return_value=result) as request:
            saved, usage = seedream.upscale_image(
                source, "sk-test", self.temp.name, aspect_ratio="1:1"
            )
        payload = request.call_args.args[0]
        self.assertEqual(payload["prompt"], seedream.UPSCALE_PROMPT)
        self.assertEqual(payload["resolution"], "4K")
        self.assertEqual(payload["n"], 1)
        self.assertTrue(
            payload["input_references"][0]["image_url"]["url"].startswith(
                "data:image/png;base64,"
            )
        )
        self.assertEqual(len(saved), 1)
        self.assertEqual(usage["cost"], 0.12)

    def test_upscale_prompt_forbids_sharpening(self):
        prompt = seedream.UPSCALE_PROMPT
        self.assertIn("ground truth", prompt)
        self.assertIn("not a new generation", prompt)
        self.assertIn("identical", prompt)
        self.assertIn("Do not over-sharpen", prompt)
        self.assertIn("Resolve natural 4K detail", prompt)
        self.assertIn("not smoothed", prompt)
        self.assertIn("edge halos", prompt)
        self.assertIn("brightness", prompt)
        self.assertIn("contrast", prompt)
        self.assertIn("skin tones", prompt)
        self.assertIn("body shape", prompt)
        self.assertIn("faces, hands", prompt)
        self.assertNotIn("Only sharpen", prompt)
        self.assertNotIn("sharpen edges", prompt)

    def test_match_image_tone_restores_source_brightness(self):
        from PIL import Image, ImageStat

        source_path = os.path.join(self.temp.name, "tone-source.png")
        output_path = os.path.join(self.temp.name, "tone-output.png")
        Image.new("RGB", (64, 64), (120, 100, 80)).save(source_path)
        Image.new("RGB", (128, 128), (80, 66, 52)).save(output_path)
        stats = seedream.match_image_tone(source_path, output_path)
        self.assertIsNotNone(stats)
        with Image.open(source_path) as source, Image.open(output_path) as output:
            source_mean = ImageStat.Stat(source).mean
            output_mean = ImageStat.Stat(output).mean
        for expected, actual in zip(source_mean, output_mean):
            self.assertAlmostEqual(expected, actual, delta=2.0)

    def test_match_image_tone_restores_local_detail(self):
        from PIL import Image, ImageFilter
        import numpy as np

        source_path = os.path.join(self.temp.name, "detail-source.png")
        output_path = os.path.join(self.temp.name, "detail-output.png")
        rng = np.random.default_rng(7)
        pixels = rng.integers(0, 256, (256, 256, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(source_path)
        with Image.open(source_path) as source:
            softened = source.resize((512, 512), Image.Resampling.LANCZOS).filter(
                ImageFilter.GaussianBlur(2.0)
            )
            softened.save(output_path)
            before = seedream._laplacian_variance(
                np.asarray(softened, dtype=np.float32)
            )
        stats = seedream.match_image_tone(source_path, output_path)
        self.assertIsNotNone(stats)
        self.assertGreater(stats["detail_gain"], 1.0)
        with Image.open(output_path) as output:
            after = seedream._laplacian_variance(
                np.asarray(output.convert("RGB"), dtype=np.float32)
            )
        self.assertGreater(after, before)
        self.assertGreater(stats["output_lap_after"], stats["output_lap_before"])

    def test_match_image_tone_skips_remote_sources(self):
        self.assertIsNone(
            seedream.match_image_tone(
                "https://example.com/a.png", os.path.join(self.temp.name, "x.png")
            )
        )

    def test_cli_upscale_path(self):
        source = os.path.join(self.temp.name, "cli-source.png")
        with open(source, "wb") as handle:
            handle.write(TINY_PNG)
        result = {
            "data": [
                {
                    "b64_json": base64.b64encode(TINY_PNG).decode(),
                    "media_type": "image/png",
                }
            ],
            "usage": {"cost": 0.5},
        }
        with mock.patch.object(seedream, "request_images", return_value=result) as request:
            cli.main(
                [
                    "--api-key",
                    "sk-test",
                    "--upscale",
                    source,
                    "--out-dir",
                    self.temp.name,
                ]
            )
        payload = request.call_args.args[0]
        self.assertEqual(payload["prompt"], seedream.UPSCALE_PROMPT)
        self.assertEqual(payload["resolution"], "4K")
        self.assertEqual(payload["aspect_ratio"], "1:1")
        self.assertEqual(payload["n"], 1)


if __name__ == "__main__":
    unittest.main()
