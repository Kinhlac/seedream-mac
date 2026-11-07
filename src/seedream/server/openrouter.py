"""HTTP transport to OpenRouter that never leaks the key to other hosts."""

import json
import urllib.parse
import urllib.request


def is_openrouter_host(hostname):
    hostname = (hostname or "").lower()
    return hostname == "openrouter.ai" or hostname.endswith(".openrouter.ai")


def open_authorized(url, api_key, method="GET", payload=None, timeout=120):
    """Open an OpenRouter URL, only ever sending the key to OpenRouter hosts."""
    headers = {"User-Agent": "seedream-web"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        headers["HTTP-Referer"] = "http://localhost/seedream-web.py"
        headers["X-OpenRouter-Title"] = "seedream-web"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers=headers,
        method=method,
    )
    # Unredirected: urllib would otherwise forward it to a redirect target
    # such as a storage CDN.
    if api_key and is_openrouter_host(urllib.parse.urlsplit(url).hostname):
        request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    return urllib.request.urlopen(request, timeout=timeout)
