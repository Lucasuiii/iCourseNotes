#!/usr/bin/env python3
"""Offline retrieval evaluation harness invoking real Swift NoteSearch/PassageIndex."""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SWIFT_SRC = ROOT / 'macos-app' / 'Sources' / 'ICourseNotes'
DEFAULT_FIXTURE = ROOT / 'macos-app' / 'Tests' / 'Fixtures' / 'rag_eval_synthetic.json'
BGE_DIR = Path(os.environ.get('ICOURSE_BGE_DIR') or '~/.cache/icoursenotes/bge-small-zh-v1.5').expanduser()


def normalize_match_text(s: str) -> str:
    s = re.sub(r'^#{1,6}\s+', '', s, flags=re.M)
    for ch in ('**', '`', '$'):
        s = s.replace(ch, '')
    s = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', s)
    s = re.sub(r'\s+', ' ', s).strip().lower()
    return s


def hit_matches_target(hit: dict, target: dict, use_expanded: bool = False) -> bool:
    if hit['lecture_id'] != target['lecture_id']:
        return False
    hay = hit.get('expanded_text') if use_expanded and hit.get('expanded_text') else (hit.get('matched_text') or hit.get('excerpt') or '')
    hay_norm = normalize_match_text(hay)
    for sub in target.get('evidence_substrings', []):
        if normalize_match_text(sub) in hay_norm:
            return True
    return False


def hit_covers_context(hit: dict, target: dict, use_expanded: bool = True) -> bool:
    if hit['lecture_id'] != target['lecture_id']:
        return False
    reqs = target.get('required_context_substrings') or []
    if not reqs:
        return True
    hay = hit.get('expanded_text') if use_expanded and hit.get('expanded_text') else (hit.get('matched_text') or hit.get('excerpt') or '')
    hay_norm = normalize_match_text(hay)
    return all(normalize_match_text(sub) in hay_norm for sub in reqs)


def build_swift_eval(bin_path: Path) -> None:
    sources = [
        SWIFT_SRC / 'Models.swift',
        SWIFT_SRC / 'PassageIndex.swift',
        SWIFT_SRC / 'NoteSearch.swift',
        ROOT / 'scripts' / 'retrieval_eval_main.swift',
    ]
    chunker = SWIFT_SRC / 'MarkdownChunker.swift'
    if chunker.is_file():
        sources.insert(1, chunker)
    mod_cache = bin_path.parent / 'swift-module-cache'
    mod_cache.mkdir(parents=True, exist_ok=True)
    cmd = [
        'swiftc', '-O', '-DDEBUG',
        '-parse-as-library',
        '-module-cache-path', str(mod_cache),
        *[str(s) for s in sources],
        '-o', str(bin_path),
    ]
    subprocess.run(cmd, check=True)


def run_swift_eval(bin_path: Path, dataset: dict, mode: str, candidate_limit: int = 8, per_lecture_limit: int = 2) -> dict:
    payload = {
        'lectures': dataset['lectures'],
        'questions': [
            {'id': q['id'], 'query': q['query'], 'scope': q.get('scope'), 'similarities': q.get('similarities')}
            for q in dataset['questions']
        ],
        'mode': mode,
        'candidate_limit': candidate_limit,
        'per_lecture_limit': per_lecture_limit,
    }
    proc = subprocess.run(
        [str(bin_path)],
        input=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout.decode('utf-8'))


def score_run(dataset: dict, raw_out: dict, baseline_map: dict | None = None) -> dict:
    q_by_id = {q['id']: q for q in dataset['questions']}
    res_by_id = {r['id']: r for r in raw_out['results']}

    def compute_slice(qids: list[str]) -> dict:
        answered = [q_by_id[qid] for qid in qids if q_by_id[qid]['expected_targets']]
        unanswered = [q_by_id[qid] for qid in qids if not q_by_id[qid]['expected_targets']]

        lec_h1 = lec_h5 = 0
        lec_rr = []
        ev_h1 = ev_h5 = 0
        ev_rr = []
        ctx_top1 = ctx_top5 = ctx_total = 0
        per_q = {}

        for q in answered:
            hits = res_by_id[q['id']]['hits']
            targets = q['expected_targets']
            target_lecs = {t['lecture_id'] for t in targets}

            # Lecture-level deduplicated rank (first occurrence of each distinct lecture_id)
            seen_lecs = []
            for h in hits:
                if h['lecture_id'] not in seen_lecs:
                    seen_lecs.append(h['lecture_id'])
            lec_rank = next((i + 1 for i, lid in enumerate(seen_lecs) if lid in target_lecs), None)
            if lec_rank == 1:
                lec_h1 += 1
            if lec_rank is not None and lec_rank <= 5:
                lec_h5 += 1
                lec_rr.append(1.0 / lec_rank)
            else:
                lec_rr.append(0.0)

            # Evidence-passage-level rank along final display order (up to 5)
            ev_rank = next(
                (i + 1 for i, h in enumerate(hits) if any(hit_matches_target(h, t, False) for t in targets)),
                None,
            )
            if ev_rank == 1:
                ev_h1 += 1
            if ev_rank is not None and ev_rank <= 5:
                ev_h5 += 1
                ev_rr.append(1.0 / ev_rank)
            else:
                ev_rr.append(0.0)

            # Expansion coverage for theorem conditions / proof steps
            if any(t.get('required_context_substrings') for t in targets):
                ctx_total += 1
                if hits[:1] and any(hit_matches_target(hits[0], t, False) and hit_covers_context(hits[0], t, True) for t in targets):
                    ctx_top1 += 1
                if any(any(hit_matches_target(h, t, False) and hit_covers_context(h, t, True) for t in targets) for h in hits[:5]):
                    ctx_top5 += 1

            per_q[q['id']] = {
                'category': q['category'],
                'query': q['query'],
                'lec_rank': lec_rank,
                'ev_rank': ev_rank,
                'top1': hits[0] if hits else None,
            }

        fp = sum(1 for q in unanswered if len(res_by_id[q['id']]['hits']) > 0)
        latencies = sorted(res_by_id[qid]['latency_ms'] for qid in qids)
        n = len(answered)
        p50 = statistics.median(latencies) if latencies else 0.0
        p95 = latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))] if latencies else 0.0

        regressions = []
        if baseline_map:
            for qid, info in per_q.items():
                base = baseline_map.get(qid)
                if not base:
                    continue
                b_ev = base['ev_rank'] if base['ev_rank'] is not None else 999
                c_ev = info['ev_rank'] if info['ev_rank'] is not None else 999
                if c_ev > b_ev:
                    regressions.append({'id': qid, 'baseline_ev_rank': base['ev_rank'], 'current_ev_rank': info['ev_rank']})

        return {
            'answered_total': n,
            'unanswered_total': len(unanswered),
            'lecture_hit1': lec_h1,
            'lecture_hit5': lec_h5,
            'lecture_mrr5': round(sum(lec_rr) / n, 4) if n else 0.0,
            'evidence_hit1': ev_h1,
            'evidence_hit5': ev_h5,
            'evidence_mrr5': round(sum(ev_rr) / n, 4) if n else 0.0,
            'context_cov_top1': ctx_top1,
            'context_cov_top5': ctx_top5,
            'context_cov_total': ctx_total,
            'no_answer_fp': fp,
            'p50_ms': round(p50, 3),
            'p95_ms': round(p95, 3),
            'regressions': regressions,
            'per_q': per_q,
        }

    all_ids = [q['id'] for q in dataset['questions']]
    dev_ids = [q['id'] for q in dataset['questions'] if q['split'] == 'dev']
    hold_ids = [q['id'] for q in dataset['questions'] if q['split'] == 'holdout']
    base_all = baseline_map.get('all', {}).get('per_q') if baseline_map else None
    base_dev = baseline_map.get('dev', {}).get('per_q') if baseline_map else None
    base_hold = baseline_map.get('holdout', {}).get('per_q') if baseline_map else None

    return {
        'mode': raw_out['mode'],
        'passage_count': raw_out['passage_count'],
        'index_build_ms': round(raw_out['index_build_ms'], 2),
        'peak_rss_mb': round(raw_out['peak_rss_bytes'] / (1024 * 1024), 2),
        'dev': compute_slice(dev_ids),
        'holdout': compute_slice(hold_ids),
        'all': compute_slice(all_ids),
    }


def run_bge_experiment(bin_path: Path, dataset: dict, mode: str) -> dict | None:
    model_path = BGE_DIR / 'model_quantized.onnx'
    tok_path = BGE_DIR / 'tokenizer.json'
    if not (model_path.is_file() and tok_path.is_file()):
        return None
    try:
        import numpy as np
        import onnxruntime as ort
        import tokenizers
    except ImportError:
        return None

    ort.disable_telemetry_events()
    # Fetch BM25 top-100 without per-lecture truncation so RRF merges top-100 BM25 + top-100 dense.
    swift_raw = run_swift_eval(bin_path, dataset, mode=mode, candidate_limit=100, per_lecture_limit=100)
    passages = swift_raw['passages']
    lec_meta = {l['id']: l for l in dataset['lectures']}

    tok = tokenizers.Tokenizer.from_file(str(tok_path))
    tok.enable_truncation(max_length=400)
    tok.enable_padding()
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 4
    sess = ort.InferenceSession(str(model_path), opt, providers=['CPUExecutionProvider'])

    def embed(texts: list[str]) -> 'np.ndarray':
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out = np.zeros((len(order), 512), dtype=np.float32)
        for i in range(0, len(order), 12):
            idx = order[i:i + 12]
            batch = tok.encode_batch([texts[j] for j in idx])
            feeds = {
                'input_ids': np.array([b.ids for b in batch], dtype=np.int64),
                'attention_mask': np.array([b.attention_mask for b in batch], dtype=np.int64),
                'token_type_ids': np.array([b.type_ids for b in batch], dtype=np.int64),
            }
            vec = sess.run(None, feeds)[0][:, 0, :]
            norms = np.linalg.norm(vec, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            out[idx] = vec / norms
        return out

    t_idx0 = time.perf_counter()
    doc_texts = [((p.get('heading') or '') + '\n' + p['text']).strip() for p in passages]
    doc_vecs = embed(doc_texts)
    index_ms = (time.perf_counter() - t_idx0) * 1000.0

    # Embed queries individually to measure query embedding latency accurately.
    q_by_id = {q['id']: q for q in dataset['questions']}
    bm25_by_id = {r['id']: r['hits'] for r in swift_raw['results']}

    def scope_allows(lid: str, scope: dict | None) -> bool:
        if not scope:
            return True
        lec = lec_meta[lid]
        if scope.get('course_id') and lec['course_id'] != scope['course_id']:
            return False
        if scope.get('term') and lec['term'] != scope['term']:
            return False
        if scope.get('before_date') and (not lec['date'] or lec['date'] >= scope['before_date']):
            return False
        return True

    dense_results = []
    hybrid_results = []
    for q in dataset['questions']:
        qt0 = time.perf_counter()
        qv = embed(['为这个句子生成表示以用于检索相关文章：' + q['query']])[0]
        sims = doc_vecs @ qv
        scope = q.get('scope')
        allowed_ordinals = [i for i, p in enumerate(passages) if scope_allows(p['lecture_id'], scope)]
        allowed_sorted = sorted(allowed_ordinals, key=lambda i: float(sims[i]), reverse=True)[:100]
        dense_latency_ms = (time.perf_counter() - qt0) * 1000.0

        def apply_limits(ordinals: list[int]) -> list[dict]:
            counts = collections.Counter()
            chosen = []
            for o in ordinals:
                p = passages[o]
                if counts[p['lecture_id']] >= 2:
                    continue
                chosen.append({
                    'lecture_id': p['lecture_id'],
                    'ordinal': o,
                    'heading': p.get('heading'),
                    'anchor': p['text'][:32],
                    'excerpt': p['text'][:120],
                    'matched_text': p['text'],
                    'expanded_text': p['expanded_text'],
                })
                counts[p['lecture_id']] += 1
                if len(chosen) == 8:
                    break
            return chosen

        # Note: pure dense has no lexical threshold, so apply a modest cosine gate 0.48 or report raw top-8.
        dense_results.append({
            'id': q['id'],
            'latency_ms': dense_latency_ms,
            'hits': apply_limits(allowed_sorted),
        })

        # RRF fusion: BM25 top-100 + dense top-100, weight 1/(20 + rank)
        bm25_ordinals = [h['ordinal'] for h in bm25_by_id[q['id']]][:100]
        rrf_scores = collections.Counter()
        for rank, o in enumerate(bm25_ordinals):
            rrf_scores[o] += 1.0 / (20 + rank)
        for rank, o in enumerate(allowed_sorted):
            rrf_scores[o] += 1.0 / (20 + rank)
        fused_ordinals = [o for o, _ in rrf_scores.most_common()]
        hybrid_results.append({
            'id': q['id'],
            'latency_ms': dense_latency_ms + next(r['latency_ms'] for r in swift_raw['results'] if r['id'] == q['id']),
            'hits': apply_limits(fused_ordinals),
        })

    dense_raw = {
        'mode': f'{mode}_bge_dense',
        'passage_count': len(passages),
        'index_build_ms': index_ms,
        'peak_rss_bytes': swift_raw['peak_rss_bytes'],
        'results': dense_results,
    }
    hybrid_raw = {
        'mode': f'{mode}_bge_rrf',
        'passage_count': len(passages),
        'index_build_ms': index_ms + swift_raw['index_build_ms'],
        'peak_rss_bytes': swift_raw['peak_rss_bytes'],
        'results': hybrid_results,
    }
    return {'dense': dense_raw, 'hybrid': hybrid_raw}


def run_qwen_experiment(bin_path: Path, dataset: dict, mode: str) -> dict | None:
    try:
        import numpy as np
        import torch
        import torch.nn.functional as F
        from transformers import AutoModel, AutoModelForCausalLM, AutoTokenizer
    except ImportError:
        return None

    device = 'mps' if torch.backends.mps.is_available() else 'cpu'
    dtype = torch.float16 if device == 'mps' else torch.float32
    emb_name = 'Qwen/Qwen3-Embedding-0.6B'
    rerank_name = 'Qwen/Qwen3-Reranker-0.6B'

    try:
        emb_tok = AutoTokenizer.from_pretrained(emb_name, padding_side='left', local_files_only=True)
        emb_model = AutoModel.from_pretrained(emb_name, dtype=dtype, local_files_only=True).to(device).eval()
    except Exception:
        return None

    swift_raw = run_swift_eval(bin_path, dataset, mode=mode, candidate_limit=100, per_lecture_limit=100)
    passages = swift_raw['passages']
    lec_meta = {l['id']: l for l in dataset['lectures']}

    def last_token_pool(last_hidden, mask):
        if mask[:, -1].sum() == mask.shape[0]:
            return last_hidden[:, -1]
        seq_lens = mask.sum(dim=1) - 1
        return last_hidden[torch.arange(last_hidden.shape[0], device=last_hidden.device), seq_lens]

    def embed_qwen(texts: list[str], batch_size: int = 16, max_len: int = 512) -> 'np.ndarray':
        vecs = []
        with torch.no_grad():
            for i in range(0, len(texts), batch_size):
                batch = emb_tok(texts[i:i + batch_size], padding=True, truncation=True, max_length=max_len, return_tensors='pt')
                batch = {k: v.to(device) for k, v in batch.items()}
                out = emb_model(**batch)
                pooled = last_token_pool(out.last_hidden_state, batch['attention_mask'])
                normed = F.normalize(pooled.float(), p=2, dim=1).cpu().numpy()
                vecs.append(normed)
        if device == 'mps':
            torch.mps.synchronize()
        return np.vstack(vecs)

    t_idx0 = time.perf_counter()
    doc_texts = [((p.get('heading') or '') + '\n' + p['text']).strip() for p in passages]
    doc_vecs = embed_qwen(doc_texts, batch_size=16, max_len=512)
    index_ms = (time.perf_counter() - t_idx0) * 1000.0

    task = 'Given a search query from university lecture notes, retrieve relevant passages that answer the query'
    bm25_by_id = {r['id']: r['hits'] for r in swift_raw['results']}

    def scope_allows(lid: str, scope: dict | None) -> bool:
        if not scope:
            return True
        lec = lec_meta[lid]
        if scope.get('course_id') and lec['course_id'] != scope['course_id']:
            return False
        if scope.get('term') and lec['term'] != scope['term']:
            return False
        if scope.get('before_date') and (not lec['date'] or lec['date'] >= scope['before_date']):
            return False
        return True

    def apply_limits(ordinals: list[int]) -> list[dict]:
        counts = collections.Counter()
        chosen = []
        for o in ordinals:
            p = passages[o]
            if counts[p['lecture_id']] >= 2:
                continue
            chosen.append({
                'lecture_id': p['lecture_id'],
                'ordinal': o,
                'heading': p.get('heading'),
                'anchor': p['text'][:32],
                'excerpt': p['text'][:120],
                'matched_text': p['text'],
                'expanded_text': p['expanded_text'],
            })
            counts[p['lecture_id']] += 1
            if len(chosen) == 8:
                break
        return chosen

    dense_results = []
    hybrid_results = []
    rrf_top20_by_id = {}

    for q in dataset['questions']:
        qt0 = time.perf_counter()
        qv = embed_qwen([f'Instruct: {task}\nQuery:{q["query"]}'], batch_size=1, max_len=256)[0]
        sims = doc_vecs @ qv
        scope = q.get('scope')
        allowed_ordinals = [i for i, p in enumerate(passages) if scope_allows(p['lecture_id'], scope)]
        dense_top100 = sorted(allowed_ordinals, key=lambda i: float(sims[i]), reverse=True)[:100]
        dense_ms = (time.perf_counter() - qt0) * 1000.0

        bm25_ordinals = [h['ordinal'] for h in bm25_by_id[q['id']]][:100]
        rrf_scores = collections.Counter()
        for rank, o in enumerate(bm25_ordinals):
            rrf_scores[o] += 1.0 / (20 + rank)
        for rank, o in enumerate(dense_top100):
            rrf_scores[o] += 1.0 / (20 + rank)
        fused_ordinals = [o for o, _ in rrf_scores.most_common()]
        rrf_top20_by_id[q['id']] = fused_ordinals[:20]

        dense_results.append({'id': q['id'], 'latency_ms': dense_ms, 'hits': apply_limits(dense_top100)})
        bm25_ms = next(r['latency_ms'] for r in swift_raw['results'] if r['id'] == q['id'])
        hybrid_results.append({'id': q['id'], 'latency_ms': dense_ms + bm25_ms, 'hits': apply_limits(fused_ordinals)})

    del emb_model
    if device == 'mps':
        torch.mps.empty_cache()

    out = {
        'meta': {'device': device, 'dtype': str(dtype).replace('torch.', ''), 'emb_max_len': 512},
        'dense': {
            'mode': f'{mode}_qwen3_emb_dense',
            'passage_count': len(passages),
            'index_build_ms': index_ms,
            'peak_rss_bytes': swift_raw['peak_rss_bytes'],
            'results': dense_results,
        },
        'hybrid': {
            'mode': f'{mode}_qwen3_emb_rrf',
            'passage_count': len(passages),
            'index_build_ms': index_ms + swift_raw['index_build_ms'],
            'peak_rss_bytes': swift_raw['peak_rss_bytes'],
            'results': hybrid_results,
        },
    }

    try:
        rerank_tok = AutoTokenizer.from_pretrained(rerank_name, padding_side='left', local_files_only=True)
        rerank_model = AutoModelForCausalLM.from_pretrained(rerank_name, dtype=dtype, local_files_only=True).to(device).eval()
    except Exception:
        return out

    token_false_id = rerank_tok.convert_tokens_to_ids('no')
    token_true_id = rerank_tok.convert_tokens_to_ids('yes')
    rerank_head_weight = rerank_model.lm_head.weight[[token_false_id, token_true_id], :].detach().contiguous()
    prefix = '<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
    suffix = '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
    prefix_tokens = rerank_tok.encode(prefix, add_special_tokens=False)
    suffix_tokens = rerank_tok.encode(suffix, add_special_tokens=False)
    rerank_max_len = 768
    rerank_task = 'Given a web search query, retrieve relevant passages that answer the query'

    rerank_results = []
    for q in dataset['questions']:
        cands = rrf_top20_by_id[q['id']]
        base_lat = next(r['latency_ms'] for r in hybrid_results if r['id'] == q['id'])
        if not cands:
            rerank_results.append({'id': q['id'], 'latency_ms': base_lat, 'hits': []})
            continue
        rt0 = time.perf_counter()
        pairs = [
            f"<Instruct>: {rerank_task}\n<Query>: {q['query']}\n<Document>: {((passages[o].get('heading') or '') + ' ' + passages[o]['text']).strip()}"
            for o in cands
        ]
        tok_in = rerank_tok(
            pairs, padding=False, truncation='longest_first',
            return_attention_mask=False, max_length=rerank_max_len - len(prefix_tokens) - len(suffix_tokens),
        )
        tok_in['input_ids'] = [prefix_tokens + ele + suffix_tokens for ele in tok_in['input_ids']]
        probs = []
        with torch.no_grad():
            for i in range(0, len(cands), 4):
                mb = rerank_tok.pad(
                    {'input_ids': tok_in['input_ids'][i:i + 4]},
                    padding=True,
                    return_tensors='pt',
                )
                mb = {k: v.to(device) for k, v in mb.items()}
                hidden = rerank_model.model(**mb).last_hidden_state[:, -1, :]
                pair_scores = F.linear(hidden, rerank_head_weight)
                mb_probs = F.log_softmax(pair_scores.float(), dim=1)[:, 1].exp().cpu().tolist()
                probs.extend(mb_probs)
        if device == 'mps':
            torch.mps.synchronize()
        rerank_ms = (time.perf_counter() - rt0) * 1000.0
        reranked = [o for o, _ in sorted(zip(cands, probs), key=lambda x: x[1], reverse=True)]
        rerank_results.append({'id': q['id'], 'latency_ms': base_lat + rerank_ms, 'hits': apply_limits(reranked)})

    out['meta']['rerank_max_len'] = rerank_max_len
    out['rerank'] = {
        'mode': f'{mode}_qwen3_rerank20',
        'passage_count': len(passages),
        'index_build_ms': index_ms + swift_raw['index_build_ms'],
        'peak_rss_bytes': swift_raw['peak_rss_bytes'],
        'results': rerank_results,
    }
    return out


def format_row(label: str, s: dict, split: str = 'all') -> str:
    m = s[split]
    n = m['answered_total']
    return (
        f"| {label:<24} | {s['passage_count']:>6} | "
        f"{m['lecture_hit1']:>2}/{n:<2} ({m['lecture_hit5']:>2}/{n:<2}, {m['lecture_mrr5']:.3f}) | "
        f"{m['evidence_hit1']:>2}/{n:<2} ({m['evidence_hit5']:>2}/{n:<2}, {m['evidence_mrr5']:.3f}) | "
        f"{m['context_cov_top1']:>2}/{m['context_cov_total']:<2} (T5 {m['context_cov_top5']:>2}) | "
        f"{m['no_answer_fp']}/{m['unanswered_total']} | "
        f"{s['index_build_ms']:>6.2f}ms | {m['p50_ms']:.3f}/{m['p95_ms']:.3f}ms | {s['peak_rss_mb']:.1f}MB |"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', type=Path, default=DEFAULT_FIXTURE)
    ap.add_argument('--modes', nargs='+', default=['baseline_bm25'])
    ap.add_argument('--bge', action='store_true')
    ap.add_argument('--qwen', action='store_true')
    ap.add_argument('--json-out', type=Path)
    args = ap.parse_args()

    dataset = json.loads(args.fixture.read_text('utf-8'))
    with tempfile.TemporaryDirectory() as tmpdir:
        bin_path = Path(tmpdir) / 'retrieval_eval'
        build_swift_eval(bin_path)

        baseline_scored = None
        all_scored = []
        for mode in args.modes:
            raw = run_swift_eval(bin_path, dataset, mode=mode)
            scored = score_run(dataset, raw, baseline_map=baseline_scored)
            if baseline_scored is None:
                baseline_scored = scored
            all_scored.append(scored)

        if args.bge:
            bge_mode = args.modes[-1]
            bge_runs = run_bge_experiment(bin_path, dataset, mode=bge_mode)
            if bge_runs:
                all_scored.append(score_run(dataset, bge_runs['dense'], baseline_map=baseline_scored))
                all_scored.append(score_run(dataset, bge_runs['hybrid'], baseline_map=baseline_scored))
            else:
                print('BGE-small-zh-v1.5: 未测（模型或 onnxruntime 依赖不可用）')

        if args.qwen:
            qwen_mode = args.modes[-1]
            qwen_runs = run_qwen_experiment(bin_path, dataset, mode=qwen_mode)
            if qwen_runs:
                print('Qwen3 hardware/config:', qwen_runs['meta'])
                all_scored.append(score_run(dataset, qwen_runs['dense'], baseline_map=baseline_scored))
                all_scored.append(score_run(dataset, qwen_runs['hybrid'], baseline_map=baseline_scored))
                if 'rerank' in qwen_runs:
                    all_scored.append(score_run(dataset, qwen_runs['rerank'], baseline_map=baseline_scored))
                else:
                    print('Qwen3-Reranker-0.6B: 未测（本机缓存未就绪）')
            else:
                print('Qwen3-Embedding-0.6B: 未测（本机缓存或 torch/transformers 依赖不可用）')

    for split in ('dev', 'holdout', 'all'):
        print(f'\n=== Split: {split} ===')
        print('| Mode                     | Chunks | Lec H@1 (H@5, MRR@5)   | Evid H@1 (H@5, MRR@5)  | Ctx Cov (T1/T5) | NoAns FP | IndexMs | p50/p95 ms    | PeakRSS |')
        print('|--------------------------|--------|------------------------|------------------------|-----------------|----------|---------|---------------|---------|')
        for s in all_scored:
            print(format_row(s['mode'], s, split=split))
            regs = s[split]['regressions']
            if regs:
                print(f'  Regressions ({split}): {regs}')

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(all_scored, ensure_ascii=False, indent=2), 'utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
