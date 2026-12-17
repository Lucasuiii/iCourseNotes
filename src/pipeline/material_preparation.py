"""Material preparation, artifact provenance/staleness, and summary context assembly."""
from __future__ import annotations

import inspect
import json
import os

from src.ai import bucketer
from src.pipeline.lecture_result import LectureResult, LectureStatus
from src.pipeline.prepared_lecture import RecognitionNeedsReview, require_resolved_recognition
from src.runtime.content_quality import assess_content_quality


def prepare_run_inputs(
    state,
    *,
    db,
    transcriber,
    course_id: str,
    course_title: str,
    sub_id: str,
    prepared_asr: dict | None,
    review_state: dict | None,
    checkpoint,
    prepared_figures,
    reprocess_stage: str | None,
    automatic_terms: bool | None,
    summary_prompt: str | None,
    freeze_prompt_fn,
) -> None:
    if summary_prompt is None:
        freeze_prompt_fn(course_id, course_title)
    else:
        state._summary_prompt = summary_prompt
    state._homework_course_id = str(course_id)
    state._homework_sub_id = sub_id
    state._prepared_asr = prepared_asr
    state._review_state = review_state
    state._checkpoint = checkpoint
    state._summary_figure_frames = list(prepared_figures or [])[:12]
    if reprocess_stage not in (None, 'summary', 'figures', 'review'):
        raise ValueError('Unknown reprocess stage')
    state._reprocess_stage = reprocess_stage
    state._retained_artifacts = {}
    if prepared_asr is not None:
        from src.pipeline.prepared_lecture import validate_material

        validate_material(prepared_asr, course_id, sub_id)
    if review_state is not None:
        from src.ai.qwen_review_ledger import validate_ledger

        validate_ledger(review_state)
        state._qwen_review_material = review_state.get('material', {})
        state._cloud_term_sources = [v['cloud_text'] for v in state._qwen_review_material.get('variants', [])]
        state._cloud_seconds = review_state.get('seconds', 0)
        state._cloud_failed = review_state.get('failed', False)
        state._cloud_windows = {(a['interval']['start_ms'], a['interval']['end_ms']) for a in review_state.get('attempts', [])}
    transcriber.reset_lecture_state()
    auto_terms = (
        automatic_terms if automatic_terms is not None else os.environ.get('AUTO_COURSE_TERMS', '').lower() == 'true'
    )
    if auto_terms:
        from src.ai.automatic_glossary import AutomaticGlossary

        state._automatic_glossary = AutomaticGlossary(db, course_id)
        state._historical_terms = state._automatic_glossary.freeze(course_title, sub_id)['terms']
    if prepared_asr is not None:
        # The prepare job's immutable snapshot wins over later DB changes,
        # for Qwen, Doubao and suspicious-window selection alike.
        state._historical_terms = list(prepared_asr['recognition_terms'])
    from src.ai.course_glossary import course_terms

    if prepared_asr is not None or not state._historical_terms:
        state._historical_terms = state._historical_terms if prepared_asr is not None else course_terms(course_title)
    transcriber.set_terms(state._historical_terms)


def model_configuration(state, summarizer, task: str, *, course_id=None):
    method = getattr(summarizer, 'configuration', None)
    if not callable(method):
        return None
    resolved_course = course_id if course_id is not None else (getattr(state, '_homework_course_id', '') or None)
    try:
        params = inspect.signature(method).parameters
        if task == 'summary' and state._summary_prompt and 'system_prompt' in params:
            value = method(task, system_prompt=state._summary_prompt)
        elif task == 'summary' and resolved_course and 'course_id' in params:
            value = method(task, course_id=resolved_course)
        else:
            value = method(task)
    except Exception:
        return None
    if isinstance(value, str):
        return {'identity': value}
    return value if isinstance(value, dict) else None


def transcript_identity(state, transcript=None):
    from src.engine import artifacts

    material = getattr(state, '_prepared_asr', None)
    if isinstance(material, dict):
        return artifacts.material_transcript_identity(material)
    text = transcript if isinstance(transcript, str) else ''
    return artifacts.transcript_identity(transcript=text)


def figures_configuration(state, summarizer, *, figures_enabled=None):
    if figures_enabled is None:
        figures_enabled = os.environ.get('SUMMARY_FIGURES', 'true').lower() == 'true'
    config_val = model_configuration(state, summarizer, 'figures')
    if not figures_enabled:
        return {'enabled': False}
    return {'enabled': True, 'config': config_val}


def publication_configuration(state):
    scope = (getattr(state, '_prepared_asr', None) or {}).get('review_scope', 'theory')
    return {'schema': 1, 'review_scope': scope}


def retain_upstream(state, db, sub_id, existing, stage):
    from src.engine import artifacts
    from src.pipeline import summary_review

    entry = summary_review.read_state(db, sub_id) or {}
    previous = entry.get('artifact_identities') or {}
    transcript = transcript_identity(state, existing.get('transcript', ''))
    if previous.get('transcript', transcript) != transcript:
        raise ValueError('Stored transcript changed; regenerate the summary first')
    summary = previous.get('summary') or entry.get('summary_identity') or artifacts.summary_identity(
        transcript, {'legacy_draft': entry.get('draft_summary') or existing['summary']}
    )
    state._retained_artifacts = {'summary': summary}
    if stage == 'review':
        saved = db.read_meta('summary_figures:' + str(sub_id))
        state._retained_artifacts['figures'] = (
            previous.get('figures')
            or entry.get('figures_identity')
            or artifacts.figures_identity(summary, {'legacy': saved})
        )


def artifact_identities(state, summarizer, transcript=None, *, figures_enabled=None, course_id=None):
    from src.engine import artifacts

    summary_config = model_configuration(state, summarizer, 'summary', course_id=course_id)
    figures_config = figures_configuration(state, summarizer, figures_enabled=figures_enabled)
    review_config = model_configuration(state, summarizer, 'review')
    publication_config = publication_configuration(state)
    transcript_id = transcript_identity(state, transcript)
    if summary_config is None and not state._retained_artifacts:
        result = {
            'transcript': transcript_id,
            'summary': None,
            'figures': None,
            'review': None,
            'publication': None,
            'summary_configuration': None,
            'figures_configuration': figures_config,
            'review_configuration': review_config,
        }
        state._last_artifact_identities = result
        return result
    ids = artifacts.pipeline_identities(
        transcript=transcript_id,
        summary_config=summary_config,
        figures_config=figures_config,
        review_config=review_config,
        publication_config=publication_config,
        retained=state._retained_artifacts,
    )
    result = {
        **ids,
        'summary_configuration': summary_config,
        'figures_configuration': figures_config,
        'review_configuration': review_config,
    }
    state._last_artifact_identities = result
    return result


def public_identities(identities: dict) -> dict:
    return {
        k: identities[k]
        for k in ('transcript', 'summary', 'figures', 'review', 'publication')
        if identities.get(k) is not None
    }


def sync_artifact_identities(state, db, summarizer, existing, sub_id):
    from src.engine import artifacts
    from src.pipeline import summary_review

    identities = artifact_identities(state, summarizer, existing.get('transcript', ''))
    public = public_identities(identities)
    if not public:
        return
    raw = db.read_meta('qwen_pipeline:' + str(sub_id))
    if isinstance(raw, str) and raw:
        try:
            meta = json.loads(raw)
        except ValueError:
            meta = None
        if isinstance(meta, dict) and meta.get('artifact_identities') != public:
            db.write_meta(
                'qwen_pipeline:' + str(sub_id),
                json.dumps(artifacts.merge_pipeline_metadata(meta, artifact_identities=public), ensure_ascii=False),
            )
    entry = summary_review.read_state(db, sub_id)
    if isinstance(entry, dict) and entry.get('artifact_identities') != public:
        entry['artifact_identities'] = public
        if 'figures' in public:
            entry['figures_identity'] = public['figures']
        summary_review.save_state(db, entry)


def artifact_staleness(state, db, summarizer, existing, sub_id):
    from src.engine import artifacts
    from src.engine.stages import FIGURE, REVIEW, SUMMARY
    from src.pipeline import summary_figures, summary_review

    if not existing or not existing.get('summary'):
        return False, False, False
    entry = summary_review.read_state(db, sub_id)
    if not entry or entry.get('status') not in summary_review.SETTLED_SUMMARY_STATUSES:
        return False, False, False
    identities = artifact_identities(state, summarizer, existing.get('transcript', ''))
    public = public_identities(identities)
    previous = entry.get('artifact_identities')
    if isinstance(previous, dict) and previous and public:
        _, affected = artifacts.changed_artifacts(previous, public)
        return SUMMARY in affected, FIGURE in affected, REVIEW in affected
    summary_is_stale = summary_review.summary_stale(entry, identities['summary'])
    raw_fig = db.read_meta(summary_figures.PREFIX + str(sub_id))
    fig_state = json.loads(raw_fig) if isinstance(raw_fig, str) and raw_fig else None
    figures_is_stale = summary_figures.figures_stale(fig_state, identities['figures'])
    review_target = identities['review']
    if (
        'figures_identity' not in entry
        and 'artifact_identities' not in entry
        and identities['summary'] is not None
        and identities['review_configuration'] is not None
    ):
        review_target = artifacts.review_identity(identities['summary'], identities['review_configuration'])
    review_is_stale = summary_review.review_stale(entry, review_target)
    return summary_is_stale, figures_is_stale or summary_is_stale, review_is_stale or figures_is_stale or summary_is_stale


def build_summary_context(state, db, transcriber, sub_id, _course_title, transcript, transcript_segments):
    kept_pages = db.get_done_ppt_pages(sub_id)
    prompt_text, mode = bucketer.assemble(transcript, transcript_segments, kept_pages)
    base_prompt = prompt_text
    from src.pipeline.recognition_coverage import missing_recognition_notice

    gap_notice = missing_recognition_notice((getattr(state, '_prepared_asr', None) or {}).get('recognition_coverage'))
    if gap_notice:
        prompt_text += '\n\n' + gap_notice + '\n不得推测或补写未识别时段的内容。'
    if getattr(state, '_prepared_asr', None) and state._prepared_asr.get('official_support'):
        prompt_text += (
            '\n\n官方字幕辅助材料（低可信度；不得覆盖 Qwen 转写，不得据此补写未识别的课堂内容）：\n'
            + json.dumps(state._prepared_asr['official_support'], ensure_ascii=False)
        )
    if state._qwen_review_material:
        general_review = {k: v for k, v in state._qwen_review_material.items() if k != 'homework'}
        prompt_text += (
            '\n\n局部云端复核版本（不保证正确，不得无条件替换原文；未解决疑点不得编造）：\n'
            + json.dumps(general_review, ensure_ascii=False)
        )
    from src.ai.homework_review import assignment_candidates, homework_prompt, prioritize_candidates

    homework = state._qwen_review_material.get('homework', {})
    if not homework.get('candidates'):
        chunks = (getattr(state, '_prepared_asr', None) or {}).get('full_chunks') or getattr(transcriber, 'last_chunks', [])
        if isinstance(chunks, list):
            homework = {'candidates': prioritize_candidates(assignment_candidates(chunks)), 'review_unavailable': True}
    if homework.get('visual'):
        from src.ai.homework_visual_evidence import apply_speech_conflicts

        chunks = (getattr(state, '_prepared_asr', None) or {}).get('full_chunks') or getattr(transcriber, 'last_chunks', [])
        homework = dict(homework, visual=apply_speech_conflicts(homework['visual'], chunks, homework.get('candidates')))
    prompt_text += homework_prompt(homework)
    return {
        'kept_pages': kept_pages,
        'prompt_text': prompt_text,
        'base_prompt': base_prompt,
        'gap_notice': gap_notice,
        'homework': homework,
        'mode': mode,
        'sources': {
            'asr': [transcript],
            'ppt': [p['text'] for p in kept_pages if p.get('text')],
            'cloud': state._cloud_term_sources,
        },
        'figures_enabled': os.environ.get('SUMMARY_FIGURES', 'true').lower() == 'true',
        'duration': (getattr(state, '_prepared_asr', None) or {}).get('audio_seconds') or state._asr_expected_duration,
    }


def evaluate_and_persist_material(
    state,
    *,
    db,
    reporter,
    release_audio_fn,
    refine_fn,
    sub_id: str,
    course_title: str,
    transcript: str,
    transcript_segments: list | None,
    ppt_failed_count: int,
) -> tuple[str, list | None, LectureResult | None]:
    """Run unclear-window refinement, recognition-review check, and content quality gate."""
    ppt_pages = db.get_done_ppt_pages(sub_id)
    ppt_status_counts = db.get_ppt_status_counts(sub_id)
    ppt_uncertain = ppt_status_counts.get("failed", 0) + ppt_status_counts.get("pending", 0)
    transcript, transcript_segments = refine_fn(transcript, transcript_segments, ppt_pages, course_title=course_title)
    if (
        state._prepared_asr is not None
        and state._review_state is not None
        and (state._serial is not None or 'review_scope' in state._prepared_asr)
    ):
        try:
            require_resolved_recognition(state._prepared_asr, state._review_state)
        except RecognitionNeedsReview:
            db.update_error(sub_id, "recognition_review", "Recognition checkpoint requires manual review")
            release_audio_fn(sub_id)
            return transcript, transcript_segments, LectureResult(LectureStatus.NEEDS_REVIEW)

    quality = assess_content_quality(
        transcript=transcript,
        segments=transcript_segments,
        ppt_pages=ppt_pages,
        transcript_source=state._transcript_source,
        actual_audio_seconds=state._asr_actual_duration,
        expected_audio_seconds=state._asr_expected_duration,
        ppt_failed_count=max(ppt_failed_count, ppt_uncertain),
    )
    if quality.action != "summarize":
        reporter.info(
            "    [Quality] Insufficient lecture material "
            f"(audio={state._asr_actual_duration / 60:.1f} min, "
            f"transcript={quality.transcript_chars} chars/"
            f"{quality.segment_count} segments, "
            f"PPT={quality.ppt_page_count} usable pages)."
        )
        release_audio_fn(sub_id)
        if quality.action == "skip_no_content":
            reporter.info("    [SKIP] No effective lecture content detected; summary and email suppressed.")
            db.update_transcript(sub_id, transcript)
            db.mark_processed(sub_id)
            db.clear_error(sub_id)
            if state._serial is not None:
                state._serial.finish()
            return transcript, transcript_segments, LectureResult(LectureStatus.NO_CONTENT)
        reporter.info("    [RETRY] Material quality is uncertain; will retry.")
        db.clear_transcript(sub_id)
        db.update_error(sub_id, "content_quality", "insufficient reliable lecture material")
        return transcript, transcript_segments, LectureResult(LectureStatus.RETRYABLE)

    db.update_transcript(sub_id, transcript)
    return transcript, transcript_segments, None
