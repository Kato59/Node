"""Smoke check of a live FinTrack deployment (CD after deploy, CI after ``docker run``).

Usage: python scripts/smoke_stage.py BASE_URL EXPECTED_SHA [--timeout SECONDS] [--interval S]

Passes when ``GET /health`` is 200 and ``GET /version`` returns ``{"sha": EXPECTED_SHA}``.
Retries until the timeout: right after a deploy the new machine may still be starting, or the
old one (previous SHA) may still be answering. Standard library only.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def _get(url: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:  # main() allows http(s) only
            status: int = response.status
            return status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def probe(base_url: str, expected_sha: str) -> str | None:
    """``None`` if the deployment is healthy and runs ``expected_sha``, else what is wrong."""
    try:
        health, _ = _get(f"{base_url}/health")
        if health != 200:
            return f"/health returned {health}"
        status, body = _get(f"{base_url}/version")
        if status != 200:
            return f"/version returned {status}"
        sha = json.loads(body).get("sha")
    except (OSError, ValueError) as exc:
        return f"request failed: {exc}"
    if sha != expected_sha:
        return f"/version sha is {sha!r}, expected {expected_sha!r}"
    return None


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url")
    parser.add_argument("expected_sha")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--interval", type=float, default=5.0)
    args = parser.parse_args(argv)
    base_url = args.base_url.rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        parser.error("BASE_URL must start with http:// or https://")

    deadline = time.monotonic() + args.timeout
    while True:
        why = probe(base_url, args.expected_sha)
        if why is None:
            print(f"smoke OK: {base_url} is healthy and runs {args.expected_sha}")
            return 0
        if time.monotonic() >= deadline:
            print(f"::error::smoke FAILED for {base_url}: {why}")
            return 1
        print(f"smoke: waiting ({why})", flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
