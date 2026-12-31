"""The optional shared speech service (SPEECH_SERVICE_URL): used first, with the local model as the fallback.

The service is played by a real HTTP server on a free port, so connection errors, timeouts and hang-ups are real.
All chats here are made up.
"""
import asyncio
import json
import logging
import socket
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

import app.services.transcription as transcription_module
from app.config import Settings
from app.dependencies import get_transcription_service
from app.main import create_app
from app.models import TranscriptionResponse
from app.services.secure_auth import AUTH_AAD, REQUEST_AAD, RESPONSE_AAD, decrypt_payload, encrypt_payload
from app.services.speech_service import MAX_CONTEXT_BYTES, parse_context
from app.services.transcription import TranscriptionServiceError, WhisperTranscriptionService
from test_transcription import make_tiny_wav

SECRET = "shared-secret"
REPO_ROOT = Path(__file__).resolve().parents[2]
CONTEXT = ["Priyanka: is the Zephyrine kiosk open?", "Kampong Lantern Club", "Priyanka"]
LOCAL = TranscriptionResponse(text="from local")


class StandIn:
    """The shared service as its README describes it: one JSON line, then the sound."""

    def __init__(self):
        self.status, self.answer, self.delay, self.raw_answer = 200, {"text": "from shared", "seconds": 0.5}, 0.0, None
        self.warm_status = 202
        self.requests, self.hung_up = [], 0

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *_exc):
        self.server.close()

    async def _serve(self, reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            method, path, _ = head.split("\r\n")[0].split(" ")
            headers = dict(line.lower().split(": ", 1) for line in head.split("\r\n")[1:] if line)
            body = await reader.readexactly(int(headers.get("content-length", 0)))
            self.requests.append((method, path, headers, body))
            status = self.warm_status if path == "/warm" else self.status
            if path != "/warm" and self.delay:
                gone = asyncio.ensure_future(reader.read(1))
                done, _ = await asyncio.wait({gone}, timeout=self.delay)
                if done:
                    self.hung_up += 1
                    return
                gone.cancel()
            answer = self.raw_answer if self.raw_answer is not None else json.dumps(self.answer).encode()
            writer.write(f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {len(answer)}\r\nConnection: close\r\n\r\n".encode() + answer)
            await writer.drain()
        finally:
            writer.close()

    def transcribed(self):
        """[(the JSON line, the sound)] of every /transcribe request."""
        found = []
        for _method, path, headers, body in self.requests:
            if path == "/transcribe":
                assert headers["content-type"] == "audio/wav"
                line, sound = body.split(b"\n", 1)
                found.append((json.loads(line), sound))
        return found


def make_settings(url=None, **extra):
    return Settings(_env_file=None, TELEGLANCE_SHARED_SECRET=SECRET, BACKEND_CORS_ORIGINS=[], SPEECH_SERVICE_URL=url, **extra)


def local_model(service, answer=LOCAL):
    return patch.object(service, "_transcribe_blocking", return_value=answer)


def closed_port_url():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


async def until(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        await asyncio.sleep(0.01)


# --- the setting ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "  "])
def test_no_address_means_no_shared_service(value):
    assert make_settings(value).speech_service_url is None


def test_the_address_is_tidied():
    assert make_settings(" http://speech:8080/ ").speech_service_url == "http://speech:8080"


@pytest.mark.parametrize("value", ["speech:8080", "ftp://speech", "http://", "http://user:pw@speech:8080", "http://speech:8080/?a=b"])
def test_a_wrong_address_is_refused_at_startup(value):
    with pytest.raises(ValueError, match="SPEECH_SERVICE_URL"):
        make_settings(value)


# --- with and without -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_without_the_setting_only_the_local_model_is_used():
    service = WhisperTranscriptionService(make_settings())
    with local_model(service) as local, patch.object(transcription_module, "SpeechServiceClient", side_effect=AssertionError("must not be made")):
        assert (await service.transcribe_wav(make_tiny_wav(), "en", CONTEXT)).text == "from local"
        await service.warm()
    local.assert_called_once()


@pytest.mark.asyncio
async def test_the_shared_service_gets_sound_language_and_context():
    async with StandIn() as shared:
        service = WhisperTranscriptionService(make_settings(shared.url))
        wav = make_tiny_wav()
        with patch.object(service, "_load_model", side_effect=AssertionError("the local model must stay unloaded")):
            result = await service.transcribe_wav(wav, "en", CONTEXT)
        [(line, sound)] = shared.transcribed()
    assert result == TranscriptionResponse(text="from shared", language="en", duration_seconds=0.5)
    assert sound == wav
    assert line["context"] == CONTEXT and line["language"] == "en" and 0 < line["deadline"] <= 15


@pytest.mark.asyncio
async def test_without_context_or_language_the_service_is_told_to_detect():
    async with StandIn() as shared:
        await WhisperTranscriptionService(make_settings(shared.url)).transcribe_wav(make_tiny_wav())
        [(line, _sound)] = shared.transcribed()
    assert "context" not in line and line["language"] == "auto"


# --- away, busy, slow, broken ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 415, 422, 500, 503, 504, 302])
async def test_any_refusal_falls_back_to_the_local_model(status):
    async with StandIn() as shared:
        shared.status, shared.answer = status, {"error": "x", "message": "x"}
        service = WhisperTranscriptionService(make_settings(shared.url))
        with local_model(service) as local:
            assert (await service.transcribe_wav(make_tiny_wav(), "en", CONTEXT)).text == "from local"
    # The local model gets the sound and the language; context is never handed to it.
    assert len(local.call_args.args[0]) == 8000 and local.call_args.args[1:] == ("en",)


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [b"not json", b"[]", b"{}", b'{"text": 5}', b"\xff\xfe"])
async def test_an_unreadable_answer_falls_back(raw):
    async with StandIn() as shared:
        shared.raw_answer = raw
        service = WhisperTranscriptionService(make_settings(shared.url))
        with local_model(service):
            assert (await service.transcribe_wav(make_tiny_wav())).text == "from local"


@pytest.mark.asyncio
async def test_an_absent_service_falls_back_at_once():
    service = WhisperTranscriptionService(make_settings(closed_port_url()))
    started = time.monotonic()
    with local_model(service):
        assert (await service.transcribe_wav(make_tiny_wav())).text == "from local"
    assert time.monotonic() - started < 1.5


@pytest.mark.asyncio
async def test_a_slow_service_is_given_up_in_time_and_hung_up_on():
    async with StandIn() as shared:
        shared.delay = 5
        service = WhisperTranscriptionService(make_settings(shared.url, SPEECH_SERVICE_TIMEOUT_SECONDS=1))
        started = time.monotonic()
        with local_model(service):
            assert (await service.transcribe_wav(make_tiny_wav())).text == "from local"
        assert time.monotonic() - started < 2.5
        await until(lambda: shared.hung_up == 1)


@pytest.mark.asyncio
async def test_waiting_for_a_slot_and_for_the_service_leaves_time_for_the_local_model():
    settings = make_settings("http://speech:8080", SPEECH_SERVICE_TIMEOUT_SECONDS=500)
    worst = transcription_module.SHARED_QUEUE_WAIT_SECONDS + settings.speech_service_timeout_seconds
    assert worst + transcription_module.LOCAL_RESERVE_SECONDS <= 60


@pytest.mark.asyncio
async def test_groq_is_not_used_next_to_the_shared_service():
    service = WhisperTranscriptionService(make_settings(closed_port_url(), GROQ_API_KEY="key"))
    with local_model(service), patch.object(service, "_transcribe_groq", side_effect=AssertionError("sound must not leave")):
        assert (await service.transcribe_wav(make_tiny_wav(), "en", CONTEXT)).text == "from local"


@pytest.mark.asyncio
async def test_groq_alone_never_sees_context():
    service = WhisperTranscriptionService(make_settings(GROQ_API_KEY="key"))
    sent = []

    def fake_urlopen(request, timeout):
        sent.append(request.data)
        raise OSError("offline")

    with local_model(service), patch.object(transcription_module.urllib.request, "urlopen", fake_urlopen):
        await service.transcribe_wav(make_tiny_wav(), "en", CONTEXT)
    assert len(sent) == 1
    assert b"Zephyrine" not in sent[0] and b"Lantern" not in sent[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,answer", [
    (400, {"error": "wrong_language"}),
    (200, {"text": "a guess in English", "language": "en"}),  # it ignored the language it was asked for
])
async def test_a_language_the_service_cannot_do_goes_to_the_local_model(status, answer):
    async with StandIn() as shared:
        shared.status, shared.answer = status, answer
        service = WhisperTranscriptionService(make_settings(shared.url))
        with local_model(service) as local:
            assert (await service.transcribe_wav(make_tiny_wav(), "de", CONTEXT)).text == "from local"
        assert shared.transcribed()[0][0]["language"] == "de"
    assert local.call_args.args[1] == "de"


@pytest.mark.asyncio
async def test_another_language_that_the_service_can_do_stays_there():
    async with StandIn() as shared:
        shared.answer = {"text": "Guten Tag", "language": "de"}
        service = WhisperTranscriptionService(make_settings(shared.url))
        with local_model(service) as local:
            assert (await service.transcribe_wav(make_tiny_wav(), "de")).text == "Guten Tag"
    local.assert_not_called()


# --- silence, and hints as text -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_silent_recording_is_refused_before_anything_is_sent():
    from test_transcription import wav_with_extra_chunk

    async with StandIn() as shared:
        shared.answer = {"text": "Zephyrine kiosk"}  # what a model fed with hints could make of silence
        service = WhisperTranscriptionService(make_settings(shared.url))
        with pytest.raises(TranscriptionServiceError, match="silent"):
            await service.transcribe_wav(wav_with_extra_chunk(b"\x00\x00" * 8000, b"abcd"), "en", CONTEXT)
        assert shared.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["", "  "])
async def test_nothing_heard_is_an_answer_and_not_a_reason_to_fall_back(text):
    async with StandIn() as shared:
        shared.answer = {"text": text}
        service = WhisperTranscriptionService(make_settings(shared.url))
        with local_model(service) as local, pytest.raises(TranscriptionServiceError, match="no speech") as caught:
            await service.transcribe_wav(make_tiny_wav(), "en", CONTEXT)
    local.assert_not_called()
    assert "Zephyrine" not in str(caught.value)


# --- the local model's memory ---------------------------------------------------------------------------


async def run_lifespan(app):
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.05)


@pytest.mark.asyncio
@pytest.mark.parametrize("url,loads", [(None, 1), ("http://127.0.0.1:9", 0)])
async def test_the_local_model_is_loaded_at_startup_only_without_the_shared_service(url, loads, monkeypatch):
    import app.main as main_module

    settings = make_settings(url)
    service = WhisperTranscriptionService(settings)
    monkeypatch.setattr(main_module, "get_transcription_service", lambda: service)
    with patch.object(service, "_load_model") as load:
        await run_lifespan(create_app(settings))
    assert load.call_count == loads


@pytest.mark.asyncio
async def test_warm_passes_on_and_leaves_the_local_model_alone():
    async with StandIn() as shared:
        service = WhisperTranscriptionService(make_settings(shared.url))
        with patch.object(service, "_load_model") as load:
            await service.warm()
        assert [(method, path) for method, path, _h, _b in shared.requests] == [("POST", "/warm")]
    load.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("away", [True, False])
async def test_warm_loads_the_local_model_when_the_service_cannot_help(away):
    async with StandIn() as shared:
        shared.warm_status = 503
        service = WhisperTranscriptionService(make_settings(closed_port_url() if away else shared.url))
        with patch.object(service, "_load_model") as load:
            await service.warm()
    load.assert_called_once()


@pytest.mark.asyncio
async def test_the_fallback_model_is_dropped_again_after_idle_time(monkeypatch):
    monkeypatch.setattr(transcription_module, "LOCAL_IDLE_SECONDS", 0.05)
    service = WhisperTranscriptionService(make_settings(closed_port_url()))

    def blocking(_audio, _language):
        service._model = object()
        return LOCAL

    with patch.object(service, "_transcribe_blocking", side_effect=blocking):
        await service.transcribe_wav(make_tiny_wav())
    assert service._model is not None
    await until(lambda: service._model is None)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_dropping_the_model_gives_its_memory_back_to_the_machine():
    # Many small blocks with one kept at the end: freed, but held by the C library until it is told to let go.
    script = '''
import ctypes, sys
sys.path.insert(0, "server")
from app.config import Settings
from app.services.transcription import WhisperTranscriptionService
def resident():
    return int(open("/proc/self/statm").read().split()[1]) * 4096 // 1_000_000
service = WhisperTranscriptionService(Settings(_env_file=None, SPEECH_SERVICE_URL="http://127.0.0.1:9"))
libc = ctypes.CDLL(None)
libc.malloc.restype, libc.free.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
class Model:
    def __init__(self):
        self.blocks = [libc.malloc(100_000) for _ in range(2000)]
        for block in self.blocks:
            ctypes.memset(block, 1, 100_000)
        self.last = libc.malloc(100_000)
    def __del__(self):
        for block in self.blocks:
            libc.free(block)
before = resident()
service._model = Model()
loaded = resident()
service._drop_model()
print(before, loaded, resident())
'''
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True, cwd=REPO_ROOT)
    before, loaded, after = map(int, out.stdout.split())
    assert loaded - before > 150
    assert after - before < 50


@pytest.mark.asyncio
async def test_the_local_model_stays_loaded_without_the_shared_service(monkeypatch):
    monkeypatch.setattr(transcription_module, "LOCAL_IDLE_SECONDS", 0.01)
    service = WhisperTranscriptionService(make_settings())
    service._model = object()
    with local_model(service):
        await service.transcribe_wav(make_tiny_wav())
    await asyncio.sleep(0.1)
    assert service._model is not None


# --- /api/transcribe and /api/transcribe/warm -----------------------------------------------------------


def auth_header(session="session-string"):
    payload = {"apiId": "12345", "apiHash": "abc", "session": session, "ts": int(time.time())}
    return encrypt_payload(json.dumps(payload).encode(), SECRET)


def seal(context, aad=REQUEST_AAD, secret=SECRET):
    return encrypt_payload(json.dumps({"texts": context}).encode(), secret, aad)


class Phone:
    def __init__(self, settings):
        self.service = WhisperTranscriptionService(settings)
        app = create_app(settings)
        app.dependency_overrides[get_transcription_service] = lambda: self.service
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def speak(self, proto="2", **fields):
        headers = {"X-TeleGlance-Auth": auth_header()}
        if proto:
            headers["X-TeleGlance-Proto"] = proto
        response = await self.client.post("/api/transcribe", headers=headers, data=fields, files={"audio": ("reply.wav", make_tiny_wav(), "audio/wav")})
        return response, json.loads(decrypt_payload(response.json()["encryptedPayload"], SECRET, RESPONSE_AAD if proto else AUTH_AAD))


@pytest.mark.asyncio
async def test_the_phones_sealed_context_reaches_the_service_and_no_log(caplog):
    caplog.set_level(logging.DEBUG)
    async with StandIn() as shared:
        phone = Phone(make_settings(shared.url))
        response, body = await phone.speak(language="en", context=seal(CONTEXT))
        [(line, _sound)] = shared.transcribed()
        shared.status = 500
        with local_model(phone.service):
            await phone.speak(language="en", context=seal(CONTEXT))
    assert response.status_code == 200 and body["text"] == "from shared"
    assert line["context"] == CONTEXT
    for private in ["Zephyrine", "Lantern", "Priyanka", "from shared", "from local"]:
        assert private not in caplog.text
        assert not any(private in str(record.__dict__) for record in caplog.records)


@pytest.mark.asyncio
async def test_an_old_phone_without_context_still_works():
    async with StandIn() as shared:
        response, body = await Phone(make_settings(shared.url)).speak(proto=None, language="en")
        [(line, _sound)] = shared.transcribed()
    assert response.status_code == 200 and body["text"] == "from shared" and "context" not in line


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    json.dumps({"texts": ["Zephyrine in the clear"]}),
    seal(["Zephyrine"], aad=RESPONSE_AAD),
    seal(["Zephyrine"], secret="another-secret-entirely"),
    "v1.x.y",
    "é",
])
async def test_context_that_is_not_sealed_for_a_request_is_dropped_but_the_reply_works(bad, caplog):
    caplog.set_level(logging.DEBUG)
    async with StandIn() as shared:
        response, body = await Phone(make_settings(shared.url)).speak(context=bad)
        [(line, _sound)] = shared.transcribed()
    assert response.status_code == 200 and body["text"] == "from shared" and "context" not in line
    assert "Zephyrine" not in caplog.text


@pytest.mark.asyncio
async def test_context_is_not_even_opened_without_the_shared_service():
    import app.main as main_module

    phone = Phone(make_settings())
    with local_model(phone.service), patch.object(main_module, "parse_context", side_effect=AssertionError("not needed")):
        response, body = await phone.speak(context=seal(CONTEXT))
    assert response.status_code == 200 and body["text"] == "from local"


@pytest.mark.parametrize("payload,expected", [
    ({"texts": ["a", "", "  ", "b"]}, ["a", "b"]),
    ({"texts": ["a", 5, None, {"x": 1}, "b"]}, ["a", "b"]),
    ({"texts": "a"}, []),
    ({"other": []}, []),
    (["a"], []),
    ({"texts": [f"t{i}" for i in range(200)]}, [f"t{i}" for i in range(100)]),
    ({"texts": ["x" * (MAX_CONTEXT_BYTES + 1)]}, []),
    ({"texts": ["half \ud83d"]}, ["half ?"]),
])
def test_context_is_bounded_and_only_texts(payload, expected):
    assert parse_context(json.dumps(payload).encode()) == expected


@pytest.mark.asyncio
async def test_warm_answers_at_once_even_when_the_service_is_slow():
    phone = Phone(make_settings("http://127.0.0.1:9"))
    release = asyncio.Event()

    async def slow_warm():
        await release.wait()

    with patch.object(phone.service, "warm", side_effect=slow_warm) as warm:
        for _ in range(3):
            response = await asyncio.wait_for(
                phone.client.post("/api/transcribe/warm", headers={"X-TeleGlance-Auth": auth_header()}), 1)
            assert response.status_code == 200
        release.set()
        await asyncio.sleep(0)
    assert warm.call_count == 1  # one at a time, however often recording begins


@pytest.mark.asyncio
async def test_warm_needs_the_shared_secret_like_everything_else():
    async with StandIn() as shared:
        response = await Phone(make_settings(shared.url)).client.post("/api/transcribe/warm")
        assert response.status_code in (400, 401)
        assert shared.requests == []


@pytest.mark.asyncio
async def test_debug_events_never_keep_speech_context():
    phone = Phone(make_settings())
    raw = {"context": {"texts": ["Zephyrine one"]}, "texts": ["Zephyrine two"], "words": ["Zephyrine"], "senders": ["Priyanka"], "bytes": 5}
    body = {"encryptedPayload": encrypt_payload(json.dumps({"source": "web", "raw": raw, "mapped": {"context": "Zephyrine"}}).encode(), SECRET, REQUEST_AAD)}
    headers = {"X-TeleGlance-Proto": "2"}
    await phone.client.post("/api/debug/events", headers={**headers, "X-TeleGlance-Auth": auth_header()}, json=body)
    listed = await phone.client.get("/api/debug/events", headers={**headers, "X-TeleGlance-Auth": auth_header()})
    kept = decrypt_payload(listed.json()["encryptedPayload"], SECRET, RESPONSE_AAD).decode()
    assert "Zephyrine" not in kept and "Priyanka" not in kept
    assert json.loads(kept)[0]["raw"]["bytes"] == 5
