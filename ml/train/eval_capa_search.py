"""
Does ranking CAPA search by sentence embeddings help? Measured, not assumed.

The corpus (data/capa_corpus) describes 30 defect modes across 10 components.
Each query names one of them the way a technician or a warranty note might,
mostly without the corpus's controlled vocabulary. A query's relevant
documents are every CAPA record with that component and defect mode.

Two paraphrase sets:
  development   written first; the serving design (rank by embeddings, keep
                TF-IDF for matched terms and the fallback) was chosen after
                seeing results on it.
  confirmation  written after that choice and before any retriever was run on
                it, so its retrieval numbers are not tuned to. The precedent
                gate for drafts was set later, after comparing gate rules on
                both sets, so the draft numbers on it are not blind.

Four retrievers: TF-IDF alone (what search was), embeddings alone with no
cut-off, a reciprocal-rank fusion of the two (tried and rejected), and what
backend/app/rca/corpus.search() now serves. Controls: the corpus's own wording
(TF-IDF's home ground), unrelated queries (which should return little), and
the demo's water-pump cluster, where the right precedent is CAPA-2023-0871.
Then what a CAPA draft (backend/app/rca/draft.py) would cite as precedent for
each paraphrase: the right defect mode, a wrong one, or nothing.

    python ml/train/eval_capa_search.py      # downloads the model on first run

Writes ml/artifacts/capa_search_metrics.json.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(HERE))

from app.config import settings  # noqa: E402
from app.rca import corpus, embeddings  # noqa: E402
from common import ARTIFACTS, save_json  # noqa: E402

PARAPHRASES = {
    ("water_pump", "impeller seal weep"): "coolant seeping out around the pump shaft",
    ("water_pump", "bearing play beyond limit"): "pump pulley wobbles and grinds when turned by hand",
    ("water_pump", "impeller vane erosion"): "pump blades eaten away so coolant barely circulates",
    ("brake_pads", "premature friction material wear"): "brake linings worn down far too early",
    ("brake_pads", "uneven pad taper"): "pads worn thicker at one end than the other",
    ("brake_pads", "backing plate corrosion"): "rust on the metal plate behind the brake lining",
    ("battery", "plate sulphation"): "battery will not hold a charge, white crystals inside the cells",
    ("battery", "terminal corrosion"): "green powdery build-up on the battery posts",
    ("battery", "low reserve capacity"): "battery goes flat quickly when the lights are left on",
    ("fuel_injector", "nozzle carbon fouling"): "soot deposits clogging the injector tip",
    ("fuel_injector", "spray pattern deviation"): "injector squirts a stream instead of a fine mist",
    ("fuel_injector", "injector body leak"): "diesel weeping from the injector housing",
    ("oil_pump", "relief valve wear"): "oil pressure regulator sticking, pressure spikes on cold start",
    ("oil_pump", "pickup screen blockage"): "sludge plugging the oil strainer in the sump",
    ("oil_pump", "rotor clearance drift"): "gears inside the oil pump have worn loose",
    ("alternator", "regulator failure"): "charging voltage too high, overcharging the battery",
    ("alternator", "slip ring wear"): "brush contact surface on the charging unit worn down",
    ("alternator", "diode bridge failure"): "rectifier burnt out, battery light flickers",
    ("clutch_assembly", "facing wear"): "clutch slipping, friction disc worn thin",
    ("clutch_assembly", "pressure plate distortion"): "warped clutch cover, judder when pulling away",
    ("clutch_assembly", "release bearing noise"): "whine whenever the clutch pedal is pressed",
    ("radiator", "core tube leak"): "coolant dripping from the middle of the radiator",
    ("radiator", "fin corrosion"): "cooling fins rotted and crumbling away",
    ("radiator", "end tank crimp seep"): "seepage where the plastic tank joins the radiator",
    ("turbocharger", "shaft bearing wear"): "turbo shaft has side to side play and whistles",
    ("turbocharger", "wastegate sticking"): "boost control flap jammed, engine overboosts",
    ("turbocharger", "oil seal leak"): "blue smoke, oil getting past the turbo into the intake",
    ("wheel_bearing", "raceway spalling"): "humming from the wheel hub that rises with speed",
    ("wheel_bearing", "seal ingress"): "water and grit got into the hub bearing",
    ("wheel_bearing", "preload loss"): "wheel has free play when rocked top to bottom",
}

# A second, independent set, written after the serving design was chosen on the
# set above and before any retriever was run on it: the confirmation.
CONFIRMATION = {
    ("water_pump", "impeller seal weep"): "green fluid trickling from the seal behind the pump pulley",
    ("water_pump", "bearing play beyond limit"): "excess movement in the pump spindle, noisy at idle",
    ("water_pump", "impeller vane erosion"): "pump rotor fins corroded and thinned, weak flow",
    ("brake_pads", "premature friction material wear"): "new pads finished within a few thousand kilometres",
    ("brake_pads", "uneven pad taper"): "lining is wedge shaped after a short service life",
    ("brake_pads", "backing plate corrosion"): "steel shim behind the pad flaking with rust",
    ("battery", "plate sulphation"): "lead plates coated with hard white deposits, cells weak",
    ("battery", "terminal corrosion"): "crusty deposits on the clamps stop the car starting",
    ("battery", "low reserve capacity"): "battery drains within an hour of running accessories",
    ("fuel_injector", "nozzle carbon fouling"): "black carbon crust blocking the injector holes",
    ("fuel_injector", "spray pattern deviation"): "fuel jet uneven and off-angle on the test bench",
    ("fuel_injector", "injector body leak"): "fuel seeping past the injector casing",
    ("oil_pump", "relief valve wear"): "pressure relief plunger scored and not seating",
    ("oil_pump", "pickup screen blockage"): "intake mesh in the sump choked with debris",
    ("oil_pump", "rotor clearance drift"): "too much gap between the inner and outer rotor",
    ("alternator", "regulator failure"): "voltage control module on the generator has failed",
    ("alternator", "slip ring wear"): "grooved contact rings on the generator rotor",
    ("alternator", "diode bridge failure"): "rectifier diodes shorted on the generator",
    ("clutch_assembly", "facing wear"): "engine revs rise but the car does not accelerate, lining gone",
    ("clutch_assembly", "pressure plate distortion"): "clutch cover not flat, uneven engagement",
    ("clutch_assembly", "release bearing noise"): "throw-out bearing chirps when the pedal is down",
    ("radiator", "core tube leak"): "pinhole in one of the radiator's cooling tubes",
    ("radiator", "fin corrosion"): "radiator fins oxidised and falling apart",
    ("radiator", "end tank crimp seep"): "coolant oozing along the folded seam of the side tank",
    ("turbocharger", "shaft bearing wear"): "turbo spindle bearings worn, siren noise under load",
    ("turbocharger", "wastegate sticking"): "bypass valve on the turbo seized, boost uncontrolled",
    ("turbocharger", "oil seal leak"): "turbo burning oil, wet intake piping",
    ("wheel_bearing", "raceway spalling"): "flaking on the bearing track, growling at the wheel",
    ("wheel_bearing", "seal ingress"): "contamination got past the hub bearing lip",
    ("wheel_bearing", "preload loss"): "hub bearing slack, wheel clunks over bumps",
}

# For setting the cut-off below which an embedding match is noise. Separate from
# UNRELATED, which is kept for reporting.
NOISE_CALIBRATION = [
    "book a test drive for Saturday morning",
    "what finance options are available for a new SUV",
    "customer complained about waiting time at reception",
    "send the monthly sales report to the regional manager",
    "how many vehicles were delivered last quarter",
    "reschedule the service appointment to next week",
    "update the customer's phone number in the CRM",
    "the showroom air conditioning is not cooling",
    "staff training schedule for new sales executives",
    "insurance renewal reminder for fleet customers",
    "generate an invoice for the accessories order",
    "the dealership website is loading slowly",
    "plan the festive season discount campaign",
    "parking space allocation for visiting customers",
    "approve leave request for the service advisor",
    "translate the brochure into Marathi",
    "loyalty points balance for a returning customer",
    "order more coffee for the customer lounge",
    "set up a meeting with the bank about the credit line",
    "audit of petty cash at the front desk",
]

UNRELATED = [
    "customer wants a quote for new floor mats",
    "update the dealership opening hours for Diwali",
    "how do I reset my account password",
    "schedule a team lunch on Friday",
    "price list for extended warranty packages",
]

TOP = 5


def mode_of(doc: dict) -> str:
    """A record's defect mode: generated records read "Wheel Bearing — raceway
    spalling"; the hand-written anchor describes the impeller seal weep in full."""
    if doc["capa_id"] == corpus.ANCHOR_CAPA_ID:
        return "impeller seal weep"
    return doc["defect_mode"].split("— ", 1)[-1].strip()


def ranked_ids(query: str, mode: str) -> list[str]:
    """Every document in the order the retriever would return it."""
    docs, _, _ = corpus._load_corpus()
    return [h["capa_id"] for h in corpus.search(query, k=len(docs), mode=mode)]


def embeddings_only(query: str) -> list[str]:
    docs, _, _ = corpus._load_corpus()
    sims = corpus._doc_embeddings() @ embeddings.embed([query])[0]
    return [docs[i]["capa_id"] for i in np.argsort(-sims)]


def scores(queries: dict, retrieve) -> dict:
    docs, _, _ = corpus._load_corpus()
    hit1, hit5, rr, per = [], [], [], []
    for (component, mode), text in queries.items():
        relevant = {d["capa_id"] for d in docs
                    if d["component"] == component and mode_of(d) == mode}
        got = retrieve(text)
        first = next((r for r, cid in enumerate(got) if cid in relevant), None)
        hit1.append(first == 0)
        hit5.append(first is not None and first < TOP)
        rr.append(0.0 if first is None else 1.0 / (first + 1))
        per.append({"query": text, "target": f"{component}: {mode}",
                    "relevant_docs": len(relevant),
                    "first_relevant_rank": None if first is None else first + 1})
    return {"hit_at_1": round(float(np.mean(hit1)), 3),
            "hit_at_5": round(float(np.mean(hit5)), 3),
            "mrr": round(float(np.mean(rr)), 3), "queries": per}


RRF_K = 60


def fusion(query: str) -> list[str]:
    """Reciprocal rank fusion of TF-IDF and embeddings (the rejected design).
    A document is in TF-IDF's list only if it shares a term with the query."""
    docs, vectorizer, matrix = corpus._load_corpus()
    from sklearn.metrics.pairwise import cosine_similarity  # noqa: PLC0415
    lexical = cosine_similarity(vectorizer.transform([query]), matrix)[0]
    semantic = corpus._doc_embeddings() @ embeddings.embed([query])[0]
    lex_rank = {i: r for r, i in enumerate(np.argsort(-lexical))}
    sem_rank = {i: r for r, i in enumerate(np.argsort(-semantic))}
    fused = [(1 / (RRF_K + lex_rank[i]) if lexical[i] > 0 else 0.0) + 1 / (RRF_K + sem_rank[i])
             for i in range(len(docs))]
    return [docs[i]["capa_id"] for i in np.argsort(-np.array(fused))]


def demo_cluster() -> list[dict]:
    """The demo's water-pump cluster, queried the way draft.py does (component,
    plant and up to three technician notes, filtered to water-pump records),
    for every combination of the notes the seed data can give it."""
    from itertools import combinations  # noqa: PLC0415

    from app.db.history_seed import TECH_NOTES  # noqa: PLC0415
    from app.rca.draft import choose_precedent  # noqa: PLC0415

    rows = []
    notes = TECH_NOTES["water_pump"]
    for r in range(1, len(notes) + 1):
        for combo in combinations(notes, r):
            query = f"water pump Nashik {' '.join(combo)}"
            row = {"notes": list(combo)}
            for name, mode in (("tfidf", "tfidf"), ("served", "semantic")):
                hits = corpus.search(query, k=200, component="water_pump", mode=mode)
                ids = [h["capa_id"] for h in hits]
                row[f"{name}_rank_of_matching_capa"] = (
                    ids.index(corpus.ANCHOR_CAPA_ID) + 1 if corpus.ANCHOR_CAPA_ID in ids else None)
                # What draft_capa would cite, by its own rule, from its top 3.
                cited = choose_precedent(hits[:3])
                row[f"{name}_draft_cites"] = cited["capa_id"] if cited else None
            rows.append(row)
    return rows


def draft_precedents(queries: dict) -> dict:
    """What a CAPA draft would cite for each paraphrase, queried the way
    draft.py builds its query and filtered to the component as it does."""
    from app.rca import draft  # noqa: PLC0415

    def word_gate(hits: list[dict]) -> dict | None:
        return hits[0] if hits and hits[0]["score"] >= draft.PRECEDENT_MIN_SCORE else None

    rules = {"tfidf (before)": ("tfidf", draft.choose_precedent),
             "served": ("semantic", draft.choose_precedent),
             "ranked by meaning, word-overlap gate (rejected)": ("semantic", word_gate)}
    out = {}
    for name, (mode, rule) in rules.items():
        counts = {"right_defect_mode": 0, "wrong_defect_mode": 0, "nothing": 0}
        for (component, target), text in queries.items():
            query = draft._cluster_query({"component": component, "plant": "",
                                          "example_notes": [text]})
            cited = rule(corpus.search(query, k=3, component=component, mode=mode))
            key = ("nothing" if cited is None else
                   "right_defect_mode" if mode_of(cited) == target else "wrong_defect_mode")
            counts[key] += 1
        out[name] = counts
    return out


def main() -> None:
    embeddings.reset()
    if embeddings.embed(["probe"]) is None:
        raise SystemExit(f"The embedding model could not be loaded: {embeddings._unavailable}")
    docs, _, _ = corpus._load_corpus()
    modes = {(d["component"], mode_of(d)) for d in docs}
    for name, qs in (("development", PARAPHRASES), ("confirmation", CONFIRMATION)):
        missing = set(qs) - modes
        if missing:
            raise SystemExit(f"{name} queries for defect modes the corpus lacks: {missing}")

    # The cut-off rule corpus.py states: the median best match of an unrelated query.
    emb = corpus._doc_embeddings()
    noise = [float((emb @ embeddings.embed([q])[0]).max()) for q in NOISE_CALIBRATION]
    measured = float(np.median(noise))
    print(f"  noise calibration: median best match {measured:.3f} "
          f"(corpus.SEMANTIC_MIN_SCORE = {corpus.SEMANTIC_MIN_SCORE})")
    if abs(measured - corpus.SEMANTIC_MIN_SCORE) > 0.01:
        raise SystemExit("corpus.SEMANTIC_MIN_SCORE no longer matches its calibration; update it.")
    # And the precedent gate draft.py states: the highest of those best matches.
    from app.rca.draft import PRECEDENT_MIN_SEMANTIC  # noqa: PLC0415
    noise_max = max(noise)
    print(f"  noise calibration: highest best match {noise_max:.3f} "
          f"(draft.PRECEDENT_MIN_SEMANTIC = {PRECEDENT_MIN_SEMANTIC})")
    if abs(noise_max - PRECEDENT_MIN_SEMANTIC) > 0.01:
        raise SystemExit("draft.PRECEDENT_MIN_SEMANTIC no longer matches its calibration; update it.")

    retrievers = {
        "tfidf (before)": lambda q: ranked_ids(q, "tfidf"),
        "embeddings, no cut-off": embeddings_only,
        "fusion (rejected)": fusion,
        "served": lambda q: ranked_ids(q, "semantic"),
    }
    sets = {"development": PARAPHRASES, "confirmation": CONFIRMATION,
            "exact_wording": {key: key[1] for key in PARAPHRASES}}
    results = {}
    for name, fn in retrievers.items():
        results[name] = {part: scores(qs, fn) for part, qs in sets.items()}
        line = "  ".join(f"{part[:5]} hit@1 {r['hit_at_1']:.2f} hit@5 {r['hit_at_5']:.2f}"
                         for part, r in results[name].items())
        print(f"  {name:24} {line}")

    unrelated = {}
    for name, mode in (("tfidf (before)", "tfidf"), ("served", "semantic")):
        counts = [len(corpus.search(q, k=TOP, mode=mode)) for q in UNRELATED]
        unrelated[name] = {"mean_slots_filled_of_5": round(float(np.mean(counts)), 2),
                           "per_query": dict(zip(UNRELATED, counts))}
        print(f"  {name:24} unrelated queries: {np.mean(counts):.1f} of {TOP} slots filled")

    precedents = {part: draft_precedents(qs) for part, qs in
                  (("development", PARAPHRASES), ("confirmation", CONFIRMATION))}
    for part, res in precedents.items():
        for name, c in res.items():
            print(f"  draft precedent, {part[:5]}, {name}: {c}")

    demo = demo_cluster()
    summary = {}
    for name in ("tfidf", "served"):
        ranks = [r[f"{name}_rank_of_matching_capa"] for r in demo]
        summary[name] = {
            "matching_capa_ranked_first": f"{sum(x == 1 for x in ranks)} of {len(demo)}",
            "draft_cites_matching_capa": f"{sum(r[f'{name}_draft_cites'] == corpus.ANCHOR_CAPA_ID for r in demo)} of {len(demo)}",
            "draft_cites_another_capa": f"{sum(r[f'{name}_draft_cites'] not in (None, corpus.ANCHOR_CAPA_ID) for r in demo)} of {len(demo)}",
        }
        print(f"  demo cluster, {name:7}: {summary[name]}")

    strip = lambda r: {k: v for k, v in r.items() if k != "queries"}  # noqa: E731
    save_json({
        "question": "Does ranking CAPA search by sentence embeddings help?",
        "model": settings.capa_embedding_model,
        "corpus_documents": len(docs),
        "served_design": "rank by embedding similarity; return a document if it shares a term "
                         f"with the query or scores >= {corpus.SEMANTIC_MIN_SCORE}; TF-IDF kept "
                         "for matched terms and as the fallback. A draft cites the top-ranked "
                         f"match only, if its embedding score is >= {PRECEDENT_MIN_SEMANTIC} "
                         "(with TF-IDF ranking: word-overlap score >= 0.25, as before)",
        "how_the_design_was_chosen": "retrieval on the development set and the demo cluster; the "
                                     "confirmation set was written afterwards, before any run. The "
                                     "precedent gate was set after comparing gate rules on both "
                                     "sets, so its confirmation numbers are not blind",
        "queries": {"development": len(PARAPHRASES), "confirmation": len(CONFIRMATION),
                    "exact_wording": len(PARAPHRASES), "unrelated": len(UNRELATED),
                    "noise_calibration": len(NOISE_CALIBRATION)},
        "relevant": "every CAPA record with the query's component and defect mode",
        "results": {name: {part: strip(r) for part, r in res.items()}
                    for name, res in results.items()},
        "unrelated_queries": unrelated,
        "semantic_cut_off": {"value": corpus.SEMANTIC_MIN_SCORE,
                             "rule": "median best-match score of the noise-calibration queries",
                             "measured": round(measured, 3)},
        "precedent_gate": {"value": PRECEDENT_MIN_SEMANTIC,
                           "rule": "highest best-match score of the noise-calibration queries",
                           "measured": round(noise_max, 3)},
        "draft_precedent": {
            "what": "what a CAPA draft cites for each paraphrase, queried as draft.py does "
                    "(component name and the text) and filtered to the component",
            **precedents},
        "demo_cluster": {"matching_capa": corpus.ANCHOR_CAPA_ID, "summary": summary,
                         "per_combination": demo},
        "per_query": {name: {part: r["queries"] for part, r in res.items() if part != "exact_wording"}
                      for name, res in results.items()},
        "limits": "The corpus is generated from templates, so its wording is narrower than real "
                  "CAPA records; the paraphrases are one person's, not a sample of real notes.",
    }, ARTIFACTS / "capa_search_metrics.json")
    print("wrote ml/artifacts/capa_search_metrics.json")


if __name__ == "__main__":
    main()
