"""
Audiobook Service - Turn a manuscript into a finished, ACX-compliant audiobook.

The full pipeline, end to end: create a project, add a manuscript (upload a
PDF/EPUB, paste text, or generate from a prompt), narrate it, export an
ACX-compliant package, and download it. Use :meth:`AudiobookService.produce`
for the whole flow in one call, or drive each step yourself.
"""

import time
import warnings
from typing import Any, Dict, List, Literal, Optional, Tuple, TypedDict

from ..exceptions import APIError
from .base import BaseService
from .._http import poll_delay

_BASE = "/api/v1/audiobook"

# PLAT-3970: how an edited, previously narrated passage is re-narrated.
NARRATION_MODES = ("auto", "sentence", "passage")
# Batch runs and cost estimates have no strict "sentence" mode.
BATCH_NARRATION_MODES = ("auto", "passage")

NarrationMode = Literal["auto", "sentence", "passage"]
BatchNarrationMode = Literal["auto", "passage"]


class NarrationBilling(TypedDict, total=False):
    """The ``billing`` object on a ``narrate_paragraph`` response.

    ``mode``, ``billed_chars``, ``passage_chars``, ``changed_sentences`` and
    ``reason`` describe how an edited passage was re-narrated and billed.
    """

    is_free_regen: bool
    estimated_credits: int
    estimated_chars: int
    estimated_seconds: float
    take_number_after: int
    #: ``"sentence"`` (only the changed sentences), ``"passage"`` (the whole
    #: passage) or ``"none"`` (nothing audible changed; nothing narrated).
    mode: Literal["sentence", "passage", "none"]
    #: Characters billed (equal to ``estimated_chars``); 0 when free.
    billed_chars: int
    passage_chars: int
    changed_sentences: Optional[int]
    #: Why the whole passage is narrated, or ``"no_audible_change"``.
    reason: Optional[str]
    skipped: bool


class NarrateParagraphResponse(TypedDict, total=False):
    """Response of ``narrate_paragraph``. ``status`` is ``"skipped"`` (with
    ``billing.reason == "no_audible_change"``) when the edit is not heard."""

    task_id: Optional[str]
    job_id: Optional[int]
    paragraph_id: str
    status: str
    engine: Optional[str]
    billing: NarrationBilling


class BatchNarrationResponse(TypedDict, total=False):
    """Response of ``batch_narrate``."""

    job_id: Optional[int]
    total_paragraphs: int
    skipped_paragraphs: int
    skipped_needs_review: int
    #: Of ``skipped_paragraphs``: edits with no audible change, kept as is and
    #: not charged. Send ``mode="passage"`` to re-narrate them anyway.
    skipped_no_audible_change: int
    estimated_completion_time: Optional[str]
    engine: Optional[str]
    run_id: Optional[str]
    warning: Optional[Dict[str, Any]]


class ParagraphTake(TypedDict, total=False):
    """One History entry (take) of a paragraph."""

    id: str
    paragraph_id: str
    take_number: int
    text: str
    voice_id: Optional[int]
    audio_file_path: Optional[str]
    duration_seconds: Optional[float]
    created_at: str
    #: ``"full"``, ``"spliced"`` (only the changed sentences were narrated
    #: into ``base_take_id``) or ``"splice_fallback"`` (an edit narrated as the
    #: whole passage so the change blends in).
    kind: Literal["full", "spliced", "splice_fallback"]
    base_take_id: Optional[str]
    #: ``[start, end)`` character ranges of ``text`` newly narrated (spliced).
    changed_ranges: Optional[List[List[int]]]


class SentenceEditsBreakdown(TypedDict, total=False):
    """``breakdown.sentence_edits`` on ``GET /audiobook/projects/{id}/cost``."""

    count: int
    characters: int
    cents: int
    credits: int
    free_count: int


class CostAmount(TypedDict, total=False):
    characters: int
    cents: int
    credits: int


class CostRegenerations(CostAmount, total=False):
    count: int


class CostTotals(TypedDict, total=False):
    charged_cents: int
    refunded_cents: int
    net_cents: int
    charged_credits: int
    refunded_credits: int
    net_credits: int
    characters_billed: int


class CostBreakdown(TypedDict, total=False):
    first_narration: CostAmount
    regenerations: CostRegenerations
    free_regenerations: int
    review_approvals: int
    sentence_edits: SentenceEditsBreakdown


class ChapterCost(TypedDict, total=False):
    chapter_id: str
    chapter_number: int
    title: str
    characters: int
    cents: int
    credits: int


class ProjectCost(TypedDict, total=False):
    """Response of ``get_cost``: what narrating the book has actually cost."""

    project_id: str
    currency: str
    #: ``"api_wallet"``, ``"credits"`` or ``"mixed"``.
    billing_lane: str
    totals: CostTotals
    breakdown: CostBreakdown
    chapters: List[ChapterCost]
    partial: bool
    notes: List[str]
    as_of: str


def _check_mode(mode: Optional[str], allowed: Tuple[str, ...]) -> None:
    if mode is not None and mode not in allowed:
        raise ValueError(f"mode must be one of {', '.join(allowed)}; got {mode!r}")

# Project statuses that mean "the manuscript is not parsed yet". `draft` is a
# project that has never been given a manuscript; `parsing` is a parse in flight
# (a re-parse re-enters `parsing` with an old `parsing_completed_at` still set,
# so status wins over the timestamp).
_PARSE_PENDING_STATUSES = frozenset({"draft", "parsing", "pending", "queued"})
# Statuses that mean the parse will never finish.
_PARSE_FAILED_STATUSES = frozenset({"failed", "error", "canceled", "cancelled"})


def _check_selection(name: str, value: Optional[List[Any]]) -> None:
    """Reject an explicit empty selection list before it reaches the server.

    ``None`` means "the whole book". An empty list used to be read the same
    way and re-billed the whole book; the API now answers it with 400
    ``empty_selection`` (PLAT-3943), so fail fast with a clear message.
    """
    if value is not None and len(value) == 0:
        raise ValueError(f"{name} is empty; pass None to use the whole book")


class AudiobookService(BaseService):
    """
    Service for automated audiobook production.

    Example:
        ```python
        from audiopod import Client

        client = Client()

        # One-call production: manuscript in, ACX package out
        result = client.audiobook.produce(
            title="The Lighthouse Keeper",
            author="A. P. Tester",
            file="book.epub",
            voice_id=387,
        )
        print(result["download_url"])

        # Or drive each step
        project = client.audiobook.create_project(title="My Book", author="Me")
        up = client.audiobook.upload_manuscript(project["id"], file="book.epub")
        client.audiobook.parse_manuscript(project["id"], up["file_key"], "book.epub")
        client.audiobook.narrate(project["id"], voice_id=387)      # waits by default
        export = client.audiobook.export(project["id"])            # waits by default
        dl = client.audiobook.download(project["id"], export["job_id"])
        ```
    """

    # ------------------------------------------------------------------ projects
    def create_project(
        self,
        title: str,
        author: Optional[str] = None,
        description: Optional[str] = None,
        isbn: Optional[str] = None,
        genre: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Create an audiobook project. ``title`` is required."""
        body = {"title": title}
        for k, v in {"author": author, "description": description, "isbn": isbn, "genre": genre}.items():
            if v is not None:
                body[k] = v
        body.update(kwargs)
        if self.async_mode:
            return self._async_request("POST", f"{_BASE}/projects", json_data=body)
        return self.client.request("POST", f"{_BASE}/projects", json_data=body)

    def list_projects(
        self,
        page: int = 1,
        per_page: int = 20,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        List your audiobook projects (paginated).

        ``page`` is 1-based; ``per_page`` is capped at 100 by the API.

        ``skip``/``limit`` are **deprecated** — the API has always spoken
        ``page``/``per_page``, so the old arguments were silently dropped and
        every caller got page 1. When supplied they are translated
        (``page = skip // per_page + 1``) and a ``DeprecationWarning`` is raised.
        """
        page, per_page = self._page_params(page, per_page, skip, limit)
        params = {"page": page, "per_page": per_page}
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/projects", params=params)
        return self.client.request("GET", f"{_BASE}/projects", params=params)

    def get_project(self, project_id: str, include_chapters: bool = False) -> Dict[str, Any]:
        """
        Get a single project.

        Pass ``include_chapters=True`` to get the project's chapters inline (a
        ``chapters`` array) instead of a second call to :meth:`list_chapters`.
        """
        # Sent as a string: aiohttp rejects bool query values outright, and
        # FastAPI parses "true" to True on the other end.
        params = {"include_chapters": "true"} if include_chapters else None
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/projects/{project_id}", params=params)
        return self.client.request("GET", f"{_BASE}/projects/{project_id}", params=params)

    def delete_project(self, project_id: str) -> Dict[str, Any]:
        """Delete a project."""
        if self.async_mode:
            return self._async_request("DELETE", f"{_BASE}/projects/{project_id}")
        return self.client.request("DELETE", f"{_BASE}/projects/{project_id}")

    # --------------------------------------------------------------- manuscript
    def upload_manuscript(self, project_id: str, file: str) -> Dict[str, Any]:
        """Upload a manuscript file (PDF, EPUB, DOCX, or TXT). Returns a ``file_key``."""
        files = self._prepare_file_upload(file, field_name="file")
        if self.async_mode:
            return self._async_request("POST", f"{_BASE}/projects/{project_id}/manuscript/upload", files=files)
        return self.client.request("POST", f"{_BASE}/projects/{project_id}/manuscript/upload", files=files)

    def parse_manuscript(
        self,
        project_id: str,
        file_key: str,
        filename: str,
        force: Optional[bool] = None,
        auto_direction: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Parse an uploaded manuscript into chapters (async; returns a parse ``job_id``).

        ``force`` re-parses a project that already has chapters. Destructive:
        existing chapters and paragraphs are replaced.

        ``auto_direction`` runs :meth:`auto_direct` automatically once parsing
        finishes, so the book narrates expressively without a second call. It
        defaults to **off for API-key callers** (this SDK) so an integration's
        narration does not change without asking — pass ``True`` to opt in.

        Both are tri-state: ``None`` (the default) omits the field entirely,
        which is NOT the same as ``False``. Absent means "use the default for my
        auth method"; ``auto_direction=False`` is an explicit "parse but leave
        my directions alone".
        """
        # The endpoint takes form fields (not JSON); send them as multipart
        # fields via (None, value) tuples so the client emits multipart/form-data.
        files: Dict[str, Any] = {
            "file_key": (None, file_key),
            "filename": (None, filename),
        }
        # Form fields are strings on the wire. Lower-case "true"/"false" is the
        # canonical spelling the API reference documents; the server also
        # accepts other casings and "1"/"yes"/"on", but sending the documented
        # form keeps the request identical to the one in the docs.
        if force is not None:
            files["force"] = (None, "true" if force else "false")
        if auto_direction is not None:
            files["auto_direction"] = (None, "true" if auto_direction else "false")
        if self.async_mode:
            return self._async_request("POST", f"{_BASE}/projects/{project_id}/manuscript/parse", files=files)
        return self.client.request("POST", f"{_BASE}/projects/{project_id}/manuscript/parse", files=files)

    def paste_text(self, project_id: str, text: str) -> Dict[str, Any]:
        """Add a manuscript by pasting raw text."""
        if self.async_mode:
            return self._async_request("POST", f"{_BASE}/projects/{project_id}/manuscript/paste", json_data={"text": text})
        return self.client.request("POST", f"{_BASE}/projects/{project_id}/manuscript/paste", json_data={"text": text})

    def generate_book(
        self,
        project_id: str,
        prompt: str,
        title: Optional[str] = None,
        audience: Optional[str] = None,
        tone: str = "warm",
        chapter_count: int = 3,
        words_per_chapter: int = 600,
    ) -> Dict[str, Any]:
        """Draft an original manuscript from a prompt, then chapter it."""
        body: Dict[str, Any] = {"prompt": prompt, "tone": tone,
                                "chapter_count": chapter_count, "words_per_chapter": words_per_chapter}
        if title is not None:
            body["title"] = title
        if audience is not None:
            body["audience"] = audience
        if self.async_mode:
            return self._async_request("POST", f"{_BASE}/projects/{project_id}/manuscript/generate", json_data=body)
        return self.client.request("POST", f"{_BASE}/projects/{project_id}/manuscript/generate", json_data=body)

    # ----------------------------------------------------------------- chapters
    def list_chapters(
        self,
        project_id: str,
        page: int = 1,
        per_page: int = 50,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        List chapters in a project (paginated).

        ``page`` is 1-based; ``per_page`` is capped at 500 by the API.
        ``skip``/``limit`` are **deprecated** — see :meth:`list_projects`.
        """
        page, per_page = self._page_params(page, per_page, skip, limit)
        params = {"page": page, "per_page": per_page}
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/projects/{project_id}/chapters", params=params)
        return self.client.request("GET", f"{_BASE}/projects/{project_id}/chapters", params=params)

    def get_chapter(self, project_id: str, chapter_id: str) -> Dict[str, Any]:
        """Get a single chapter."""
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/projects/{project_id}/chapters/{chapter_id}")
        return self.client.request("GET", f"{_BASE}/projects/{project_id}/chapters/{chapter_id}")

    def update_chapter(self, project_id: str, chapter_id: str, **fields: Any) -> Dict[str, Any]:
        """Edit a chapter (``title``, ``content``, ``skip_narration``, ``voice_id``, ``narration_notes``)."""
        if self.async_mode:
            return self._async_request("PUT", f"{_BASE}/projects/{project_id}/chapters/{chapter_id}", json_data=fields)
        return self.client.request("PUT", f"{_BASE}/projects/{project_id}/chapters/{chapter_id}", json_data=fields)

    def regenerate_chapter(
        self, project_id: str, chapter_id: str, voice_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """Re-render a whole chapter's audio (e.g. after an edit).

        Posts to ``/narration/batch``. The older
        ``/chapters/{chapter_id}/regenerate`` route is deprecated and returns
        410 Gone unconditionally — as ``/narration/start`` does — so every call
        through this method used to fail outright.

        ``include_completed`` is always true here: a chapter being RE-rendered
        already has audio, and without it every paragraph is skipped and the
        call 400s with "No eligible paragraphs to narrate".

        The return shape changed with the route — this now returns a queued
        batch job (``job_id``, ``total_paragraphs``, ``skipped_paragraphs``),
        not a finished chapter. Poll :meth:`narration_progress` for completion.
        """
        body: Dict[str, Any] = {
            "chapter_ids": [chapter_id],
            "include_completed": True,
        }
        if voice_id is not None:
            body["voice_id"] = voice_id
        path = f"{_BASE}/projects/{project_id}/narration/batch"
        if self.async_mode:
            return self._async_request("POST", path, json_data=body)
        return self.client.request("POST", path, json_data=body)

    # --------------------------------------------------------------- paragraphs
    def list_paragraphs(
        self,
        project_id: str,
        chapter_id: str,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        List a chapter's paragraphs, ordered by position.

        Pagination is optional: with ``page``/``per_page`` omitted the API
        returns every paragraph in the chapter.
        """
        params: Dict[str, Any] = {}
        if page is not None:
            params["page"] = page
        if per_page is not None:
            params["per_page"] = per_page
        path = f"{_BASE}/projects/{project_id}/chapters/{chapter_id}/paragraphs"
        if self.async_mode:
            return self._async_request("GET", path, params=params or None)
        return self.client.request("GET", path, params=params or None)

    def narrate_paragraph(
        self,
        project_id: str,
        paragraph_id: str,
        mode: Optional[NarrationMode] = None,
        **options: Any,
    ) -> NarrateParagraphResponse:
        """
        Generate (or regenerate) audio for a single paragraph; records a take.

        ``mode`` chooses how an edited, already narrated
        paragraph is re-narrated: ``"auto"`` (server default) narrates only the
        changed sentences when the edit is small and bills only their
        characters, otherwise the whole passage; ``"sentence"`` requires that
        and raises on 409 ``sentence_mode_unavailable``; ``"passage"`` always
        narrates the whole passage. An edit with no audible change returns
        ``status == "skipped"`` with ``billing.reason == "no_audible_change"``
        and is not charged.

        Options: ``voice_id``, ``text_override``, ``narration_speed``,
        ``narration_style``, ``emotion``, ``character_name``, ``direction``.
        Returns the queued ``task_id`` plus a ``billing`` breakdown (first take
        billed, first regen free). Raises on 402 when credits are short and on
        409 when the paragraph is locked.

        ``direction`` is a short performance note the narrator acts on, e.g.
        ``"urgent, low, barely audible"``. The field accepts up to 500
        characters, but only the first ~110 shape the performance — write one
        instruction of roughly a dozen words. A longer one comes back with a
        ``warnings`` entry saying how much is not voiced.
        """
        _check_mode(mode, NARRATION_MODES)
        body = {k: v for k, v in options.items() if v is not None}
        if mode is not None:
            body["mode"] = mode
        path = f"{_BASE}/projects/{project_id}/paragraphs/{paragraph_id}/narrate"
        if self.async_mode:
            return self._async_request("POST", path, json_data=body)
        return self.client.request("POST", path, json_data=body)

    def batch_narrate(
        self,
        project_id: str,
        voice_id: Optional[int] = None,
        chapter_ids: Optional[List[str]] = None,
        paragraph_ids: Optional[List[str]] = None,
        include_completed: bool = False,
        include_locked: bool = False,
        include_skipped: bool = False,
        narration_settings: Optional[Dict[str, Any]] = None,
        mode: Optional[BatchNarrationMode] = None,
    ) -> BatchNarrationResponse:
        """
        Queue one job that narrates the selected paragraphs sequentially.

        ``mode``: ``"auto"`` (server default) re-narrates only
        the changed sentences of small edits; ``"passage"`` narrates whole
        passages. Edits with no audible change are skipped and counted in
        ``skipped_no_audible_change``.

        With both ``chapter_ids`` and ``paragraph_ids`` omitted the whole
        project is narrated. Already-completed, locked and skip-flagged
        paragraphs are excluded unless the matching ``include_*`` flag is set.
        Returns ``job_id``, ``total_paragraphs`` and ``skipped_paragraphs``.

        ``narration_settings`` is passed through verbatim. The key that matters
        most for how a book SOUNDS is ``delivery_mode``:

        * ``"stable"`` — one steady narrator across hundreds of paragraphs, at
          the cost of performance range. This is the default for books.
        * ``"balanced"`` — between the two.
        * ``"creative"`` — the most range; the read a narrative title usually
          wants.

        ``speed`` (0.5–2.0) and ``language`` (a bare subtag such as ``"it"``,
        overriding the project's) are also honoured here.

        To re-narrate a book that is already finished, pass
        ``include_completed=True`` — otherwise every paragraph is skipped and
        the call 400s with "No eligible paragraphs to narrate".

        Raises ``ValueError`` if a selection list (``chapter_ids`` / ``paragraph_ids``) is passed
        explicitly empty; pass ``None`` to use the whole book.
        """
        _check_selection("chapter_ids", chapter_ids)
        _check_selection("paragraph_ids", paragraph_ids)
        _check_mode(mode, BATCH_NARRATION_MODES)
        body: Dict[str, Any] = {
            "include_completed": include_completed,
            "include_locked": include_locked,
            "include_skipped": include_skipped,
            "narration_settings": narration_settings or {},
        }
        if voice_id is not None:
            body["voice_id"] = voice_id
        if chapter_ids is not None:
            body["chapter_ids"] = chapter_ids
        if paragraph_ids is not None:
            body["paragraph_ids"] = paragraph_ids
        if mode is not None:
            body["mode"] = mode
        path = f"{_BASE}/projects/{project_id}/narration/batch"
        if self.async_mode:
            return self._async_request("POST", path, json_data=body)
        return self.client.request("POST", path, json_data=body)

    def cancel_narration(self, project_id: str) -> Dict[str, Any]:
        """
        Abort the project's running narration batch.

        Cancellation is resume-not-restart: paragraphs that already have audio
        are left untouched, and only the un-narrated paragraphs are returned to
        a runnable state so a later ``batch_narrate`` picks up where this left
        off. Charges for the undelivered paragraphs are released.

        Returns ``job_id``, ``status`` (``"cancelled"``), ``paragraphs_kept``,
        ``paragraphs_reset``, ``billing_released`` and ``project_status``.

        If nothing is running (for example a prior cancel already succeeded)
        the call is idempotent and raises :class:`~audiopod.exceptions.APIError`
        with ``status_code`` 404 and error code ``no_narration_running`` — that
        is the "nothing left to stop" case, not a failure.
        """
        path = f"{_BASE}/projects/{project_id}/narration/cancel"
        if self.async_mode:
            return self._async_request("POST", path)
        return self.client.request("POST", path)

    # ---------------------------------------------------------------- direction
    def auto_direct(
        self, project_id: str, chapter_ids: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Write contextual reading direction onto every narratable paragraph, so
        the book narrates expressively instead of flat.

        Two passes: one narration brief for the whole book (its reading
        identity, derived from the metadata and opening pages), then a short
        performance note plus an emotion per paragraph, anchored to that brief
        so the tone holds across chapters instead of drifting. Dialogue gets
        directed as dialogue.

        Free on every plan. It never re-splits or deletes anything — it only
        writes ``direction``/``emotion`` onto rows that already exist — and a
        direction YOU wrote is never overwritten: those rows are marked
        user-owned and skipped on every later run.

        Pass ``chapter_ids`` to direct a subset; omit it for the whole book.
        Returns ``job_id`` and ``total_chapters``.

        Directing does NOT re-render existing audio. Follow it with
        ``batch_narrate(..., include_completed=True)`` to hear it.

        Raises :class:`~audiopod.exceptions.APIError` with ``status_code`` 409
        when a direction run is already in flight for this project.

        Raises ``ValueError`` if ``chapter_ids`` is an explicit empty list;
        pass ``None`` to direct the whole book.
        """
        _check_selection("chapter_ids", chapter_ids)
        body: Dict[str, Any] = {}
        # Omit the key when no subset is given — the server reads its absence
        # as "the whole book". A non-None list is always sent.
        if chapter_ids is not None:
            body["chapter_ids"] = chapter_ids
        path = f"{_BASE}/projects/{project_id}/direction/auto"
        if self.async_mode:
            return self._async_request("POST", path, json_data=body)
        return self.client.request("POST", path, json_data=body)

    def auto_direction_status(self, project_id: str, job_id: Any) -> Dict[str, Any]:
        """Progress of a specific auto-direction run."""
        path = f"{_BASE}/projects/{project_id}/direction/auto/{job_id}/status"
        if self.async_mode:
            return self._async_request("GET", path)
        return self.client.request("GET", path)

    def latest_auto_direction(self, project_id: str) -> Dict[str, Any]:
        """Progress of this project's most recent auto-direction run."""
        path = f"{_BASE}/projects/{project_id}/direction/auto/latest"
        if self.async_mode:
            return self._async_request("GET", path)
        return self.client.request("GET", path)

    def auto_direct_and_wait(
        self,
        project_id: str,
        chapter_ids: Optional[List[str]] = None,
        timeout: int = 900,
        poll_interval: int = 3,
    ) -> Dict[str, Any]:
        """Direct the book and block until the run reaches a terminal state.

        Returns the final status payload, whether the run completed or failed —
        read ``status`` and ``result``. Raises ``TimeoutError`` if it never
        settles; the service treats a run still pending after 90 minutes as
        dead, so waiting longer than that is never useful.
        """
        if self.async_mode:
            return self._async_auto_direct_and_wait(
                project_id, chapter_ids, timeout, poll_interval
            )

        job = self.auto_direct(project_id, chapter_ids=chapter_ids)
        job_id = job.get("job_id")
        start = time.time()
        status: Dict[str, Any] = {}
        while time.time() - start < timeout:
            status = self.auto_direction_status(project_id, job_id)
            if self._direction_finished(status):
                return status
            time.sleep(poll_delay(status, poll_interval))
        raise TimeoutError(
            f"Auto direction for project {project_id} (job {job_id}) did not "
            f"finish within {timeout}s; last status: {status.get('status')!r}"
        )

    async def _async_auto_direct_and_wait(
        self,
        project_id: str,
        chapter_ids: Optional[List[str]],
        timeout: int,
        poll_interval: int,
    ) -> Dict[str, Any]:
        import asyncio

        job = await self.auto_direct(project_id, chapter_ids=chapter_ids)
        job_id = job.get("job_id")
        start = time.time()
        status: Dict[str, Any] = {}
        while time.time() - start < timeout:
            status = await self.auto_direction_status(project_id, job_id)
            if self._direction_finished(status):
                return status
            await asyncio.sleep(poll_delay(status, poll_interval))
        raise TimeoutError(
            f"Auto direction for project {project_id} (job {job_id}) did not "
            f"finish within {timeout}s; last status: {status.get('status')!r}"
        )

    @staticmethod
    def _direction_finished(status: Dict[str, Any]) -> bool:
        """Terminal states for a direction job. Both spellings of "cancelled"
        are accepted because the job tables are not uniform about it."""
        return str(status.get("status") or "").upper() in {
            "COMPLETED",
            "FAILED",
            "CANCELED",
            "CANCELLED",
        }

    # ------------------------------------------------------------------- voices
    def list_voices(self) -> Dict[str, Any]:
        """List narration voices (``available_voices``, ``recommended_voices``, ``user_custom_voices``)."""
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/voices/available")
        return self.client.request("GET", f"{_BASE}/voices/available")

    def list_languages(self) -> Dict[str, Any]:
        """List supported narration languages."""
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/voices/languages")
        return self.client.request("GET", f"{_BASE}/voices/languages")

    def cost_estimate(
        self,
        project_id: str,
        chapter_id: Optional[str] = None,
        paragraph_id: Optional[str] = None,
        mode: Optional[BatchNarrationMode] = None,
    ) -> Dict[str, Any]:
        """Per-paragraph cost breakdown for a project before narrating.

        Narrow it with ``chapter_id`` or ``paragraph_id``. ``mode`` (rolling
        out): ``"auto"`` prices an edited passage by its changed sentences when
        it would be narrated that way; ``"passage"`` prices the whole passage.
        Each paragraph then carries ``mode``, ``billed_chars``,
        ``passage_chars`` and ``reason``.
        """
        _check_mode(mode, BATCH_NARRATION_MODES)
        params = {
            k: v
            for k, v in (("chapter_id", chapter_id), ("paragraph_id", paragraph_id), ("mode", mode))
            if v is not None
        }
        path = f"{_BASE}/projects/{project_id}/cost-estimate"
        if self.async_mode:
            return self._async_request("GET", path, params=params or None)
        return self.client.request("GET", path, params=params or None)

    def get_cost(self, project_id: str) -> ProjectCost:
        """What narrating this book has actually cost so far, read from billing
        records (not estimated): ``totals``, ``breakdown`` (incl.
        ``sentence_edits``), per-``chapters`` net, ``partial``, ``notes``,
        ``as_of``. Every ``*_cents`` value is US cents."""
        path = f"{_BASE}/projects/{project_id}/cost"
        if self.async_mode:
            return self._async_request("GET", path)
        return self.client.request("GET", path)

    # ----------------------------------------------------------------- narration
    def start_narration(
        self,
        project_id: str,
        voice_id: int,
        chapter_ids: Optional[List[str]] = None,
        narration_speed: float = 1.0,
        narration_style: str = "narrative",
    ) -> Dict[str, Any]:
        """Queue narration for all chapters (or ``chapter_ids``) without waiting.

        Posts to ``/narration/batch``. The older ``/narration/start`` route is
        deprecated and returns 410 Gone unconditionally — so every call through
        this method, including :meth:`produce`, used to fail outright.

        ``batch`` narrates the whole project when no ``chapter_ids`` are given,
        which is what this method has always meant.

        Raises ``ValueError`` if ``chapter_ids`` is an explicit empty list;
        pass ``None`` to narrate the whole book.
        """
        _check_selection("chapter_ids", chapter_ids)
        body: Dict[str, Any] = {
            "voice_id": voice_id,
            # The batch worker reads speed/style out of narration_settings under
            # the SHORT keys "speed"/"style" — passing narration_speed /
            # narration_style here would be accepted and then silently dropped.
            "narration_settings": {
                "speed": narration_speed,
                "style": narration_style,
            },
        }
        if chapter_ids is not None:
            body["chapter_ids"] = chapter_ids
        path = f"{_BASE}/projects/{project_id}/narration/batch"
        if self.async_mode:
            return self._async_request("POST", path, json_data=body)
        return self.client.request("POST", path, json_data=body)

    def narration_progress(self, project_id: str) -> Dict[str, Any]:
        """Current narration progress (``total_chapters``, ``completed_chapters``, ``failed_chapters``)."""
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/projects/{project_id}/narration/progress")
        return self.client.request("GET", f"{_BASE}/projects/{project_id}/narration/progress")

    def narrate(
        self,
        project_id: str,
        voice_id: int,
        chapter_ids: Optional[List[str]] = None,
        narration_speed: float = 1.0,
        narration_style: str = "narrative",
        wait_for_completion: bool = True,
        timeout: int = 1800,
        poll_interval: int = 5,
    ) -> Dict[str, Any]:
        """Narrate the project. Waits for all chapters by default."""
        if self.async_mode:
            return self._async_narrate(
                project_id, voice_id, chapter_ids, narration_speed, narration_style,
                wait_for_completion, timeout, poll_interval,
            )
        started = self.start_narration(project_id, voice_id, chapter_ids, narration_speed, narration_style)
        if not wait_for_completion:
            return started
        return self.wait_for_narration(project_id, timeout=timeout, poll_interval=poll_interval)

    async def _async_narrate(
        self,
        project_id: str,
        voice_id: int,
        chapter_ids: Optional[List[str]],
        narration_speed: float,
        narration_style: str,
        wait_for_completion: bool,
        timeout: int,
        poll_interval: int,
    ) -> Dict[str, Any]:
        started = await self.start_narration(project_id, voice_id, chapter_ids, narration_speed, narration_style)
        if not wait_for_completion:
            return started
        return await self._async_wait_for_narration(project_id, timeout, poll_interval)

    def wait_for_narration(self, project_id: str, timeout: int = 1800, poll_interval: int = 5) -> Dict[str, Any]:
        """Block until narration finishes (``completed + failed >= total``)."""
        if self.async_mode:
            return self._async_wait_for_narration(project_id, timeout, poll_interval)
        start = time.time()
        while time.time() - start < timeout:
            p = self.client.request("GET", f"{_BASE}/projects/{project_id}/narration/progress")
            total = p.get("total_chapters", 0)
            if total and p.get("completed_chapters", 0) + p.get("failed_chapters", 0) >= total:
                return p
            time.sleep(poll_delay(p, poll_interval))
        raise TimeoutError(f"Narration for {project_id} did not finish within {timeout}s")

    async def _async_wait_for_narration(self, project_id: str, timeout: int, poll_interval: int) -> Dict[str, Any]:
        import asyncio

        start = time.time()
        while time.time() - start < timeout:
            p = await self.client.request("GET", f"{_BASE}/projects/{project_id}/narration/progress")
            total = p.get("total_chapters", 0)
            if total and p.get("completed_chapters", 0) + p.get("failed_chapters", 0) >= total:
                return p
            await asyncio.sleep(poll_delay(p, poll_interval))
        raise TimeoutError(f"Narration for {project_id} did not finish within {timeout}s")

    # -------------------------------------------------------------------- export
    def start_export(self, project_id: str, include_chapters: Optional[List[str]] = None) -> Dict[str, Any]:
        """Start an ACX export (runs a compliance check). Returns a ``job_id`` + ``compliance_check``.

        Raises ``ValueError`` if ``include_chapters`` is an explicit empty list;
        pass ``None`` to export the whole book.
        """
        _check_selection("include_chapters", include_chapters)
        body: Dict[str, Any] = {}
        if include_chapters is not None:
            body["include_chapters"] = include_chapters
        if self.async_mode:
            return self._async_request("POST", f"{_BASE}/projects/{project_id}/export", json_data=body)
        return self.client.request("POST", f"{_BASE}/projects/{project_id}/export", json_data=body)

    def export_status(self, project_id: str, job_id: int) -> Dict[str, Any]:
        """Status of an export job."""
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/projects/{project_id}/export/{job_id}/status")
        return self.client.request("GET", f"{_BASE}/projects/{project_id}/export/{job_id}/status")

    def export(
        self,
        project_id: str,
        include_chapters: Optional[List[str]] = None,
        wait_for_completion: bool = True,
        timeout: int = 600,
        poll_interval: int = 5,
    ) -> Dict[str, Any]:
        """Export an ACX package. Waits for completion by default; returns the export job (with ``job_id``)."""
        if self.async_mode:
            return self._async_export(project_id, include_chapters, wait_for_completion, timeout, poll_interval)
        started = self.start_export(project_id, include_chapters)
        job_id = started.get("job_id")
        if not wait_for_completion or job_id is None:
            return started
        self.wait_for_export(project_id, job_id, timeout=timeout, poll_interval=poll_interval)
        return started

    async def _async_export(
        self,
        project_id: str,
        include_chapters: Optional[List[str]],
        wait_for_completion: bool,
        timeout: int,
        poll_interval: int,
    ) -> Dict[str, Any]:
        started = await self.start_export(project_id, include_chapters)
        job_id = started.get("job_id")
        if not wait_for_completion or job_id is None:
            return started
        await self._async_wait_for_export(project_id, job_id, timeout, poll_interval)
        return started

    def wait_for_export(self, project_id: str, job_id: int, timeout: int = 600, poll_interval: int = 5) -> Dict[str, Any]:
        """Block until an export job reaches ``COMPLETED`` (raises on failure)."""
        if self.async_mode:
            return self._async_wait_for_export(project_id, job_id, timeout, poll_interval)
        start = time.time()
        while time.time() - start < timeout:
            s = self.client.request("GET", f"{_BASE}/projects/{project_id}/export/{job_id}/status")
            status = str(s.get("status", "")).upper()
            if status in ("COMPLETED", "SUCCESS", "DONE"):
                return s
            if status in ("FAILED", "ERROR"):
                raise Exception(f"Export {job_id} failed: {s.get('error') or s}")
            time.sleep(poll_delay(s, poll_interval))
        raise TimeoutError(f"Export {job_id} did not finish within {timeout}s")

    async def _async_wait_for_export(self, project_id: str, job_id: int, timeout: int, poll_interval: int) -> Dict[str, Any]:
        import asyncio

        start = time.time()
        while time.time() - start < timeout:
            s = await self.client.request("GET", f"{_BASE}/projects/{project_id}/export/{job_id}/status")
            status = str(s.get("status", "")).upper()
            if status in ("COMPLETED", "SUCCESS", "DONE"):
                return s
            if status in ("FAILED", "ERROR"):
                raise Exception(f"Export {job_id} failed: {s.get('error') or s}")
            await asyncio.sleep(poll_delay(s, poll_interval))
        raise TimeoutError(f"Export {job_id} did not finish within {timeout}s")

    def download(self, project_id: str, job_id: int) -> Dict[str, Any]:
        """Get the ACX package manifest, including a presigned ``download_url`` to the ZIP."""
        if self.async_mode:
            return self._async_request("GET", f"{_BASE}/projects/{project_id}/export/{job_id}/download")
        return self.client.request("GET", f"{_BASE}/projects/{project_id}/export/{job_id}/download")

    # ----------------------------------------------------------------- one-call
    def produce(
        self,
        title: str,
        voice_id: int,
        file: Optional[str] = None,
        text: Optional[str] = None,
        author: Optional[str] = None,
        narration_speed: float = 1.0,
        narration_style: str = "narrative",
        timeout: int = 1800,
        poll_interval: int = 5,
    ) -> Dict[str, Any]:
        """
        Run the whole pipeline and return the ACX package manifest.

        Provide a manuscript via ``file`` (PDF/EPUB/DOCX/TXT) or ``text``.
        Creates a project, ingests + parses the manuscript, narrates with
        ``voice_id``, exports an ACX package, and returns its ``download_url``.
        """
        if not file and not text:
            raise ValueError("Provide either file= or text=")

        if self.async_mode:
            return self._async_produce(
                title, voice_id, file, text, author,
                narration_speed, narration_style, timeout, poll_interval,
            )

        project = self.create_project(title=title, author=author)
        pid = project["id"]

        if file:
            up = self.upload_manuscript(pid, file=file)
            filename = file.split("/")[-1]
            self.parse_manuscript(pid, up["file_key"], filename)
            self._wait_for_chapters(pid, timeout=timeout, poll_interval=poll_interval)
        else:
            self.paste_text(pid, text=text)
            self._wait_for_chapters(pid, timeout=timeout, poll_interval=poll_interval)

        self.narrate(pid, voice_id=voice_id, narration_speed=narration_speed,
                     narration_style=narration_style, wait_for_completion=True,
                     timeout=timeout, poll_interval=poll_interval)
        export = self.export(pid, wait_for_completion=True, timeout=timeout, poll_interval=poll_interval)
        manifest = self.download(pid, export["job_id"])
        return {"project_id": pid, "export_job_id": export["job_id"],
                "compliance_check": export.get("compliance_check"), **manifest}

    async def _async_produce(
        self,
        title: str,
        voice_id: int,
        file: Optional[str],
        text: Optional[str],
        author: Optional[str],
        narration_speed: float,
        narration_style: str,
        timeout: int,
        poll_interval: int,
    ) -> Dict[str, Any]:
        project = await self.create_project(title=title, author=author)
        pid = project["id"]

        if file:
            up = await self.upload_manuscript(pid, file=file)
            filename = file.split("/")[-1]
            await self.parse_manuscript(pid, up["file_key"], filename)
            await self._async_wait_for_chapters(pid, timeout=timeout, poll_interval=poll_interval)
        else:
            await self.paste_text(pid, text=text)
            await self._async_wait_for_chapters(pid, timeout=timeout, poll_interval=poll_interval)

        await self._async_narrate(
            pid, voice_id, None, narration_speed, narration_style,
            True, timeout, poll_interval,
        )
        export = await self._async_export(pid, None, True, timeout, poll_interval)
        manifest = await self.download(pid, export["job_id"])
        return {"project_id": pid, "export_job_id": export["job_id"],
                "compliance_check": export.get("compliance_check"), **manifest}

    # -------------------------------------------------------------- parse status
    def wait_for_parse(self, project_id: str, timeout: int = 600, poll_interval: int = 3) -> Dict[str, Any]:
        """
        Block until the project's manuscript has finished parsing; returns the project.

        ``/manuscript/parse`` is asynchronous and has no status endpoint of its
        own — the project row carries the state (``status``,
        ``parsing_completed_at``, ``error_message``). Raises
        :class:`~audiopod.exceptions.APIError` as soon as the parse fails
        (instead of polling on until timeout), and ``TimeoutError`` — naming the
        last state seen — if it never settles.
        """
        if self.async_mode:
            return self._async_wait_for_parse(project_id, timeout, poll_interval)

        start = time.time()
        project: Dict[str, Any] = {}
        while time.time() - start < timeout:
            project = self.client.request("GET", f"{_BASE}/projects/{project_id}")
            if self._parse_finished(project_id, project):
                return project
            time.sleep(poll_delay(project, poll_interval))
        raise TimeoutError(self._parse_timeout_message(project_id, project, timeout))

    async def _async_wait_for_parse(self, project_id: str, timeout: int, poll_interval: int) -> Dict[str, Any]:
        import asyncio

        start = time.time()
        project: Dict[str, Any] = {}
        while time.time() - start < timeout:
            project = await self.client.request("GET", f"{_BASE}/projects/{project_id}")
            if self._parse_finished(project_id, project):
                return project
            await asyncio.sleep(poll_delay(project, poll_interval))
        raise TimeoutError(self._parse_timeout_message(project_id, project, timeout))

    @staticmethod
    def _parse_finished(project_id: str, project: Dict[str, Any]) -> bool:
        """True once parsing has completed. Raises ``APIError`` if it failed."""
        status = str(project.get("status") or "").lower()
        error = project.get("error_message")
        if error:
            raise APIError(f"Manuscript parsing failed for project {project_id}: {error}")
        if status in _PARSE_FAILED_STATUSES:
            raise APIError(
                f"Manuscript parsing failed for project {project_id} (status={status or 'unknown'})"
            )
        if status in _PARSE_PENDING_STATUSES:
            return False
        return project.get("parsing_completed_at") is not None

    @staticmethod
    def _parse_timeout_message(project_id: str, project: Dict[str, Any], timeout: int) -> str:
        return (
            f"Manuscript for {project_id} did not finish parsing within {timeout}s "
            f"(last seen status={project.get('status') or 'unknown'}, "
            f"parsing_completed_at={project.get('parsing_completed_at')})"
        )

    def _wait_for_chapters(self, project_id: str, timeout: int = 600, poll_interval: int = 3) -> List[Dict[str, Any]]:
        """Wait for parsing to finish, then return the project's chapters.

        Kept for backwards compatibility; :meth:`wait_for_parse` is the public
        entry point and does the actual waiting (it fails fast on a parse error
        instead of spinning until timeout).
        """
        if self.async_mode:
            return self._async_wait_for_chapters(project_id, timeout, poll_interval)
        self.wait_for_parse(project_id, timeout=timeout, poll_interval=poll_interval)
        data = self.client.request(
            "GET", f"{_BASE}/projects/{project_id}/chapters", params={"page": 1, "per_page": 50}
        )
        chapters = data.get("chapters") or data.get("items") or (data if isinstance(data, list) else [])
        if not chapters:
            raise APIError(f"Manuscript for {project_id} parsed but produced no chapters")
        return chapters

    async def _async_wait_for_chapters(self, project_id: str, timeout: int, poll_interval: int) -> List[Dict[str, Any]]:
        # wait_for_parse returns a coroutine in async mode (via its own branch).
        await self.wait_for_parse(project_id, timeout=timeout, poll_interval=poll_interval)
        data = await self.client.request(
            "GET", f"{_BASE}/projects/{project_id}/chapters", params={"page": 1, "per_page": 50}
        )
        chapters = data.get("chapters") or data.get("items") or (data if isinstance(data, list) else [])
        if not chapters:
            raise APIError(f"Manuscript for {project_id} parsed but produced no chapters")
        return chapters

    # ------------------------------------------------------------------- helpers
    @staticmethod
    def _page_params(
        page: int, per_page: int, skip: Optional[int], limit: Optional[int]
    ) -> Tuple[int, int]:
        """Normalize the deprecated ``skip``/``limit`` pair onto ``page``/``per_page``."""
        if limit is not None:
            warnings.warn(
                "limit= is deprecated and was never honoured by the API; use per_page=",
                DeprecationWarning,
                stacklevel=3,
            )
            per_page = limit
        if skip is not None:
            warnings.warn(
                "skip= is deprecated and was never honoured by the API; use page= "
                "(1-based). Translating skip -> page.",
                DeprecationWarning,
                stacklevel=3,
            )
            page = (skip // per_page) + 1 if per_page else 1
        return page, per_page

    def _async_request(self, method: str, path: str, **kwargs: Any):
        """Async passthrough mirroring the sync ``client.request`` (await the result)."""
        return self.client.request(method, path, **kwargs)
