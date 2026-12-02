"""Server startup: build the frontend if stale, migrate data, serve."""

import argparse
import glob
import importlib.util
import os
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import ThreadingHTTPServer

from . import config, history, jobs, settings
from .handler import Handler


def _frontend_stale():
    sources = glob.glob(os.path.join(settings.WEB_SRC_DIR, "*.ts"))
    sources.append(os.path.join(settings.WEB_DIR, "tsconfig.json"))
    newest_source = max((os.path.getmtime(path) for path in sources if os.path.exists(path)), default=0)
    outputs = [
        os.path.join(settings.WEB_DIST_DIR, os.path.basename(path)[:-3] + ".js")
        for path in sources
        if path.endswith(".ts")
    ]
    if not outputs:
        return False
    if not all(os.path.exists(path) for path in outputs):
        return True
    return min(os.path.getmtime(path) for path in outputs) < newest_source


def ensure_frontend_built():
    if not _frontend_stale():
        return
    tsc = os.path.join(settings.WEB_DIR, "node_modules", ".bin", "tsc")
    if not os.path.exists(tsc):
        print("warning: web/src is newer than web/dist but tsc is not installed")
        print("         run: cd web && npm install && npm run build")
        return
    print("building web/src -> web/dist ...")
    try:
        result = subprocess.run(
            [tsc, "-p", os.path.join(settings.WEB_DIR, "tsconfig.json")],
            cwd=settings.WEB_DIR,
            check=False,
        )
    except OSError as error:
        # Typically node_modules copied over SMB, which loses executable bits.
        # web/dist still works, so this must not stop the server from starting.
        print(f"warning: could not run tsc: {error}")
        print("         run: cd web && rm -rf node_modules && npm ci && npm run build")
        return
    if result.returncode:
        print(f"warning: frontend build failed with exit code {result.returncode}")


def warn_missing_dependencies():
    """These imports are optional at runtime, so without this they fail silently."""
    for module, feature in (("PIL", "thumbnails and reference optimization"),):
        if importlib.util.find_spec(module) is None:
            print(f"warning: {module} is not installed, so {feature} will not work")
            print("         run: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt")


def browser_url(host, port):
    """The URL to open; a wildcard bind address is not one a browser can visit."""
    return f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="seedream-web.py",
        description="Local web UI for OpenRouter image and video models.",
    )
    parser.add_argument("--host", default=settings.DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=settings.DEFAULT_PORT)
    parser.add_argument(
        "--no-browser", action="store_true", help="don't open a browser automatically"
    )
    args = parser.parse_args(argv)

    warn_missing_dependencies()
    ensure_frontend_built()
    history.migrate_history()
    if not config.load_config().get("api_key"):
        print("warning: no API key configured; add one in the web UI settings")
    jobs.resume_video_jobs()

    if os.name == "nt":
        # On Windows SO_REUSEADDR lets a second copy bind the same port without
        # an error, so two servers would silently share (and race on) the data.
        ThreadingHTTPServer.allow_reuse_address = False
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as error:
        sys.exit(f"cannot listen on {args.host}:{args.port}: {error}")
    url = browser_url(args.host, server.server_address[1])
    print(f"seedream-web listening on {url}")
    if not args.no_browser:
        threading.Thread(
            target=lambda: (time.sleep(0.4), webbrowser.open(url)), daemon=True
        ).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
