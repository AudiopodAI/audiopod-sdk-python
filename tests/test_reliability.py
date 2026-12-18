"""
Request reliability (PLAT-4805): connect/read timeouts, an Idempotency-Key on
every POST reused across retries, retries only where a resend is safe, and
polling that honours ``poll_after_seconds`` and survives a lost poll. Also the
speaker wait route (PLAT-4692) and the deprecated translation/video services.

The HTTP session is faked at ``session.request`` (sync) or ``_send`` (async);
sleeps are patched out.
"""

import asyncio
import time
import uuid

import pytest
import requests

from audiopod import _http
from audiopod.client import AsyncClient, Client
from audiopod.exceptions import APIError, AudioPodError
from audiopod.services.music import MusicService
from audiopod.services.speaker import SpeakerService


@pytest.fixture
def sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(time, "sleep", slept.append)

    async def _fast_sleep(s):
        slept.append(s)

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    return slept


class _Resp:
    headers: dict = {}

    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {"job": {"id": 7}}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)

    def json(self):
        return self._body


def _client(monkeypatch, *outcomes):
    """A sync Client whose session returns (or raises) ``outcomes`` in order."""
    client = Client(api_key="ap_test")
    calls = []
    queue = list(outcomes)

    def _fake(**kwargs):
        calls.append(kwargs)
        out = queue.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr(client.session, "request", _fake)
    return client, calls


def test_timeouts_split_connect_and_read(monkeypatch, sleeps):
    client, calls = _client(monkeypatch, _Resp())
    client.request("GET", "/api/v1/music/jobs/1/status")
    assert calls[0]["timeout"] == (10, 30)


def test_post_key_generated_and_reused_across_retries(monkeypatch, sleeps):
    client, calls = _client(
        monkeypatch, requests.ConnectionError("reset"), _Resp(503), _Resp()
    )
    client.music.instrumental(prompt="ambient")
    keys = {c["headers"]["Idempotency-Key"] for c in calls}
    assert len(calls) == 3 and len(keys) == 1
    uuid.UUID(keys.pop())
    assert len(sleeps) == 2


def test_new_call_gets_a_new_key(monkeypatch, sleeps):
    client, calls = _client(monkeypatch, _Resp(), _Resp())
    client.music.instrumental(prompt="a")
    client.music.instrumental(prompt="b")
    assert calls[0]["headers"]["Idempotency-Key"] != calls[1]["headers"]["Idempotency-Key"]


def test_caller_supplied_key_is_used(monkeypatch, sleeps):
    client, calls = _client(monkeypatch, _Resp(504), _Resp())
    client.music.instrumental(prompt="ambient", idempotency_key="my-key")
    assert [c["headers"]["Idempotency-Key"] for c in calls] == ["my-key", "my-key"]


def test_post_to_route_without_dedupe_is_not_retried(monkeypatch, sleeps):
    client, calls = _client(monkeypatch, _Resp(503), _Resp())
    with pytest.raises(APIError) as err:
        client.request("POST", "/api/v1/denoiser/denoise", json_data={})
    assert err.value.status_code == 503
    assert len(calls) == 1
    assert calls[0]["headers"]["Idempotency-Key"]  # still sent


def test_post_read_timeout_without_dedupe_is_not_retried(monkeypatch, sleeps):
    client, calls = _client(monkeypatch, requests.ReadTimeout("slow"), _Resp())
    with pytest.raises(requests.ReadTimeout):
        client.request("POST", "/api/v1/stem-extraction/extract", json_data={})
    assert len(calls) == 1


def test_get_retried_on_timeout_then_gives_up(monkeypatch, sleeps):
    client, calls = _client(monkeypatch, *[requests.ReadTimeout("slow")] * 3)
    with pytest.raises(requests.ReadTimeout):
        client.request("GET", "/api/v1/transcription/jobs/1")
    assert len(calls) == 3


def test_4xx_never_retried(monkeypatch, sleeps):
    client, calls = _client(monkeypatch, _Resp(422, {"detail": "bad"}), _Resp())
    with pytest.raises(APIError):
        client.request("GET", "/api/v1/music/jobs/1/status")
    assert len(calls) == 1


def test_max_retries_zero_disables_retries(monkeypatch, sleeps):
    client = Client(api_key="ap_test", max_retries=0)
    calls = []

    def _fake(**kwargs):
        calls.append(kwargs)
        return _Resp(503)

    monkeypatch.setattr(client.session, "request", _fake)
    with pytest.raises(APIError):
        client.request("GET", "/api/v1/music/jobs/1/status")
    assert len(calls) == 1


def test_retry_rewinds_upload(monkeypatch, sleeps, tmp_path):
    path = tmp_path / "a.mp3"
    path.write_bytes(b"abc")
    client = Client(api_key="ap_test")
    seen = []

    def _fake(**kwargs):
        seen.append(kwargs["files"]["file"][1].read())
        return _Resp(503) if len(seen) == 1 else _Resp()

    monkeypatch.setattr(client.session, "request", _fake)
    with open(path, "rb") as fh:
        client.request("POST", "/api/v1/music/cover", files={"file": ("a.mp3", fh)})
    assert seen == [b"abc", b"abc"]


# --- async transport --------------------------------------------------------


class _AsyncResp:
    def __init__(self, status):
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def test_async_post_key_reused_across_retries(monkeypatch, sleeps):
    client = AsyncClient(api_key="ap_test")
    sent = []

    def _send(method, url, data, json_data, files, params, headers):
        sent.append(headers)
        return _AsyncResp(502 if len(sent) == 1 else 200)

    async def _ok(_resp):
        return {"job_id": 1}

    monkeypatch.setattr(client, "_send", _send)
    monkeypatch.setattr(client, "_handle_async_response", _ok)
    asyncio.run(client.request("POST", "/api/v1/music/v3/plan", json_data={}))
    assert len(sent) == 2
    assert sent[0]["Idempotency-Key"] == sent[1]["Idempotency-Key"]


def test_async_post_without_dedupe_not_retried(monkeypatch, sleeps):
    client = AsyncClient(api_key="ap_test")
    sent = []

    def _send(*args):
        sent.append(args)
        return _AsyncResp(503)

    async def _err(_resp):
        raise APIError("API error", status_code=503)

    monkeypatch.setattr(client, "_send", _send)
    monkeypatch.setattr(client, "_handle_async_response", _err)
    with pytest.raises(APIError):
        asyncio.run(client.request("POST", "/api/v1/denoiser/denoise", json_data={}))
    assert len(sent) == 1


# --- polling ----------------------------------------------------------------


class _FakeClient:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def request(self, method, endpoint, **kwargs):
        self.calls.append((method, endpoint))
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def test_music_wait_polls_returned_id_and_honours_poll_after(sleeps):
    client = _FakeClient(
        {"job": {"id": 42}},
        {"status": "PROCESSING", "poll_after_seconds": 12},
        {"status": "PROCESSING", "poll_after_seconds": None},
        {"status": "COMPLETED", "id": 42},
    )
    job = MusicService(client).instrumental(prompt="x", wait_for_completion=True)
    assert job["status"] == "COMPLETED"
    assert client.calls[1:] == [("GET", "/api/v1/music/jobs/42/status")] * 3
    assert sleeps == [12, 5]


def test_music_wait_survives_transient_poll_error(sleeps):
    client = _FakeClient(
        {"job": {"id": 42}},
        APIError("API error", status_code=503),
        requests.ConnectionError("reset"),
        {"status": "COMPLETED", "id": 42},
    )
    job = MusicService(client).instrumental(prompt="x", wait_for_completion=True)
    assert job["status"] == "COMPLETED"


def test_music_wait_still_raises_real_errors(sleeps):
    client = _FakeClient({"job": {"id": 42}}, APIError("gone", status_code=404))
    with pytest.raises(APIError):
        MusicService(client).instrumental(prompt="x", wait_for_completion=True)


def test_v3_wait_honours_poll_after_and_survives_blip(sleeps):
    client = _FakeClient(
        {"job_id": 9, "status": "PENDING"},
        requests.Timeout("slow"),
        {"job_id": 9, "status": "PROCESSING", "poll_after_seconds": 8},
        {"job_id": 9, "status": "COMPLETED"},
    )
    job = MusicService(client).generate_v3(style="pop", wait_for_completion=True)
    assert job["status"] == "COMPLETED"
    assert sleeps == [5, 8]


def test_speaker_wait_polls_speaker_route(sleeps):
    """PLAT-4692: it polled /api/v1/jobs/{id}, which the API does not serve."""
    client = _FakeClient({"id": 3}, {"status": "COMPLETED", "id": 3})
    SpeakerService(client).extract(url="https://x/a.mp3", wait_for_completion=True)
    assert client.calls[1] == ("GET", "/api/v1/speaker/jobs/3")


def test_poll_delay_ignores_bad_hints():
    assert _http.poll_delay({"poll_after_seconds": 0}, 5) == 5
    assert _http.poll_delay({"poll_after_seconds": True}, 5) == 5
    assert _http.poll_delay({"poll_after_seconds": "3"}, 5) == 5
    assert _http.poll_delay(None, 5) == 5


@pytest.mark.parametrize("service", ["translation", "video"])
def test_unserved_services_raise_clearly(service):
    client = Client(api_key="ap_test")
    method = "translate" if service == "translation" else "create_karaoke"
    with pytest.raises(AudioPodError, match="deprecated"):
        getattr(getattr(client, service), method)("x")


def test_speaker_extract_failure_raises_the_server_reason(monkeypatch, sleeps):
    failed = {"id": 9, "status": "FAILED", "error": "No speakers detected"}
    client, calls = _client(monkeypatch, _Resp(body={"id": 9}), _Resp(body=failed))
    with pytest.raises(Exception, match="No speakers detected"):
        client.speaker.extract(url="https://example.com/a.mp3", wait_for_completion=True)
    assert calls[1]["url"].endswith("/api/v1/speaker/jobs/9")
