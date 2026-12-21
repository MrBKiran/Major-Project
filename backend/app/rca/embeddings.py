"""
Sentence embeddings for CAPA search.

TF-IDF finds documents that use the query's words. A warranty note rarely
does: "coolant seeping out around the pump shaft" and "impeller seal weep"
share almost nothing. A sentence-embedding model maps both close together, so
corpus.search() ranks by it and keeps TF-IDF for the matched terms, the
precedent gate and as the fallback.

Optional by design. If sentence-transformers is not installed, the model
cannot be downloaded, or CAPA_SEMANTIC_SEARCH is off, `embed()` returns None
and search is TF-IDF alone, as before. The reason is logged once.
"""

from __future__ import annotations

import logging
import threading

import numpy as np

from app.config import settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_model = None
_unavailable: str | None = None


def _load():
    global _model, _unavailable
    if _model is not None or _unavailable is not None:
        return _model
    with _lock:
        if _model is not None or _unavailable is not None:
            return _model
        if not settings.capa_semantic_search:
            _unavailable = "CAPA_SEMANTIC_SEARCH is off"
        else:
            try:
                from sentence_transformers import SentenceTransformer  # noqa: PLC0415
                _model = SentenceTransformer(settings.capa_embedding_model, device="cpu")
            except Exception as e:  # noqa: BLE001 — any failure means "no embeddings"
                _unavailable = f"{type(e).__name__}: {e}"
        if _unavailable:
            log.warning("CAPA search is TF-IDF only (%s)", _unavailable)
    return _model


def embed(texts: list[str]) -> np.ndarray | None:
    """Unit-length embeddings, one row per text; None when unavailable."""
    model = _load()
    if model is None:
        return None
    return model.encode(texts, batch_size=32, normalize_embeddings=True,
                        convert_to_numpy=True, show_progress_bar=False)


def reset() -> None:
    """Forget the model and any failure, so the next call tries again (tests)."""
    global _model, _unavailable
    with _lock:
        _model, _unavailable = None, None
