"""Stable CLI and explicitly exported helpers for the production pipeline."""
from scripts import sharded_qwen_pilot as shards
from scripts.parallel_courses import configured_courses
from scripts.production.artifacts import artifact, decode, encode, out, root, write_outputs
from scripts.production.diagnostics import failure_code
from scripts.production.finalization import gather
from scripts.production.planning import (
    latest_validation_task, plan, validation_before_date, validation_course,
    validation_rank, validation_ranks, validation_selection_queue, validation_source_queue,
)
from scripts.production.preparation import (
    encode_audio_chunks, freeze_course_terms, prepare, preparation_failure_audit,
    recover_preparation, retain_prepared_audio,
)
from scripts.production.publishing import deliver, finalize, persist_pool_failures, publish_result
from scripts.production.recognition import shared_results, worker
from scripts.production.recovery import historical_asr_cost, last_finalization_attempt, validate_checkpoint_age
from scripts.production.runtime import cli, main
from scripts.production_db import lecture_snapshot, load_remote, publish, snapshot
from src.data.database import Database
from src.runtime.audio_preparation import validate_prepared_audio


if __name__ == '__main__':
    cli()
