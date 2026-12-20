"""Summary drafting, figure selection/clearing, and verification/revision stage."""
from __future__ import annotations

import hashlib
import inspect
import json
import time
from typing import Optional

from src.ai import bucketer
from src.pipeline import material_preparation


def freeze_summary_prompt(state, summarizer, course_id, course_title) -> None:
    """Use one prompt for reservation, reuse decisions and all provider attempts."""
    resolve = getattr(summarizer, 'system_prompt_for', None)
    state._summary_prompt = resolve(str(course_id), course_title) if callable(resolve) else None


def summarize_lecture(
    state,
    *,
    db,
    client,
    summarizer,
    transcriber,
    reporter,
    ppt_pipeline,
    media_client_factory,
    sub_id: str,
    course_title: str,
    transcript: str,
    transcript_segments: list[dict] | None,
    force_figures: bool = False,
    force_review: bool = False,
) -> Optional[str]:
    try:
        from src.ai.homework_review import ensure_homework_notice
        from src.pipeline import summary_figures, summary_review

        context = material_preparation.build_summary_context(
            state, db, transcriber, sub_id, course_title, transcript, transcript_segments
        )
        kept_pages = context['kept_pages']
        prompt_text = context['prompt_text']
        base_prompt = context['base_prompt']
        mode = context['mode']
        gap_notice = context['gap_notice']
        homework = context['homework']
        sources = context['sources']
        figures_enabled = context['figures_enabled']
        duration = context['duration']
        reporter.info(
            f"    [Time] Generating summary at {time.strftime('%H:%M:%S')}"
            f" — mode={mode}, prompt={len(prompt_text)} chars"
        )
        course = str(getattr(state, '_homework_course_id', ''))
        if state._summary_prompt is None and course:
            freeze_summary_prompt(state, summarizer, course, course_title)
        identities = material_preparation.artifact_identities(
            state, summarizer, transcript, figures_enabled=figures_enabled, course_id=course or None
        )
        public = material_preparation.public_identities(identities)

        def generate():
            if state._reprocess_stage in ('review', 'figures'):
                raise ValueError('Cannot replace the summary during downstream reprocessing')
            material, options = prompt_text, {}
            if figures_enabled and transcript_segments:
                timed_material, _ = bucketer.assemble(transcript, transcript_segments, kept_pages, timestamp_asr=True)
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
                if state._summary_prompt and 'system_prompt' in params:
                    return fn(*args, system_prompt=state._summary_prompt, **options)
                if course and accepts_course:
                    return fn(*args, course_id=course, **options)
                return fn(*args, **options)

            if state._automatic_glossary:
                text, model, words = _call_summary(
                    summarizer.summarize_with_keywords,
                    course_title,
                    material,
                    sources,
                    state._historical_terms,
                )
            else:
                text, model = _call_summary(summarizer.summarize, course_title, material)
                words = []
            windows = []
            if options:
                text, windows = summary_figures.extract_windows(text, duration)
            text = ensure_homework_notice(text, homework)
            if gap_notice:
                text += '\n\n> ' + gap_notice
            return text, model, words, windows

        summary, model_used, keywords, review_state = summary_review.draft(
            db,
            course,
            sub_id,
            prompt_text,
            generate,
            identity=identities['summary'],
            force=state._reprocess_stage == 'summary',
            identities=public,
        )
        reporter.info(f"    [OK] Summary by {model_used}: {len(summary)} chars")

        figure_state = None
        figures_changed = force_figures
        if figures_enabled:
            frames = state._summary_homework_frames + state._summary_figure_frames + ppt_pipeline.figure_frames(sub_id)
            raw_before = db.read_meta(summary_figures.PREFIX + str(sub_id))
            before_fig = json.loads(raw_before) if isinstance(raw_before, str) and raw_before else None
            summary, figure_state = summary_figures.add_figures(
                db,
                client,
                summarizer,
                str(getattr(state, "_homework_course_id", "")),
                sub_id,
                summary,
                kept_pages,
                transcript_segments,
                duration,
                retained=frames,
                homework=homework,
                media_client_factory=media_client_factory,
                windows=review_state.get('figure_windows', ()),
                identity=identities['figures'],
                force=force_figures,
            )
            if (before_fig is None and figure_state.get('status') == 'complete') or (
                isinstance(before_fig, dict)
                and (
                    before_fig.get('figures_identity') != figure_state.get('figures_identity')
                    or before_fig.get('figures') != figure_state.get('figures')
                )
            ):
                figures_changed = True
            reporter.info(
                f"    [Figures] {figure_state['status']}; selected={len(figure_state['figures'])}; candidates={figure_state['image_count']}"
            )
            if figure_state.get('homework_warning'):
                reporter.info(figure_state['homework_warning'])
            if 'guided_candidate_count' in figure_state:
                reporter.info(f"    [Figures] guided candidates={figure_state['guided_candidate_count']}")
            if figure_state.get('error_code'):
                reporter.info(
                    f"    [Figures diagnostic] {figure_state['error_code']}; finish={figure_state.get('response_finish_reason')}"
                )
        else:
            figure_key = summary_figures.PREFIX + str(sub_id)
            saved_figures = db.read_meta(figure_key)
            if isinstance(saved_figures, str) and saved_figures:
                try:
                    saved_state = json.loads(saved_figures)
                except ValueError:
                    saved_state = {}
                if (
                    not isinstance(saved_state, dict)
                    or saved_state.get('summary_sha256') != hashlib.sha256(summary.encode()).hexdigest()
                    or summary_figures.figures_stale(saved_state, identities['figures'])
                    or force_figures
                ):
                    db.delete_meta(figure_key)
                    figures_changed = True

        review_state = summary_review.review(
            db,
            summarizer,
            course,
            sub_id,
            course_title,
            prompt_text,
            summary,
            state=review_state,
            figures=figure_state,
            identity=identities['review'],
            force=(force_review or figures_changed or state._reprocess_stage == 'review'),
            identities=public,
        )
        reporter.info(
            f"    [Summary review] {review_state['status']}; issues={len(review_state.get('result', {}).get('issues', []))}"
        )
        review_state = summary_review.revise(db, summarizer, course, sub_id, course_title, prompt_text, state=review_state)
        if review_state.get('revision'):
            reporter.info(f"    [Summary revision] {review_state['revision']['status']}")
        summary_review.require_accepted(review_state)
        summary = review_state['reviewed_summary']
        if review_state['status'] == 'revised':
            model_used += ' + ' + review_state['revision']['revision_model'] + ' correction'
        db.update_summary(sub_id, summary, model_used)
        if state._automatic_glossary:
            try:
                state._automatic_glossary.save(sub_id, keywords, sources=sources, frozen_terms=state._historical_terms)
            except Exception as error:
                reporter.info(f'    [WARN] Keyword metadata not saved: {type(error).__name__}')
        return summary
    except Exception as e:
        reporter.info(f"    [FAIL] Summarization error: {type(e).__name__}")
        from src.pipeline.summary_review import SummaryReviewBlocked

        db.update_error(sub_id, "summary_review" if isinstance(e, SummaryReviewBlocked) else "summarize", str(e))
        raise


def review_existing_summary(
    state, *, db, summarizer, transcriber, reporter, course_id, course_title, sub_id, existing, force: bool = False
):
    from src.pipeline import summary_review

    entry = summary_review.read_state(db, sub_id)
    if not entry:
        return None
    material = getattr(state, '_prepared_asr', None)
    if isinstance(material, dict):
        transcript, segments = material['transcript'], material.get('segments')
    else:
        transcript, segments = existing.get('transcript', ''), None
    context = material_preparation.build_summary_context(state, db, transcriber, sub_id, course_title, transcript, segments)
    raw = db.read_meta('summary_figures:' + str(sub_id))
    figure_state = json.loads(raw) if isinstance(raw, str) and raw else None
    identities = material_preparation.artifact_identities(state, summarizer, transcript)
    public = material_preparation.public_identities(identities)
    reporter.info('    [Summary review] configuration changed; reusing the generated summary')
    entry = summary_review.review(
        db,
        summarizer,
        str(course_id),
        sub_id,
        course_title,
        context['prompt_text'],
        existing['summary'],
        state=entry,
        figures=figure_state,
        identity=identities['review'],
        force=force,
        identities=public,
    )
    entry = summary_review.revise(db, summarizer, str(course_id), sub_id, course_title, context['prompt_text'], state=entry)
    summary_review.require_accepted(entry)
    summary = entry['reviewed_summary']
    model_used = existing.get('summary_model') or entry.get('summary_model') or ''
    if entry.get('status') == 'revised' and entry.get('revision'):
        model_used += ' + ' + entry['revision']['revision_model'] + ' correction'
    db.update_summary(sub_id, summary, model_used)
    db.mark_processed(sub_id)
    db.clear_error(sub_id)
    material_preparation.sync_artifact_identities(state, db, summarizer, dict(existing, transcript=transcript, summary=summary), sub_id)
    return summary


def reillustrate_existing_summary(
    state, *, db, reporter, summarize_fn, sub_id, course_title, existing, force: bool = False
):
    from src.pipeline import summary_review

    entry = summary_review.read_state(db, sub_id)
    if not entry or not entry.get('draft_summary'):
        return None
    material = getattr(state, '_prepared_asr', None)
    if isinstance(material, dict):
        transcript, segments = material['transcript'], material.get('segments')
    else:
        transcript, segments = existing.get('transcript', ''), None
    reporter.info('    [Summary figures] configuration changed; reusing summary draft')
    return summarize_fn(sub_id, course_title, transcript, segments, force_figures=force, force_review=True)
