"""Shared, offline fixtures for recognition and lecture runner tests."""
import importlib
import sys
import types
from unittest.mock import patch

from scripts.qwen_sharding import build_audio_plan, fingerprint
from src.data.database import Database


def fixture(slot=0, run='99'):
    audio = {
        'selection': {'course_id': '10', 'sub_id': '1'},
        'audio_seconds': 600,
        'full_chunks': [{'start': 0, 'end': 120}, {'start': 119, 'end': 239}],
        'recognition_terms': ['条件期望'],
        'vad_windows': [[0, 120], [119, 239]],
    }
    plan = build_audio_plan(audio, reference={'pipeline': 'production'}, course_slot=slot,
                            run_id=run, audio_sha256='a'*64, production=True)
    plan_hash = fingerprint(plan)
    texts = ['定义随机变量的分布与期望。'*70, '计算方差并使用条件概率公式。'*70]
    results = []
    for shard in plan['shards']:
        rows = [dict(plan['blocks'][index], text=texts[0 if index == 0 else 1])
                for index in shard['chunk_ids']]
        results.append({'plan_hash': plan_hash, 'shard_id': shard['shard_id'],
                        'complete': True, 'chunks': rows, 'attempts': []})
    return plan, results


def database(path, *, summary=None):
    db = Database(str(path))
    db.upsert_course('10', '概率论', '教师')
    db.insert_lecture('1', '10', '课次', '2026-10-04')
    if summary:
        db.update_summary('1', summary, 'test')
        db.mark_processed('1')
    return db


def _load_runner_class():
    """Import the runner without loading native ASR/OCR engines in unit tests."""
    sherpa = types.ModuleType("sherpa_onnx")
    rapid = types.ModuleType("rapidocr_onnxruntime")
    rapid.RapidOCR = object
    imagehash = types.ModuleType("imagehash")
    imagehash.dhash = lambda _image: "0" * 16
    crypto = types.ModuleType("Crypto")
    crypto_cipher = types.ModuleType("Crypto.Cipher")
    crypto_cipher.AES = object
    crypto_cipher.PKCS1_v1_5 = object
    crypto_public_key = types.ModuleType("Crypto.PublicKey")
    crypto_public_key.RSA = object
    with patch.dict(sys.modules, {
        "sherpa_onnx": sherpa,
        "rapidocr_onnxruntime": rapid,
        "imagehash": imagehash,
        "Crypto": crypto,
        "Crypto.Cipher": crypto_cipher,
        "Crypto.PublicKey": crypto_public_key,
    }):
        module = importlib.import_module("src.pipeline.lecture_runner")
    return module.LectureRunner


def write_silent_pcm(path, *, seconds):
    """Create the same zero-filled 16 kHz float32 PCM without allocating a bytes buffer."""
    with path.open('wb') as audio:
        audio.truncate(seconds * 16000 * 4)
