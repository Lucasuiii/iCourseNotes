"""Offline Qwen3-Reranker-0.6B for the Mac reader. One line in, one permutation out."""
import json
import math
import sys
from pathlib import Path

PREFIX = ("<|im_start|>system\nJudge whether the Document meets the requirements based on the Query "
          'and the Instruct provided. Note that the answer can only be "yes" or "no".'
          "<|im_end|>\n<|im_start|>user\n")
SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"


class QwenBackbone:
    def last_hidden(self, ids):
        import mlx.core as mx
        import mlx.nn as nn

        batch, length = len(ids), max(map(len, ids))
        # Right padding cannot affect the last real token under causal attention.
        tokens = mx.array([seq + [0] * (length - len(seq)) for seq in ids])
        w = self.weights
        x = w["model.embed_tokens.weight"][tokens]
        eps = self.config["rms_norm_eps"]
        for layer in range(self.config["num_hidden_layers"]):
            root = f"model.layers.{layer}."

            def norm(tensor, name):
                return mx.fast.rms_norm(tensor, w[root + name + ".weight"], eps)

            def linear(tensor, name):
                return tensor @ w[root + name + ".weight"].T

            y = norm(x, "input_layernorm")

            def project(name):
                z = linear(y, f"self_attn.{name}_proj").reshape(batch, length, -1, 128).transpose(0, 2, 1, 3)
                if name == "v":
                    return z
                return mx.fast.rope(norm(z, f"self_attn.{name}_norm"), 128, traditional=False,
                                    base=self.config["rope_theta"], scale=1., offset=0)

            attn = mx.fast.scaled_dot_product_attention(project("q"), project("k"), project("v"),
                                                        scale=128 ** -0.5, mask="causal")
            x = x + linear(attn.transpose(0, 2, 1, 3).reshape(batch, length, -1), "self_attn.o_proj")
            y = norm(x, "post_attention_layernorm")
            x = x + linear(nn.silu(linear(y, "mlp.gate_proj")) * linear(y, "mlp.up_proj"), "mlp.down_proj")

        last = x[mx.arange(batch), mx.array([len(seq) - 1 for seq in ids])]
        result = mx.fast.rms_norm(last, w["model.norm.weight"], eps).astype(mx.float32)
        mx.eval(result)
        return result



class Reranker(QwenBackbone):
    def __init__(self, folder):
        import mlx.core as mx
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.prefix = self.encode(PREFIX)
        self.suffix = self.encode(SUFFIX)
        self.tokenizer.enable_truncation(max_length=768 - len(self.prefix) - len(self.suffix))
        config = json.loads((folder / "config.json").read_text())
        if not config["tie_word_embeddings"] or config["head_dim"] != 128:
            raise ValueError("Unexpected architecture")
        self.config = config
        self.weights = {k: v.astype(mx.float16) for k, v in mx.load(str(folder / "model.safetensors")).items()}
        self.head = self.weights["model.embed_tokens.weight"][mx.array(
            [self.tokenizer.token_to_id(s) for s in ("no", "yes")])].astype(mx.float32)
        mx.eval(self.weights, self.head)
        mx.clear_cache()

    def encode(self, text):
        return self.tokenizer.encode(text, add_special_tokens=False).ids

    def order(self, query, documents):
        import mlx.core as mx

        prompt = ("<Instruct>: Given a web search query, retrieve relevant passages that answer the query"
                  f"\n<Query>: {query}\n<Document>: ")
        ids = [self.prefix + self.encode(prompt + doc) + self.suffix for doc in documents]
        # Bound attention work even when the offline evaluator sends twelve passages.
        hidden = mx.concatenate([self.last_hidden([seq]) for seq in ids], axis=0)
        scores = mx.softmax(hidden @ self.head.T, axis=-1)[:, 1].tolist()
        if not all(map(math.isfinite, scores)):
            raise ValueError("Invalid scores")
        return sorted(range(len(ids)), key=scores.__getitem__, reverse=True)


def serve():
    import mlx.core as mx
    mx.set_cache_limit(64 << 20)
    model = Reranker(Path(sys.argv[1]))
    for line in sys.stdin:
        request = json.loads(line)
        docs = request["documents"]
        if not 2 <= len(docs) <= 3:
            return
        print(json.dumps(model.order(request["query"], docs)), flush=True)
        del line, docs, request


if __name__ == "__main__":
    serve()
