"""Dataset, fixed splits and the label oracle.

The oracle stands in for "users fixing labels in a dropdown": every simulated
day it reveals the true label of a few more train/validation rows. Test and
vault rows are a fixed, fully labelled evaluation set that only score.py reads.

Datasets:
  synthetic   - built-in support-ticket generator (no download, default)
  newsgroups  - 5 categories of 20 Newsgroups (scikit-learn downloads ~14 MB once)
"""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field

import numpy as np

SPLITS = {"train": 0.60, "val": 0.15, "test": 0.15, "vault": 0.10}


# --------------------------------------------------------------------------- #
# Synthetic support tickets: 5 classes, one rare, overlapping vocabulary,
# typos and a little label noise, so feature/model choices actually matter.
# --------------------------------------------------------------------------- #
_CATS = {
    "billing": {
        "share": 0.30,
        "phrases": ["charged twice", "refund request", "invoice wrong", "card declined",
                    "subscription fee", "payment failed", "billing cycle", "extra charge"],
    },
    "technical": {
        "share": 0.28,
        "phrases": ["app crashes", "page not loading", "error message", "sync failed",
                    "update broke", "screen frozen", "login error", "upload failed"],
    },
    "shipping": {
        "share": 0.22,
        "phrases": ["package late", "wrong address", "tracking number", "delivery failed",
                    "item missing", "order delayed", "courier lost", "package damaged"],
    },
    "account": {
        "share": 0.16,
        "phrases": ["reset password", "change email", "delete account", "update profile",
                    "password forgot", "username change", "account settings", "login help"],
    },
    "security": {  # rare, and deliberately close to "account"
        "share": 0.04,
        "phrases": ["password leaked", "account hacked", "suspicious login", "unknown device",
                    "login alert", "email compromised", "account stolen", "phishing email"],
    },
}
_FILLER = ("hi please help my the order account app i need this asap thanks today again "
           "not working can you check it was is still why hello team urgent issue").split()


def _typo(word: str, rng: random.Random) -> str:
    if len(word) < 4:
        return word
    i = rng.randrange(1, len(word) - 1)
    return word[:i] + word[i + 1] + word[i] + word[i + 2:]


def _synthetic(n: int, seed: int) -> tuple[list[str], list[str]]:
    rng = random.Random(seed)
    names = list(_CATS)
    weights = [_CATS[c]["share"] for c in names]
    all_phrases = [p for c in names for p in _CATS[c]["phrases"]]
    texts, labels = [], []
    for _ in range(n):
        cat = rng.choices(names, weights)[0]
        words: list[str] = []
        for _ in range(rng.randint(1, 2)):  # signal phrases
            words += rng.choice(_CATS[cat]["phrases"]).split()
        if rng.random() < 0.45:  # confuser phrase from another class
            words += rng.choice(all_phrases).split()
        words += rng.sample(_FILLER, rng.randint(3, 8))
        rng.shuffle(words)  # word order mostly lost ...
        if rng.random() < 0.5:  # ... except sometimes the signal phrase stays intact
            words.insert(rng.randrange(len(words) + 1), rng.choice(_CATS[cat]["phrases"]))
        words = [_typo(w, rng) if rng.random() < 0.12 else w for w in words]
        label = cat if rng.random() > 0.03 else rng.choice(names)  # 3% label noise
        texts.append(" ".join(words))
        labels.append(label)
    return texts, labels


def _newsgroups(seed: int) -> tuple[list[str], list[str]]:
    from sklearn.datasets import fetch_20newsgroups  # downloads on first use

    cats = ["comp.graphics", "rec.autos", "sci.med", "talk.politics.guns", "sci.space"]
    ds = fetch_20newsgroups(subset="all", categories=cats, remove=("headers", "footers", "quotes"))
    rng = random.Random(seed)
    texts, labels = [], []
    for text, target in zip(ds.data, ds.target):
        name = ds.target_names[target]
        if name == "sci.space" and rng.random() > 0.08:  # make one class rare
            continue
        if text.strip():
            texts.append(text[:2000])
            labels.append(name)
    return texts, labels


# --------------------------------------------------------------------------- #
# Splits: hash of row id, stratified per label. Decided once, never changed.
# --------------------------------------------------------------------------- #
def _h(s: str) -> float:
    return int(hashlib.sha256(s.encode()).hexdigest()[:12], 16) / 16**12


def assign_splits(ids: list[str], labels: list[str]) -> list[str]:
    out = [""] * len(ids)
    by_label: dict[str, list[int]] = {}
    for i, y in enumerate(labels):
        by_label.setdefault(y, []).append(i)
    edges = np.cumsum(list(SPLITS.values()))
    names = list(SPLITS)
    for idx in by_label.values():
        idx.sort(key=lambda i: _h(ids[i]))
        for rank, i in enumerate(idx):
            q = (rank + 0.5) / len(idx)
            out[i] = names[int(np.searchsorted(edges, q))]
    return out


@dataclass
class Dataset:
    texts: list[str]
    labels: list[str]
    split: list[str]
    classes: list[str]
    reveal_order: list[int] = field(default_factory=list)  # train/val rows in label order

    def rows(self, split: str) -> list[int]:
        return [i for i, s in enumerate(self.split) if s == split]


def load(name: str = "synthetic", n: int = 6000, seed: int = 0) -> Dataset:
    texts, labels = _synthetic(n, seed) if name == "synthetic" else _newsgroups(seed)
    ids = [f"row-{i}" for i in range(len(texts))]
    split = assign_splits(ids, labels)
    pool = [i for i, s in enumerate(split) if s in ("train", "val")]
    pool.sort(key=lambda i: _h("reveal" + ids[i]))  # order in which "users" label rows
    return Dataset(texts, labels, split, sorted(set(labels)), pool)


class Oracle:
    """Simulated users: reveals true labels for more train/val rows each day."""

    def __init__(self, ds: Dataset, initial: int = 150, per_day: int = 60):
        self.ds, self.initial, self.per_day = ds, initial, per_day

    def labelled(self, day: int) -> list[int]:
        k = min(len(self.ds.reveal_order), self.initial + self.per_day * day)
        return self.ds.reveal_order[:k]
