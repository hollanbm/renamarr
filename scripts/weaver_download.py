"""Fetch the pinned Weaver release on a telemetry CI cache miss."""

import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time

_PROTOCOL = "=https"
_TRANSIENT = {408, 429, 500, 502, 503, 504, 522, 524}


def _retry_after(value: str) -> float | None:
    if re.fullmatch("[0-9]+", value):
        return float(value)
    now = datetime.fromtimestamp(time(), UTC)
    for pattern in (
        "%a, %d %b %Y %H:%M:%S GMT",
        "%A, %d-%b-%y %H:%M:%S GMT",
        "%a %b %d %H:%M:%S %Y",
    ):
        try:
            date = datetime.strptime(value, pattern).replace(tzinfo=UTC)
            if "%y" in pattern:
                # RFC 9110 uses a rolling 50-year cutoff for two-digit years.
                cutoff = now.year + 50
                if date.timetuple()[1:6] > now.timetuple()[1:6]:
                    cutoff -= 1
                date = date.replace(year=cutoff - (cutoff - date.year) % 100)
        except ValueError:
            continue
        return (date - now).total_seconds()
    return None


def _delay(
    status: int, headers: dict[str, list[str]], body: Path, fallback: int
) -> float | None:
    waits = [
        delay
        for value in headers.get("retry-after", [])
        if (delay := _retry_after(value)) is not None
    ]
    for delay in waits:
        if isfinite(delay):
            print(f"Rate limit retry-after={delay}", file=sys.stderr)
    exhausted = "0" in headers.get("x-ratelimit-remaining", [])
    for name in ("remaining", "reset"):
        for value in headers.get(f"x-ratelimit-{name}", []):
            if re.fullmatch("[0-9]+", value):
                print(f"Rate limit {name}={value}", file=sys.stderr)
                if name == "reset" and exhausted:
                    waits.append(float(value) - time())
    if status != 403 and status not in _TRANSIENT:
        return None
    if status in (403, 429):
        with body.open("rb") as response:
            message = response.read(4096).lower()
        if b"secondary rate limit" in message:
            waits.append(60)
        elif (
            status == 403
            and not waits
            and not exhausted
            and b"api rate limit exceeded" not in message
        ):
            return None
    return max([fallback, *waits])


def _download(url: str, output: Path) -> None:
    deadline = monotonic() + 120
    for attempt in range(4):
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        # Curl can leave the output untouched when a transfer ends before the first byte.
        output.write_bytes(b"")
        try:
            result = subprocess.run(
                [
                    "curl",
                    "--disable",
                    "--silent",
                    "--location",
                    "--proto",
                    _PROTOCOL,
                    "--output",
                    output,
                    "--write-out",
                    "%{response_code} %{header_json}",
                    url,
                ],
                capture_output=True,
                check=False,
                timeout=remaining,
            )
        except subprocess.TimeoutExpired:
            break
        code, _, headers = result.stdout.partition(b" ")
        status = int(code or 0)
        if result.returncode == 0 and status == 200:
            return
        print(
            f"Registry download HTTP {status}, curl {result.returncode}",
            file=sys.stderr,
        )
        if result.returncode not in (0, 28) and not (
            result.returncode == 18 and status in _TRANSIENT
        ):
            break
        if result.returncode == 28 and status < 400:
            delay = 2**attempt
        else:
            delay = _delay(
                status, json.loads(headers.decode("latin-1")), output, 2**attempt
            )
        if delay is None or delay >= deadline - monotonic():
            break
        if attempt < 3:
            print(f"Retrying in {delay:g}s", file=sys.stderr)
            sleep(delay)
    raise SystemExit("Registry download failed")


def _prepare(url: str, directory: Path, hit: str) -> None:
    files = [directory / "manifest-dev.yaml", directory / "registry-dev.yaml"]
    if hit == "true" and all(path.is_file() and path.stat().st_size for path in files):
        return
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as staging:
        for path in files:
            _download(f"{url}/{path.name}", Path(staging) / path.name)
        for path in files:
            (Path(staging) / path.name).replace(path)


if __name__ == "__main__":
    _prepare(sys.argv[1], Path(sys.argv[2]), sys.argv[3])
