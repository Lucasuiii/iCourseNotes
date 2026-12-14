"""Offline comparison of contextual and hierarchical embeddings on the native passage index."""
from collections import Counter, defaultdict
import argparse
import gc
import json
import sys
import tempfile
from pathlib import Path
from time import perf_counter

import numpy as np

if __package__:
    from . import eval_retrieval as evaluation
else:
    import eval_retrieval as evaluation


def display(passages, order):
    counts = Counter()
    hits = []
    for i in order:
        p = passages[i]
        if counts[p['lecture_id']] < 2:
            counts[p['lecture_id']] += 1
            hits.append(dict(p, matched_text=p['text']))
            if len(hits) == 8:
                break
    return hits


def compare(data, raw, matrices, queries, reranker):
    passages = raw['passages']
    lectures = {r['id']: r for r in data['lectures']}
    runs = defaultdict(list)
    for q, vector, lexical in zip(data['questions'], queries, raw['results'], strict=True):
        assert q['id'] == lexical['id']
        scope = q.get('scope') or {}
        eligible = {key for key, row in lectures.items()
                    if all(not scope.get(k) or row[k] == scope[k] for k in ('course_id', 'term'))
                    and (not scope.get('before_date') or '' < row['date'] < scope['before_date'])}
        source = evaluation.normalize_match_text(q.get('source_quote', ''))
        allowed = np.array([i for i,p in enumerate(passages) if p['lecture_id'] in eligible
                            and not (source and source in evaluation.normalize_match_text(p['text']))], dtype=int)
        accepted = set(allowed)
        bm = [h['ordinal'] for h in lexical['hits'] if h['ordinal'] in accepted]
        orders = {'BM25': bm}
        for name, matrix in matrices.items():
            scores = matrix @ vector
            orders[name] = allowed[np.argsort(-scores[allowed], kind='stable')[:30]].tolist()
        fusion = Counter()
        for order in (bm[:30], orders['C']):
            for rank, idx in enumerate(order, 1):
                fusion[idx] += 1/(20+rank)
        orders['RRF'] = [idx for idx,_ in fusion.most_common()]
        for label, source, count in [('current', bm, 3), ('D', orders['RRF'], 12)]:
            head = source[:count]
            docs = [((passages[i].get('heading') or '') + ' ' + passages[i]['text']).strip() for i in head]
            perm = reranker.order(q['query'], docs) if len(head) > 1 else range(len(head))
            orders[label] = [head[i] for i in perm] + source[count:]
        for name, order in orders.items():
            runs[name].append(dict(id=q['id'], hits=display(passages, order), latency_ms=0))
    for name, rows in runs.items():
        score = evaluation.score_run(data, dict(raw, results=rows))
        print(name, 'H1 H5 FP | holdout H1 H5 FP', *[tuple(score[s][k] for k in
              ('evidence_hit1', 'evidence_hit5', 'no_answer_fp')) for s in ('all','holdout')])
        if len(rows) <= 16:
            print('ranks:', [v['ev_rank'] for v in score['all']['per_q'].values()])


def layers(data, passages, encode):
    lectures = {r['id']:r for r in data['lectures']}
    outlines = defaultdict(dict)
    for p in passages:
        for title in p['path']:
            outlines[p['lecture_id']][title] = None
    body, contextual, sections, titles = [], [], [], []
    for p in passages:
        key = p['lecture_id']
        row = lectures[key]
        title = row['course_title'] + ' · ' + row['title']
        section = ' > '.join(p['path']) or title
        body.append(p['text'])
        contextual.append('\n'.join([title, section, p['text']]))
        sections.append(section)
        titles.append(title + '\n' + '、'.join(outlines[key]))
    unique = list(dict.fromkeys(sections + titles))
    lookup = dict(zip(unique, encode(unique)))
    a = encode(body)
    b = encode(contextual)
    # Unit inputs only. Renormalizing the sum changes the weighted cosine score.
    c = .75*a + .18*np.stack([lookup[x] for x in sections]) + .07*np.stack([lookup[x] for x in titles])
    return dict(A=a, B=b, C=c)

def reader_eval(data, folder, use_ranker):
    """Score production retrieval with/without CPU vectors. No corpora saved."""
    from semantic_index import Encoder
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'bench'
        evaluation.build_swift_eval(binary)
        baseline = evaluation.run_swift_eval(binary, data, 'structured_syn_bm25')
        titles = {r['id']: r['title'] for r in data['lectures']}
        texts = ['\n'.join([titles[p['lecture_id']], *p['path'], p['text']]) for p in baseline['passages']]
        encoder = Encoder(folder)
        matrix = encoder.embed(texts)
        questions = [dict(q, similarities=(matrix @ encoder.query(q['query'])).tolist()) for q in data['questions']]
        del encoder, matrix
        gc.collect()
        hybrid = evaluation.run_swift_eval(binary, dict(data, questions=questions), 'structured_syn_bm25')

    if use_ranker:
        import mlx.core as mx
        from huggingface_hub.constants import HF_HUB_CACHE
        from related_reranker import Reranker
        mx.set_cache_limit(64 << 20)
        ranker = Reranker(Path(HF_HUB_CACHE) / 'models--Qwen--Qwen3-Reranker-0.6B/snapshots/e61197ed45024b0ed8a2d74b80b4d909f1255473')
        previous = {}
        for run in (baseline, hybrid):
            for q, row in zip(data['questions'], run['results'], strict=True):
                head = row['hits'][:3]
                if len(head) < 2:
                    continue
                key = (q['id'], tuple(h['ordinal'] for h in head))
                if key not in previous:
                    docs = [(h.get('heading') or '') + ' ' + h['matched_text'][:4096] for h in head]
                    previous[key] = ranker.order(q['query'], docs)
                row['hits'][:3] = [head[i] for i in previous[key]]
        print('peak MLX MiB', round(mx.get_peak_memory()/2**20))
    for name, raw in [('lexical',baseline), ('adaptive',hybrid)]:
        scores = evaluation.score_run(data, raw)
        print(name, 'H1 H5 FP | holdout H1 H5 FP', *[tuple(scores[s][k] for k in
              ('evidence_hit1','evidence_hit5','no_answer_fp')) for s in ('all','holdout')])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    fixtures = parser.add_mutually_exclusive_group()
    fixtures.add_argument('--fixture', type=Path, default=evaluation.DEFAULT_FIXTURE)
    fixtures.add_argument('--probes', action='store_true')
    parser.add_argument('--reader', type=Path, metavar='BGE_DIR', help='Run the production CPU index')
    parser.add_argument('--rerank', action='store_true', help='Also run serial MLX reranking with --reader')
    args = parser.parse_args()
    sys.path.insert(0, str(evaluation.ROOT / 'macos-app/bridge'))
    if args.probes:
        if __package__:
            from .retrieval_probes import fixture
        else:
            from retrieval_probes import fixture
        data = fixture()
    else:
        data = json.loads(args.fixture.read_text())
    if args.reader:
        return reader_eval(data, args.reader, args.rerank)
    if args.rerank:
        parser.error('--rerank requires --reader')
    import mlx.core as mx
    mx.set_cache_limit(64 << 20)
    from huggingface_hub.constants import HF_HUB_CACHE
    from tokenizers import Tokenizer
    from related_reranker import QwenBackbone, Reranker

    class Encoder(QwenBackbone):
        """Both 0.6B checkpoints use the same causal Qwen3 backbone."""
        def __init__(self, folder):
            self.config = json.loads((folder / 'config.json').read_text())
            self.tokenizer = Tokenizer.from_file(str(folder / 'tokenizer.json'))
            self.weights = {'model.' + key.removeprefix('model.'): weight.astype(mx.float16)
                            for key, weight in mx.load(str(folder / 'model.safetensors')).items()}
            mx.eval(self.weights)

        def vectors(self, ids):
            hidden = self.last_hidden(ids)
            return np.array(hidden / mx.linalg.norm(hidden, axis=-1, keepdims=True))

    hub = Path(HF_HUB_CACHE)
    embedding = hub / 'models--Qwen--Qwen3-Embedding-0.6B/snapshots/97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3'
    ranking = hub / 'models--Qwen--Qwen3-Reranker-0.6B/snapshots/e61197ed45024b0ed8a2d74b80b4d909f1255473'
    with tempfile.TemporaryDirectory() as folder:
        binary = Path(folder) / 'bench'
        evaluation.build_swift_eval(binary)
        raw = evaluation.run_swift_eval(binary, data, 'structured_syn_bm25', 100, 100)
    model = Encoder(embedding)
    start = perf_counter()
    model.tokenizer.enable_truncation(max_length=512)

    def encode(docs):
        ids = [model.tokenizer.encode(doc).ids for doc in docs]
        order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
        result = np.vstack([model.vectors([ids[i] for i in order[j:j+1]])
                            for j in range(0, len(order), 1)])[np.argsort(order)]
        print('encoded', len(ids), 'elapsed seconds', round(perf_counter()-start, 2), flush=True)
        return result.astype(np.float32)

    matrices = layers(data, raw['passages'], encode)
    prefix = 'Instruct: Given a search query from university lecture notes, retrieve relevant passages that answer the query\nQuery:'
    queries = encode([prefix + q['query'] for q in data['questions']])
    del model
    gc.collect()
    mx.clear_cache()
    compare(data, raw, matrices, queries, Reranker(ranking))


if __name__ == '__main__':
    main()
