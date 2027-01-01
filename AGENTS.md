# TeleGlance Glasses App Plan

## Summary

Build a fresh Even Hub app in this workspace with:

- A Vite/TypeScript glasses frontend using `@evenrealities/even_hub_sdk`.
- A local FastAPI backend using Telethon/MTProto for the user's real Telegram account.
- Local Whisper transcription using `faster-whisper`.
- Local-first development with the Even Hub simulator and QR sideloading before any cloud deployment.

Use MTProto rather than a Telegram bot because v1 needs access to the user's real Telegram inbox: recent users/groups, message history, and forum topics. Bot-only access cannot replicate the desktop/mobile Telegram inbox.

## Key Changes

- Scaffold a two-part app:
  - `web/`: Even Hub glasses UI, SDK bridge, touch/audio event handling, API client.
  - `server/`: FastAPI API, Telethon Telegram session, local Whisper transcription, CORS for local dev.
- Add `app.json` for Even Hub with:
  - `network` permission for the backend origin.
  - `g2-microphone` permission for voice commands.
  - `min_sdk_version` set to the current SDK baseline.
- Public self-hosted setup stores Telegram API credentials, the required backend shared secret, and the MTProto StringSession in phone localStorage, then sends credentials/session to the backend inside encrypted `X-TeleGlance-Auth`.
- Telegram credentials/session are not supported as backend environment settings.
- Root `.env` must include `TELEGLANCE_SHARED_SECRET`; other root `.env` config is limited to backend overrides such as CORS, Tailscale, and Whisper STT tuning.

## Telegram Backend

- Implement Telegram login with phone-code auth only. QR login has been removed from the app and backend API surface.
- Normalize backend API responses so the glasses frontend never handles raw Telegram entities:
  - `GET /api/session/status`
  - `POST /api/session/phone/start`
  - `POST /api/session/phone/verify`
  - `POST /api/session/logout`
  - `GET /api/chats?limit=5`
  - `GET /api/chats/{chat_id}/topics`
  - `GET /api/chats/{chat_id}/messages?topic_id=&before_id=&limit=8`
  - `POST /api/chats/{chat_id}/messages`
  - `POST /api/transcribe`
- Fetch the last 5 dialog threads from Telegram.
- For normal chats, fetch history with `messages.getHistory`.
- For forum groups, fetch topics with `channels.getForumTopics`; fetch topic messages using the topic top-message id via reply-thread history.
- Send plain text only:
  - Normal chat: send to peer.
  - Forum topic: send with reply metadata targeting the topic top-message id.
- Exclude calls, contact search, media sending, secret chats, and Telegram-wide search from v1.

## Glasses UX

- Use Even Hub's 576x288 container UI constraints:
  - Native list container for chat selection.
  - Native list container for topic selection when topics exist.
  - Text container for message history, relying on firmware scrolling when content overflows.
  - Text/list confirmation screen for sending.
- Navigation:
  - Chat list: swipe up/down changes selection, single press selects.
  - Topic list: swipe up/down changes selection, single press selects; no-topic chats skip this screen.
  - Message view: swipe scrolls older/recent messages, further when swipes follow quickly; double press goes back. After a failed transcription, a press tries the same recording again.
  - Recording is hold-to-record (`longPress` starts, `longPressRelease` stops and transcribes; auto-stops at the byte cap). A click near a hold is ignored. The simulator fixture harness cannot hold, so it keeps tap-to-record (`isTeleGlanceFixtureMode()`).
    - Confirmation shows `Send` and `Cancel` as selectable items.
    - Swipe changes selected confirmation action.
    - Single press executes the highlighted action.
- Audio flow:
  - Start/stop `bridge.audioControl(true/false)`.
  - Collect 16 kHz signed 16-bit little-endian PCM chunks from `audioEvent`.
  - Send WAV-wrapped audio to `/api/transcribe`.
  - Show transcript before sending.
  - Show clear states: recording, transcribing, confirm, sending, sent, error.

## Test Plan

- Backend tests:
  - Auth status without session.
  - Chat normalization from mocked Telegram entities.
  - Topic detection and topic message pagination.
  - Send payload generation for normal chats and topic chats.
  - PCM-to-WAV wrapping and Whisper transcription endpoint with a tiny fixture.
- Frontend tests:
  - State machine transitions: auth, chats, topics, messages, recording, confirmation.
  - Event mapping for press, double press, swipe up/down.
  - API error states and retry surfaces.
- Integration checks:
  - Run Vite app in the Even simulator.
  - Verify nonblank 576x288 screens.
  - Verify list navigation, message scrolling, recording state, and confirmation flow.
  - Test on real G2 hardware before packaging because simulator input and scrolling can differ.
## Testing Infrastructure
`./dev check` runs every unit, type and backend test side by side and is the one way to say that a version passed. A new feature adds its line to `devkit/features.json`; a mistake gets a failing test first, then the fix, then its line in `devkit/mistakes.json`.

Three test surfaces, each with a different scope:

### 1. Unit tests (`npm test --prefix web`)

Vitest tests for pure logic: model, event mapping, storage, controller state machine, evenBridge. No Vite, no simulator, no backend. Fast (~400ms total).

### 2. Simulator fixture harness (`npm run test:simulator --prefix web`)

Drives the catalog from `docs/UI_INVARIANTS.json` through a fixture-backed instance of the app. The Vite plugin sets `VITE_TELEGLANCE_FIXTURE=1` so the frontend uses deterministic fixture data instead of real Telegram. This validates the full UI flow without a backend or real session; the JSON catalog is the source of truth for the current step count.

### 3. Fuzzy test runner (`npm run test:fuzzy --prefix web`)

Drives 100+ random input sequences (up/down/click/double_click) and validates structural invariants after each input. Content-agnostic; works in either mode.

### 4. Real-data mode (`--mode real`)
`npm run test:simulator:real` and `npm run test:fuzzy:real` run against the actual backend and your real Telegram session. The simulator's WebView shares `localStorage` per-origin with the URL it was opened with. The harness uses the same origin (default `http://localhost:5173/`) as the manually-run simulator, so the session you have already populated is reused directly — no re-entry, no phone-code re-verification.
Requirements:
1. The backend must be running (default `http://localhost:8787/`) and reachable from the same host as the simulator.
2. The simulator must have been opened at least once at `http://localhost:5173` with valid Telegram credentials saved to its `localStorage` (run `npm run dev --prefix web`, then `npx @evenrealities/evenhub-simulator@0.9.5 http://localhost:5173`, then complete the Settings page and phone-code login once).
3. The harness uses the same origin. Override with `VITE_PORT` and `TELEGLANCE_TEST_HOST` env vars if you use different ports or `127.0.0.1` instead of `localhost`.
`logTeleGlanceTest` emits structured `[TeleGlanceTest]` console events that the harness parses to detect state transitions. These are enabled in any dev mode and disabled in production builds.
## Assumptions

## Assumptions

- The repo is intentionally empty, so implementation starts from a new scaffold.
- v1 is for a self-hosted user's Telegram account, not a shared multi-user hosted service.
- Local Whisper is preferred over cloud STT.
- Local-first backend runs on the same LAN or Tailscale network as the phone during sideload testing.
- The frontend calls only the backend, not Telegram directly, to avoid WebView/CORS issues. In public mode it supplies Telegram credentials/session inside encrypted `X-TeleGlance-Auth` from frontend storage.
- References used while preparing this plan: Even Hub overview, display, input, device APIs, networking, simulator, packaging docs; Telegram MTProto auth, phone-code login, dialogs, history, replies, forum topics, and sendMessage docs.

## Current Implementation Status

- Repository scaffold is initialized with a Vite/TypeScript frontend, FastAPI backend, app manifest, tests, and simulator validation notes.
- Backend service boundaries are implemented for Telegram MTProto, encrypted phone-code session APIs, normalized DTOs, message/topic/history APIs, and local Whisper transcription.
- Frontend controller is implemented for auth, chats, topics, messages, recording, transcription, send/cancel confirmation, and Even Hub input/audio event mapping.
- Current validation passes:
  - `PYTHONPYCACHEPREFIX=.pycache server/.venv/bin/python -m pytest tests/backend`
  - `npm run typecheck --prefix web`
  - `npm test --prefix web`
  - `npm run build:tailscale --prefix web`
- `npx --yes @evenrealities/evenhub-cli pack app.json web/dist -o tele-glance-1.0.34.ehpk`
- Even Hub simulator smoke validation passes for startup rendering, automation health, screenshot capture, and click input. With no Telegram credentials configured, the expected phone-code setup screen renders cleanly.
- Forum topic message history/sending uses the forum `topic.id` for Telethon 1.43; `topMessageId` remains in the DTO for display/debug context.
- Even Hub page rebuilds now use stable title/body/list container IDs so stale topic-list containers do not remain visible after transitioning to message history in the simulator.
- Even Hub container output is capped for SDK constraints: text content <=999 UTF-8 bytes and list item count 1-20.
- Message history uses page-style navigation for the glasses display: the current page is byte-bounded for the SDK, swipe up fetches the next older page, and swipe down reloads the newest page.
- Message pages now carry an explicit back target so double press returns to the topic list or chat list instead of interacting with message pagination.
- Even Hub click input is coalesced so two rapid click events become one `doublePress`; single-click actions such as recording start only after the double-click window expires.
- List click events now carry their selected item index into chat/topic opening so the app does not open a stale topic after scrolling.
- After sending a message, the frontend starts a short non-blocking refresh poll so quick Telegram replies appear in the glasses message view.
- List selection changes update controller state without rebuilding the Even Hub list container, preventing simulator/glasses selection from snapping back to the first item.
- Text pages use a separate footer/banner container for controls such as click-to-record and double-click-back so message content stays distinct.
- Open message threads show `Checking replies...` in the footer while polling for new messages; after sending, the app returns to the message screen instead of staying on a separate sent page.
- Message pages normalize API results into oldest-to-newest order before display, keep the latest page anchored as the bottom page, leave a reader of older messages where they are when a new one arrives, and prevent swipe-down from cycling/reloading when already at the newest page.
- Sending a message refreshes the newest page before display; incoming replies detected while reading older pages automatically jump the message view back to the newest/bottom page, while unchanged polls leave older pages in place.
- Tailscale is the default device-test backend route. `TAILSCALE_ENABLED=true` enables CORS for Tailscale 100.64.0.0/10 origins, and `npm run configure:tailscale --prefix web` saves the detected backend origin to the gitignored `app.local.json` (tracked `app.json` keeps the placeholder) and prints the URL to enter in Settings. `scripts/effective-manifest.mjs` merges the two into the gitignored `.app-build/app.json` that `scripts/upload.mjs` packs.
- Device input mapping now runs raw Even Hub events through the SDK parser and a fallback mapper that accepts proto-style keys, snake_case keys, numeric strings, and press/tap aliases. This is intended to handle real G2 payloads where list scrolling works but single-click selection is not shaped like the simulator event.
- The app manifest version has been bumped to `1.0.34` so the packaged `.ehpk` metadata matches the file name.
- A hardware-test package has been built at `tele-glance-1.0.34.ehpk` after the Settings UI banner and shared-test-secret changes.
- Real Telegram login has succeeded and `server/data/telegram.session` is present locally.
- Real chat loading, forum topic listing, and forum topic message loading have been validated against the Akira Agents group. For Telethon 1.43, forum message history uses the forum `topic.id`, not `topMessageId`; `topMessageId` remains part of the DTO for display/debug context.
- Frontend now ignores too-short/all-zero simulator audio recordings instead of invoking Whisper on silent audio.
- Public setup now collects Telegram API ID/hash on the frontend Settings page with `my.telegram.org` instructions.
- Phone-code login in frontend-credential mode uses Telethon `StringSession` and returns `sessionString` to the frontend; the backend does not persist that session to `server/data`.
- Phone login is gated by backend shared secret plus frontend API ID/API hash configuration. Disconnected public setup must happen from the phone Settings page.
- Frontend API calls send encrypted `X-TeleGlance-Auth`; plaintext `X-Telegram-*` headers and old `/api/auth/*` paths are not supported. The update stream uses `fetch` streaming instead of `EventSource` so encrypted auth is attached without query strings.
- JSON request bodies and JSON responses for Telegram/session APIs are encrypted with `TELEGLANCE_SHARED_SECRET`; CORS must expose `X-TeleGlance-Encrypted` so the frontend knows to decrypt responses.
- `STT Server Url (Optional)` is a frontend override. Blank uses the backend `/api/transcribe` endpoint with local `faster-whisper`; custom STT endpoints never receive Telegram auth headers.
- Settings includes backend setup instructions with `https://github.com/jalatif/even-g2-tele-glance.git` and centralizes backend URL, Telegram credentials, polling, recording, and debug configuration.
- Backend `/api/transcribe` and `/api/debug/events` now require encrypted shared-secret auth when using the main backend. Custom STT endpoints still do not receive Telegram auth headers.
- Sensitive frontend settings remain in localStorage only; Telegram API credentials, MTProto StringSession, and backend shared secret are no longer mirrored to cookies. Older sensitive cookies are removed on save/reset.
- Topic preview state is cleared on topic selection changes and preview reuse is gated by matching topic id, preventing a fast swipe/press from opening one topic with another topic's cached preview.
- Topic screens now show selected-topic loading copy instead of mirroring the full topic list in the right panel before preview messages load, and the first selected topic preview starts immediately when a forum chat opens.
- Topic listing no longer fetches one preview message per topic serially. The backend returns topic metadata quickly; the frontend fetches recent messages only for the selected preview/opened topic.
- Boxed message previews are rendered only through the native `panelBox`; topic preview, recording, and sent states suppress `panelBody` when `panelBox` exists so ASCII box text cannot overlap with the native container.
- Sidebar rebuilds always include the `panel-box` container id, hidden when unused, so boxed message content does not remain stale after transitions to normal text.
- Forum update matching now tolerates Telethon update payloads that carry either `topic.id`, `topMessageId`, or no topic id, so active forum threads refresh immediately instead of waiting for polling.
- Confirmation rendering now marks only the selected `Send` or `Cancel` action.
- Viewing a message page or selected topic preview now posts `/api/chats/{chat_id}/read` with the newest visible message id. Normal chats use Telethon read acknowledgements; forum topics use `messages.ReadDiscussionRequest`.
- Read acknowledgements optimistically clear local unread badges for the opened chat/topic. For loaded forum topics, the parent chat unread count becomes the sum of the other still-unread topics, and saved back targets are updated so stale badges do not return after navigating back.
- Read acknowledgements are deduped per thread/newest visible message id and only sent for locally unread threads or newly arrived active-thread messages. Local unread clearing is folded into the same render that displays messages, avoiding an extra immediate glasses render.
- Chat/topic navigation now uses an app-rendered text sidebar and one full-screen event-capturing text overlay. The hidden native list is compatibility-only and does not capture events.
- Message history pagination now renders a `Loading older messages...` panel immediately when the user swipes beyond loaded history, then fetches and merges the older page in the background.
- Packaged phone builds persist frontend settings through Even App SDK local storage, with browser `localStorage` kept as the simulator/development fallback. Telegram API credentials, backend shared secret, and MTProto StringSession are restored from SDK storage before backend auth/controller startup.
- Chat/topic list scroll updates controller selection immediately and enqueues a coalesced partial text update for both the sidebar marker and right-side preview.
- Hardware input mapping now prefers fast raw-event parsing before the SDK normalizer. Debug event logging is default-off and throttled to one background event at a time so WebCrypto/fetch logging cannot flood the phone input path.
- Hardware input dispatch and glasses rendering are separated from the SDK event callback. Controller state changes enqueue a deferred, coalesced render instead of calling `rebuildPageContainer` synchronously, and slow chat/topic opens keep the sidebar/message surface interactive while the right panel shows loading.
- Controller state changes also defer React phone UI notifications and screen-model formatting. Sidebar-focus pages use app-rendered text because native-list highlight movement is not observable early enough to synchronize the right-side preview.
- Even Hub bridge listeners are guarded by an active-listener token and disposed from `AppProvider` cleanup. This prevents React dev StrictMode or simulator SDK unsubscribe gaps from leaving stale listeners that consume the first input or duplicate subsequent inputs.
- Glasses input now opens a short interaction quiet window. During that window, polling refreshes, update-stream processing, topic preview fetches, older-history prefetch, and read acknowledgements are deferred; audio start/stop and visible UI state changes do not await native bridge calls.
- Startup renders the chat list before speculative work. After a 1.2 second idle delay it warms only chats 2-3, and forum prefetch is limited to the first topic, reducing startup network/decryption contention.
- Hardware gesture delivery is bounded to one gesture per 20 ms window. Swipes and selection are latest-wins, so inputs released together after native bridge stalls no longer replay across several later screens; presses are never coalesced or dropped, and a pending swipe is dispatched before a press that follows it.
- Open chat/topic threads use the full glasses width; double click rebuilds the prior chat/topic split view.
- Transcribing, confirmation, and sending use standalone full-window screens. Confirmation shows the transcript with selectable `Send` and `Cancel` actions instead of overlaying controls on message content.
- Partial sidebar rendering skips unchanged containers, reducing ordinary selection updates from five native upgrades to the sidebar marker and changed preview content only.
- App cleanup now disposes controller polls, timers, delayed prefetches, render work, and the Even Hub listener so React remounts do not leave background startup work alive.
- Raw native selection payloads are still accepted for compatibility, but normal chat/topic navigation is driven by overlay swipe and press events against controller-owned selection state.
- No-activity root chat refreshes and topic preview loads avoid unnecessary full rebuilds. The app-owned sidebar marker cannot be reset independently by firmware.
- Chat/topic list scroll is decoupled from native render: `setStateForListScroll` calls the new fire-and-forget `bridge.enqueueSidebarPanel(model)` instead of awaiting `renderSidebarPanel`. The bridge coalesces rapid swipes into a single latest-wins `textContainerUpgrade` chain; the input handler never blocks on native render latency. `render.partial.enqueue` and `render.partial.flush` events provide harness-visible coalescing counters. The legacy `renderSidebarPanel` path remains for read-ack updates.
- Real-mode harness profile added to `simulator-flow.mjs`: `--mode real` skips `renderBodyContains` and `state` content assertions, tracks `currentScreen`/`currentFocus` from state events, logs per-input dispatch latency, asleep no-op inputs, partial-render timings, and `api.timing` events. The `latency.json` artifact includes a `realMode` block; the report includes "Real-mode latency buckets", "Asleep no-op inputs", and "Real-mode API timings" sections.
- `InstrumentedTelegramApi` now emits `api.timing` events in real mode with timing-only data (call name, ids, duration, ok/error). Sensitive fields (phone, code, session, message text) are redacted.
- LVGL unsupported glyphs U+2757 and U+26A0 are now stripped in `sanitizeGlassesText`. Unit test added.
- Latest validation after the shared-test-secret and Settings UI banner changes: 117/117 frontend tests pass, frontend typecheck is clean, and the production frontend build succeeds.
- Hardware latency telemetry: four new `[TeleGlanceTest]` event types instrument the controller and bridge — `input.dispatch` (listener callback time + dispatch context), `state.work` (setState sync work by kind), `bridge.queueDepth` (partial/full render queue depth), plus existing `prefetch` events now include `backgroundWorkActive` context. The harness report (`scripts/simulator-flow.mjs`) captures all four in new sections: Input dispatch latency, setState sync work, Bridge queue depth. `latency.json` includes `inputDispatch`, `stateWork`, and `bridgeQueueDepth` arrays. To collect real G2 firmware latency data, capture `[TeleGlanceTest]` console events from the device; the harness can post-process a JSON dump to produce the same report. To collect real-data simulator timing, start the backend and run `npm run test:simulator:real --prefix web`.
- Glasses text sanitization now strips unsupported emoji ranges after replacing known status-circle emoji, avoiding LVGL unsupported-glyph warnings observed in simulator runs.
- Automated simulator fixture validation is implemented with `npm run test:simulator --prefix web`. It launches fixture-mode Vite plus `@evenrealities/evenhub-simulator@0.9.5`, drives chat indexes 1-3 and forum topics 1-3, validates deterministic message content, compares `web/test/simulator-goldens`, and writes report/video artifacts under `artifacts/simulator-flow/<timestamp>/`.

- There is no default or shared backend: the former testing backend
  (`teleglance.akira-os.net`) and its built-in secret were removed in the 2026-11-10
  audit. An empty Backend URL leads to the setup flow; every user configures their
  own backend URL and `TELEGLANCE_SHARED_SECRET`.
- `scripts/start-backend.sh` accepts `--local` to bind to `127.0.0.1` instead of
  `0.0.0.0`.

- The backend shared secret from Settings is always the one used for wire
  encryption (there is no per-host substitute secret any more).

- Popups: the sidebar page always carries a `popup` text container (id 10, stacked above everything via `zOrderIndex`, a 1x1 blank when unused). Z-order is all-or-nothing and unique per page, so every sidebar container has an index; text/list pages have none. The reply confirmation (transcript + Send/Cancel) is the first popup, drawn over the thread. Whether the container is opaque on real glasses is unverified.
- Recording auto-stops and transcribes when the byte cap is reached; the recording screen title carries `REC`. Chat/topic labels lead with the unread count (`(3) Title`). The message footer leads with `N newer` while scrolled back.

- Unread-aware opening: a thread with unread messages opens at its last read point, not the newest message. The Nth newest incoming message (N = the thread's unread count) is flagged `firstUnread` and a `----- last read -----` divider is drawn before it; the view opens a couple of blocks past it. Nothing is acknowledged as read until the user scrolls down to the newest message, and refreshes keep the same message in view (`keepPlace`). If more messages are unread than are loaded, it opens at the newest message as before.

- Page rejection fallback: the host answers `false` (rebuild) or a non-zero code (startup) when it refuses a page, and ignoring that leaves the glasses on the previous screen while the phone moves on (seen as being stuck on "Checking Telegram session..."). The bridge now checks the result and steps the sidebar layout down: tier 0 (stacking order + popup container) -> tier 1 (no stacking order) -> tier 2 (original layout, popup folded into body text), staying on the tier the host accepted. Debug events show which screen the glasses are on: container name `body` = text page, `event-overlay` = sidebar/list page.

- Inline pictures: photos and stickers flow with the conversation. A picture message is its full wrapped caption (`HH:MM Sender: caption [photo]`, never truncated) plus 5 blank rows; a caption longer than 2 rows reads as ordinary 7-row text pages and the picture appears on the last page beside the final 2 caption rows (a day divider/reply row is never left alone on a page); the image container (288x120, id 9) is placed over those rows at `38 + 4 + topLine * 26 + 3` px, where `topLine` is the number of text rows above the gap in the visible window (`PanelImage.topLine`, part of the layout key so scrolling rebuilds the page and resends the pixels). The 26 px row height is an estimate, not measured on the glasses. The backend letterboxes pictures onto 288x120.
- Hosting: the backend containers sit on the external `homelab_app-network` and are reached only through Caddy at `https://teleglance.homelab.chanyaoying.com` (`~/Projects/homelab/caddy/conf.d/teleglance.caddy`). They no longer bind the Tailscale IP, which raced Tailscale at boot (Docker failed with `cannot assign requested address` and the containers exited 128). Loopback bind `127.0.0.1:8788` (backend) remains for debugging; the `teleglance-web` container and `Dockerfile.web` were removed because the beta build is a packaged `.ehpk` Package with `BACKEND_ORIGIN=https://teleglance.homelab.chanyaoying.com npm run configure:tailscale --prefix web`. After editing the homelab `Caddyfile` itself, restart the caddy container: its single-file bind mount keeps the old inode.
- Message extras: replies (`replyTo`, resolved server-side from the batch or one batched lookup; forum topic-root links are filtered out), forwards (`forwardedFrom`), read-only polls (`poll`), link cards (`link`) and `[voice 0:12]`-style labels for content the glasses cannot show (`server/app/services/message_content.py`). They render as one-row extras (`Fwd: Bob`, `> Alice: quote`, `[x] Option 75%`, `> Title` / `domain - description`) inside the 7-row page budget; boxed long messages skip them and image messages take at most one header row when there is no day divider. Live SSE updates do not resolve reply quotes until the next fetch.

## Observed Issues and Learnings

- Even Hub text/list container limits are strict on device and simulator. Message display must be byte-bounded, not character-bounded, because content over 999 UTF-8 bytes can fail rendering or leave the glasses on a stale screen.
- Stable container IDs matter. Rebuilding from topic list to message view with different or stale IDs can make the browser/debug view look correct while the glasses display remains on the previous page.
- Stable container IDs also apply to optional containers. If a sidebar page sometimes omits a previously used container such as `panel-box`, the device can retain stale native content. Keep the same container id present and hide it with an empty 1x1 container when unused.
- The simulator and real G2 hardware can emit input events with different shapes. Scroll events can work while click events do not, so event mapping must accept normalized SDK objects and raw/protobuf-like payloads.
- In Vite dev/React StrictMode, the simulator SDK may keep old Even Hub event listeners alive even after React cleanup. A stale listener can consume the first `down` event without updating the active controller, and duplicate active listeners can skip list rows. Guard event callbacks with an active token in addition to calling SDK unsubscribe.
- The SDK can normalize `CLICK_EVENT` value `0` to `undefined` in some paths. Treat `undefined` event type on an event-capturing text/list container as single press.
- Single-click and double-click cannot be handled as immediate independent events without coalescing. Single-click actions must wait briefly for the double-click window, otherwise double press is seen as two single presses.
- List selection state should not trigger a full page rebuild on every swipe. Use coalesced `TextContainerUpgrade` updates for the app-rendered sidebar and preview.
- List click handling should prefer the selected index from the click event when present. Relying only on controller state can open the wrong item after hardware-side scrolling.
- Native list selection payload variants remain covered as compatibility inputs, but they are not the primary selection source.
- On real G2 hardware, click payloads may still arrive as selection events. Compatibility mapping may interpret a same-index selection as press, but the visible marker remains controller-owned.
- Message ordering must be normalized oldest-to-newest after every Telegram API response. Telegram pagination and new-message refreshes can otherwise make the visible conversation order appear jumbled.
- The newest message page should be treated as the bottom boundary. Scrolling down at the bottom should stay there, not cycle pages or reload history in a way that changes order.
- After send or incoming reply detection, the message view should jump to the newest/bottom page because that matches Telegram user expectations.
- Real Telegram forum topics in Telethon 1.43 use `topic.id` for message history in this implementation. `topMessageId` is still useful DTO/debug context but should not be assumed to be the fetch key.
- Forum update payloads may not use the same topic identifier as history/sending. When already inside a forum thread, treat matching chat id plus `topic.id`, `topMessageId`, or missing topic id as a refresh signal and let the message fetch resolve truth.
- Topic previews are asynchronous cached state and must be tied to the selected topic id. Clearing preview fields on selection change avoids wrong-thread display/send risks if the user swipes and presses before a new preview finishes.
- Topic preview loading should not use the complete topic list as a right-panel fallback. That briefly duplicates the left sidebar and looks like a broken split view; show the selected topic name plus loading copy until preview messages arrive.
- Topic preview and no-op chat polling refreshes must not force unnecessary full page rebuilds while the user is navigating.
- Any state that supplies a native `panelBox` must leave `panelBody` empty for that page. Rendering both the old text-drawn box body and the native bordered container causes ghost/jumbled text on the right side.
- Fetching preview messages for every forum topic inside `/topics` scales poorly. A serial 20-topic preview loop can stall the glasses for a long time; return topic metadata first and preview only the selected topic.
- Forum read state has two visible layers: the selected topic badge and the parent chat badge. Clearing only the topic creates a stale group unread count, so local read handling must propagate to the chat list and any saved navigation/back state.
- Read acknowledgements are part of the UI hot path on glasses. Sending them for every selected preview, including already-read topics, can make topic scrolling feel slow because each swipe can add backend/Telegram work; gate and dedupe read calls aggressively.
- Native list containers may emit a selection-only event for the already-selected row during initial render. Treating that immediately as a press can make startup appear frozen by auto-opening a forum chat and launching topic/message fetches before the user clicks.
- Swipe handlers should not await Telegram page loads before rendering feedback. If older/newer history is not already loaded, update the glasses UI first with a loading state and complete network pagination asynchronously.
- Opening chats/topics should reuse prefetched latest pages when available and start a background freshness fetch. If cache is missing, only the right-side panel should show loading; the async result must be ignored if the user has already backed away or opened another thread.
- Phone packaged WebView `localStorage` is not reliable across reopen/update even when simulator browser storage works. Use the Even Hub SDK app-side local storage for durable phone settings, and update the React settings draft after asynchronous restore so the phone UI does not show stale empty fields.
- On-device scroll events can arrive faster than page rebuilds complete. Do not await or trigger full glasses rebuilds for plain list selection movement, and keep same-direction swipe debounce narrow enough to filter duplicates without dropping intentional repeated swipes.
- The real G2 hardware path can be much slower than simulator if every input runs through expensive SDK normalization or debug logging. Keep input mapping synchronous work minimal, use raw payload parsing first, and make debug telemetry best-effort/throttled.
- `setState()` must not start native page rebuilds synchronously from input handling. Even when render promises are not awaited, calling `bridge.render()` inline can still build containers and enter the native bridge before the event callback returns, making all clicks/swipes feel delayed on real hardware.
- Avoid full-screen loading states for chat/topic open and message pagination during normal navigation. Keep the current UI navigable, show loading only in the right-side panel/status area, and ignore stale async results if the user has already swiped/backed away.
- Deferring `bridge.render()` is not enough if `setState()` still builds `screenModel(state)` or notifies React synchronously. Message page formatting and phone WebView rerenders share the same JS thread as glasses input events, so both must be deferred/coalesced.
- Use the text-rendered sidebar with a full-screen event overlay for chat/topic navigation. This keeps the visible marker, controller selection, and right-side preview synchronized.
- Background Telegram work must not run during active glasses input. Treat polling, SSE decrypt/parse, topic previews, read acknowledgements, and speculative prefetches as noncritical; delay them briefly after any click/swipe so the phone WebView JS thread stays available for input handling.
- Automated frontend tests need explicit native-list invariants, not only controller state transitions. Regressions to catch include no-render-on-selection movement, no-render-on-no-op background refresh, item-name-only native click payloads, and simulator-visible unsupported glyph warnings.
- Simulator testing can validate startup rendering, click/scroll event mapping, and LVGL warnings, but it does not reproduce every phone/glasses hardware delay. Use simulator screenshots/logs as a required smoke check and still package/test on real G2 for input latency.
- Simulator automation can perturb its own latency if the harness polls console or captures webview screenshots too aggressively. Keep polling/frame capture lightweight, filter shadow-timer/audio console spam, and treat generated `latency.json` as invalid if the harness is flooding the automation server.
- WebCrypto PBKDF2 key derivation is expensive on phone hardware. Cache the derived AES key per backend shared secret while still generating fresh encrypted auth nonces for every request to satisfy backend replay protection.
- For device testing, the backend is not packaged into `.ehpk`. The `.ehpk` contains the frontend and manifest; the FastAPI backend must stay running and reachable from the phone/glasses path.
- Tailscale is a practical local device-test route, but the phone running the Even Realities app must be able to reach the Tailscale backend URL in `app.json` and the frontend's configured backend URL.
- Simulator microphone input can produce silent/all-zero audio. Guarding that path avoids unnecessary Whisper calls and confusing transcription errors during simulator validation.
- Frontend-local Telegram sessions and the backend shared secret improve backend disk privacy but are still sensitive. LocalStorage can be read by anyone with device/browser access, malicious extensions, or injected JavaScript. Do not mirror these values into cookies because cookies are sent to the frontend origin on requests.
- Debug endpoints and local STT are useful but sensitive. Raw hardware event logs can include gesture/message context and local Whisper can consume meaningful compute, so both should require backend shared-secret auth on the main backend.

- Telethon sessions can expire (logged out elsewhere, auth key revoked) without the service being explicitly disconnected. `AuthKeyUnregisteredError` and `AuthKeyDuplicatedError` must be caught and converted to a distinct `TelegramSessionExpiredError` that the API layer returns as 401, not 400. The Telethon logger must be filtered to suppress background `GetDifferenceRequest` noise from dead sessions (`account is not logged in`). An `_expired` flag on the service provides fast-fail: once set, `_get_client()` raises immediately without reconnecting. After first connect with a saved session string, a lightweight `get_me()` call validates the session before registering update handlers.
- When no backend shared secret or Telegram API credentials are configured, `init()` must skip all API calls and go directly to the `needsSetup` auth screen with a friendly message. Calling `authStatus()` without credentials throws `Backend shared secret is required` which surfaces as a confusing error screen on first launch.
- Do not classify `eventSource === 1` double clicks as idle firmware noise. Simulator user input uses the same source, so source-based suppression drops legitimate back/cancel gestures. Diagnose duplicate or unsolicited input from raw event traces and listener ownership instead.
- Simulator 0.9.5 renders the glasses: `/api/screenshot/glasses` returns a real 576x288 PNG (monochrome green, simulator font, so exact pixels differ from hardware). The harness saves one `<step>.glasses.png` per step under `artifacts/simulator-flow/<timestamp>/steps/` so screens can be reviewed visually. The JSON render goldens (`web/test/simulator-goldens/*.glasses.json`, from the controller's `summarizeScreenModel`) remain the load-bearing regression signal; they do not describe the popup container, so check popups in the PNG.
- When the simulator's Flutter main thread is blocked, the HTTP server can't respond. `bridge.timeout` events in the console artifact identify which SDK call exceeded its budget — that is the bottleneck, not the one the test was waiting for. The simulator hangs are not necessarily a `rebuildPageContainer` deadlock; the actual culprit for the recording flow is `sdk.audioControl()` keeping Flutter busy while the microphone handler initializes. In fixture mode the audio path is fully simulated (`injectAudioChunks` + `setNextTranscript`), so `setAudioEnabled(true/false)` must short-circuit to a no-op via `isTeleGlanceFixtureMode()` in the bridge. On real G2 hardware the call still runs.
- The bridge `render()` method uses fire-and-forget for SDK calls (no `await` on `rebuildPageContainer` / `createStartUpPageContainer`). The post-call bookkeeping (`this.lastSidebarModel = ...` and the completion `render` log) runs in a `.then()` microtask. On real hardware the SDK call completes synchronously and the microtask fires within microseconds. On the simulator, this detaches the JS side from the simulator's processing time and lets the controller enqueue the next render immediately. The pre-await `logTeleGlanceTest('render', { attempted: true })` event is the harness's signal that the right content was sent to the bridge even if the SDK never resolves.
- Harness `withTimeout(ms, label)` races SDK calls against a deadline (2s for full rebuilds, 1s for `textContainerUpgrade` and `audioControl`). On a hung simulator, the await resolves after the deadline and the bridge proceeds. The timeout fires a `bridge.timeout` event for harness observability. On real hardware the calls complete in 50-200ms so the timeout never fires.
- The harness now treats render contract timeouts as WARNINGS, not failures. The state predicate already validates the controller reached the target screen; the render event is logged after the native SDK call resolves, and the simulator can take several seconds on the recording flow. State correctness is the load-bearing signal; render contract is a best-effort content check.
- When the simulator dies mid-flow (no response to `/api/ping` for 4+ seconds), the harness's `runFlow` catch block marks the failed step as `SKIPPED — simulator died during step (...)` and breaks the loop. Subsequent steps are skipped by the per-step `executeStep` dead-check guard, so the report does not flood with misleading "timed out waiting for TeleGlanceTest event" failures.
- The harness's `pollConsole`, `postInput`, and `sendTestCommand` retry up to 3 times with backoff (8s → 5s → 5s, 500/1000ms sleep between attempts) on `AbortError`. Each retry checks `processHandles.get('simulator').alive` and short-circuits if the simulator is dead. This survives transient simulator recovery windows without masking real failures.
- Stable container IDs matter even more for partial renders. The `panelBox` container (ID 7) and `panel-body` (ID 6) occupy overlapping glasses coordinates; if `panelBox` flips from defined to undefined, the partial-render path leaves the previous box geometry in place. Detect the visibility flip in `screenModel` and force a full rebuild when it changes.
- Debug log (1.0.85, opt-in via Settings > Debug events): the phone sends controller/API diagnostics through `web/src/debugLog.ts` (`debugLog(note, data)`; ids, counts, durations and error text only, never message text): `input`, `screen`, `hold.start`, `hold.ignored`, `press.dropped-near-hold`, `record.stop` (bytes, heldMs), `record.unusable`, `transcribe`, `send`, `error-screen`, `api.error`, `api.slow` (>=3 s), `stream.open`, `stream.error`, plus the existing `page-rebuild`, `image-transfer`, `js-error`. The backend appends every event to `logs/debug-events.jsonl` (compose mounts `./logs:/logs`, `DEBUG_LOG_PATH`; rotating 5 MB x 4). After a test session run `node scripts/read-debug-log.mjs --minutes 30`: a timeline with `!!` problem lines and a summary.

- Startup list, service messages, emoji (1.0.86): (1) While the text startup page (stored chat list) is on the glasses, swipes now scroll it by upgrading its `body` container and the pending interactive rebuild is kept in step (`onBootstrapPage`, `selectionAfterRebuild`); the startup page has a bordered footer `Fetching chats...` and a `startup-page` debug note (accepted, durationMs). Why scrolling used to do nothing is unconfirmed: it was partial updates aimed at containers that only exist on the interactive page. (2) Service messages (joins, pins, renames, calls...) are sentences built server-side (`message_content.service_text`) with `service: true`, drawn as `-- Alice added Bob --` rows without sender/time; the old `[service]` label is gone. (3) The glasses font has no emoji: `emojiToText` maps ~90 common ones to text (`:+1:`, `:<3:`, `:joy:`) and everything else to `[emoji]`; skin tones/ZWJ sequences count as one; symbols below U+2300 such as (c) stay.

- Link stalls and line width (prepared for 1.0.88, from the 2026-11-06 1.0.87 debug log): every "refused" rebuild in the logs took ~2.1 s (`accepted:false`): the host timed out, it did not reject the layout, and each one stepped the layout tier down. At every launch the interactive rebuild right after the startup page timed out three times (~6.5 s with no scrolling) before one was accepted. In the crash session an image transfer (4 KB) ran 6.4 s and failed (`sendFailed`) while rebuilds overlapped it, then two rebuilds and a second transfer timed out and the glasses delivered no more input; the phone kept polling for another ~40 s, no `js-error` was reported, so the end of the session is a stuck glasses link (and then the app being closed), not a JS exception. Changes: a rebuild answered `false` after >=1.5 s is retried at the SAME tier after 1 s (up to 2 times) before any step-down (`page-retry` note; `page-rebuild` notes now carry `tier` and `imageBusy`); a rebuild waits (max 3 s) for a running picture transfer, and a picture transfer waits for any page being drawn (`pageSettled`) and sends only the newest queued picture. Unverified on the glasses. Message rows were wrapped at 44 characters (about 2/3 of the screen in the simulator, less on the glasses); that character-count setting (1.0.88) is replaced in the next build by pixel-width wrapping, below.

- Pixel-width wrapping and the simulator probe (prepared for 1.0.89): rows are wrapped by their measured width in the glasses font (`web/src/glassesFont.ts`, generated; `glassesTextWidthPx`, `ROW_TEXT_WIDTH_PX` 556) instead of 44 characters, so lines reach the right edge (prose rows fill 86-95% of the text area; they filled 41-62% before). Applies to messages, replies/forwards/polls/links, service rows and the chat list; fixture/simulator catalog runs and unit tests stay in character mode (44) so goldens are unchanged. Settings field "Glasses font width correction (%)" (`fontWidthPercent`, 70-150, default 100) scales the measured widths if the real glasses font differs from the simulator's. Measured in the simulator: row pitch 27 px (was assumed 26; `MESSAGE_ROW_HEIGHT_PX` now comes from the table), the text container needed 200 px height for seven rows (was 188, the seventh row lost its descenders), and the font has no backtick (replaced by an apostrophe). Only the simulator's font is measured: the real glasses font is unverified. `npm run test:simulator:probe --prefix web` (alias for `simulator-flow.mjs --probe`) draws every printable ASCII and common typographic character, fails if real wrapped messages fill under 85% of the width, if the renderer wraps a row again (rows sent != rows drawn), if a row touches the right edge, or if the seventh row is cut off; add `--write-metrics` to regenerate `web/src/glassesFont.ts` (do that in a separate run, the dev server reloads when the file changes). The harness drives it through the fixture commands `probeText` and `probeMessage`.
- Native chat/topic lists (native-list branch, unreleased): the chat list and the forum topic list are drawn by the glasses firmware again (`ListContainerProperty`, selection box, momentum scrolling), so a big swipe on the glasses or R1 moves through several rows. The list page is 4 containers (outer, title, footer, list `chat-list-<n>`/`topic-list-<n>` capturing input). The app does not see the highlight: swipes do nothing in the app, a click reports the row (row 0 comes without an index), and rows are read against the page as drawn. Windows of at most 20 rows (64-byte names) start at the controller's anchor (top, the chat just left, or after `More chats...`) with `Back to top` last; topic previews are gone. Background changes to a list the user has swiped are held (footer `New activity`) until a rebuild the user causes. A refused native page falls back to the old text list for good. Simulator-verified: page accepted, up/down move the box silently, clicks carry the index (not the name), rebuilds reset the box to row 0. Hardware-unverified: momentum, ring clicks, scroll/echo events, item limits. Details: `docs/UI_INVARIANTS.md` section 1.6.

## Pending Checklist

- Validate `tele-glance-1.0.33.ehpk` on real G2 hardware to confirm the simulator input and event-listener fixes on device.
- If hardware clicks still fail, add a temporary debug screen or backend log endpoint that displays the raw last Even Hub event payload on the glasses/browser.
- Public setup docs now use `https://github.com/jalatif/even-g2-tele-glance.git`.
- Decide whether public distribution should keep frontend-local StringSession storage or move to encrypted per-user backend storage with real user authentication.
- Add real Telegram typing indicators. Message updates currently use server-sent events plus polling fallback.
- Add production-grade backend process management for device testing, such as a launch script, `uvicorn` service wrapper, health check, and clearer restart instructions.
- The shipped `app.json` network whitelist carries a runtime placeholder `http://<BACKEND_URL>:8787` and does not bake in any per-developer Tailscale IP. `npm run configure:tailscale --prefix web` records this machine's real Tailscale IP in the gitignored `app.local.json`, and packaging swaps it for the placeholder in the generated `.app-build/app.json`, so the .ehpk only carries a specific IP when the developer is actually packaging for their own device test. Tailscale HTTP, Tailscale Serve HTTPS, LAN, and hosted HTTPS backends are all supported by editing the Backend URL in TeleGlance Settings; the whitelist's `localhost`/`127.0.0.1` entries cover the simulator, and `<BACKEND_URL>:8787` is the only entry that needs substitution.
- Add a package/version script that builds Tailscale output and writes a versioned `.ehpk` in one command.
- Before every repack, bump `app.json` `version` first and delete stale `.ehpk` outputs so the workspace only keeps the latest package artifact.
- Add on-device QA cases for phone locked/backgrounded, idle for 2+ minutes, returning from another phone app, root-page exit behavior, and recovery after backend disconnect.
- Add stronger backend tests for real-ish Telethon forum topic pagination and send-message payloads using saved mocked entity fixtures.
- Add a user-facing reconnect/retry state when the backend is unreachable after the packaged app launches.
- Review privacy/security before any external distribution: MTProto credentials, local session file handling, backend network exposure, CORS scope, and whether multi-user hosting is explicitly unsupported.
- Consider rate limiting or debounce on send/transcribe actions so accidental repeated taps do not duplicate Telegram sends.
- Improve audio UX on real hardware after testing actual G2 microphone payloads, including minimum duration, empty transcript handling, and confirmation copy.
- Add a private-build release checklist covering tests, packaging, backend reachability from phone, Telegram auth status, and a short real-message send/receive smoke test.
- Frontend-only feasibility is documented in `docs/NO_BACKEND_FEASIBILITY.md`. Verdict: not achievable for v1 with full feature parity; Whisper in WebView is the blocker.

## Validation Harness

Headless run (Linux, no display): install `libgtk-3-0t64 libwebkit2gtk-4.1-0 libsoup-3.0-0 libjavascriptcoregtk-4.1-0 xvfb`, then `xvfb-run -a npm run test:simulator --prefix web -- --budget-scale 2`. The harness sets `WEBKIT_DISABLE_DMABUF_RENDERER=1 LIBGL_ALWAYS_SOFTWARE=1` for the simulator. The 0.9.x simulator takes ~25 s to answer `/api/ping` (the harness waits up to 90 s and only arms its liveness probe after the first answer). Software rendering is slower than a desktop, so `--budget-scale 2` (or `TELEGLANCE_BUDGET_SCALE`) multiplies every catalog `budgetMs`. Add `--update-goldens` after intentional UI changes.

Every screen the app can show is documented in `docs/UI_INVARIANTS.md` and validated by `scripts/simulator-flow.mjs`. The harness is the source of truth for "does this still work?"; manual smoke tests on real G2 hardware are a follow-up, not a replacement.

When adding a new screen or transition:
1. Add a screen block to `docs/UI_INVARIANTS.md` and the matching entry to `docs/UI_INVARIANTS.json`. The block must include `state`, `render`, `left` (for sidebar-kind screens), `right`, `transitions`, `budgetMs`, and any `apiCalls`/`bridgeCalls`/`eventMustEmit` expectations.
2. Add at least one step to the `steps` array in `UI_INVARIANTS.json` that exercises the new state.
5. Run `npm test --prefix web` to validate the catalog; run `npm run test:simulator --prefix web` to drive the simulator flow.
6. After a green harness run, the `*.glasses.json` render goldens in `web/test/simulator-goldens/` are the source of truth for that step. Commit them alongside the code change. To refresh after intentional content changes, run with `--update-goldens`.

The harness enforces a 1 s latency budget on every state transition. If a step legitimately needs more time (e.g. `sidebarTranscribing` waiting on Whisper), update its `budgetMs` in the catalog and explain why.
Do not replace a blank simulator glasses capture with a macOS desktop screenshot. Desktop captures can contain unrelated windows and create false passes. The harness now reports blank glasses captures honestly; `--fast` is the state/content-focused mode.

**Render golden comparison is the load-bearing signal**; the glasses PNG is for visual review. The harness diffs the structured render model from `[TeleGlanceTest] render` events against `web/test/simulator-goldens/<step>.<locale>.glasses.json`. Render mismatches are reported with a path-based diff (e.g. `panelBody: expected="..." actual="..."`).

**Render contract timeouts are warnings, not failures.** The state predicate already validates the controller reached the target screen. Render events are logged after the native SDK call resolves, and the simulator can take several seconds on the recording flow. If the render never fires within the deadline, the harness downgrades the failure to a warning and the `latestTestEvent` lookup for content validation uses the last successful render instead.

**Simulator death is a SKIPPED marker, not a flow error.** When the spawned simulator stops responding to `/api/ping` for 4+ seconds, the `runFlow` catch block marks the failed step as `SKIPPED — simulator died during step (...)` and breaks the loop. Subsequent steps are skipped by the per-step `executeStep` dead-check guard. The 2s `bridge.timeout` event identifies which SDK call exceeded its budget — that is the bottleneck, not the one the test was waiting for.


- On-phone cache (1.0.68): `web/src/cache/persistentCache.ts` stores the chat list and the newest page of recent threads in Even App SDK storage (400 KB budget, LRU, 7-day max age, account-stamp invalidation, idle-only debounced writes). Stored chats/threads display instantly and are refreshed from the network; threads with unread messages are never opened from the stored page (changed in the offline-first work below). Settings has a Clear cache button; logout and Reset settings also clear it.
- Update stream: the backend sends `: keepalive` comments every 15 s; the phone reconnects with backoff (1–30 s) after an end/error or 45 s of silence and catches up on the open thread and chat list. Live `NewMessage`/`MessageEdited` events carry resolved reply quotes and are merged straight into the open thread. Polling uses `after_id` (Telethon `min_id`) and only falls back to a full page when a full page comes back. `Server-Timing: app;dur=N` is returned on `/api/` responses.

- Failure handling (1.0.71): silent/empty recordings, transcription failures and failed sends all return to the open thread with a short status ("Didn't catch that", "Transcription failed", "Send failed") instead of an error screen. A retry after a failed send goes through the duplicate check, so a message that actually reached Telegram is not sent twice.

- Long-thread performance (1.0.72): message blocks are cached per message object and per messages array, and page windows are built from precomputed line/byte counts (no re-joining text per candidate), so loading older pages no longer reformats the whole loaded thread. The phone message list renders only the latest 60 messages. Desktop measurement: building pages for 3,000 loaded messages went from ~74 ms to ~51 ms; on-device effect not yet measured.

- Picture transfers (1.0.73): the picture for a photo page is sent to the glasses only after scrolling pauses (350 ms), because every swipe past a picture changes its position (new layout, new transfer) and the transfer occupies the glasses link for seconds. Backend message fetches were measured at ~70-90 ms, so slowness while scrolling a thread is client/link side.

- Scroll past photos (1.0.74): while the user is swiping, a photo page is rendered without its image container; once input pauses for 350 ms the page is rebuilt with the picture and the pixels are sent. Swiping past photos therefore no longer queues a rebuild plus image transfer per step. Unverified on the glasses.

- Photo settle cap (1.0.75): the picture is added back after 350 ms of quiet, or after 1.5 s at most even if input keeps arriving (stray firmware input must not keep it off the glasses). An `image.settle` debug event marks each add-back. Cause of "photo never appears" after 1.0.74 not confirmed; this cap is a guard against the settle timer being reset forever.

- No new-message takeover (1.0.76): new chat activity no longer switches the glasses to the `newMessage` prompt (the Even app already notifies natively). On the chat list the new badge/preview is just applied to the list; a sleeping screen stays asleep with its list updated. Messages arriving in the thread you have open still appear in it. The `newMessage` screen/handler remains in the code but is no longer entered.

- Optional Groq transcription (backend): with `GROQ_API_KEY` set in the root `.env`, `/api/transcribe` sends recordings to Groq's hosted Whisper (`GROQ_STT_MODEL`, default `whisper-large-v3-turbo`) and falls back to the local faster-whisper model if Groq errors. Unset = fully local (default `WHISPER_MODEL=base`, int8, beam 1). Audio leaves the machine when the key is set. Uses stdlib `urllib`, no new dependency.

- Photo caches (1.0.77): the phone keeps up to 64 prepared pictures in memory (was 16) and the backend 128 (was 48). The `image` debug event now carries `durationMs` (how long `updateImageRawData` took), so the glasses-link transfer time can finally be measured instead of assumed.

- Photos on the phone (1.0.78): prepared pictures are saved in Even App SDK storage (`PersistentCache.putPhoto/getPhoto`, one key per picture, own 2.5 MB LRU budget kept apart from the 400 KB message budget, 7-day max age, account-stamp invalidation, cleared by Clear cache / logout / Reset settings). `loadPhoto` order: memory -> phone storage -> backend. A picture bigger than a quarter of the photo budget is not stored. Real storage speed/limits for this volume are unverified on the phone.

- Photo store (1.0.79): the stored-picture budget is 7.5 MB (was 2.5 MB) and pictures no longer expire; only the size budget removes them, least recently used first. Messages keep the 7-day expiry (they can be edited or deleted; a picture never changes for a given message).

- Debug timing notes (1.0.80): with the Debug events setting on, the phone also posts `image-transfer` (bytes, ok, durationMs of `updateImageRawData`) and `page-rebuild` (durationMs, accepted, withImage) notes to `/api/debug/events`; the backend logs each as `debug-note {...}` (`docker logs teleglance | grep debug-note`). The setting itself lives in the phone's Settings page and cannot be changed from the backend.

- Rich messages and no message card (1.0.81): bot messages such as ARIA's carry their body in Telegram's `rich_message` (page blocks) with an empty `message`, so they used to render blank. `message_content.rich_text` flattens the blocks to plain text (styling dropped, tables as `a | b` rows, lists as `- item`, code blocks keep their lines, quotes get `> `) and is used by `_message_readable_text` and `reply_preview`. The bordered message card (25+ words, 3 rows per part) was removed: every message flows in the thread, and a message taller than one 7-row page is cut into page-sized blocks (`formatMessageBlocks`) so it scrolls normally. The `panelBox` plumbing in the bridge/controller is now unused by messages.

- Faster glasses startup (1.0.82): `init()` starts the chat-list request, reads the stored chat list and draws it as the very first page, so a launch with a stored list never shows "Checking Telegram session..." (that screen remains only when nothing is stored). The bridge now sends full page rebuilds one at a time (`rebuildInFlight`): the newest screen waits (`render.queued` event) and goes out when the host answers, or after 3 s (`REBUILD_MAX_WAIT_MS`) if it never does. Evidence behind it: with Debug events on, startup showed ~12 rebuilds in 30 s, several taking 2-2.8 s and being refused (`accepted: false`), each refusal stepping the layout tier down; overlapping rebuilds are the suspected cause, not yet confirmed on the glasses. `AppContext` no longer awaits the settings write to phone storage before creating the controller. The first `/api/chats` after a backend restart is slow (~10 s measured) because Telegram has to reconnect; later calls take ~0.2 s.

- Startup page fix and error reports (1.0.83): the 1.0.82 launch could leave the glasses without the interactive page (no swipes, presses only, no page rebuilds in the debug trail). Likely cause, not confirmed: 1.0.82 started drawing the stored chat list as a full sidebar page through the host's one-time `createStartUpPageContainer`, which every earlier build only ever used for a plain text page. The bridge now always sends that startup call a plain text page (for a sidebar it carries the chat list text, `startupBootstrapped`) and applies the interactive layout right after as a normal rebuild (queued as the pending screen). If the startup call itself is refused it falls back to the old direct path once. Uncaught errors and unhandled promise rejections are sent as `js-error` debug notes (`docker logs teleglance | grep js-error`) when Debug events is on. Reading the app's recent debug events without the phone: run a small Python script inside the container that builds an `X-TeleGlance-Auth` header with `app.services.secure_auth.encrypt_payload` and the container's `TELEGLANCE_SHARED_SECRET`, calls `GET http://127.0.0.1:8787/api/debug/events` and decrypts the `encryptedPayload` (events are kept in memory, last 100).

- Pictures wait for their page (1.0.84): since 1.0.82 full rebuilds are queued one at a time, but the controller sent a picture's pixels right after handing the page to the bridge, so they could reach the glasses while the previous page (with the 20x20 placeholder in the picture slot) was still on screen; the new page then landed with an empty slot ("image gone after scrolling back", `sendFailed`/`undefined` image-transfer notes). `GlassesBridge.pageSettled()` resolves when no rebuild is in flight or waiting (max 4 s) and `showPanelImage` awaits it after fetching the picture and before re-checking that the page is still the one shown. Not yet confirmed on the glasses. Backend photo fetch measured 170-310 ms (first after a quiet spell ~1.2 s), glasses-link transfer 130-720 ms typical with rare multi-second stalls/8 s timeouts.
- Offline-first startup (offline-first branch, unreleased): stored data stays usable however slow the backend is. When the network chat list arrives after the user has left the stored list (opened a chat, error screen, sleep), it replaces every carried copy (`chats` in the current state, its `back`/`previous`) without moving the user; the startup retry runs from any screen. A thread with unread messages opens from its stored page with `Updating...` and no read marks or divider; when the fresh page lands the normal unread planning runs on it (merged with the stored page when they overlap), or the user's place is kept if they scrolled up (`staleThreadKey`, `applyFreshPageToStaleOpen`). Forum topic lists are stored too (`PersistentCache.putTopics/getTopics`, same budget, age and account rules) and open a forum chat at once, refreshed behind it. A failed background refresh of stored data shows `Offline` (topics footer included) instead of the error screen; polling, stream reconnect or foreground retry it; an expired session still signs out. Picture GETs get a 45 s timeout and never count toward the backend failure streak/backoff; a failed picture is retried once after 4 s while still on screen and again whenever its page is drawn.
- Shared speech service (shared-speech branch, unreleased): with `SPEECH_SERVICE_URL` set, `/api/transcribe` asks that service first (`server/app/services/speech_service.py`) and uses the local model only when it is away, busy, broken or late; the local model is then loaded on demand and dropped after 10 idle minutes (`LOCAL_IDLE_SECONDS`). Queue wait 10 s + service timeout (15 s, at most 25 s) + 25 s for the local model stay within the phone's 60 s. The phone sends the open thread as `context` (`web/src/controller/speechContext.ts`), sealed inside the multipart upload like a request body, and calls `/api/transcribe/warm` when recording begins; a 404 from an older backend stops that for the session. Context must never reach a log, Groq or a custom STT URL. Unset, the backend behaves as before.
