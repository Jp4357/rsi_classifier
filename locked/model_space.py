"""LOCKED. The only model configs an agent may propose, and how they are built.

Agents (Layer 1 / Layer 2) never edit this file. They hand over a config dict;
validate_config() rejects anything outside this space.
"""
from __future__ import annotations

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import ComplementNB
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC

SCHEMA = {
    "features": ["word", "char", "word+char"],
    "word_ngram_max": [1, 2, 3],
    "char_ngram_max": [3, 4, 5],
    "min_df": [1, 2, 3],
    "sublinear_tf": [False, True],
    "max_features": [None, 5000, 20000],
    "clf": ["logreg", "linear_svc", "complement_nb"],
    "C": [0.1, 0.3, 1.0, 3.0, 10.0, 30.0],
    "class_weight": [None, "balanced"],
    "nb_alpha": [0.01, 0.1, 0.3, 1.0],
}

DEFAULT = {  # the hand-written Layer 0 model
    "features": "word", "word_ngram_max": 1, "char_ngram_max": 4, "min_df": 1,
    "sublinear_tf": False, "max_features": None, "clf": "logreg", "C": 1.0,
    "class_weight": None, "nb_alpha": 1.0,
}


def validate_config(cfg: dict) -> dict:
    out = dict(DEFAULT)
    for k, v in cfg.items():
        if k not in SCHEMA:
            raise ValueError(f"unknown key {k!r}")
        if v not in SCHEMA[k]:
            raise ValueError(f"{k}={v!r} not in {SCHEMA[k]}")
        out[k] = v
    return out


def key(cfg: dict) -> str:
    return "|".join(f"{k}={cfg[k]}" for k in sorted(SCHEMA))


def build_pipeline(cfg: dict) -> Pipeline:
    cfg = validate_config(cfg)
    common = dict(min_df=cfg["min_df"], sublinear_tf=cfg["sublinear_tf"],
                  max_features=cfg["max_features"])
    word = TfidfVectorizer(analyzer="word", ngram_range=(1, cfg["word_ngram_max"]), **common)
    char = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, cfg["char_ngram_max"]), **common)
    feats = {"word": word, "char": char,
             "word+char": FeatureUnion([("w", word), ("c", char)])}[cfg["features"]]
    if cfg["clf"] == "logreg":
        clf = LogisticRegression(C=cfg["C"], class_weight=cfg["class_weight"], max_iter=3000)
    elif cfg["clf"] == "linear_svc":
        clf = LinearSVC(C=cfg["C"], class_weight=cfg["class_weight"], max_iter=5000)
    else:
        clf = ComplementNB(alpha=cfg["nb_alpha"])
    return Pipeline([("features", feats), ("clf", clf)])
