"""Per-lecture state machine: prefetch → ASR → OCR drain → summarize → release.

One ``LectureRunner`` instance drives one lecture from "started" to either
"summary saved" or "deliberately skipped". Instances may be reused; all
lecture-specific evidence and budgets are reset before each run.

Phases (named like the original ``main.process_lecture`` for diff-friendly
log greps):

  A  short-circuit ``summary already exists`` → mark processed, return.
  B  ``PPTPipeline.submit`` with ``defer_ocr=True``: stages 1-3 (fetch,
     register, dedup) run inline; the OCR jobs are held on the returned
     ``PPTAsyncHandle`` and only enter the pool at drain time, so ASR in
     Phase D gets the CPU to itself.
  C  schedule **next** lecture's prefetch (images always; audio only when
     the next lecture will actually be ASR-transcribed) so its download
     overlaps with the current lecture's ASR.
  D  transcript: cached → local ASR → bounded Seed-ASR rescue. Official iCourse
     subtitles only warn about timeline differences and supplement substantial
     ASR gaps.
     For ASR, ``Scheduler.audio_downloader
     .get`` blocks for the ffmpeg spawn scheduled earlier, then
     ``Transcriber.transcribe_tail`` validates the completed decode and
     resolves channel polarity before handing PCM to VAD and ASR.
  E  ``handle.drain()`` submits the deferred OCR jobs and blocks for them.
  E1 reject consistently empty audio + visual material before the LLM.
  E2 ``PPTPipeline.prefetch_and_ocr`` spawns a background thread that
     collects + dedups + OCRs the next lecture's pages, overlapping with
     this lecture's LLM wait; leftovers are absorbed by the next
     ``submit``.
  F  ``bucketer.assemble`` builds the prompt; ``Summarizer.summarize``
     calls the LLM round-robin until one succeeds.
  G  persist ``update_summary``, ``mark_processed``, ``clear_error``.
  H  ``audio_downloader.release`` kills ffmpeg + deletes scratch file.

The runner never owns the WebVPN session check; the orchestrator
(LectureRunner's caller) calls ``_check_session`` between lectures so all
threads pick up refreshed cookies through the shared ``ICourseClient``.
"""

from __future__ import annotations

import time
import os
import inspect
import json
from pathlib import Path
import subprocess
import tempfile
from typing import TYPE_CHECKING, Optional

from src.ai import bucketer
from src.ai import doubao_asr
from src.ai.segment_rescue import (
    MAX_CLOUD_CLIPS,
    MAX_CLOUD_SECONDS,
    merge_rescued_segments,
    select_weak_windows,
)
from src.pipeline.lecture_result import LectureResult, LectureStatus
from src.pipeline.ppt_pipeline import PPTPipeline
from src.pipeline.prepared_lecture import RecognitionNeedsReview, require_resolved_recognition
from src.ai.transcriber import IncompleteAudioError, NoAudioStreamError
from src.runtime import config
from src.runtime.audio_preparation import AudioPreparationError
from src.runtime.content_quality import assess_content_quality
from src.runtime.transcript_policy import (
    OFFICIAL_SUPPORT_MAX_CHARS,
    assess_official_transcript,
    supplement_asr_gaps,
)

if TYPE_CHECKING:
    from src.data.database import Database
    from src.api.icourse import ICourseClient
    from src.runtime.reporter import Reporter
    from src.runtime.scheduler import Scheduler
    from src.ai.summarizer import Summarizer
    from src.ai.transcriber import Transcriber


class LectureRunner:
    """Run one lecture end-to-end.  Construct once per orchestration session,
    call ``run`` for each lecture in order."""

    def __init__(self, client: "ICourseClient", db: "Database",
                 scheduler: "Scheduler" | None, transcriber: "Transcriber" | None,
                 summarizer: "Summarizer", reporter: "Reporter", *, media_client_factory=None, serial_recognition=False):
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

    # ── Public entry point ──────────────────────────────────────────────

    def run(self, course_id, course_title, lecture, next_info=None, **kwargs):
        """Legacy callers consume only the summary eligible for delivery."""
        result = self.run_result(course_id, course_title, lecture, next_info, **kwargs)
        if result.error is not None:
            raise result.error
        return result.summary

    def _freeze_summary_prompt(self, course_id, course_title):
        """Use one prompt for reservation, reuse decisions and all provider attempts."""
        resolve = getattr(self._summarizer, 'system_prompt_for', None)
        self._summary_prompt = resolve(str(course_id), course_title) if callable(resolve) else None

    def run_result(self, course_id: str, course_title: str, lecture: dict,
                   next_info: Optional[tuple[str, str]] = None, *,
                   prepared_asr: dict | None = None, review_state: dict | None = None,
                   checkpoint=None, prepared_ppt: bool = False, prepared_figures=None,
                   reprocess_stage: str | None = None, automatic_terms: bool | None = None,
                   summary_prompt: str | None = None) -> LectureResult:
        """Process a lecture and report its outcome separately from delivery text."""
        sub_id = str(lecture["sub_id"])
        self._reset_lecture_state()
        if summary_prompt is None:
            self._freeze_summary_prompt(course_id, course_title)
        else:
            self._summary_prompt = summary_prompt
        self._homework_course_id = str(course_id)
        self._homework_sub_id = sub_id
        self._prepared_asr = prepared_asr
        self._review_state = review_state
        self._checkpoint = checkpoint
        self._summary_figure_frames = list(prepared_figures or [])[:12]
        if reprocess_stage not in (None, 'summary', 'figures', 'review'):
            raise ValueError('Unknown reprocess stage')
        self._reprocess_stage = reprocess_stage
        self._retained_artifacts = {}
        if prepared_asr is not None:
            from src.pipeline.prepared_lecture import validate_material
            validate_material(prepared_asr, course_id, sub_id)
        if review_state is not None:
            from src.ai.qwen_review_ledger import validate_ledger
            validate_ledger(review_state)
            self._qwen_review_material = review_state.get('material', {})
            self._cloud_term_sources = [v['cloud_text'] for v in self._qwen_review_material.get('variants', [])]
            self._cloud_seconds = review_state.get('seconds', 0)
            self._cloud_failed = review_state.get('failed', False)
            self._cloud_windows = {(a['interval']['start_ms'], a['interval']['end_ms'])
                                   for a in review_state.get('attempts', [])}
        self._transcriber.reset_lecture_state()
        auto_terms = (automatic_terms if automatic_terms is not None
                      else os.environ.get('AUTO_COURSE_TERMS', '').lower() == 'true')
        if auto_terms:
            from src.ai.automatic_glossary import AutomaticGlossary
            self._automatic_glossary = AutomaticGlossary(self._db,course_id)
            self._historical_terms = self._automatic_glossary.freeze(course_title, sub_id)['terms']
        if prepared_asr is not None:
            # The prepare job's immutable snapshot wins over later DB changes,
            # for Qwen, Doubao and suspicious-window selection alike.
            self._historical_terms = list(prepared_asr['recognition_terms'])
        from src.ai.course_glossary import course_terms
        if prepared_asr is not None or not self._historical_terms:
            self._historical_terms = self._historical_terms if prepared_asr is not None else course_terms(course_title)
        self._transcriber.set_terms(self._historical_terms)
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
        # ── Phase A — reuse a settled summary, or rebuild only the stage
        # whose model/configuration changed (ASR and its transcript survive) ──
        if self._has_summary(existing):
            if reprocess_stage is None:
                summary_stale, figures_stale, review_stale = self._artifact_staleness(existing, sub_id)
            else:
                # An explicit request caps what can be regenerated. Settings
                # changed since the original draft must not relabel its model.
                summary_stale = reprocess_stage == 'summary'
                figures_stale = reprocess_stage in ('summary', 'figures')
                review_stale = True
                if not summary_stale:
                    self._retain_upstream(sub_id, existing, reprocess_stage)
            if not summary_stale and not figures_stale and not review_stale:
                self._sync_artifact_identities(existing, sub_id)
                self._reporter.lecture_skip_v2_done(
                    sub_title, len(existing["summary"])
                )
                self._schedule_next(next_info)
                self._db.mark_processed(sub_id)
                self._db.clear_error(sub_id)
                # The return value feeds the email batch — suppress it when
                # this summary already went out so it isn't re-sent.
                return LectureResult(LectureStatus.SUMMARY, None if existing.get("emailed_at") else existing["summary"])
            if not summary_stale and not figures_stale and review_stale:
                try:
                    reviewed = self._review_existing_summary(course_id, course_title, sub_id, existing,
                                                             force=self._reprocess_stage == 'review')
                except Exception as error:
                    from src.pipeline.summary_review import SummaryReviewBlocked
                    if isinstance(error, SummaryReviewBlocked):
                        self._db.update_error(sub_id, "summary_review", str(error))
                        self._release_audio(sub_id)
                        return LectureResult(LectureStatus.NEEDS_REVIEW, error=error)
                    raise
                if reviewed is not None:
                    self._schedule_next(next_info)
                    return LectureResult(LectureStatus.SUMMARY,
                                         None if existing.get("emailed_at") else reviewed)
                if self._reprocess_stage == 'review':
                    raise ValueError('Stored summary review state is unavailable')
            if not summary_stale and figures_stale:
                try:
                    rebuilt = self._reillustrate_existing_summary(
                        course_id, course_title, sub_id, existing,
                        force=self._reprocess_stage == 'figures',
                    )
                except Exception as error:
                    from src.pipeline.summary_review import SummaryReviewBlocked
                    if isinstance(error, SummaryReviewBlocked):
                        self._db.update_error(sub_id, "summary_review", str(error))
                        self._release_audio(sub_id)
                        return LectureResult(LectureStatus.NEEDS_REVIEW, error=error)
                    raise
                if rebuilt is not None:
                    self._schedule_next(next_info)
                    self._db.mark_processed(sub_id)
                    self._db.clear_error(sub_id)
                    return LectureResult(LectureStatus.SUMMARY,
                                         None if existing.get("emailed_at") else rebuilt)
                if self._reprocess_stage == 'figures':
                    raise ValueError('Stored summary draft is unavailable for figure reprocessing')
            # A changed summary configuration falls through to regenerate the
            # summary from the cached transcript without touching ASR.

        # ── Phase B — submit PPT pipeline (fetch + dedup, no OCR yet) ──
        # OCR is deferred (defer_ocr=True) so ASR in Phase D gets exclusive
        # CPU.  OCR will be submitted in Phase E (handle.drain()).
        if prepared_asr is not None or prepared_ppt:
            from types import SimpleNamespace
            ppt_handle = SimpleNamespace(drain=lambda: SimpleNamespace(failed=0))
        else:
            if self._serial_recognition:
                self._db.retry_failed_ppt_pages(sub_id)
            ppt_handle = self._ppt.submit(
                self._client, course_id, sub_id, defer_ocr=True,
            )

        # ── Phase C — schedule next lecture's prefetch ─────────────────
        # Done BEFORE ASR so the next audio download can start filling its
        # AudioDownloader slot while we transcribe.  Both audio + image
        # prefetches are idempotent so this is safe to call any time.
        self._schedule_next(next_info)

        # ── Phase D — ASR transcription ────────────────────────────────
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
            # The acquisition error is already recorded. Drain deferred OCR.
            ppt_handle.drain()
            return LectureResult(LectureStatus.RETRYABLE)

        # ── Phase E — drain remaining OCR work ─────────────────────────
        ppt_stats = ppt_handle.drain()
        ppt_status_counts = self._db.get_ppt_status_counts(sub_id)
        ppt_uncertain = ppt_status_counts.get("failed", 0) + ppt_status_counts.get("pending", 0)
        if self._serial is not None and (ppt_stats.failed or ppt_uncertain):
            self._db.update_error(sub_id, "ppt", "PPT material is incomplete")
            self._release_audio(sub_id)
            return LectureResult(LectureStatus.RETRYABLE)

        # ── Phase E1 — reject empty/uncertain material before the LLM ───
        # A complete long recording with almost no speech and no useful PPT
        # is terminal "No Content" (for example, the teacher never arrived).
        # Ambiguous technical cases are retried instead of being summarized.
        ppt_pages = self._db.get_done_ppt_pages(sub_id)
        transcript, transcript_segments = self._refine_unclear_transcript(
            transcript, transcript_segments, ppt_pages, course_title=course_title,
        )
        if (self._prepared_asr is not None and self._review_state is not None
                and (self._serial is not None or 'review_scope' in self._prepared_asr)):
            try:
                require_resolved_recognition(self._prepared_asr, self._review_state)
            except RecognitionNeedsReview:
                self._db.update_error(sub_id, "recognition_review", "Recognition checkpoint requires manual review")
                self._release_audio(sub_id)
                return LectureResult(LectureStatus.NEEDS_REVIEW)
        quality = assess_content_quality(
            transcript=transcript,
            segments=transcript_segments,
            ppt_pages=ppt_pages,
            transcript_source=self._transcript_source,
            actual_audio_seconds=self._asr_actual_duration,
            expected_audio_seconds=self._asr_expected_duration,
            ppt_failed_count=max(ppt_stats.failed, ppt_uncertain),
        )
        if quality.action != "summarize":
            self._reporter.info(
                "    [Quality] Insufficient lecture material "
                f"(audio={self._asr_actual_duration / 60:.1f} min, "
                f"transcript={quality.transcript_chars} chars/"
                f"{quality.segment_count} segments, "
                f"PPT={quality.ppt_page_count} usable pages)."
            )
            self._release_audio(sub_id)
            if quality.action == "skip_no_content":
                self._reporter.info(
                    "    [SKIP] No effective lecture content detected; "
                    "summary and email suppressed."
                )
                self._db.update_transcript(sub_id, transcript)
                self._db.mark_processed(sub_id)
                self._db.clear_error(sub_id)
                if self._serial is not None:
                    self._serial.finish()
                return LectureResult(LectureStatus.NO_CONTENT)
            self._reporter.info("    [RETRY] Material quality is uncertain; will retry.")
            self._db.clear_transcript(sub_id)
            self._db.update_error(sub_id, "content_quality", "insufficient reliable lecture material")
            return LectureResult(LectureStatus.RETRYABLE)

        # Persist only after the material has passed the gate. This preserves
        # ASR work across a later LLM failure without allowing a crash between
        # transcription and quality assessment to bypass the gate next run.
        self._db.update_transcript(sub_id, transcript)

        # ── Phase E2 — kick off next lecture's OCR (runs during LLM) ───
        # Images were prefetched in Phase C; prefetch_and_ocr spawns a
        # background thread that collects them, dedups and submits OCR,
        # so the whole thing genuinely overlaps with this lecture's LLM
        # wait.  Whatever isn't finished when the LLM returns is absorbed
        # by the next lecture's own PPTPipeline.submit().
        if next_info:
            next_course, next_sub = next_info
            self._ppt.prefetch_and_ocr(self._client, next_course, next_sub)

        # ── Phase F — bucketed-prompt LLM summary ──────────────────────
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

        # ── Phase G — persist + clear errors ───────────────────────────
        self._db.mark_processed(sub_id)
        self._db.clear_error(sub_id)

        # ── Phase H — release audio resources (ffmpeg + file) ──────────
        self._release_audio(sub_id)

        elapsed = time.time() - t_start
        self._reporter.lecture_done(course_title, sub_title, elapsed)
        if self._serial is not None:
            self._serial.finish()
        return LectureResult(LectureStatus.SUMMARY, summary)

    # ── Internal helpers ────────────────────────────────────────────────

    @staticmethod
    def _has_summary(existing: dict | None) -> bool:
        return bool(
            existing
            and existing.get("summary")
        )

    def prefetch_first(self, course_id: str, sub_id: str) -> None:
        """Prefetch for the first lecture in the batch — same decision
        logic (skip the audio download when transcription won't need it)
        as the in-loop Phase C prefetch."""
        self._schedule_next((course_id, sub_id))

    def _schedule_next(self, next_info: Optional[tuple[str, str]]):
        if next_info is None:
            return
        next_course, next_sub = next_info
        # Image prefetch is always useful; the audio download — a full
        # ffmpeg pull of the lecture — only when the next lecture will
        # actually be ASR-transcribed.  Both are idempotent so repeated
        # invocations are no-ops; the audio side blocks on its semaphore
        # until a download slot frees.
        self._scheduler.prefetch_lecture(
            self._client, next_course, next_sub,
            audio=self._needs_audio(next_course, next_sub),
        )

    def _needs_audio(self, course_id: str, sub_id: str) -> bool:
        """Every uncached lecture needs audio, regardless of subtitle quality."""
        existing = self._db.get_lecture(sub_id)
        return not (existing and existing.get("transcript"))

    def _warn_official_tail(self, actual_seconds: float,
                            official: list[dict] | None) -> None:
        """Do not reject audio based solely on unreliable subtitle timing."""
        if not official or not actual_seconds:
            return
        official_tail = max(int(item.get("end_ms", 0)) for item in official) / 1000
        if official_tail - actual_seconds > max(120, actual_seconds * 0.05):
            self._reporter.info(
                "    [WARN] Official subtitle timeline exceeds audio; "
                "continuing with ASR."
            )

    def _warn_short_audio(self, actual: float, expected: float) -> None:
        """Keep a private-content-free warning for a moderate shortfall."""
        if expected > 0 and actual / expected < 0.90:
            self._reporter.info(
                "    [WARN] Audio shorter than media timeline "
                f"({actual / expected:.0%}); continuing with ASR."
            )

    def _get_transcript(self, existing: dict | None, course_id: str,
                        sub_id: str) -> tuple[Optional[str], Optional[list]]:
        """Return (transcript, segments) or (None, None) on skip.

        Local ASR takes priority; cloud rescue only reviews selected windows.
        Official subtitles are never used as the main transcript.
        """
        if getattr(self, '_prepared_asr', None) is not None:
            return self._use_prepared_transcript(self._prepared_asr)
        if self._serial is not None:
            material = self._serial.cached(existing)
            if material is not None:
                return self._use_prepared_transcript(material)
        if existing and existing.get("transcript"):
            self._transcript_source = "cached"
            self._reporter.info(
                f"    Transcript exists "
                f"({len(existing['transcript'])} chars), "
                f"skipping transcription."
            )
            return existing["transcript"], None

        # Read official subtitles as lower-trust supporting evidence only.
        official: list[dict] | None = None
        if config.USE_OFFICIAL_TRANSCRIPT:
            try:
                official = self._client.get_transcript_segments(sub_id)
            except Exception as e:
                self._reporter.info(
                    f"    [Official transcript] unavailable: {type(e).__name__}"
                )

        # Pull the audio handle.  ``schedule`` is idempotent — usually the
        # previous lecture already kicked it off (Phase C), but for the
        # first lecture in the batch we still need to fire it ourselves.
        downloader = self._scheduler.audio_downloader
        downloader.schedule(self._client, course_id, sub_id, preserve_timestamps=True)
        try:
            handle = downloader.get(sub_id, timeout=120)
        except TimeoutError as e:
            self._reporter.info("    [SKIP] Audio download timed out.")
            self._db.update_error(sub_id, "transcribe", str(e))
            return None, None
        if handle is None:
            # AudioDownloader returns None when get_video_url() returned
            # None — i.e. the lecture has no playable video.  Record an
            # error so the lecture is retried (the video may appear later)
            # and then paused with a private notice after max_errors.
            # The "no_video" stage is a contract with the frontend, which
            # renders it as a gray "无视频" hint instead of a red failure.
            self._reporter.lecture_skip_no_video(
                existing.get("sub_title", sub_id) if existing else sub_id
            )
            self._db.update_error(sub_id, "no_video", "no playable video URL")
            return None, None

        try:
            if self._serial is not None:
                from src.ai.recognition_policy import normalize_terms

                support = official if isinstance(official, list) and len(json.dumps(official, ensure_ascii=False)) <= OFFICIAL_SUPPORT_MAX_CHARS else []
                try:
                    material = self._serial.prepare(handle, normalize_terms(self._historical_terms), support)
                except RecognitionNeedsReview:
                    raise
                except (ValueError, TimeoutError) as error:
                    raise AudioPreparationError(str(error)) from error
                return self._use_prepared_transcript(material)
            transcript, segments = self._transcriber.transcribe_tail(
                handle.path, handle.process, handle.stderr_chunks, audio_handle=handle,
            )
            self._transcript_source = "local_asr"
            self._asr_audio_path = handle.path
            self._asr_actual_duration = self._transcriber.last_audio_duration
            self._asr_expected_duration = (
                self._transcriber.last_media_duration or 0.0
            )
            self._warn_short_audio(
                self._asr_actual_duration, self._asr_expected_duration,
            )
            self._warn_official_tail(self._asr_actual_duration, official)
            if config.DOUBAO_ASR_API_KEY:
                weak = select_weak_windows(
                    self._transcriber.last_speech_windows,
                    self._asr_actual_duration,
                    # Leave clip slots for the context/PPT review when there
                    # is enough local text to make that review meaningful.
                    max_clips=(MAX_CLOUD_CLIPS // 2 if len(transcript) >= 200
                               else MAX_CLOUD_CLIPS),
                )
                if weak:
                    rescues, attempted, failed = doubao_asr.rescue_intervals_pcm(
                        handle.path, config.DOUBAO_ASR_API_KEY, weak,
                        **({'hotwords':self._historical_terms} if self._automatic_glossary else {}),
                    )
                    self._cloud_term_sources.extend(s['text'] for _,result in rescues for s in result)
                    self._cloud_seconds = attempted
                    self._cloud_failed = failed
                    self._cloud_windows.update(
                        (w["start_ms"], w["end_ms"]) for w in weak
                    )
                    segments = merge_rescued_segments(segments, rescues)
                    transcript = " ".join(s["text"] for s in segments)
                    if any(result for _, result in rescues):
                        self._transcript_source = "hybrid_asr"
                    self._reporter.info(
                        f"    [ASR] Local-first; cloud rescue attempted "
                        f"{attempted:.1f}s/{MAX_CLOUD_SECONDS}s, "
                        f"recovered {sum(bool(result) for _, result in rescues)} "
                        f"of {len(weak)} weak clips"
                        + ("; stopped after cloud error" if failed else "")
                        + "."
                    )
                else:
                    self._reporter.info(
                        "    [ASR] Local-first; no weak speech clips "
                        "eligible for cloud rescue."
                    )
        except RecognitionNeedsReview:
            raise
        except NoAudioStreamError as e:
            self._reporter.info("    [SKIP] Video-only (no audio stream).")
            # Do not mark this as processed: retry it like other media
            # failures, then surface it through the attention notice.
            self._db.update_error(sub_id, "no_audio", str(e))
            self._release_audio(sub_id)
            return None, None
        except AudioPreparationError as error:
            self._reporter.info(f"    [RETRY] {error}")
            self._db.update_error(sub_id, "transcribe", str(error))
            self._release_audio(sub_id)
            return None, None
        except IncompleteAudioError as e:
            # Other audio paths may still detect a genuine truncated stream.
            # Do not persist the partial transcript; retry on the next run.
            self._reporter.info(
                "    [SKIP] Incomplete audio "
                f"({e.actual_duration:.0f}s/{e.expected_duration:.0f}s); "
                "will retry next run."
            )
            self._db.update_error(sub_id, "transcribe", str(e))
            self._release_audio(sub_id)
            return None, None
        except Exception as e:
            self._reporter.info(
                f"    [FAIL] Transcription error: {type(e).__name__}"
            )
            self._db.update_error(sub_id, "transcribe", str(e))
            self._release_audio(sub_id)
            raise

        if official:
            mode, _ = assess_official_transcript(
                official, self._asr_actual_duration,
            )
            self._reporter.info(
                f"    [Official transcript] completeness={mode}; "
                "ASR remains primary."
            )
            segments = supplement_asr_gaps(
                segments, official, self._asr_actual_duration,
            )
            transcript = " ".join(s["text"] for s in segments)
        return transcript, segments

    def _use_prepared_transcript(self, material):
        self._prepared_asr = material
        if self._serial is not None:
            self._review_state = self._serial.review
            self._checkpoint = self._serial.save
        self._transcript_source = ('hybrid_asr' if any(
            row.get('quality_state') == 'doubao_fallback' for row in material['full_chunks']) else 'local_asr')
        self._asr_actual_duration = material['audio_seconds']
        self._asr_expected_duration = material.get('media_seconds') or 0.0
        self._asr_audio_path = material.get('audio_path')
        self._historical_terms = material['recognition_terms']
        self._transcriber.last_chunks = material['full_chunks']
        self._transcriber.last_vad_windows = material['vad_windows']
        self._transcriber.set_terms(self._historical_terms)
        return material['transcript'], material['segments']

    def _refine_unclear_transcript(self, transcript, segments, ppt_pages,
                                   *, course_title=""):
        """Let the LLM propose existing speech windows within remaining quota."""
        remaining = MAX_CLOUD_SECONDS - self._cloud_seconds
        clips_left = MAX_CLOUD_CLIPS - len(self._cloud_windows)
        if (getattr(self, '_prepared_asr', None) is not None
                and getattr(self, '_review_state', None) is not None):
            return self._refine_qwen(transcript, segments, ppt_pages, remaining, clips_left)
        if (not config.DOUBAO_ASR_API_KEY or self._cloud_failed
                or not self._asr_audio_path or remaining <= 0 or clips_left <= 0
                or self._transcript_source not in ("local_asr", "hybrid_asr")
                or len(transcript.strip()) < 200):
            return transcript, segments
        chunks=getattr(self._transcriber,'last_chunks',None)
        if isinstance(chunks,list) and chunks:
            return self._refine_qwen(transcript,segments,ppt_pages,remaining,clips_left)
        options = {'terms':self._historical_terms} if self._automatic_glossary else {}
        suspects = self._summarizer.find_unclear_windows(
            self._transcriber.last_speech_windows, ppt_pages, self._cloud_windows,
            course_title=course_title, **options,
        )
        if not suspects:
            return transcript, segments
        rescues, attempted, failed = doubao_asr.rescue_intervals_pcm(
            self._asr_audio_path, config.DOUBAO_ASR_API_KEY, suspects,
            max_seconds=remaining, max_clips=clips_left,
            **({'hotwords':self._historical_terms} if self._automatic_glossary else {}),
        )
        self._cloud_term_sources.extend(s['text'] for _,result in rescues for s in result)
        self._cloud_seconds += attempted
        self._cloud_failed = failed
        merged = merge_rescued_segments(segments or [], rescues)
        if any(result for _, result in rescues):
            self._transcript_source = "hybrid_asr"
        self._reporter.info(
            f"    [ASR] LLM review rescue: {attempted:.1f}s attempted; "
            f"lecture total={self._cloud_seconds:.1f}s/{MAX_CLOUD_SECONDS}s; "
            f"recovered {sum(bool(result) for _, result in rescues)} clips"
            + ("; stopped after cloud error" if failed else "") + "."
        )
        return " ".join(segment["text"] for segment in merged), merged

    def _refine_qwen(self, transcript, segments, ppt_pages, remaining, clips_left):
        """Exact quotes + whole-block alignment; uncertain variants stay separate."""
        if getattr(self, '_review_state', None) is not None:
            from src.ai.qwen_review_ledger import review_prepared
            material = review_prepared(self._prepared_asr, ppt_pages, self._summarizer,
                                       self._review_state, self._checkpoint, homework_ocr=self._homework_visual)
            self._qwen_review_material = material
            self._cloud_term_sources = [v['cloud_text'] for v in material.get('variants', [])]
            self._cloud_seconds = self._review_state.get('seconds', 0)
            self._cloud_failed = self._review_state.get('failed', False)
            weak = material.get('weak_rescues', [])
            if weak:
                segments = merge_rescued_segments(segments or [], weak)
                transcript = ' '.join(s['text'] for s in segments)
                self._transcript_source = 'hybrid_asr'
                self._prepared_asr['transcript'] = transcript
                self._prepared_asr['segments'] = segments
                self._cloud_term_sources.extend(s['text'] for _, result in weak for s in result)
            return transcript, segments
        from src.ai.qwen_quality import review_quality
        from src.ai.qwen_audio_alignment import align_suspects
        try:
            report={'full_chunks':self._transcriber.last_chunks,
                    'vad_windows':self._transcriber.last_vad_windows}
            provider=self._summarizer.providers[0]
            from src.ai.desktop_api import route
            selected=review_quality(*(route('transcript') or (self._summarizer._clients[provider['name']], provider['models'][0])),
                report,{'ppt':ppt_pages},max_suspects=min(MAX_CLOUD_CLIPS,clips_left),input_budget=96000)
            if not selected: return transcript,segments
            with tempfile.TemporaryDirectory(prefix='icourse-qwen-align-') as tmp:
                wav=Path(tmp)/'speech.wav'
                subprocess.run(['ffmpeg','-nostdin','-v','error','-f','f32le','-ar','16000','-ac','1',
                    '-i',self._asr_audio_path,'-y',str(wav)],stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,check=True,timeout=120)
                intervals,located,unresolved,_=align_suspects(report,selected,wav,lambda _:None,budget=remaining)
            rescues,attempted,failed=doubao_asr.rescue_intervals_pcm(self._asr_audio_path,
                config.DOUBAO_ASR_API_KEY,intervals,max_seconds=remaining,max_clips=clips_left,
                hotwords=self._historical_terms or self._transcriber._terms)
            self._cloud_seconds+=attempted;self._cloud_failed=failed
            variants=[]
            for interval,result in rescues:
                if not any(s['start_ms']<interval['quote_end_ms'] and interval['quote_start_ms']<s['end_ms'] for s in result):
                    continue
                cloud=' '.join(s['text'] for s in result)
                self._cloud_term_sources.append(cloud)
                variants.append({'original_quote':interval['text'],'cloud_text':cloud})
            self._qwen_review_material={'variants':variants,'unresolved':unresolved}
            self._reporter.info(f'    [Qwen review] located={len(located)}, unresolved={len(unresolved)}, cloud={attempted:.1f}s')
        except Exception as error:
            self._reporter.info(f'    [WARN] Qwen review unavailable: {type(error).__name__}; preserving local text')
        return transcript,segments

    def _homework_visual(self, candidates, intervals):
        from src.pipeline.homework_visual import collect_visual_evidence
        reader = None
        state, checkpoint = self._review_state, self._checkpoint
        if isinstance(state, dict) and callable(checkpoint):
            ledger = state.setdefault('homework', {}).setdefault('vision_calls', [])
            reader = self._summarizer.homework_image_reader(ledger, checkpoint)
        from src.api.media_client import media_client_context
        with media_client_context(self._client, factory=self._media_client_factory) as client:
            return collect_visual_evidence(client, self._homework_course_id, self._homework_sub_id,
                                           candidates, intervals,
                                           vision_reader=reader, frame_observer=self._retain_figure_frame,
                                           audio_seconds=(getattr(self, '_prepared_asr', None) or {}).get('audio_seconds'))

    def _retain_figure_frame(self, image, row):
        from src.pipeline.summary_figures import retain_homework_frame, cache_homework_frames
        retain_homework_frame(self._summary_homework_frames, image, row)
        cache_homework_frames(self._db, self._homework_course_id, self._homework_sub_id,
                              self._summary_homework_frames)

    def _model_configuration(self, task, *, course_id=None):
        method = getattr(self._summarizer, 'configuration', None)
        if not callable(method):
            return None
        resolved_course = course_id if course_id is not None else (getattr(self, '_homework_course_id', '') or None)
        try:
            params = inspect.signature(method).parameters
            if task == 'summary' and self._summary_prompt and 'system_prompt' in params:
                value = method(task, system_prompt=self._summary_prompt)
            elif task == 'summary' and resolved_course and 'course_id' in params:
                value = method(task, course_id=resolved_course)
            else:
                value = method(task)
        except Exception:
            return None
        if isinstance(value, str):
            return {'identity': value}
        return value if isinstance(value, dict) else None

    def _transcript_identity(self, transcript=None):
        from src.engine import artifacts
        material = getattr(self, '_prepared_asr', None)
        if isinstance(material, dict):
            return artifacts.material_transcript_identity(material)
        text = transcript if isinstance(transcript, str) else ''
        return artifacts.transcript_identity(transcript=text)

    def _figures_configuration(self, *, figures_enabled=None):
        if figures_enabled is None:
            figures_enabled = os.environ.get('SUMMARY_FIGURES', 'true').lower() == 'true'
        config_val = self._model_configuration('figures')
        if not figures_enabled:
            return {'enabled': False}
        return {'enabled': True, 'config': config_val}

    def _publication_configuration(self):
        scope = (getattr(self, '_prepared_asr', None) or {}).get('review_scope', 'theory')
        return {'schema': 1, 'review_scope': scope}

    def _retain_upstream(self, sub_id, existing, stage):
        from src.engine import artifacts
        from src.pipeline import summary_review
        state = summary_review.read_state(self._db, sub_id) or {}
        previous = state.get('artifact_identities') or {}
        transcript = self._transcript_identity(existing.get('transcript', ''))
        if previous.get('transcript', transcript) != transcript:
            raise ValueError('Stored transcript changed; regenerate the summary first')
        # Legacy notes have no model fingerprint. Use the saved material as
        # provenance rather than claiming the currently configured model.
        summary = previous.get('summary') or state.get('summary_identity') or artifacts.summary_identity(
            transcript, {'legacy_draft': state.get('draft_summary') or existing['summary']})
        self._retained_artifacts = {'summary': summary}
        if stage == 'review':
            saved = self._db.read_meta('summary_figures:' + str(sub_id))
            self._retained_artifacts['figures'] = (previous.get('figures') or state.get('figures_identity')
                                                   or artifacts.figures_identity(summary, {'legacy': saved}))

    def _artifact_identities(self, transcript=None, *, figures_enabled=None, course_id=None):
        from src.engine import artifacts
        summary_config = self._model_configuration('summary', course_id=course_id)
        figures_config = self._figures_configuration(figures_enabled=figures_enabled)
        review_config = self._model_configuration('review')
        publication_config = self._publication_configuration()
        transcript_id = self._transcript_identity(transcript)
        if summary_config is None and not self._retained_artifacts:
            result = {
                'transcript': transcript_id, 'summary': None, 'figures': None,
                'review': None, 'publication': None,
                'summary_configuration': None, 'figures_configuration': figures_config,
                'review_configuration': review_config,
            }
            self._last_artifact_identities = result
            return result
        ids = artifacts.pipeline_identities(
            transcript=transcript_id,
            summary_config=summary_config,
            figures_config=figures_config,
            review_config=review_config,
            publication_config=publication_config,
            retained=self._retained_artifacts,
        )
        result = {
            **ids,
            'summary_configuration': summary_config,
            'figures_configuration': figures_config,
            'review_configuration': review_config,
        }
        self._last_artifact_identities = result
        return result

    @staticmethod
    def _public_identities(identities):
        return {k: identities[k] for k in ('transcript', 'summary', 'figures', 'review', 'publication')
                if identities.get(k) is not None}

    def _sync_artifact_identities(self, existing, sub_id):
        from src.engine import artifacts
        from src.pipeline import summary_review
        identities = self._artifact_identities(existing.get('transcript', ''))
        public = self._public_identities(identities)
        if not public:
            return
        raw = self._db.read_meta('qwen_pipeline:' + str(sub_id))
        if isinstance(raw, str) and raw:
            try:
                meta = json.loads(raw)
            except ValueError:
                meta = None
            if isinstance(meta, dict) and meta.get('artifact_identities') != public:
                self._db.write_meta('qwen_pipeline:' + str(sub_id), json.dumps(
                    artifacts.merge_pipeline_metadata(meta, artifact_identities=public), ensure_ascii=False))
        state = summary_review.read_state(self._db, sub_id)
        if isinstance(state, dict) and state.get('artifact_identities') != public:
            state['artifact_identities'] = public
            if 'figures' in public:
                state['figures_identity'] = public['figures']
            summary_review.save_state(self._db, state)

    def _artifact_staleness(self, existing, sub_id):
        from src.engine import artifacts
        from src.engine.stages import FIGURE, REVIEW, SUMMARY
        from src.pipeline import summary_figures, summary_review
        if not existing or not existing.get('summary'):
            return False, False, False
        state = summary_review.read_state(self._db, sub_id)
        if not state or state.get('status') not in summary_review.SETTLED_SUMMARY_STATUSES:
            return False, False, False
        identities = self._artifact_identities(existing.get('transcript', ''))
        public = self._public_identities(identities)
        previous = state.get('artifact_identities')
        if isinstance(previous, dict) and previous and public:
            _, affected = artifacts.changed_artifacts(previous, public)
            return SUMMARY in affected, FIGURE in affected, REVIEW in affected
        summary_is_stale = summary_review.summary_stale(state, identities['summary'])
        raw_fig = self._db.read_meta(summary_figures.PREFIX + str(sub_id))
        fig_state = json.loads(raw_fig) if isinstance(raw_fig, str) and raw_fig else None
        figures_is_stale = summary_figures.figures_stale(fig_state, identities['figures'])
        review_target = identities['review']
        if ('figures_identity' not in state and 'artifact_identities' not in state
                and identities['summary'] is not None and identities['review_configuration'] is not None):
            review_target = artifacts.review_identity(identities['summary'], identities['review_configuration'])
        review_is_stale = summary_review.review_stale(state, review_target)
        return summary_is_stale, figures_is_stale or summary_is_stale, review_is_stale or figures_is_stale or summary_is_stale

    def _summary_staleness(self, existing, sub_id):
        summary_stale, _figures_stale, review_stale = self._artifact_staleness(existing, sub_id)
        return summary_stale, review_stale

    def _summary_context(self, sub_id, course_title, transcript, transcript_segments):
        kept_pages = self._db.get_done_ppt_pages(sub_id)
        prompt_text, mode = bucketer.assemble(transcript, transcript_segments, kept_pages)
        base_prompt = prompt_text
        from src.pipeline.recognition_coverage import missing_recognition_notice
        gap_notice = missing_recognition_notice((getattr(self, '_prepared_asr', None) or {}).get('recognition_coverage'))
        if gap_notice:
            prompt_text += '\n\n' + gap_notice + '\n不得推测或补写未识别时段的内容。'
        if getattr(self, '_prepared_asr', None) and self._prepared_asr.get('official_support'):
            prompt_text += ('\n\n官方字幕辅助材料（低可信度；不得覆盖 Qwen 转写，不得据此补写未识别的课堂内容）：\n'
                            + json.dumps(self._prepared_asr['official_support'], ensure_ascii=False))
        if self._qwen_review_material:
            general_review = {k: v for k, v in self._qwen_review_material.items() if k != 'homework'}
            prompt_text += ('\n\n局部云端复核版本（不保证正确，不得无条件替换原文；未解决疑点不得编造）：\n'
                            + json.dumps(general_review, ensure_ascii=False))
        from src.ai.homework_review import assignment_candidates, prioritize_candidates, homework_prompt
        homework = self._qwen_review_material.get('homework', {})
        if not homework.get('candidates'):
            chunks = (getattr(self, '_prepared_asr', None) or {}).get('full_chunks') or getattr(self._transcriber, 'last_chunks', [])
            if isinstance(chunks, list):
                homework = {'candidates': prioritize_candidates(assignment_candidates(chunks)), 'review_unavailable': True}
        if homework.get('visual'):
            from src.ai.homework_visual_evidence import apply_speech_conflicts
            chunks = (getattr(self, '_prepared_asr', None) or {}).get('full_chunks') or getattr(self._transcriber, 'last_chunks', [])
            homework = dict(homework, visual=apply_speech_conflicts(homework['visual'], chunks, homework.get('candidates')))
        prompt_text += homework_prompt(homework)
        from src.pipeline import summary_figures
        return {
            'kept_pages': kept_pages, 'prompt_text': prompt_text, 'base_prompt': base_prompt,
            'gap_notice': gap_notice, 'homework': homework, 'mode': mode,
            'sources': {'asr': [transcript], 'ppt': [p['text'] for p in kept_pages if p.get('text')],
                        'cloud': self._cloud_term_sources},
            'figures_enabled': os.environ.get('SUMMARY_FIGURES', 'true').lower() == 'true',
            'duration': ((getattr(self, '_prepared_asr', None) or {}).get('audio_seconds')
                         or self._asr_expected_duration),
        }

    def _review_existing_summary(self, course_id, course_title, sub_id, existing, *, force=False):
        from src.pipeline import summary_review
        state = summary_review.read_state(self._db, sub_id)
        if not state:
            return None
        material = getattr(self, '_prepared_asr', None)
        if isinstance(material, dict):
            transcript, segments = material['transcript'], material.get('segments')
        else:
            transcript, segments = existing.get('transcript', ''), None
        context = self._summary_context(sub_id, course_title, transcript, segments)
        raw = self._db.read_meta('summary_figures:' + str(sub_id))
        figure_state = json.loads(raw) if isinstance(raw, str) and raw else None
        identities = self._artifact_identities(transcript)
        public = self._public_identities(identities)
        self._reporter.info('    [Summary review] configuration changed; reusing the generated summary')
        state = summary_review.review(
            self._db, self._summarizer, str(course_id), sub_id, course_title,
            context['prompt_text'], existing['summary'], state=state, figures=figure_state,
            identity=identities['review'], force=force, identities=public)
        state = summary_review.revise(self._db, self._summarizer, str(course_id), sub_id,
                                      course_title, context['prompt_text'], state=state)
        summary_review.require_accepted(state)
        summary = state['reviewed_summary']
        model_used = existing.get('summary_model') or state.get('summary_model') or ''
        if state.get('status') == 'revised' and state.get('revision'):
            model_used += ' + ' + state['revision']['revision_model'] + ' correction'
        self._db.update_summary(sub_id, summary, model_used)
        self._db.mark_processed(sub_id)
        self._db.clear_error(sub_id)
        self._sync_artifact_identities(dict(existing, transcript=transcript, summary=summary), sub_id)
        return summary

    def _reillustrate_existing_summary(self, course_id, course_title, sub_id, existing, *, force=False):
        from src.pipeline import summary_review
        state = summary_review.read_state(self._db, sub_id)
        if not state or not state.get('draft_summary'):
            return None
        material = getattr(self, '_prepared_asr', None)
        if isinstance(material, dict):
            transcript, segments = material['transcript'], material.get('segments')
        else:
            transcript, segments = existing.get('transcript', ''), None
        self._reporter.info('    [Summary figures] configuration changed; reusing summary draft')
        return self._summarize(sub_id, course_title, transcript, segments,
                               force_figures=force, force_review=True)

    def _summarize(self, sub_id: str, course_title: str, transcript: str,
                   transcript_segments: list[dict] | None,
                   *, force_figures: bool = False, force_review: bool = False) -> Optional[str]:
        try:
            from src.ai.homework_review import ensure_homework_notice
            from src.pipeline import summary_figures, summary_review
            context = self._summary_context(sub_id, course_title, transcript, transcript_segments)
            kept_pages = context['kept_pages']; prompt_text = context['prompt_text']
            base_prompt = context['base_prompt']; mode = context['mode']
            gap_notice = context['gap_notice']; homework = context['homework']
            sources = context['sources']; figures_enabled = context['figures_enabled']
            duration = context['duration']
            self._reporter.info(
                f"    [Time] Generating summary at "
                f"{time.strftime('%H:%M:%S')}"
                f" — mode={mode}, prompt={len(prompt_text)} chars"
            )
            course = str(getattr(self, '_homework_course_id', ''))
            if self._summary_prompt is None and course:
                self._freeze_summary_prompt(course, course_title)
            identities = self._artifact_identities(
                transcript, figures_enabled=figures_enabled, course_id=course or None,
            )
            public = self._public_identities(identities)
            def generate():
                if self._reprocess_stage in ('review', 'figures'):
                    raise ValueError('Cannot replace the summary during downstream reprocessing')
                material, options = prompt_text, {}
                if figures_enabled and transcript_segments:
                    timed_material, _ = bucketer.assemble(
                        transcript, transcript_segments, kept_pages, timestamp_asr=True)
                    material = timed_material + prompt_text[len(base_prompt):]
                    options['figure_guidance'] = summary_figures.WINDOW_GUIDANCE
                def _call_summary(fn, *args):
                    try:
                        params = inspect.signature(fn).parameters
                        accepts_course = 'course_id' in params or any(
                            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                        )
                    except (TypeError, ValueError):
                        params = {}
                        accepts_course = False
                    if self._summary_prompt and 'system_prompt' in params:
                        return fn(*args, system_prompt=self._summary_prompt, **options)
                    if course and accepts_course:
                        return fn(*args, course_id=course, **options)
                    return fn(*args, **options)
                if self._automatic_glossary:
                    text, model, words = _call_summary(
                        self._summarizer.summarize_with_keywords,
                        course_title, material, sources, self._historical_terms,
                    )
                else:
                    text, model = _call_summary(
                        self._summarizer.summarize, course_title, material,
                    )
                    words = []
                windows = []
                if options:
                    text, windows = summary_figures.extract_windows(text, duration)
                text = ensure_homework_notice(text, homework)
                if gap_notice:
                    text += '\n\n> ' + gap_notice
                return text, model, words, windows
            summary, model_used, keywords, review_state = summary_review.draft(
                self._db, course, sub_id, prompt_text, generate, identity=identities['summary'],
                force=self._reprocess_stage == 'summary', identities=public)
            self._reporter.info(
                f"    [OK] Summary by {model_used}: {len(summary)} chars"
            )
            figure_state = None
            figures_changed = force_figures
            if figures_enabled:
                frames = self._summary_homework_frames + self._summary_figure_frames + self._ppt.figure_frames(sub_id)
                raw_before = self._db.read_meta(summary_figures.PREFIX + str(sub_id))
                before_fig = json.loads(raw_before) if isinstance(raw_before, str) and raw_before else None
                summary, figure_state = summary_figures.add_figures(self._db, self._client, self._summarizer,
                    str(getattr(self, "_homework_course_id", "")), sub_id, summary, kept_pages, transcript_segments,
                    duration, retained=frames, media_client_factory=self._media_client_factory,
                    windows=review_state.get('figure_windows', ()),
                    identity=identities['figures'], force=force_figures)
                if (before_fig is None and figure_state.get('status') == 'complete') or (
                    isinstance(before_fig, dict)
                    and (before_fig.get('figures_identity') != figure_state.get('figures_identity')
                         or before_fig.get('figures') != figure_state.get('figures'))
                ):
                    figures_changed = True
                self._reporter.info(f"    [Figures] {figure_state['status']}; selected={len(figure_state['figures'])}; candidates={figure_state['image_count']}")
                if 'guided_candidate_count' in figure_state:
                    self._reporter.info(
                        f"    [Figures] guided candidates={figure_state['guided_candidate_count']}")
                if figure_state.get('error_code'):
                    self._reporter.info(f"    [Figures diagnostic] {figure_state['error_code']}; finish={figure_state.get('response_finish_reason')}")
            else:
                # The new summary reuses no old image references. Remove a
                # figure artifact that still describes an earlier summary.
                import hashlib
                figure_key = summary_figures.PREFIX + str(sub_id)
                saved_figures = self._db.read_meta(figure_key)
                if isinstance(saved_figures, str) and saved_figures:
                    try:
                        saved_state = json.loads(saved_figures)
                    except ValueError:
                        saved_state = {}
                    if (not isinstance(saved_state, dict)
                            or saved_state.get('summary_sha256') != hashlib.sha256(summary.encode()).hexdigest()
                            or summary_figures.figures_stale(saved_state, identities['figures'])
                            or force_figures):
                        self._db.delete_meta(figure_key)
                        figures_changed = True
            review_state = summary_review.review(self._db, self._summarizer, course, sub_id,
                course_title, prompt_text, summary, state=review_state, figures=figure_state,
                identity=identities['review'],
                force=(force_review or figures_changed or self._reprocess_stage == 'review'),
                identities=public)
            self._reporter.info(f"    [Summary review] {review_state['status']}; issues="
                                f"{len(review_state.get('result', {}).get('issues', []))}")
            review_state = summary_review.revise(self._db, self._summarizer, course, sub_id,
                course_title, prompt_text, state=review_state)
            if review_state.get('revision'):
                self._reporter.info(f"    [Summary revision] {review_state['revision']['status']}")
            summary_review.require_accepted(review_state)
            summary = review_state['reviewed_summary']
            if review_state['status'] == 'revised':
                model_used += ' + '+review_state['revision']['revision_model']+' correction'
            self._db.update_summary(sub_id, summary, model_used)
            if self._automatic_glossary:
                try:
                    self._automatic_glossary.save(sub_id, keywords, sources=sources,
                                                  frozen_terms=self._historical_terms)
                except Exception as error:
                    self._reporter.info(f'    [WARN] Keyword metadata not saved: {type(error).__name__}')
            return summary
        except Exception as e:
            self._reporter.info(
                f"    [FAIL] Summarization error: {type(e).__name__}"
            )
            from src.pipeline.summary_review import SummaryReviewBlocked
            self._db.update_error(sub_id, "summary_review" if isinstance(e, SummaryReviewBlocked) else "summarize", str(e))
            raise

    def _release_audio(self, sub_id: str):
        try:
            self._scheduler.audio_downloader.release(sub_id)
        except Exception as e:
            self._reporter.info(
                f"    [WARN] audio release failed: {type(e).__name__}"
            )
