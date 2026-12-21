"""
CAPA search and the precedent a draft cites.

Search ranks by sentence embeddings when the model is available and falls back
to TF-IDF, exactly as it worked before, when it is not. The draft cites only
the top-ranked match, and only if it clears the gate for the score that ranked
it: meaning similarity, or word overlap when search fell back to TF-IDF.
"""

from __future__ import annotations

import itertools
import logging
import sys

import pytest

from app.config import settings
from app.db.history_seed import TECH_NOTES
from app.rca import corpus, draft, embeddings

CLUSTER = {
    "cluster_key": "water_pump|Nashik|BATCH-2024-Q3-WP", "component": "water_pump",
    "batch_id": "BATCH-2024-Q3-WP", "plant": "Nashik", "failures": 9, "cohort_size": 60,
    "failure_rate": 0.15, "baseline_rate": 0.02, "lift": 7.5, "p_value": 0.0001,
    "q_value": 0.001, "survives_fdr": True, "example_notes": [],
}

PARAPHRASE = "coolant seeping out around the pump shaft"


def _forget_model() -> None:
    embeddings.reset()
    corpus._doc_embeddings.cache_clear()


@pytest.fixture
def tfidf_only(monkeypatch):
    monkeypatch.setattr(settings, "capa_semantic_search", False)
    _forget_model()
    yield
    _forget_model()


@pytest.fixture
def semantic():
    if corpus._doc_embeddings() is None:
        pytest.skip("the embedding model is not available here, so search is TF-IDF only")


def _hit(capa_id: str, score: float, semantic: float | None = None) -> dict:
    return {"capa_id": capa_id, "score": score, "semantic_score": semantic,
            "defect_mode": f"{capa_id} mode",
            "root_cause": f"{capa_id} cause", "five_why": ["Why x? Because y."],
            "corrective_action": f"{capa_id} corrective",
            "preventive_action": f"{capa_id} preventive"}


# ── TF-IDF, the fallback ───────────────────────────────────────────────────

def test_tfidf_mode_ranks_by_shared_terms():
    hits = corpus.search(PARAPHRASE, k=5, mode="tfidf")
    assert hits, "the paraphrase shares 'coolant', 'pump' and 'shaft' with the corpus"
    scores = [h["score"] for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert all(s > 0 for s in scores)
    assert all(h["retrieval"] == "tfidf" and h["semantic_score"] is None for h in hits)
    assert all(h["matched_terms"] for h in hits)


def test_nothing_shared_nothing_returned_by_tfidf():
    assert corpus.search("schedule a team lunch on Friday", mode="tfidf") == []


def test_search_is_tfidf_when_semantic_search_is_off(tfidf_only):
    assert corpus.search(PARAPHRASE, k=5) == corpus.search(PARAPHRASE, k=5, mode="tfidf")


def test_search_is_tfidf_when_the_library_is_missing(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    _forget_model()
    try:
        with caplog.at_level(logging.WARNING, logger="app.rca.embeddings"):
            first = corpus.search(PARAPHRASE, k=5)
            corpus.search("water pump bearing", k=5)
        assert first == corpus.search(PARAPHRASE, k=5, mode="tfidf")
        reasons = [r.getMessage() for r in caplog.records]
        assert len(reasons) == 1, reasons
        assert "TF-IDF only" in reasons[0]
    finally:
        _forget_model()


# ── the precedent a draft cites ────────────────────────────────────────────

def test_draft_cites_nothing_when_the_top_match_misses_the_gate(monkeypatch):
    """A lower-ranked record that shares more words is not the same defect."""
    monkeypatch.setattr(draft, "search", lambda *a, **k: [_hit("A", 0.20), _hit("B", 0.40)])
    d = draft.draft_capa(CLUSTER)
    assert d["cited_capa_ids"] == []
    assert d["confidence"] == "needs_review"
    assert "No sufficiently similar" in d["five_why"][2]["because"]
    assert "B corrective" not in d["recommended_corrective"]


def test_draft_cites_the_top_match_first(monkeypatch):
    monkeypatch.setattr(draft, "search",
                        lambda *a, **k: [_hit("A", 0.30), _hit("B", 0.10), _hit("C", 0.28)])
    d = draft.draft_capa(CLUSTER)
    assert d["cited_capa_ids"] == ["A", "C"]
    assert d["confidence"] == "high"
    assert d["recommended_corrective"] == "A corrective"
    assert d["five_why"][2]["evidence"].startswith("matches historical A ")


def test_ranked_by_meaning_the_gate_is_on_meaning(monkeypatch):
    """The right record is often worded unlike the cluster's notes, so its word
    overlap is low; that is the case ranking by meaning is for."""
    monkeypatch.setattr(draft, "search",
                        lambda *a, **k: [_hit("A", 0.05, 0.62), _hit("B", 0.40, 0.31),
                                         _hit("C", 0.30, 0.20)])
    d = draft.draft_capa(CLUSTER)
    assert d["cited_capa_ids"] == ["A", "B"]
    assert d["confidence"] == "high"
    assert "meaning similarity 0.62" in d["five_why"][2]["evidence"]


def test_ranked_by_meaning_a_weak_top_match_is_not_cited(monkeypatch):
    monkeypatch.setattr(draft, "search",
                        lambda *a, **k: [_hit("A", 0.40, 0.25), _hit("B", 0.50, 0.20)])
    d = draft.draft_capa(CLUSTER)
    assert d["cited_capa_ids"] == [] and d["confidence"] == "needs_review"


def test_draft_with_no_hits_needs_review(monkeypatch):
    monkeypatch.setattr(draft, "search", lambda *a, **k: [])
    d = draft.draft_capa(CLUSTER)
    assert d["cited_capa_ids"] == [] and d["confidence"] == "needs_review"


def test_tfidf_gate_rule_is_unchanged():
    """With TF-IDF ranking the hits are in gate-score order, so citing the top
    hit only if it passes is what citing the first hit that passes always did."""
    for notes in _note_combinations():
        hits = corpus.search(draft._cluster_query({**CLUSTER, "example_notes": notes}),
                             k=3, component="water_pump", mode="tfidf")
        old = next((h for h in hits if h["score"] >= draft.PRECEDENT_MIN_SCORE), None)
        assert draft.choose_precedent(hits) == old


# ── embeddings, when the model is available ────────────────────────────────

def test_semantic_hits_are_ranked_by_meaning(semantic):
    hits = corpus.search(PARAPHRASE, k=5)
    assert hits and all(h["retrieval"] == "semantic" for h in hits)
    sem = [h["semantic_score"] for h in hits]
    assert sem == sorted(sem, reverse=True)
    for h in hits:
        assert h["score"] > 0 or h["semantic_score"] >= corpus.SEMANTIC_MIN_SCORE


def test_component_filter_still_applies(semantic):
    hits = corpus.search(PARAPHRASE, k=5, component="radiator")
    assert hits and {h["component"] for h in hits} == {"radiator"}


def test_demo_cluster_cites_the_capa_behind_the_scripted_defect(semantic):
    """CAPA-2023-0871 (vehicles.yaml's matching_capa), whatever mix of the seeded
    technician notes the cluster happens to show."""
    for notes in _note_combinations():
        cluster = {**CLUSTER, "example_notes": notes}
        hits = corpus.search(draft._cluster_query(cluster), k=3, component="water_pump")
        assert hits[0]["capa_id"] == corpus.ANCHOR_CAPA_ID, notes
        d = draft.draft_capa(cluster)
        assert d["cited_capa_ids"][:1] == [corpus.ANCHOR_CAPA_ID], (notes, d["cited_capa_ids"])
        assert d["confidence"] == "high"


def _note_combinations() -> list[list[str]]:
    notes = TECH_NOTES["water_pump"]
    return [list(c) for r in range(1, len(notes) + 1)
            for c in itertools.combinations(notes, r)]
