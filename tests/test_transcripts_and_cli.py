"""PLAT-4877: text transcripts over real HTTP, and the CLI's transcribe and stems commands."""

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from audiopod import AsyncClient, Client, cli

SRT = "1\n00:00:00,000 --> 00:00:01,000\nCafé\n"


class _Transcripts(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server API)
        fmt = parse_qs(urlsplit(self.path).query)["format"][0]
        ctype, body = (
            ("text/srt", SRT) if fmt == "srt" else ("application/json", '{"segments": []}')
        )
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *_args):
        pass


@pytest.fixture
def base_url():
    server = HTTPServer(("127.0.0.1", 0), _Transcripts)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_get_transcript_returns_text_or_json(base_url):
    client = Client(api_key="ap_test", base_url=base_url)
    assert client.transcription.get_transcript(1, format="srt") == SRT
    assert client.transcription.get_transcript(1) == {"segments": []}


def test_async_get_transcript_returns_text(base_url):
    async def run():
        async with AsyncClient(api_key="ap_test", base_url=base_url) as client:
            return await client.transcription.get_transcript(1, format="srt")

    assert asyncio.run(run()) == SRT


@pytest.fixture
def calls(monkeypatch):
    made = []

    def request(self, method, endpoint, **kwargs):
        made.append((method, endpoint, kwargs))
        if endpoint.endswith("/transcript"):
            return SRT
        return {"id": 1, "job_id": 1, "status": "COMPLETED"}

    monkeypatch.setattr(Client, "request", request)
    return made


def test_list_jobs_sends_offset(calls):
    Client(api_key="ap_test").transcription.list_jobs(skip=10, limit=5)
    assert calls[0][2]["params"] == {"offset": 10, "limit": 5}


def test_cli_transcribe_file_writes_the_requested_format(calls, tmp_path):
    source, out = tmp_path / "a.mp3", tmp_path / "a.srt"
    source.write_bytes(b"x")
    cli.main(
        ["--api-key", "ap_test", "transcribe", str(source), "--diarize"]
        + ["--format", "srt", "--out", str(out)]
    )
    assert calls[0][1] == "/api/v1/transcription/transcribe-upload"
    assert calls[0][2]["data"] == {"enable_speaker_diarization": True}
    assert calls[-1][2]["params"] == {"format": "srt"}
    assert out.read_text(encoding="utf-8") == SRT


def test_cli_stems_url_sends_the_api_mode(calls):
    cli.main(["--api-key", "ap_test", "stems", "https://example.com/a.mp3", "--mode", "sixteen"])
    assert calls[0][1] == "/api/v1/stem-extraction/api/extract"
    assert calls[0][2]["data"] == {"mode": "mastering", "url": "https://example.com/a.mp3"}
