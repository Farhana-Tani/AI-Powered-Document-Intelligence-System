"""Embeddings for semantic search.
hashing: offline, dependency-light hashed char/word n-grams + a small synonym map (lexical-semantic, fast).
sbert:   true neural sentence embeddings (needs `pip install sentence-transformers` and a model download)."""
import re

import numpy as np

SYNONYMS = {
    "vendor": "supplier", "seller": "supplier", "provider": "supplier", "company": "supplier",
    "client": "customer", "buyer": "customer", "purchaser": "customer",
    "bill": "invoice", "receipt": "invoice", "statement": "invoice",
    "vat": "tax", "gst": "tax", "levy": "tax",
    "price": "amount", "cost": "amount", "sum": "amount", "payment": "amount", "charge": "amount",
    "owed": "total", "due": "total",
}


def expand(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())
    extra = [SYNONYMS[w] for w in words if w in SYNONYMS]
    return text.lower() + " " + " ".join(extra)


class HashingEmbedder:
    dim = 2048

    def __init__(self):
        from sklearn.feature_extraction.text import HashingVectorizer
        self.word = HashingVectorizer(n_features=1024, analyzer="word", ngram_range=(1, 2), alternate_sign=False,
                                      norm=None, token_pattern=r"(?u)\b\w+\b")
        self.char = HashingVectorizer(n_features=1024, analyzer="char_wb", ngram_range=(3, 5), alternate_sign=False, norm=None)

    def embed(self, texts):
        texts = [expand(t) for t in texts]
        w = self.word.transform(texts).toarray().astype("float32")
        c = self.char.transform(texts).toarray().astype("float32")
        w = np.log1p(w)
        c = np.log1p(c)
        w /= np.linalg.norm(w, axis=1, keepdims=True) + 1e-9
        c /= np.linalg.norm(c, axis=1, keepdims=True) + 1e-9
        m = np.hstack([w, c]) / np.sqrt(2)
        return m.astype("float32")


class SbertEmbedder:
    def __init__(self, model):
        from sentence_transformers import SentenceTransformer
        self.m = SentenceTransformer(model)
        self.dim = self.m.get_sentence_embedding_dimension()

    def embed(self, texts):
        return np.asarray(self.m.encode(texts, normalize_embeddings=True, show_progress_bar=False), dtype="float32")


def make_embedder(s):
    if s.embedding_backend == "sbert":
        try:
            return SbertEmbedder(s.sbert_model)
        except Exception as e:
            print(f"[docintel] sbert unavailable ({e}); falling back to hashing embedder")
    return HashingEmbedder()
