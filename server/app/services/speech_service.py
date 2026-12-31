"""Client for an optional shared speech-to-text service on the same private network (SPEECH_SERVICE_URL).

`POST /transcribe` takes one JSON line, a newline and the WAV bytes, and answers `{"text", "seconds"}`;
an empty text means that no words were heard. `POST /warm` asks it to load its model. Any other answer, or none in
time (or a language it cannot do), raises SpeechServiceUnavailable and the caller uses its own model.

`context` is text from the open chat. It goes to this service only, and never into a log or an exception.
"""
import asyncio
import json
from typing import Optional, Sequence

import httpx

from app.models import TranscriptionResponse

CONNECT_TIMEOUT_SECONDS = 2.0
WARM_TIMEOUT_SECONDS = 4.0
# The phone sends about 4,000 characters; more than this is not from our app.
MAX_CONTEXT_BYTES = 32 * 1024
MAX_CONTEXT_TEXTS = 100


class SpeechServiceUnavailable(RuntimeError):
    """The service gave no usable answer. The message names the kind of failure only."""


class SpeechServiceClient:
    def __init__(self, base_url: str, timeout_seconds: float) -> None:
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds

    async def transcribe(self, wav_bytes: bytes, language: Optional[str], context: Sequence[str]) -> TranscriptionResponse:
        """The service's text, which is empty when no words were heard."""
        line: dict[str, object] = {"language": language or "auto", "deadline": max(1, self.timeout_seconds)}
        if context:
            line["context"] = list(context)
        body = json.dumps(line).encode("utf-8") + b"\n" + wav_bytes
        response = await self._post("/transcribe", self.timeout_seconds, body, {"Content-Type": "audio/wav"})
        if response.status_code != 200:
            raise SpeechServiceUnavailable(f"status {response.status_code}")
        try:
            payload = json.loads(response.content)
        except ValueError:
            payload = None
        text = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(text, str):
            raise SpeechServiceUnavailable("unreadable answer")
        heard_language, seconds = payload.get("language"), payload.get("seconds")
        if language and text.strip() and isinstance(heard_language, str) and heard_language != language:
            raise SpeechServiceUnavailable("wrong language")
        return TranscriptionResponse(
            text=text.strip(),
            language=heard_language if isinstance(heard_language, str) else language,
            duration_seconds=seconds if isinstance(seconds, (int, float)) else None,
        )

    async def warm(self) -> None:
        response = await self._post("/warm", WARM_TIMEOUT_SECONDS)
        if response.status_code not in (200, 202):
            raise SpeechServiceUnavailable(f"status {response.status_code}")

    async def _post(self, path: str, timeout: float, body: bytes = b"", headers: Optional[dict[str, str]] = None) -> httpx.Response:
        # wait_for bounds the whole exchange (httpx's own limits are per read); cancelling closes the connection,
        # which tells the service to stop working on this recording. No proxy: the service is on our own network.
        limits = httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT_SECONDS, timeout))
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=limits) as client:
                return await asyncio.wait_for(client.post(self.base_url + path, content=body, headers=headers), timeout)
        except (httpx.HTTPError, asyncio.TimeoutError, OSError) as exc:
            raise SpeechServiceUnavailable(exc.__class__.__name__) from None


def parse_context(raw: bytes) -> list[str]:
    """The phone's `{"texts": [...]}`, nearest first; anything unexpected gives no context rather than an error."""
    if len(raw) > MAX_CONTEXT_BYTES:
        return []
    try:
        payload = json.loads(raw)
    except ValueError:
        return []
    texts = payload.get("texts") if isinstance(payload, dict) else None
    if not isinstance(texts, list):
        return []
    # A cut emoji can arrive as half a character, which cannot be written as UTF-8.
    usable = [text.encode("utf-8", "replace").decode("utf-8") for text in texts if isinstance(text, str) and text.strip()]
    return usable[:MAX_CONTEXT_TEXTS]
