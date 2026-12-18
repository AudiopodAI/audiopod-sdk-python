# Changelog

## 2.15.0 — 2026-12-18

### Added — speaker count and crosstalk on speaker extraction (PLAT-4799)

- `speaker.extract(..., num_speakers=, min_speakers=, max_speakers=,
  overlap_mode=)`, sync and async. `overlap_mode` is `"separate"`,
  `"duplicate"` or `"exclusive"`. Anything you leave out is not sent, so
  existing calls are unchanged.

### Added — format conversion (PLAT-4877)

- `media_converter.convert(output_format, file= or url=, ...)` converts audio
  and video and returns a `download_url`. `media_converter.get_job(job_id)`
  looks a job up.

### Fixed

- A failed speaker job now raises with the server's reason instead of
  "Unknown error".
- `transcription.get_transcript(format="txt" | "srt" | "vtt")` returns the text.
  It used to fail trying to read the file as JSON.
- `transcription.list_jobs(skip=)` now skips; the API calls it `offset`.
- CLI: `audiopod transcribe` and `audiopod stems` crashed before sending
  anything. Both work again, and `transcribe` honours `--format` and `--out`.

### Removed

- CLI: `audiopod jobs`. It called `/api/v1/jobs/{id}`, which the API does not
  serve. Use the service's `get_job(job_id)` instead.

## 2.14.0 — 2026-12-14

### Changed — safer requests and polling (PLAT-4805)

- Separate timeouts: `connect_timeout` (new, default 10 s) for opening the
  connection and `timeout` (default 30 s) for waiting on the response.
- Every POST now carries an `Idempotency-Key` header (a UUID4 per call, reused
  on that call's retries). Music submits (`generate`, `instrumental`, `song`,
  `rap`, `simple`, `cover`, `reference`, `extract_stem`, `compose`,
  `record_score`, `generate_v3`, `revise_score`) take `idempotency_key=` to
  pass your own, so a retry after a lost response returns the original job
  instead of charging for a second one.
- Retries: connection errors, timeouts and 502/503/504 are retried at most
  twice (about 1 s, then 3 s, with jitter). GETs always; POSTs only on routes
  that dedupe on the key (music today). A 4xx is never retried; 429 keeps
  honouring `Retry-After` (sync client). Previously the sync client retried
  every POST, including after a read timeout, which could start a second job.
  `max_retries=0` turns retries off.
- Wait helpers sleep the server's `poll_after_seconds` when the status response
  has it, else the old interval; the music waits keep polling through a
  network blip or 502/503/504 instead of failing.

### Fixed

- `speaker.diarize/extract(wait_for_completion=True)` polled
  `/api/v1/jobs/{id}`, which the API does not serve; it now polls
  `/api/v1/speaker/jobs/{id}` (PLAT-4692).

### Deprecated

- `client.translation` and `client.video` called routes the API does not serve
  (`/api/v1/translation`, `/api/v2/video`), so every call 404ed. Their methods
  now raise `AudioPodError` saying so.

## 2.13.0 — 2026-12-09

### Added — TTS engine choice (WEB-1388)

- `voice.generate_speech(..., engine=, style=, instructions=)` — pick the
  engine per request (`"audiosonic"` for AudioSonic, `"gemini_tts"` for
  Gemini TTS, `"openai_tts"` for OpenAI TTS). Omit `engine` to use the voice's
  own engine; a voice the engine cannot speak with is a 422. `style` (at most
  500 characters) and `instructions` (at most 1,000 characters) apply only to
  engines that list those params and are ignored on the others.
- `voice.list_tts_engines()` — the engines available now (`default_engine`
  and `engines`, each with `id`, `label`, `languages` and `params`).
- `voice.list_voices(engine=)` — keep only the voices that engine can speak
  with.

### Changed

- Music: `audiomusic-v1.5` is retired from the model docstring; use
  `audiomusic-v2` (PLAT-4776).
- README links the public example repos (PLAT-4047).

### Podcast episodes: stereo master and busy responses (WEB-1370)

- Every podcast episode, API included, is now a mastered stereo file at -16
  LUFS: MP3 192 kbps plus WAV (was mono, MP3 128 kbps).
- While a paid step is running for a project, paid podcast requests and
  outline/transcript saves return 409 with `Retry-After`; nothing is charged.
- Projects report `master_pending` and `master_update_failed` while the
  episode is re-mastered after a single-line re-voice.
- No SDK code change.

## 2.12.0 — 2026-10-16

### Added — sentence-level re-narration (PLAT-3970)

When you edit a paragraph that is already narrated, AudioPod re-narrates only
the sentences you changed when the edit is small (otherwise the whole passage)
and bills only the changed sentences' characters. A passage's first
regeneration is free, and if a sentence-level take does not blend in, the whole
passage is re-narrated at no extra charge beyond the quote.

- `narrate_paragraph(..., mode=)` — `"auto"` (server default) narrates only
  the changed sentences when the edit is small, otherwise the whole passage;
  `"sentence"` requires it (409 `sentence_mode_unavailable` with a `reason`
  when not possible); `"passage"` always narrates the whole passage.
- `batch_narrate(..., mode=)` — `"auto"` or `"passage"`. The response adds
  `skipped_no_audible_change`.
- `cost_estimate(project_id, chapter_id=, paragraph_id=, mode=)` — new
  optional filters and `mode` (`"auto"` or `"passage"`).
- An edit with no audible change (quote marks, spacing) returns
  `status: "skipped"` with `billing.reason == "no_audible_change"`, no charge.
- Typed responses: `NarrateParagraphResponse`, `NarrationBilling` (`mode`,
  `billed_chars`, `passage_chars`, `changed_sentences`, `reason`),
  `BatchNarrationResponse`, `ParagraphTake` (`kind`, `base_take_id`,
  `changed_ranges`) and `SentenceEditsBreakdown` (`breakdown.sentence_edits` on
  the project cost) in `audiopod.services.audiobook`.
- `get_cost(project_id)` — new: `GET /audiobook/projects/{id}/cost`, the book's
  actual cost (`totals`, `breakdown`, `chapters`, `partial`, `notes`, `as_of`),
  typed as `ProjectCost`.
- Invalid `mode` values raise `ValueError` before any request.

## 2.11.1 — 2026-10-16

### Fixed — readable API errors when `detail` is an object (PLAT-3961)

When the API returns a structured error (`{"detail": {"message": ..., ...}}`),
`APIError` now shows `detail.message` instead of the raw dict.

## 2.11.0 — 2026-10-14

### Added — `create_voice(..., wait_for_ready=True)` (PLAT-3976)

A new clone is `PENDING` while it processes, and speech with it fails until it
is `COMPLETED`. `create_voice` now takes `wait_for_ready` (default `False`),
`timeout` and `poll_interval`, and polls the voice status until it is usable;
a failed or cancelled clone raises `AudioPodError` with the reason. The poll is
also public as `client.voice.wait_for_voice_ready(voice_or_id)`. Sync and
async. `audiopod clone` waits too, and no longer crashes on an unknown
`files=` argument.

### Changed — 401 and 402 errors say how to fix them

`AuthenticationError` now says to set `AUDIOPOD_API_KEY` and where to create a
key. `InsufficientBalanceError` explains that API-key calls are paid from the
prepaid API wallet first and then the account's credits, and how to top up
either, and now reads the server's message and `required_cents` /
`available_cents` from the nested `detail` object (they were always `None`).
Exception classes are unchanged.

### Fixed — form requests without a file reach the API as a form (PLAT-3976)

Requests that send form fields but no file were posted with the client's
default `Content-Type: application/json`, so the API ignored every field.
`client.voice.generate_speech(...)` failed with 422 (`input_text` missing), and
URL-based `stem_extraction.separate(url=...)`, `midi.convert(url=...)`,
`denoiser.denoise(url=...)` and `speaker.diarize(url=...)` arrived without
their URL. The sync client now lets `requests` set the form content type, and
`AsyncClient` (which dropped the fields entirely) sends them urlencoded.

### Fixed — `denoiser.denoise(mode=...)` is honoured

The mode is now sent as the API's `quality_mode` field. It used to be sent as
`mode`, which the API ignored, so every job ran at the `"studio"` default.
`mode` now defaults to `None` (server default, `"studio"`), which keeps that
behaviour for callers that never set it.

### Fixed — `music.generate(..., wait_for_completion=True)` polls the right job

The create endpoints answer `{"job": {"id": N}, "message": ...}`; the SDK read
only a flat `id` / `job_id` and polled job `None`. Same fix for `instrumental`,
`song`, `rap`, `cover`, `reference` and `extract_stem`.

### Fixed — `speaker.diarize(num_speakers=...)` is honoured

The API reads `num_speakers` from the query string; it was sent as a form field
and dropped. Sync and async clients both send it as a query parameter now.

### Docs

README opens with a one-call quickstart per task and a "Using with AI agents"
section; `examples/` adds `fastapi-transcribe` and `stems-cli`.

## 2.10.1

### Fixed — an empty selection no longer means "the whole book" (PLAT-3944)

`auto_direct`, `batch_narrate`, `start_narration` and `start_export` (and the
wrappers built on them) now raise `ValueError` for an explicitly empty
`chapter_ids`, `paragraph_ids` or `include_chapters` list, e.g.
`chapter_ids is empty; pass None to use the whole book`. Previously
`auto_direct(chapter_ids=[])` dropped the list and directed the whole book
again. Pass `None` (or omit the argument) to use the whole book; the API itself
now rejects an empty list with 400 `empty_selection`.

## 2.10.0

### Added — Score-first music (v3)

New `client.music` methods for AudioMusic v3, where the song is written as an
editable score (ABC notation) first and the audio is rendered from it:

- `v3_availability()` — `{"available", "revise"}`: whether v3, and score
  revision, are offered for your account.
- `compose(...)` — write a score only, no audio (`POST /music/v3/plan`). Bring
  your own `lyrics`, or send a `description` (with optional `target_seconds`
  30–300 and `language`) and AudioPod writes the lyrics first.
- `revise_score(...)` — change a score in plain English (`POST /music/v3/revise`),
  narrowed by `section` or `bars`; returns a new score-only job whose
  `score_comparison.changed_bars` is `{voice: [[start, end], ...]}`. Available
  when enabled for your account. `idempotency_key` is sent as the
  `Idempotency-Key` header.
- `record_score(...)` — render audio from a score (`POST /music/v3/edit`). Omit
  `abc` to record the source job's score as it is (fetched via `get_score`).
- `generate_v3(...)` — score and audio in one call (`POST /music/v3/generate`).
- `get_v3_job()`, `get_score()`, `list_v3_jobs()`, `wait_for_v3_job()`.
- Client-side validation mirroring the server limits (`ValidationError`).
- `Client.request` / `AsyncClient.request` accept an optional `headers` dict.

### Changed

- The `quality` argument on the v2 music methods is deprecated and no longer
  needed: every plan now gets the highest-quality music model at the standard
  rate. It is still accepted and is only sent when passed explicitly.
- `audiopod.__version__` now matches the package version.
