import os
import runpy
import subprocess
import sys
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
from pytest_mock import MockerFixture

from scripts import weaver_download as download

type Response = tuple[int, dict[str, str], bytes]
type Release = tuple[str, list[Response], list[str]]


@pytest.fixture
def release(mocker: MockerFixture) -> Iterator[Release]:
    responses: list[Response] = []
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            if "?" not in self.path:
                requests.append(self.path)
                self.send_response(302)
                self.send_header("Location", self.path + "?private-redirect")
                self.send_header("Retry-After", "500")
                self.send_header("X-RateLimit-Remaining", "0")
                self.end_headers()
                return
            status, headers, body = (
                responses.pop(0) if responses else (200, {}, b"data")
            )
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

    mocker.patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"})
    mocker.patch.object(download, "_PROTOCOL", "=http")
    mocker.patch.object(download, "time", return_value=1000)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", responses, requests
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    ("status", "headers", "message", "wait"),
    [
        (403, {"Retry-After": "3"}, b"", 3),
        (
            403,
            {
                "x-ratelimit-remaining": "0",
                "X-RateLimit-Reset": "1009",
                "Retry-After": "2",
            },
            b"",
            9,
        ),
        (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "bad"}, b"", 1),
        (403, {}, b"API rate limit exceeded", 1),
        (403, {}, b"You have exceeded a secondary rate limit.", 60),
        (403, {"Retry-After": "2"}, b"secondary rate limit", 60),
        (403, {"Retry-After": "90"}, b"secondary rate limit", 90),
        (429, {"Retry-After": "2"}, b"secondary rate limit", 60),
        (429, {"Retry-After": "90"}, b"secondary rate limit", 90),
        (
            429,
            {
                "Retry-After": "2",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": "1080",
            },
            b"secondary rate limit",
            80,
        ),
        (429, {"Retry-After": "Thu, 01 Jan 1970 00:16:45 GMT"}, b"", 5),
        (429, {"Retry-After": "Thursday, 01-Jan-70 00:16:45 GMT"}, b"", 5),
        (429, {"Retry-After": "Thu Jan  1 00:16:45 1970"}, b"", 5),
        (429, {}, b"", 1),
        (429, {"Retry-After": "invalid"}, b"secondary rate limit", 60),
        (408, {}, b"", 1),
        (503, {"Retry-After": "6"}, b"", 6),
        (503, {"Content-Length": "12", "Retry-After": "6"}, b"short", 6),
    ],
)
def test_retries_only_the_failed_transfer(
    release: Release,
    tmp_path: Path,
    mocker: MockerFixture,
    status: int,
    headers: dict[str, str],
    message: bytes,
    wait: int,
) -> None:
    url, responses, requests = release
    responses.extend([(200, {}, b"manifest"), (status, headers, message)])
    sleep = mocker.patch.object(download, "sleep")
    download._prepare(url, tmp_path, "true")
    assert requests == [
        "/manifest-dev.yaml",
        "/registry-dev.yaml",
        "/registry-dev.yaml",
    ]
    sleep.assert_called_once_with(wait)
    assert (tmp_path / "manifest-dev.yaml").read_bytes() == b"manifest"
    assert (tmp_path / "registry-dev.yaml").read_bytes() == b"data"


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (206, {"Content-Length": "12", "Content-Range": "bytes 0-11/24"}),
        (403, {}),
        (
            403,
            {
                "Retry-After": "$(private-header)",
                "X-RateLimit-Remaining": "5",
                "X-RateLimit-Reset": "1005",
            },
        ),
        (404, {"Retry-After": "2"}),
        (429, {"Retry-After": "120"}),
        (429, {"Retry-After": "9" * 310}),
        (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1200"}),
    ],
)
def test_stops_without_publishing_partial_release(
    release: Release,
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    status: int,
    headers: dict[str, str],
) -> None:
    url, responses, requests = release
    responses.extend([(200, {}, b"manifest"), (status, headers, b"private-body")])
    sleep = mocker.patch.object(download, "sleep")
    with pytest.raises(SystemExit, match="Registry download failed"):
        download._prepare(url, tmp_path, "false")
    sleep.assert_not_called()
    assert requests == ["/manifest-dev.yaml", "/registry-dev.yaml"]
    assert not list(tmp_path.iterdir())
    log = capsys.readouterr().err
    assert f"HTTP {status}, curl 0" in log
    assert "inf" not in log
    assert "private" not in log


@pytest.mark.parametrize(
    ("value", "timestamp"),
    [
        ("Wednesday, 01-Jan-20 00:16:40 GMT", 1577837800),
        ("Thursday, 01-Jan-20 00:16:41 GMT", -1577922199),
    ],
)
def test_rfc850_year_rolls_back_only_beyond_fifty_years(
    mocker: MockerFixture, value: str, timestamp: int
) -> None:
    mocker.patch.object(download, "time", return_value=1000)
    assert download._retry_after(value) == timestamp - 1000


@pytest.mark.parametrize("status", [403, 429])
def test_secondary_limit_wait_must_fit_remaining_budget(
    release: Release, tmp_path: Path, mocker: MockerFixture, status: int
) -> None:
    url, responses, requests = release
    responses.append((status, {"Retry-After": "2"}, b"secondary rate limit"))
    mocker.patch.object(download, "monotonic", side_effect=[0, 0, 60, 120])
    sleep = mocker.patch.object(download, "sleep")
    with pytest.raises(SystemExit, match="Registry download failed"):
        download._prepare(url, tmp_path, "false")
    sleep.assert_not_called()
    assert requests == ["/manifest-dev.yaml"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("status", "retry_after", "seconds"),
    [(404, "2", 2), (429, "Thu, 01 Jan 1970 00:18:40 GMT", 120)],
)
def test_terminal_http_error_logs_only_validated_headers(
    status: int,
    retry_after: str,
    seconds: int,
    release: Release,
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url, responses, requests = release
    headers = {
        "Retry-After": retry_after,
        "X-RateLimit-Remaining": "5",
        "X-RateLimit-Reset": "1005",
        "X-Other": "private-header",
    }
    responses.append((status, headers, b"private-body"))
    sleep = mocker.patch.object(download, "sleep")
    with pytest.raises(SystemExit, match="Registry download failed"):
        download._prepare(url, tmp_path, "false")
    sleep.assert_not_called()
    assert requests == ["/manifest-dev.yaml"]
    log = capsys.readouterr().err
    assert f"retry-after={seconds}" in log
    assert "remaining=5" in log
    assert "reset=1005" in log
    assert "private" not in log


def test_complete_cache_hit_skips_curl(tmp_path: Path, mocker: MockerFixture) -> None:
    for name in ("manifest-dev.yaml", "registry-dev.yaml"):
        (tmp_path / name).write_bytes(b"cached")
    run = mocker.patch("subprocess.run")
    mocker.patch.object(
        sys, "argv", ["download", "https://example.invalid", str(tmp_path), "true"]
    )
    runpy.run_path(download.__file__, run_name="__main__")
    run.assert_not_called()


def test_transient_errors_stop_after_three_retries(
    release: Release,
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url, responses, requests = release
    responses.extend((code, {}, b"error") for code in (500, 502, 503))
    headers = {
        "Retry-After": "9",
        "X-RateLimit-Remaining": "private-remaining",
        "X-RateLimit-Reset": "private-reset",
    }
    responses.append((504, headers, b"private-body"))
    sleep = mocker.patch.object(download, "sleep")
    with pytest.raises(SystemExit):
        download._prepare(url, tmp_path, "")
    assert requests == ["/manifest-dev.yaml"] * 4
    log = capsys.readouterr().err
    assert "retry-after=9" in log
    assert "private" not in log
    assert sleep.call_args_list == [mocker.call(1), mocker.call(2), mocker.call(4)]


def test_incomplete_response_is_not_cached(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    run = mocker.patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess("curl", 18, b"200 {}"),
    )
    with pytest.raises(SystemExit):
        download._prepare("https://example.invalid", tmp_path, "false")
    run.assert_called_once()
    assert not list(tmp_path.iterdir())


def test_transfer_and_sleep_share_the_deadline(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    mocker.patch.object(download, "monotonic", side_effect=[0, 0, 80, 81])
    sleep = mocker.patch.object(download, "sleep")
    run = mocker.patch(
        "subprocess.run",
        side_effect=[
            subprocess.CompletedProcess("curl", 28, b"000 {}"),
            subprocess.TimeoutExpired("curl", 39),
        ],
    )
    with pytest.raises(SystemExit):
        download._download("https://example.invalid", tmp_path / "download")
    assert [call.kwargs["timeout"] for call in run.call_args_list] == [120, 39]
    sleep.assert_called_once_with(1)


def test_no_transfer_after_sleep_exhausts_budget(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    mocker.patch.object(download, "monotonic", side_effect=[0, 0, 118, 120])
    mocker.patch.object(download, "sleep")
    run = mocker.patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess("curl", 28, b"000 {}"),
    )
    with pytest.raises(SystemExit):
        download._download("https://example.invalid", tmp_path / "download")
    run.assert_called_once()
