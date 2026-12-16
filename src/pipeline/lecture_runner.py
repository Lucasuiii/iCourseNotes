"""Per-lecture state machine: prefetch → ASR → OCR drain → summarize → release.

One ``LectureRunner`` instance drives one lecture from "started" to either
"summary saved" or "deliberately skipped". Stage implementations live in
``recognition_stage``, ``material_preparation``, and ``summary_stage`` while
``LectureRunner`` coordinates phase ordering and shared lecture state.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Optional

from src.pipeline import material_preparation, recognition_stage, summary_stage
from src.pipeline.lecture_result import LectureResult, LectureStatus
from src.pipeline.ppt_pipeline import PPTPipeline
from src.pipeline.prepared_lecture import RecognitionNeedsReview

if TYPE_CHECKING:
    from src.ai.summarizer import Summarizer
    from src.ai.transcriber import Transcriber
    from src.api.icourse import ICourseClient
    from src.data.database import Database
    from src.runtime.reporter import Reporter
    from src.runtime.scheduler import Scheduler


class LectureRunner:
    """Run one lecture end-to-end. Construct once per orchestration session,
    call ``run`` for each lecture in order."""

    def __init__(
        self,
        client: "ICourseClient",
        db: "Database",
        scheduler: "Scheduler" | None,
        transcriber: "Transcriber" | None,
        summarizer: "Summarizer",
        reporter: "Reporter",
        *,
        media_client_factory=None,
        serial_recognition=False,
    ):
        from src.engine.backends import NullScheduler, TranscriptOnlyBackend

        self._client = client
        self._media_client_factory = media_client_factory
        self._serial_recognition = serial_recognition
        self._db = db
        self._scheduler = scheduler if scheduler is not None else NullScheduler()
        self._transcriber = transcriber if transcriber is not None else TranscriptOnlyBackend()
        self._summarizer = summarizer
        self._reporter = reporter
        self._ppt = PPTPipeline(db, self._scheduler, reporter)
        self._reset_lecture_state()

    def _reset_lecture_state(self):
        """Keep evidence, terminology and cloud budgets within one lecture."""
        self._serial = None
        self._transcript_source = "unknown"
        self._asr_actual_duration = 0.0
        self._asr_expected_duration = 0.0
        self._cloud_seconds = 0.0
        self._cloud_windows = set()
        self._cloud_failed = False
        self._asr_audio_path = None
        self._automatic_glossary = None
        self._historical_terms = []
        self._cloud_term_sources = []
        self._qwen_review_material = {}
        self._summary_figure_frames = []
        self._summary_homework_frames = []
        self._reprocess_stage = None
        self._retained_artifacts = {}
        self._last_artifact_identities = None
        self._summary_prompt = None
        self._homework_course_id = ""
        self._homework_sub_id = ""
        self._prepared_asr = None
        self._review_state = None
        self._checkpoint = None

    # ── Public entry point ──────────────────────────────────────────────

    def run(self, course_id, course_title, lecture, next_info=None, **kwargs):
        """Legacy callers consume only the summary eligible for delivery."""
        result = self.run_result(course_id, course_title, lecture, next_info, **kwargs)
        if result.error is not None:
            raise result.error
        return result.summary

    def _freeze_summary_prompt(self, course_id, course_title):
        summary_stage.freeze_summary_prompt(self, self._summarizer, course_id, course_title)

    def run_result(
        self,
        course_id: str,
        course_title: str,
        lecture: dict,
        next_info: Optional[tuple[str, str]] = None,
        *,
        prepared_asr: dict | None = None,
        review_state: dict | None = None,
        checkpoint=None,
        prepared_ppt: bool = False,
        prepared_figures=None,
        reprocess_stage: str | None = None,
        automatic_terms: bool | None = None,
        summary_prompt: str | None = None,
    ) -> LectureResult:
        """Process a lecture and report its outcome separately from delivery text."""
        sub_id = str(lecture["sub_id"])
        self._reset_lecture_state()
        material_preparation.prepare_run_inputs(
            self,
            db=self._db,
            transcriber=self._transcriber,
            course_id=course_id,
            course_title=course_title,
            sub_id=sub_id,
            prepared_asr=prepared_asr,
            review_state=review_state,
            checkpoint=checkpoint,
            prepared_figures=prepared_figures,
            reprocess_stage=reprocess_stage,
            automatic_terms=automatic_terms,
            summary_prompt=summary_prompt,
            freeze_prompt_fn=self._freeze_summary_prompt,
        )
        sub_title = lecture.get("sub_title", sub_id)
        date = lecture.get("date", "")
        t_start = time.time()
        self._reporter.lecture_start(course_title, sub_title, date)

        existing = self._db.get_lecture(sub_id)
        if reprocess_stage and not (existing and existing.get('summary')):
            raise ValueError('Reprocessing requires a settled summary')
        if existing and existing.get('deleted_at'):
            self._schedule_next(next_info)
            return LectureResult(LectureStatus.DELETED)

        # ── Phase A — reuse settled summary or rerun affected downstream stages ──
        if self._has_summary(existing):
            settled_result = self._handle_settled_summary(
                course_id, course_title, sub_id, sub_title, existing, next_info, reprocess_stage
            )
            if settled_result is not None:
                return settled_result

        # ── Phase B — submit PPT pipeline (defer OCR until after ASR) ──
        if prepared_asr is not None or prepared_ppt:
            from types import SimpleNamespace

            ppt_handle = SimpleNamespace(drain=lambda: SimpleNamespace(failed=0))
        else:
            if self._serial_recognition:
                self._db.retry_failed_ppt_pages(sub_id)
            ppt_handle = self._ppt.submit(self._client, course_id, sub_id, defer_ocr=True)

        # ── Phase C — schedule next lecture's prefetch ──────────────────
        self._schedule_next(next_info)

        # ── Phase D — ASR transcription / prepared recognition ──────────
        try:
            if self._serial_recognition and prepared_asr is None:
                from src.pipeline.serial_recognition import SerialRecognition

                self._serial = SerialRecognition(self._db, self._transcriber, course_id, sub_id, date=date)
            transcript, transcript_segments = self._get_transcript(existing, course_id, sub_id)
        except RecognitionNeedsReview:
            self._db.update_error(sub_id, "recognition_review", "Recognition checkpoint requires manual review")
            ppt_handle.drain()
            self._release_audio(sub_id)
            return LectureResult(LectureStatus.NEEDS_REVIEW)
        if transcript is None:
            ppt_handle.drain()
            return LectureResult(LectureStatus.RETRYABLE)

        # ── Phase E & E1 — drain OCR & verify material quality ──────────
        ppt_stats = ppt_handle.drain()
        ppt_status_counts = self._db.get_ppt_status_counts(sub_id)
        ppt_uncertain = ppt_status_counts.get("failed", 0) + ppt_status_counts.get("pending", 0)
        if self._serial is not None and (ppt_stats.failed or ppt_uncertain):
            self._db.update_error(sub_id, "ppt", "PPT material is incomplete")
            self._release_audio(sub_id)
            return LectureResult(LectureStatus.RETRYABLE)

        transcript, transcript_segments, gate_result = material_preparation.evaluate_and_persist_material(
            self,
            db=self._db,
            reporter=self._reporter,
            release_audio_fn=self._release_audio,
            refine_fn=self._refine_unclear_transcript,
            sub_id=sub_id,
            course_title=course_title,
            transcript=transcript,
            transcript_segments=transcript_segments,
            ppt_failed_count=ppt_stats.failed,
        )
        if gate_result is not None:
            return gate_result

        # ── Phase E2 — overlap next lecture's OCR with current LLM ────
        if next_info:
            next_course, next_sub = next_info
            self._ppt.prefetch_and_ocr(self._client, next_course, next_sub)

        # ── Phase F — summarize + figures + review ──────────────────────
        if not transcript.strip():
            self._reporter.info("    Empty transcript, skipping summary.")
            self._release_audio(sub_id)
            self._db.mark_processed(sub_id)
            self._db.clear_error(sub_id)
            if self._serial is not None:
                self._serial.finish()
            return LectureResult(LectureStatus.NO_CONTENT)

        from src.pipeline.summary_review import SummaryReviewBlocked

        try:
            summary = self._summarize(sub_id, course_title, transcript, transcript_segments)
        except SummaryReviewBlocked as error:
            self._release_audio(sub_id)
            return LectureResult(LectureStatus.NEEDS_REVIEW, error=error)
        if summary is None:
            self._release_audio(sub_id)
            return LectureResult(LectureStatus.RETRYABLE)

        # ── Phase G & H — persist & release audio scratch ───────────────
        self._db.mark_processed(sub_id)
        self._db.clear_error(sub_id)
        self._release_audio(sub_id)

        self._reporter.lecture_done(course_title, sub_title, time.time() - t_start)
        if self._serial is not None:
            self._serial.finish()
        return LectureResult(LectureStatus.SUMMARY, summary)

    def _handle_settled_summary(self, course_id, course_title, sub_id, sub_title, existing, next_info, reprocess_stage):
        if reprocess_stage is None:
            summary_stale, figures_stale, review_stale = self._artifact_staleness(existing, sub_id)
        else:
            summary_stale = reprocess_stage == 'summary'
            figures_stale = reprocess_stage in ('summary', 'figures')
            review_stale = True
            if not summary_stale:
                material_preparation.retain_upstream(self, self._db, sub_id, existing, reprocess_stage)

        if not summary_stale and not figures_stale and not review_stale:
            material_preparation.sync_artifact_identities(self, self._db, self._summarizer, existing, sub_id)
            self._reporter.lecture_skip_v2_done(sub_title, len(existing["summary"]))
            self._schedule_next(next_info)
            self._db.mark_processed(sub_id)
            self._db.clear_error(sub_id)
            return LectureResult(LectureStatus.SUMMARY, None if existing.get("emailed_at") else existing["summary"])

        from src.pipeline.summary_review import SummaryReviewBlocked

        if not summary_stale and not figures_stale and review_stale:
            try:
                reviewed = self._review_existing_summary(
                    course_id, course_title, sub_id, existing, force=self._reprocess_stage == 'review'
                )
            except SummaryReviewBlocked as error:
                self._db.update_error(sub_id, "summary_review", str(error))
                self._release_audio(sub_id)
                return LectureResult(LectureStatus.NEEDS_REVIEW, error=error)
            if reviewed is not None:
                self._schedule_next(next_info)
                return LectureResult(LectureStatus.SUMMARY, None if existing.get("emailed_at") else reviewed)
            if self._reprocess_stage == 'review':
                raise ValueError('Stored summary review state is unavailable')

        if not summary_stale and figures_stale:
            try:
                rebuilt = self._reillustrate_existing_summary(
                    course_id, course_title, sub_id, existing, force=self._reprocess_stage == 'figures'
                )
            except SummaryReviewBlocked as error:
                self._db.update_error(sub_id, "summary_review", str(error))
                self._release_audio(sub_id)
                return LectureResult(LectureStatus.NEEDS_REVIEW, error=error)
            if rebuilt is not None:
                self._schedule_next(next_info)
                self._db.mark_processed(sub_id)
                self._db.clear_error(sub_id)
                return LectureResult(LectureStatus.SUMMARY, None if existing.get("emailed_at") else rebuilt)
            if self._reprocess_stage == 'figures':
                raise ValueError('Stored summary draft is unavailable for figure reprocessing')
        return None

    # ── Delegating helpers preserving test & subclass seams ─────────────

    @staticmethod
    def _has_summary(existing: dict | None) -> bool:
        return bool(existing and existing.get("summary"))

    def prefetch_first(self, course_id: str, sub_id: str) -> None:
        self._schedule_next((course_id, sub_id))

    def _schedule_next(self, next_info: Optional[tuple[str, str]]):
        if next_info is None:
            return
        next_course, next_sub = next_info
        self._scheduler.prefetch_lecture(
            self._client, next_course, next_sub, audio=self._needs_audio(next_course, next_sub)
        )

    def _needs_audio(self, course_id: str, sub_id: str) -> bool:
        return recognition_stage.needs_audio(self._db, sub_id)

    def _warn_official_tail(self, actual_seconds: float, official: list[dict] | None) -> None:
        recognition_stage.warn_official_tail(self._reporter, actual_seconds, official)

    def _get_transcript(self, existing: dict | None, course_id: str, sub_id: str) -> tuple[Optional[str], Optional[list]]:
        return recognition_stage.acquire_transcript(
            self,
            client=self._client,
            db=self._db,
            scheduler=self._scheduler,
            transcriber=self._transcriber,
            reporter=self._reporter,
            release_audio_fn=self._release_audio,
            existing=existing,
            course_id=course_id,
            sub_id=sub_id,
        )

    def _refine_unclear_transcript(self, transcript, segments, ppt_pages, *, course_title=""):
        return recognition_stage.refine_unclear_transcript(
            self,
            client=self._client,
            db=self._db,
            summarizer=self._summarizer,
            transcriber=self._transcriber,
            reporter=self._reporter,
            media_client_factory=self._media_client_factory,
            transcript=transcript,
            segments=segments,
            ppt_pages=ppt_pages,
            course_title=course_title,
        )

    def _artifact_identities(self, transcript=None, *, figures_enabled=None, course_id=None):
        return material_preparation.artifact_identities(
            self, self._summarizer, transcript, figures_enabled=figures_enabled, course_id=course_id
        )

    def _model_configuration(self, task, *, course_id=None):
        return material_preparation.model_configuration(self, self._summarizer, task, course_id=course_id)

    @staticmethod
    def _public_identities(identities):
        return material_preparation.public_identities(identities)

    def _artifact_staleness(self, existing, sub_id):
        return material_preparation.artifact_staleness(self, self._db, self._summarizer, existing, sub_id)

    def _summary_staleness(self, existing, sub_id):
        summary_stale, _figures_stale, review_stale = self._artifact_staleness(existing, sub_id)
        return summary_stale, review_stale

    def _review_existing_summary(self, course_id, course_title, sub_id, existing, *, force=False):
        return summary_stage.review_existing_summary(
            self,
            db=self._db,
            summarizer=self._summarizer,
            transcriber=self._transcriber,
            reporter=self._reporter,
            course_id=course_id,
            course_title=course_title,
            sub_id=sub_id,
            existing=existing,
            force=force,
        )

    def _reillustrate_existing_summary(self, course_id, course_title, sub_id, existing, *, force=False):
        return summary_stage.reillustrate_existing_summary(
            self,
            db=self._db,
            reporter=self._reporter,
            summarize_fn=self._summarize,
            sub_id=sub_id,
            course_title=course_title,
            existing=existing,
            force=force,
        )

    def _summarize(
        self,
        sub_id: str,
        course_title: str,
        transcript: str,
        transcript_segments: list[dict] | None,
        *,
        force_figures: bool = False,
        force_review: bool = False,
    ) -> Optional[str]:
        return summary_stage.summarize_lecture(
            self,
            db=self._db,
            client=self._client,
            summarizer=self._summarizer,
            transcriber=self._transcriber,
            reporter=self._reporter,
            ppt_pipeline=self._ppt,
            media_client_factory=self._media_client_factory,
            sub_id=sub_id,
            course_title=course_title,
            transcript=transcript,
            transcript_segments=transcript_segments,
            force_figures=force_figures,
            force_review=force_review,
        )

    def _release_audio(self, sub_id: str):
        try:
            self._scheduler.audio_downloader.release(sub_id)
        except Exception as e:
            self._reporter.info(f"    [WARN] audio release failed: {type(e).__name__}")
