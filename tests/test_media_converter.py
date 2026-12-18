"""PLAT-4877: media_converter.convert posts form fields and waits on its own job route."""

import asyncio

import pytest

from audiopod import AsyncClient, Client
from audiopod.exceptions import ValidationError

CONVERT = "/api/v1/media-converter/convert"
JOB = "/api/v1/media-converter/jobs/5"


def _stub(monkeypatch, client, *responses):
    calls = []
    queue = list(responses)

    def request(method, endpoint, **kwargs):
        calls.append((method, endpoint, kwargs))
        return queue.pop(0)

    async def async_request(method, endpoint, **kwargs):
        return request(method, endpoint, **kwargs)

    is_async = isinstance(client, AsyncClient)
    monkeypatch.setattr(client, "request", async_request if is_async else request)
    return calls


def test_convert_url_sends_only_set_fields_and_waits(monkeypatch):
    client = Client(api_key="ap_test")
    done = {"id": 5, "status": "COMPLETED", "download_url": "https://x/o.mp3"}
    calls = _stub(monkeypatch, client, {"id": 5, "status": "PENDING"}, done)
    assert (
        client.media_converter.convert("mp3", url="https://example.com/a.mov", end_time=30) == done
    )
    assert calls == [
        (
            "POST",
            CONVERT,
            {
                "data": {
                    "output_format": "mp3",
                    "input_url": "https://example.com/a.mov",
                    "end_time": 30,
                },
                "files": None,
            },
        ),
        ("GET", JOB, {}),
    ]


def test_convert_file_uploads_it(monkeypatch, tmp_path):
    source = tmp_path / "a.wav"
    source.write_bytes(b"x")
    client = Client(api_key="ap_test")
    calls = _stub(monkeypatch, client, {"id": 5})
    client.media_converter.convert("mp3", file=str(source), wait_for_completion=False)
    kwargs = calls[0][2]
    assert kwargs["data"] == {"output_format": "mp3"}
    assert kwargs["files"]["file"][0] == "a.wav"


def test_async_convert_waits(monkeypatch):
    async def run():
        async with AsyncClient(api_key="ap_test") as client:
            calls = _stub(monkeypatch, client, {"id": 5}, {"id": 5, "status": "COMPLETED"})
            return await client.media_converter.convert("wav", url="https://e.com/a.mp3"), calls

    job, calls = asyncio.run(run())
    assert job["status"] == "COMPLETED"
    assert [c[:2] for c in calls] == [("POST", CONVERT), ("GET", JOB)]


def test_convert_failure_raises_the_reason(monkeypatch):
    client = Client(api_key="ap_test")
    failed = {"id": 5, "status": "FAILED", "error_message": "Unreadable file"}
    _stub(monkeypatch, client, {"id": 5}, failed)
    with pytest.raises(Exception, match="Unreadable file"):
        client.media_converter.convert("mp3", url="https://example.com/a.mov")


@pytest.mark.parametrize("source", [{}, {"file": "a.wav", "url": "https://e.com/a.wav"}])
def test_convert_needs_exactly_one_source(source):
    with pytest.raises(ValidationError):
        Client(api_key="ap_test").media_converter.convert("mp3", **source)
