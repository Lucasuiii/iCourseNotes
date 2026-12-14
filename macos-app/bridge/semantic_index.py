"""Small local, CPU-only encoder. No downloads or persistent plaintext."""
import os

os.environ['TOKENIZERS_PARALLELISM'] = 'false'
os.environ['VECLIB_MAXIMUM_THREADS'] = '1'

import numpy as np


class Encoder:
    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        ort.disable_telemetry_events()
        self.tokenizer = Tokenizer.from_file(str(folder / 'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = 1
        opt.inter_op_num_threads = 1
        opt.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(str(folder / 'model_quantized.onnx'), opt,
                                            providers=['CPUExecutionProvider'])

    def embed(self, texts):
        result = np.empty((len(texts), 512), dtype=np.float32)
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        for start in range(0, len(order), 4):
            indices = order[start:start+4]
            batch = self.tokenizer.encode_batch([texts[i] for i in indices])
            inputs = {name: np.asarray([getattr(b, key) for b in batch], dtype=np.int64)
                      for name, key in [('input_ids','ids'), ('attention_mask','attention_mask'), ('token_type_ids','type_ids')]}
            v = self.session.run(None, inputs)[0][:,0,:]
            result[indices] = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8)
        return result

    def query(self, text):
        return self.embed(['为这个句子生成表示以用于检索相关文章：' + text])[0]


def serve(folder, requests, output):
    """A worker owns one in-memory catalog. Index and query never overlap."""
    import hashlib
    import json
    expected = {
        'model_quantized.onnx': '15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc',
        'tokenizer.json': '48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26',
    }
    for name, digest in expected.items():
        with (folder / name).open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() != digest:
                raise ValueError('Unsupported encoder')
    encoder = Encoder(folder)
    texts = json.loads(next(requests))
    if not isinstance(texts, list) or not 0 < len(texts) <= 30000:
        raise ValueError('Unsupported catalog size')
    vectors = encoder.embed(texts)
    del texts
    output.write(b'1')
    output.flush()
    for line in requests:
        query = json.loads(line)
        scores = vectors @ encoder.query(query)
        output.write(scores.astype('<f4', copy=False).tobytes())
        output.flush()


if __name__ == '__main__':
    import sys
    from pathlib import Path
    serve(Path(sys.argv[1]), sys.stdin.buffer, sys.stdout.buffer)
