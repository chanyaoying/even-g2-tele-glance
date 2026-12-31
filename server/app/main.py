import asyncio
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import logging
import logging.handlers
import os
from queue import SimpleQueue
import time
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.body_limits import AUTH_VALIDATED_STATE_KEY, RequestBodyLimitMiddleware
from app.config import Settings, get_settings
from app.dependencies import (
    ERROR_CODE_HEADER,
    SESSION_EXPIRED_ERROR_HEADERS,
    SWEEP_INTERVAL_SECONDS,
    close_all_telegram_services,
    discard_pending_telegram_service,
    forget_telegram_service,
    get_telegram_service,
    get_transcription_service,
    sweep_telegram_services,
    validate_backend_auth,
)
from app.models import (
    AuthStatus,
    ChatSummary,
    FolderSummary,
    DebugEvent,
    MessageSummary,
    PhotoResponse,
    MarkReadRequest,
    MarkReadResponse,
    PhoneLoginStart,
    PhoneLoginStartRequest,
    PhoneLoginStatus,
    PhoneLoginVerifyRequest,
    SendMessageRequest,
    SendMessageResponse,
    ResyncUpdate,
    TopicSummary,
    TelegramUpdate,
    TranscriptionResponse,
    TypingUpdate,
)
from app.services.audio import pcm16le_to_wav
from app.services.secure_auth import PROTO_HEADER, SecureAuthError, decrypt_payload, encrypt_payload, payload_aads
from app.services.speech_service import parse_context
from app.services.telegram import (
    TelegramRateLimitError,
    TelegramService,
    TelegramServiceError,
    TelegramServiceTimeoutError,
    TelegramSessionExpiredError,
    TelegramUnavailableError,
)
from app.services.transcription import TranscriptionBusyError, TranscriptionServiceError, WhisperTranscriptionService

# Seconds of silence before the update stream sends a keepalive comment; the phone treats ~3x this as dead.
STREAM_KEEPALIVE_SECONDS = 15.0
# Room for the multipart boundary, part headers and the language field around the audio upload itself.
MULTIPART_OVERHEAD_BYTES = 512 * 1024
timing_logger = logging.getLogger("uvicorn.error")


def _debug_file_logger() -> Optional[logging.Logger]:
    """Append every phone debug event to a rotating JSONL file (DEBUG_LOG_PATH; unset or unwritable = off).

    Writes happen on a background thread (QueueHandler/QueueListener) so a slow disk never blocks requests.
    """
    path = os.environ.get("DEBUG_LOG_PATH", "").strip()
    if not path:
        return None
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        return None
    handler.setFormatter(logging.Formatter("%(message)s"))
    global _debug_listener
    _stop_debug_listener()
    queue: "SimpleQueue[logging.LogRecord]" = SimpleQueue()
    _debug_listener = logging.handlers.QueueListener(queue, handler)
    _debug_listener.start()
    logger = logging.getLogger("teleglance.debug-events")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.handlers = [logging.handlers.QueueHandler(queue)]
    return logger


_debug_listener: Optional[logging.handlers.QueueListener] = None


def _stop_debug_listener() -> None:
    """Flush queued debug lines to the file and stop the writer thread."""
    global _debug_listener
    listener, _debug_listener = _debug_listener, None
    if listener is not None:
        listener.stop()
# A debug event's `raw` / `mapped` larger than this (serialised) is replaced by a size marker.
DEBUG_FIELD_MAX_BYTES = 4096
DEBUG_NOTE_MAX_CHARS = 200
# String values under these keys can carry chat names or message text; diagnostics never need them.
_DEBUG_REDACTED_KEYS = {"text", "caption", "title", "body", "content", "transcript", "sender", "username", "firstname", "lastname", "phone", "code", "password", "session"}

# Speech context (text from the open chat) is dropped whole, lists and objects included.
_DEBUG_DROPPED_KEYS = {"context", "texts", "words", "hints", "senders"}


def _redact_debug_value(value: object, depth: int = 0) -> object:
    if depth > 8:
        return "[nested]"
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if lowered in _DEBUG_DROPPED_KEYS and item is not None:
                redacted[key] = "[redacted]"
            elif isinstance(item, str) and (lowered in _DEBUG_REDACTED_KEYS or lowered.endswith("itemname")):
                redacted[key] = f"[redacted {len(item)} chars]"
            else:
                redacted[key] = _redact_debug_value(item, depth + 1)
        return redacted
    if isinstance(value, list):
        return [_redact_debug_value(item, depth + 1) for item in value]
    return value


def _bounded_debug_value(value: object) -> object:
    value = _redact_debug_value(value)
    size = len(json.dumps(value, default=str, separators=(",", ":")))
    if size > DEBUG_FIELD_MAX_BYTES:
        return {"truncated": True, "bytes": size}
    return value


def raise_telegram_http_error(exc: Exception) -> None:
    if isinstance(exc, TelegramSessionExpiredError):
        raise HTTPException(status_code=401, detail=str(exc), headers=SESSION_EXPIRED_ERROR_HEADERS) from exc
    if isinstance(exc, TelegramRateLimitError):
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": str(exc.seconds)}) from exc
    if isinstance(exc, TelegramUnavailableError):
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "5"}) from exc
    if isinstance(exc, (TelegramServiceTimeoutError, TimeoutError)):
        raise HTTPException(status_code=504, detail=str(exc) or "Telegram request timed out. Please retry.") from exc
    raise HTTPException(status_code=400, detail=str(exc)) from exc


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    app_settings = settings or get_settings()
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if app_settings.whisper_preload and not app_settings.speech_service_url:
            # Warm the model in the background so the first recording after a restart is not slow. With a shared
            # speech service the local model is only the fallback and stays out of memory until needed.
            _app.state.preload_task = asyncio.create_task(get_transcription_service().preload())
        sweeper = asyncio.create_task(_sweep_services_forever())
        try:
            yield
        finally:
            sweeper.cancel()
            try:
                await sweeper
            except asyncio.CancelledError:
                pass
            await close_all_telegram_services()
            _stop_debug_listener()

    api = FastAPI(title="TeleGlance Backend", lifespan=lifespan)
    debug_events: deque[dict] = deque(maxlen=100)
    debug_file_logger = _debug_file_logger()
    warm_task: Optional[asyncio.Task] = None

    async def require_app_backend_auth(request: Request) -> None:
        validate_backend_auth(request.headers.get("X-TeleGlance-Auth"), app_settings.teleglance_shared_secret)

    @api.middleware("http")
    async def encrypted_json_payloads(request: Request, call_next):
        shared_secret = app_settings.teleglance_shared_secret
        encrypted_auth = request.headers.get("X-TeleGlance-Auth")
        should_encrypt = bool(shared_secret and encrypted_auth and request.url.path.startswith("/api/"))
        request_aad, response_aad = payload_aads(request.headers.get(PROTO_HEADER))

        if should_encrypt and _requires_encrypted_body(request):
            try:
                raw_body = await request.body()
                if raw_body:
                    envelope = json.loads(raw_body.decode("utf-8"))
                    encrypted_body = envelope.get("encryptedPayload") if isinstance(envelope, dict) else None
                    if not isinstance(encrypted_body, str):
                        return JSONResponse({"detail": "Encrypted JSON request body is required"}, status_code=400)
                    decrypted = decrypt_payload(encrypted_body, shared_secret, request_aad)
                    request = _replace_request_body(request, decrypted)
            except SecureAuthError as exc:
                return JSONResponse({"detail": str(exc)}, status_code=400)  # fixed messages, no internals
            except (json.JSONDecodeError, UnicodeDecodeError):
                return JSONResponse({"detail": "Encrypted JSON request body is required"}, status_code=400)

        started = time.perf_counter()
        response = await call_next(request)
        handled_ms = (time.perf_counter() - started) * 1000
        if request.url.path.startswith("/api/") and request.url.path != "/api/updates":
            # Lets the phone tell server time from network time (readable via Server-Timing / DevTools).
            response.headers["Server-Timing"] = f"app;dur={handled_ms:.0f}"
            # Handler time (Telegram + normalising), excluding wire transfer; shows where a slow load went.
            timing_logger.info("%s %s -> %s in %.0f ms", request.method, request.url.path, response.status_code, handled_ms)
        if not should_encrypt or not _is_json_response(response):
            return response

        body = b""
        async for chunk in response.body_iterator:
            body += chunk
        encrypted = encrypt_payload(body, shared_secret, response_aad)
        headers = dict(response.headers)
        headers.pop("content-length", None)
        headers["X-TeleGlance-Encrypted"] = "1"
        return JSONResponse(
            {"encryptedPayload": encrypted},
            status_code=response.status_code,
            headers=headers,
        )

    # Added after (so outside) the encryption middleware: bodies are size-checked before anything reads them.
    api.add_middleware(
        RequestBodyLimitMiddleware,
        default_limit=app_settings.request_max_json_bytes,
        path_limits={"/api/transcribe": app_settings.transcribe_max_upload_bytes + MULTIPART_OVERHEAD_BYTES},
        auth_first_paths={"/api/transcribe"},
        validate_auth=lambda header: validate_backend_auth(header, app_settings.teleglance_shared_secret),
    )
    # Outermost, so every response (including the early 4xx answers above) carries CORS headers.
    api.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.backend_cors_origins,
        allow_origin_regex=app_settings.backend_cors_origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-TeleGlance-Encrypted", "Server-Timing", "Retry-After", ERROR_CODE_HEADER],
    )

    async def require_transcribe_auth(request: Request) -> None:
        if request.scope.get("state", {}).get(AUTH_VALIDATED_STATE_KEY):
            return  # the body-limit middleware checked the header before the upload was read
        await require_app_backend_auth(request)

    @api.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @api.post("/api/debug/events", dependencies=[Depends(require_app_backend_auth)])
    async def append_debug_event(payload: DebugEvent) -> dict[str, int]:
        event = payload.model_dump(mode="json")
        mapped = event.get("mapped") or {}
        if isinstance(mapped, dict) and mapped.get("type") == "audioChunk":
            return {"count": len(debug_events)}
        event["raw"] = _bounded_debug_value(event.get("raw"))
        event["mapped"] = _bounded_debug_value(event.get("mapped"))
        if event.get("note"):
            event["note"] = str(event["note"])[:DEBUG_NOTE_MAX_CHARS]
        for key in ("source", "build_version"):
            if isinstance(event.get(key), str):
                event[key] = event[key][:DEBUG_NOTE_MAX_CHARS]
        event["received_at"] = datetime.now(timezone.utc).isoformat()
        if event.get("note"):
            # Timing notes from the phone (picture transfer, page rebuild) also go to the log for easy reading.
            timing_logger.info("debug-note %s", event.get("raw"))
        debug_events.append(event)
        if debug_file_logger is not None:
            debug_file_logger.info(json.dumps(event, default=str, separators=(",", ":")))
        return {"count": len(debug_events)}

    @api.get("/api/debug/events", dependencies=[Depends(require_app_backend_auth)])
    async def list_debug_events() -> list[dict]:
        return list(debug_events)

    @api.delete("/api/debug/events", dependencies=[Depends(require_app_backend_auth)])
    async def clear_debug_events() -> dict[str, int]:
        debug_events.clear()
        return {"count": 0}

    @api.get("/api/session/status", response_model=AuthStatus)
    async def session_status(
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> AuthStatus:
        try:
            return AuthStatus(**await telegram.auth_status())
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.post("/api/session/phone/start", response_model=PhoneLoginStart)
    async def start_phone_login(
        payload: PhoneLoginStartRequest,
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> PhoneLoginStart:
        try:
            return await telegram.start_phone_login(payload.phone)
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.post("/api/session/phone/verify", response_model=PhoneLoginStatus)
    async def verify_phone_login(
        payload: PhoneLoginVerifyRequest,
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> PhoneLoginStatus:
        try:
            status = await telegram.complete_phone_login(payload.phone, payload.code or "", payload.phone_code_hash, payload.password)
            if _login_finished(status):
                # The session now belongs to this caller; do not leave the signed-in client in the
                # pending cache where another caller with the same api_id/api_hash could reuse it.
                discarded = discard_pending_telegram_service(telegram)
                if discarded is not None:
                    await discarded.close()
            return status
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.post("/api/session/logout")
    async def logout_session(
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> dict[str, str]:
        try:
            await telegram.logout()
            return {"status": "ok"}
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)
        finally:
            # A logged-out service must not be handed to the next request with the same header.
            forget_telegram_service(telegram)

    @api.get("/api/chats", response_model=list[ChatSummary])
    async def list_chats(
        limit: int = Query(default=5, ge=1, le=20),
        offset: int = Query(default=0, ge=0, le=5000),
        folder_id: Optional[int] = Query(default=None, ge=1),
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> list[ChatSummary]:
        try:
            return await telegram.list_chats(limit=limit, offset=offset, folder_id=folder_id)
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.get("/api/folders", response_model=list[FolderSummary])
    async def list_folders(
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> list[FolderSummary]:
        try:
            return await telegram.list_folders()
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.get("/api/chats/{chat_id}/topics", response_model=list[TopicSummary])
    async def list_topics(
        chat_id: int,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=400),
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> list[TopicSummary]:
        # Only pass paging when asked for, so the default request stays the original single fetch of 20.
        paging = {"limit": limit, "offset": offset} if (limit, offset) != (20, 0) else {}
        try:
            return await telegram.list_topics(chat_id, **paging)
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.get("/api/chats/{chat_id}/messages", response_model=list[MessageSummary])
    async def list_messages(
        chat_id: int,
        topic_id: Optional[int] = None,
        before_id: Optional[int] = None,
        after_id: Optional[int] = None,
        limit: int = Query(default=8, ge=1, le=50),
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> list[MessageSummary]:
        extra = {"after_id": after_id} if after_id is not None else {}
        try:
            return await telegram.list_messages(
                chat_id,
                topic_id=topic_id,
                before_id=before_id,
                limit=limit,
                **extra,
            )
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.get("/api/updates")
    async def stream_updates(
        request: Request,
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> StreamingResponse:
        encrypt_events = bool(app_settings.teleglance_shared_secret and request.headers.get("X-TeleGlance-Auth"))
        _request_aad, event_aad = payload_aads(request.headers.get(PROTO_HEADER))

        def event_data(payload: str) -> str:
            if not encrypt_events:
                return payload
            encrypted = encrypt_payload(payload.encode("utf-8"), app_settings.teleglance_shared_secret or "", event_aad)
            return json.dumps({"encryptedPayload": encrypted})

        async def events():
            updates = telegram.update_events().__aiter__()
            pending: Optional[asyncio.Future] = None
            try:
                while True:
                    if pending is None:
                        pending = asyncio.ensure_future(updates.__anext__())
                    done, _ = await asyncio.wait({pending}, timeout=STREAM_KEEPALIVE_SECONDS)
                    if not done:
                        # A quiet stream is only healthy while Telegram is connected: reconnect a dropped
                        # client (the service then queues a resync) or end with an error event.
                        ensure_connected = getattr(telegram, "ensure_stream_connection", None)
                        if ensure_connected is not None:
                            await ensure_connected()
                        # A comment line: ignored by the phone's parser, but it proves the connection is alive
                        # and stops proxies and phones from silently dropping an idle stream.
                        yield ": keepalive\n\n"
                        continue
                    future, pending = pending, None
                    try:
                        update = future.result()
                    except StopAsyncIteration:
                        return
                    payload = update.model_dump_json(by_alias=True)
                    if isinstance(update, ResyncUpdate):
                        yield f"event: resync\ndata: {event_data(payload)}\n\n"
                    elif isinstance(update, TypingUpdate):
                        yield f"event: typing\ndata: {event_data(payload)}\n\n"
                    else:
                        yield f"event: message\ndata: {event_data(payload)}\n\n"
            except TelegramServiceError as exc:
                error = {"detail": str(exc)}
                if isinstance(exc, TelegramSessionExpiredError):
                    error["code"] = "session_expired"
                payload = json.dumps(error)
                yield f"event: error\ndata: {event_data(payload)}\n\n"
            except Exception:
                timing_logger.exception("update stream failed")
                payload = json.dumps({"detail": "Update stream failed. Please retry."})
                yield f"event: error\ndata: {event_data(payload)}\n\n"
            finally:
                if pending is not None:
                    pending.cancel()
                    # The cancelled __anext__ must finish before the generator can be closed.
                    try:
                        await pending
                    except BaseException:
                        pass
                aclose = getattr(updates, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except RuntimeError:
                        pass

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "Connection": "keep-alive",
            },
        )

    @api.get("/api/chats/{chat_id}/messages/{message_id}/photo", response_model=PhotoResponse)
    async def get_photo(
        chat_id: int,
        message_id: int,
        max_width: int = Query(default=288, ge=20, le=288),
        max_height: int = Query(default=120, ge=20, le=144),
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> PhotoResponse:
        try:
            return await telegram.get_photo(chat_id, message_id, max_width=max_width, max_height=max_height)
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.post("/api/chats/{chat_id}/messages", response_model=SendMessageResponse)
    async def send_message(
        chat_id: int,
        payload: SendMessageRequest,
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> SendMessageResponse:
        try:
            return await telegram.send_message(chat_id, text=payload.text, topic_id=payload.topic_id)
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.post("/api/chats/{chat_id}/read", response_model=MarkReadResponse)
    async def mark_read(
        chat_id: int,
        payload: MarkReadRequest,
        telegram: TelegramService = Depends(get_telegram_service),
    ) -> MarkReadResponse:
        try:
            await telegram.mark_read(chat_id, topic_id=payload.topic_id, max_id=payload.max_id)
            return MarkReadResponse()
        except (TelegramServiceError, TimeoutError) as exc:
            raise_telegram_http_error(exc)

    @api.post("/api/transcribe", response_model=TranscriptionResponse, dependencies=[Depends(require_transcribe_auth)])
    async def transcribe(
        request: Request,
        audio: UploadFile = File(...),
        language: str = Form(""),
        context: str = Form(""),
        transcription: WhisperTranscriptionService = Depends(get_transcription_service),
    ) -> TranscriptionResponse:
        max_bytes = app_settings.transcribe_max_upload_bytes
        raw = await audio.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise HTTPException(status_code=413, detail="audio upload is too large")
        if audio.content_type in {"audio/pcm", "application/octet-stream"}:
            try:
                raw = pcm16le_to_wav(raw)
            except ValueError as exc:  # our own validation messages
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        # Text from the open chat, sealed by the phone like a request body. Only a shared speech service gets it.
        hints = {}
        if context and app_settings.speech_service_url:
            hints["context"] = _open_context(context, request, app_settings.teleglance_shared_secret or "")
        try:
            return await transcription.transcribe_wav(raw, language=language or None, **hints)
        except TranscriptionBusyError as exc:
            raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "5"}) from exc
        except TranscriptionServiceError as exc:
            # These messages are written for the user (silent, no speech, wrong format).
            timing_logger.warning("transcribe rejected (%d bytes): %s", len(raw), exc)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            timing_logger.exception("transcription failed (%d bytes)", len(raw))
            raise HTTPException(status_code=500, detail="transcription failed") from exc

    @api.post("/api/transcribe/warm", dependencies=[Depends(require_app_backend_auth)])
    async def warm_transcription(
        transcription: WhisperTranscriptionService = Depends(get_transcription_service),
    ) -> dict[str, str]:
        """The phone calls this when recording begins; the answer never waits for a model."""
        nonlocal warm_task
        if app_settings.speech_service_url and (warm_task is None or warm_task.done()):
            warm_task = asyncio.create_task(transcription.warm())
        return {"status": "ok"}

    return api


app = create_app()


def _open_context(sealed: str, request: Request, shared_secret: str) -> list[str]:
    request_aad, _response_aad = payload_aads(request.headers.get(PROTO_HEADER))
    try:
        return parse_context(decrypt_payload(sealed, shared_secret, request_aad))
    except SecureAuthError as exc:  # fixed messages; a reply must not fail because of its hints
        timing_logger.warning("transcribe context ignored: %s", exc)
        return []


async def _sweep_services_forever() -> None:
    while True:
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
        try:
            await sweep_telegram_services()
        except Exception:
            timing_logger.warning("Telegram service sweep failed", exc_info=True)


def _login_finished(status: object) -> bool:
    if isinstance(status, dict):
        return bool(status.get("authorized") and (status.get("session_string") or status.get("sessionString")))
    return bool(getattr(status, "authorized", False) and getattr(status, "session_string", None))


ENCRYPTED_BODY_EXEMPT_PATHS = {"/api/transcribe"}  # multipart audio upload; authenticated by header only


def _requires_encrypted_body(request: Request) -> bool:
    """Every mutating /api request that carries an auth header must send an encrypted JSON envelope.

    This deliberately does not look at Content-Type: FastAPI parses application/json and
    application/*+json case-insensitively, so a Content-Type-based gate can be bypassed.
    """
    return request.method in {"POST", "PUT", "PATCH"} and request.url.path not in ENCRYPTED_BODY_EXEMPT_PATHS


def _is_json_response(response: Response) -> bool:
    content_type = response.headers.get("content-type", "")
    return content_type.startswith("application/json")


def _replace_request_body(request: Request, body: bytes) -> Request:
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    request._receive = receive  # type: ignore[attr-defined]
    request._body = body  # type: ignore[attr-defined]
    headers = [
        (name, value)
        for name, value in request.scope.get("headers", [])
        if name.lower() != b"content-length"
    ]
    headers.append((b"content-length", str(len(body)).encode("ascii")))
    request.scope["headers"] = headers
    return request
