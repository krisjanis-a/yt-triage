"""Reranking (RAG step 5): re-score the top candidates of hybrid search with a cross-encoder.

Retrieval (embeddings, BM25) scores query and document separately: the document vector is computed once, without
knowing the question. That is what makes it fast enough for every row, and also why it is fuzzy. A cross-encoder
reads query and document together in one pass and outputs a single relevance score, so it can see that "why is my
sourdough flat" and "3-Flats" share a word but not a meaning. Too slow for 3,000 rows, fine for 30: retrieve wide
and cheap, then rerank narrow and expensive.

Model: ms-marco-MiniLM-L-6-v2 (80 MB, English, trained on Bing query/passage relevance). Its score is a logit, not a
similarity: measured on this library, real matches scored about -0.5 to +8 and queries with nothing relevant had
every candidate below about -6. So unlike cosine similarity it says something absolute ("nothing here fits").

Speed: a batch is padded to its longest text, so one long description slows the whole batch. Sorting candidates by
length and using small batches halved the time here (1.5 s -> 0.7 s for 30 videos); cutting video text at 1,000
characters brought it to ~0.6 s with the same top 3 on every test query.
"""
import logging
import threading

from . import llm
from .config import resolve

log = logging.getLogger(__name__)

BATCH = 8
VIDEO_CHARS = 1000     # title, topics, reason and summary come first in doc_text, so the cut drops description tail
NO_MATCH_BELOW = -5.0  # every candidate under this: say nothing looks relevant (observed, see module docstring)

_model = None
_lock = threading.Lock()


class Reranker:
    def __init__(self, model: str):
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        cache = resolve("data/models")
        cache.mkdir(parents=True, exist_ok=True)
        self.model_name = model
        self.m = TextCrossEncoder(model_name=model, cache_dir=str(cache))

    def score(self, query: str, docs: list[str]) -> list[float]:
        order = sorted(range(len(docs)), key=lambda i: len(docs[i]))   # similar lengths share a batch
        scores = list(self.m.rerank(query, [docs[i] for i in order], batch_size=BATCH))
        out = [0.0] * len(docs)
        for pos, i in enumerate(order):
            out[i] = float(scores[pos])
        return out


def reranker(cfg: dict) -> Reranker:
    global _model
    name = cfg["rerank"]["model"]
    with _lock:
        if _model is None or _model.model_name != name:
            _model = Reranker(name)
        return _model


def score(cfg: dict, query: str, docs: list[str]) -> list[float]:
    """Relevance per doc (higher = better). Counts as AI for the kill switch, like embeddings."""
    llm.guard(cfg)
    return reranker(cfg).score(query, docs) if docs else []
