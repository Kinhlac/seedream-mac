"""Helpers shared by the video jobs: errors, references and output names."""

import base64
import mimetypes
import os

EXT_BY_MEDIA = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}


class SeedreamError(RuntimeError):
    """A user-facing API/transport error."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def load_references(paths):
    """Turn local paths, URLs, and data URLs into OpenRouter image references."""
    references = []
    for path in paths:
        if path.startswith(("http://", "https://", "data:")):
            references.append({"type": "image_url", "image_url": {"url": path}})
            continue
        try:
            with open(path, "rb") as handle:
                blob = handle.read()
        except OSError as error:
            raise SeedreamError(f"cannot read reference {path!r}: {error}") from error
        if not blob:
            raise SeedreamError(f"reference {path!r} is empty")
        media = mimetypes.guess_type(path)[0] or "image/png"
        encoded = base64.b64encode(blob).decode("ascii")
        url = f"data:{media};base64,{encoded}"
        references.append({"type": "image_url", "image_url": {"url": url}})
    return references


def unique_path(out_dir, stem, ext):
    """Claim a new file name by creating it empty, and return its path.

    Creating the file is what makes this safe: jobs run in parallel and names
    only have one-second resolution, so a "does it exist yet?" check would let
    two jobs pick the same name and one paid video would overwrite the other.
    """
    candidate = os.path.join(out_dir, f"{stem}.{ext}")
    index = 2
    while True:
        try:
            with open(candidate, "xb"):
                return candidate
        except FileExistsError:
            candidate = os.path.join(out_dir, f"{stem}_{index}.{ext}")
            index += 1
