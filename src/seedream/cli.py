"""Command-line image generation and 4K upscaling."""

import argparse
import sys
import time

from .core import (
    MAX_COUNT,
    MAX_REFERENCES,
    MODEL,
    SeedreamError,
    closest_aspect_ratio,
    generate,
    image_dimensions,
    load_references,
    resolve_api_key,
    upscale_image,
)


def _print_cost(usage):
    try:
        cost = float(usage.get("cost") or 0)
    except (TypeError, ValueError):
        return
    if cost:
        print(f"cost: ${cost:.4f}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="seedream.py",
        description="Generate images through OpenRouter (default model: Seedream 4.5).",
    )
    parser.add_argument(
        "--model",
        default=MODEL,
        help=f"OpenRouter image model id (default: {MODEL})",
    )
    parser.add_argument(
        "prompt",
        nargs="*",
        help="text description of the image to generate (omit with --upscale)",
    )
    parser.add_argument(
        "--upscale",
        metavar="IMAGE_OR_URL",
        help="upscale an existing image to 4K using the built-in upscale prompt",
    )
    parser.add_argument(
        "--no-tone-match",
        action="store_true",
        help="keep the model's color grade instead of matching the source tone",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="OpenRouter API key (default: $OPENROUTER_API_KEY, then seedream-web settings)",
    )
    parser.add_argument("--out-dir", default=".", help="directory to save images (default: current dir)")
    parser.add_argument("--resolution", choices=["1K", "2K", "4K"], help="output resolution tier")
    parser.add_argument(
        "--aspect-ratio",
        metavar="RATIO",
        help="e.g. 1:1, 16:9, 9:16, 2:3, 4:5 (default: auto)",
    )
    parser.add_argument(
        "--count",
        "-n",
        type=int,
        default=1,
        help=f"number of images (1-{MAX_COUNT})",
    )
    parser.add_argument("--seed", type=int, help="seed for reproducible output")
    parser.add_argument(
        "--subject",
        metavar="PATH_OR_URL",
        help="reference for the subject/person in the scene",
    )
    parser.add_argument(
        "--outfit",
        metavar="PATH_OR_URL",
        help="reference for the clothing/outfit to wear",
    )
    parser.add_argument(
        "--background",
        metavar="PATH_OR_URL",
        help="reference for the background setting/location",
    )
    parser.add_argument(
        "--reference",
        "-r",
        action="append",
        default=[],
        metavar="PATH_OR_URL",
        help="extra reference image (local file or URL); repeat as needed",
    )
    args = parser.parse_args(argv)

    if not 1 <= args.count <= MAX_COUNT:
        parser.error(f"--count must be between 1 and {MAX_COUNT}")

    reference_paths = [p for p in (args.subject, args.outfit, args.background) if p]
    reference_paths += args.reference

    if args.upscale:
        if args.prompt:
            parser.error("--upscale uses the built-in upscale prompt; don't pass a prompt")
        if args.resolution not in (None, "4K"):
            parser.error("--upscale always generates at 4K")
        if args.count != 1:
            parser.error("--upscale always generates one image")
        if reference_paths:
            parser.error("--upscale takes a single source image; don't combine it with references")
        aspect_ratio = args.aspect_ratio
        if not aspect_ratio:
            size = image_dimensions(args.upscale)
            if size:
                aspect_ratio = closest_aspect_ratio(*size)
    elif not args.prompt:
        parser.error("a prompt is required unless --upscale is used")
    elif len(reference_paths) > MAX_REFERENCES:
        parser.error(f"too many references: at most {MAX_REFERENCES} are accepted")

    api_key = resolve_api_key(args.api_key)
    if not api_key:
        parser.error("no API key: pass --api-key, set OPENROUTER_API_KEY, or save one in the web UI")

    started = time.time()
    try:
        if args.upscale:
            saved, usage = upscale_image(
                args.upscale,
                api_key,
                args.out_dir,
                aspect_ratio=aspect_ratio,
                model=args.model,
                seed=args.seed,
                tone_match=not args.no_tone_match,
            )
        else:
            references = load_references(reference_paths)
            saved, usage = generate(
                " ".join(args.prompt),
                api_key,
                args.out_dir,
                args.resolution,
                args.aspect_ratio,
                args.count,
                args.seed,
                references,
                model=args.model,
            )
    except SeedreamError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit("interrupted; a request already sent may still be billed")

    for path, _media in saved:
        print(f"saved: {path}")
    _print_cost(usage)
    print(f"elapsed: {time.time() - started:.1f}s")
