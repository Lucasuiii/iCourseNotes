"""Recognition & ASR transcript acquisition stage for LectureRunner."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
from typing import Optional

from src.ai import doubao_asr
from src.ai.segment_rescue import (
    MAX_CLOUD_CLIPS,
    MAX_CLOUD_SECONDS,
    merge_rescued_segments,
    select_weak_windows,
)
from src.ai.transcriber import IncompleteAudioError, NoAudioStreamError
from src.pipeline.prepared_lecture import RecognitionNeedsReview
from src.runtime import config
from src.runtime.audio_preparation import AudioPreparationError
from src.runtime.transcript_policy import OFFICIAL_SUPPORT_MAX_CHARS


def needs_audio(db, sub_id: str) -> bool:
    """Every uncached lecture needs audio, regardless of subtitle quality."""
    existing = db.get_lecture(sub_id)
    return not (existing and existing.get("transcript"))


def warn_official_tail(reporter, actual_seconds: float, official: list[dict] | None) -> None:
    """Do not reject audio based solely on unreliable subtitle timing."""
    if not official or not actual_seconds:
        return
    official_tail = max(int(item.get("end_ms", 0)) for item in official) / 1000
    if official_tail - actual_seconds > max(120, actual_seconds * 0.05):
        reporter.info(
            "    [WARN] Official subtitle timeline exceeds audio; "
            "continuing with ASR."
        )


def warn_short_audio(reporter, actual: float, expected: float) -> None:
    """Keep a private-content-free warning for a moderate shortfall."""
    if expected > 0 and actual / expected < 0.90:
        reporter.info(
            "    [WARN] Audio shorter than media timeline "
            f"({actual / expected:.0%}); continuing with ASR."
        )


def use_prepared_transcript(state, transcriber, material: dict) -> tuple[str, list]:
    state._prepared_asr = material
    if state._serial is not None:
        state._review_state = state._serial.review
        state._checkpoint = state._serial.save
    state._transcript_source = (
        'hybrid_asr'
        if any(row.get('quality_state') == 'doubao_fallback' for row in material['full_chunks'])
        else 'local_asr'
    )
    state._asr_actual_duration = material['audio_seconds']
    state._asr_expected_duration = material.get('media_seconds') or 0.0
    state._asr_audio_path = material.get('audio_path')
    state._historical_terms = material['recognition_terms']
    transcriber.last_chunks = material['full_chunks']
    transcriber.last_vad_windows = material['vad_windows']
    transcriber.set_terms(state._historical_terms)
    return material['transcript'], material['segments']


def acquire_transcript(
    state,
    *,
    client,
    db,
    scheduler,
    transcriber,
    reporter,
    release_audio_fn,
    existing: dict | None,
    course_id: str,
    sub_id: str,
) -> tuple[Optional[str], Optional[list]]:
    """Return (transcript, segments) or (None, None) on skip."""
    if getattr(state, '_prepared_asr', None) is not None:
        return use_prepared_transcript(state, transcriber, state._prepared_asr)
    if state._serial is not None:
        material = state._serial.cached(existing)
        if material is not None:
            return use_prepared_transcript(state, transcriber, material)
    if existing and existing.get("transcript"):
        state._transcript_source = "cached"
        reporter.info(
            f"    Transcript exists ({len(existing['transcript'])} chars), skipping transcription."
        )
        return existing["transcript"], None

    official: list[dict] | None = None
    if config.USE_OFFICIAL_TRANSCRIPT:
        try:
            official = client.get_transcript_segments(sub_id)
        except Exception as e:
            reporter.info(f"    [Official transcript] unavailable: {type(e).__name__}")

    downloader = scheduler.audio_downloader
    downloader.schedule(client, course_id, sub_id, preserve_timestamps=True)
    try:
        handle = downloader.get(sub_id, timeout=120)
    except TimeoutError as e:
        reporter.info("    [SKIP] Audio download timed out.")
        db.update_error(sub_id, "transcribe", str(e))
        return None, None
    if handle is None:
        reporter.lecture_skip_no_video(existing.get("sub_title", sub_id) if existing else sub_id)
        db.update_error(sub_id, "no_video", "no playable video URL")
        return None, None

    try:
        if state._serial is not None:
            from src.ai.recognition_policy import normalize_terms

            support = (
                official
                if isinstance(official, list) and len(json.dumps(official, ensure_ascii=False)) <= OFFICIAL_SUPPORT_MAX_CHARS
                else []
            )
            try:
                material = state._serial.prepare(handle, normalize_terms(state._historical_terms), support)
            except RecognitionNeedsReview:
                raise
            except (ValueError, TimeoutError) as error:
                raise AudioPreparationError(str(error)) from error
            return use_prepared_transcript(state, transcriber, material)
        transcript, segments = transcriber.transcribe_tail(
            handle.path, handle.process, handle.stderr_chunks, audio_handle=handle,
        )
        state._transcript_source = "local_asr"
        state._asr_audio_path = handle.path
        state._asr_actual_duration = transcriber.last_audio_duration
        state._asr_expected_duration = transcriber.last_media_duration or 0.0
        warn_short_audio(reporter, state._asr_actual_duration, state._asr_expected_duration)
        warn_official_tail(reporter, state._asr_actual_duration, official)
        if config.DOUBAO_ASR_API_KEY:
            weak = select_weak_windows(
                transcriber.last_speech_windows,
                state._asr_actual_duration,
                max_clips=(MAX_CLOUD_CLIPS // 2 if len(transcript) >= 200 else MAX_CLOUD_CLIPS),
            )
            if weak:
                rescues, attempted, failed = doubao_asr.rescue_intervals_pcm(
                    handle.path,
                    config.DOUBAO_ASR_API_KEY,
                    weak,
                    **({'hotwords': state._historical_terms} if state._automatic_glossary else {}),
                )
                state._cloud_term_sources.extend(s['text'] for _, result in rescues for s in result)
                state._cloud_seconds = attempted
                state._cloud_failed = failed
                state._cloud_windows.update((w["start_ms"], w["end_ms"]) for w in weak)
                segments = merge_rescued_segments(segments, rescues)
                transcript = " ".join(s["text"] for s in segments)
                if any(result for _, result in rescues):
                    state._transcript_source = "hybrid_asr"
                reporter.info(
                    f"    [ASR] Local-first; cloud rescue attempted "
                    f"{attempted:.1f}s/{MAX_CLOUD_SECONDS}s, "
                    f"recovered {sum(bool(result) for _, result in rescues)} "
                    f"of {len(weak)} weak clips"
                    + ("; stopped after cloud error" if failed else "")
                    + "."
                )
            else:
                reporter.info("    [ASR] Local-first; no weak speech clips eligible for cloud rescue.")
    except RecognitionNeedsReview:
        raise
    except NoAudioStreamError as e:
        reporter.info("    [SKIP] Video-only (no audio stream).")
        db.update_error(sub_id, "no_audio", str(e))
        release_audio_fn(sub_id)
        return None, None
    except AudioPreparationError as error:
        reporter.info(f"    [RETRY] {error}")
        db.update_error(sub_id, "transcribe", str(error))
        release_audio_fn(sub_id)
        return None, None
    except IncompleteAudioError as e:
        reporter.info(
            "    [SKIP] Incomplete audio "
            f"({e.actual_duration:.0f}s/{e.expected_duration:.0f}s); will retry next run."
        )
        db.update_error(sub_id, "transcribe", str(e))
        release_audio_fn(sub_id)
        return None, None
    except Exception as e:
        reporter.info(f"    [FAIL] Transcription error: {type(e).__name__}")
        db.update_error(sub_id, "transcribe", str(e))
        release_audio_fn(sub_id)
        return None, None

    if not transcript or not transcript.strip():
        return "", segments
    return transcript, segments


def retain_figure_frame(state, db, image, row) -> None:
    from src.pipeline.summary_figures import cache_homework_frames, retain_homework_frame

    retain_homework_frame(state._summary_homework_frames, image, row)
    cache_homework_frames(db, state._homework_course_id, state._homework_sub_id, state._summary_homework_frames)


def collect_homework_visual(state, *, client, db, summarizer, media_client_factory, candidates, intervals):
    from src.api.media_client import media_client_context
    from src.pipeline.homework_visual import collect_visual_evidence

    reader = None
    review_state, checkpoint = state._review_state, state._checkpoint
    if isinstance(review_state, dict) and callable(checkpoint):
        ledger = review_state.setdefault('homework', {}).setdefault('vision_calls', [])
        reader = summarizer.homework_image_reader(ledger, checkpoint)
    with media_client_context(client, factory=media_client_factory) as media_client:
        return collect_visual_evidence(
            media_client,
            state._homework_course_id,
            state._homework_sub_id,
            candidates,
            intervals,
            vision_reader=reader,
            frame_observer=lambda image, row: retain_figure_frame(state, db, image, row),
            audio_seconds=(getattr(state, '_prepared_asr', None) or {}).get('audio_seconds'),
        )


def refine_qwen(
    state,
    *,
    client,
    db,
    summarizer,
    transcriber,
    reporter,
    media_client_factory,
    transcript,
    segments,
    ppt_pages,
    remaining,
    clips_left,
):
    """Exact quotes + whole-block alignment; uncertain variants stay separate."""
    if getattr(state, '_review_state', None) is not None:
        from src.ai.qwen_review_ledger import review_prepared

        material = review_prepared(
            state._prepared_asr,
            ppt_pages,
            summarizer,
            state._review_state,
            state._checkpoint,
            homework_ocr=lambda cands, ivs: collect_homework_visual(
                state,
                client=client,
                db=db,
                summarizer=summarizer,
                media_client_factory=media_client_factory,
                candidates=cands,
                intervals=ivs,
            ),
        )
        state._qwen_review_material = material
        state._cloud_term_sources = [v['cloud_text'] for v in material.get('variants', [])]
        state._cloud_seconds = state._review_state.get('seconds', 0)
        state._cloud_failed = state._review_state.get('failed', False)
        weak = material.get('weak_rescues', [])
        if weak:
            segments = merge_rescued_segments(segments or [], weak)
            transcript = ' '.join(s['text'] for s in segments)
            state._transcript_source = 'hybrid_asr'
            state._prepared_asr['transcript'] = transcript
            state._prepared_asr['segments'] = segments
            state._cloud_term_sources.extend(s['text'] for _, result in weak for s in result)
        return transcript, segments

    from src.ai.desktop_api import route
    from src.ai.qwen_audio_alignment import align_suspects
    from src.ai.qwen_quality import review_quality

    try:
        report = {
            'full_chunks': transcriber.last_chunks,
            'vad_windows': transcriber.last_vad_windows,
        }
        provider = summarizer.providers[0]
        selected = review_quality(
            *(route('transcript') or (summarizer._clients[provider['name']], provider['models'][0])),
            report,
            {'ppt': ppt_pages},
            max_suspects=min(MAX_CLOUD_CLIPS, clips_left),
            input_budget=96000,
        )
        if not selected:
            return transcript, segments
        with tempfile.TemporaryDirectory(prefix='icourse-qwen-align-') as tmp:
            wav = Path(tmp) / 'speech.wav'
            subprocess.run(
                ['ffmpeg', '-nostdin', '-v', 'error', '-f', 'f32le', '-ar', '16000', '-ac', '1', '-i', state._asr_audio_path, '-y', str(wav)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=120,
            )
            intervals, located, unresolved, _ = align_suspects(report, selected, wav, lambda _: None, budget=remaining)
        rescues, attempted, failed = doubao_asr.rescue_intervals_pcm(
            state._asr_audio_path,
            config.DOUBAO_ASR_API_KEY,
            intervals,
            max_seconds=remaining,
            max_clips=clips_left,
            hotwords=state._historical_terms or transcriber._terms,
        )
        state._cloud_seconds += attempted
        state._cloud_failed = failed
        variants = []
        for interval, result in rescues:
            if not any(s['start_ms'] < interval['quote_end_ms'] and interval['quote_start_ms'] < s['end_ms'] for s in result):
                continue
            cloud = ' '.join(s['text'] for s in result)
            state._cloud_term_sources.append(cloud)
            variants.append({'original_quote': interval['text'], 'cloud_text': cloud})
        state._qwen_review_material = {'variants': variants, 'unresolved': unresolved}
        reporter.info(f'    [Qwen review] located={len(located)}, unresolved={len(unresolved)}, cloud={attempted:.1f}s')
    except Exception as error:
        reporter.info(f'    [WARN] Qwen review unavailable: {type(error).__name__}; preserving local text')
    return transcript, segments


def refine_unclear_transcript(
    state,
    *,
    client,
    db,
    summarizer,
    transcriber,
    reporter,
    media_client_factory,
    transcript,
    segments,
    ppt_pages,
    course_title: str = "",
):
    """Let the LLM propose existing speech windows within remaining quota."""
    remaining = MAX_CLOUD_SECONDS - state._cloud_seconds
    clips_left = MAX_CLOUD_CLIPS - len(state._cloud_windows)
    if getattr(state, '_prepared_asr', None) is not None and getattr(state, '_review_state', None) is not None:
        return refine_qwen(
            state,
            client=client,
            db=db,
            summarizer=summarizer,
            transcriber=transcriber,
            reporter=reporter,
            media_client_factory=media_client_factory,
            transcript=transcript,
            segments=segments,
            ppt_pages=ppt_pages,
            remaining=remaining,
            clips_left=clips_left,
        )
    if (
        not config.DOUBAO_ASR_API_KEY
        or state._cloud_failed
        or not state._asr_audio_path
        or remaining <= 0
        or clips_left <= 0
        or state._transcript_source not in ("local_asr", "hybrid_asr")
        or len(transcript.strip()) < 200
    ):
        return transcript, segments
    chunks = getattr(transcriber, 'last_chunks', None)
    if isinstance(chunks, list) and chunks:
        return refine_qwen(
            state,
            client=client,
            db=db,
            summarizer=summarizer,
            transcriber=transcriber,
            reporter=reporter,
            media_client_factory=media_client_factory,
            transcript=transcript,
            segments=segments,
            ppt_pages=ppt_pages,
            remaining=remaining,
            clips_left=clips_left,
        )
    options = {'terms': state._historical_terms} if state._automatic_glossary else {}
    suspects = summarizer.find_unclear_windows(
        transcriber.last_speech_windows, ppt_pages, state._cloud_windows, course_title=course_title, **options
    )
    if not suspects:
        return transcript, segments
    rescues, attempted, failed = doubao_asr.rescue_intervals_pcm(
        state._asr_audio_path,
        config.DOUBAO_ASR_API_KEY,
        suspects,
        max_seconds=remaining,
        max_clips=clips_left,
        **({'hotwords': state._historical_terms} if state._automatic_glossary else {}),
    )
    state._cloud_term_sources.extend(s['text'] for _, result in rescues for s in result)
    state._cloud_seconds += attempted
    state._cloud_failed = failed
    merged = merge_rescued_segments(segments or [], rescues)
    if any(result for _, result in rescues):
        state._transcript_source = "hybrid_asr"
    reporter.info(
        f"    [ASR] LLM review rescue: {attempted:.1f}s attempted; "
        f"lecture total={state._cloud_seconds:.1f}s/{MAX_CLOUD_SECONDS}s; "
        f"recovered {sum(bool(result) for _, result in rescues)} clips"
        + ("; stopped after cloud error" if failed else "")
        + "."
    )
    return " ".join(segment["text"] for segment in merged), merged
