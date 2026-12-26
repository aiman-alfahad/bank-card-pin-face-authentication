"""Attack-scenario evaluation on real face descriptors (pure NumPy).

Input: a mapping ``identity -> array (n_images, 128)`` of dlib face descriptors
(the tool script builds it from the LFW encodings computed by the sibling
project). All sampling is seeded, so results are reproducible.

Scenarios (each "attempt" is a *different photo* of the person at the camera):

* **genuine**: the customer, enrolled from one photo, comes back with other photos;
* **thief**: someone else holds the stolen card *and* PIN and shows their own face;
* **lookalike thief**: the thief is the most similar-looking person out of a crowd
  of ``pool`` strangers (a deliberately pessimistic case);
* **card only**: the thief must also guess the PIN within the 3 allowed tries.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Sequence

import numpy as np

from . import crypto


def group_by_identity(encodings: Dict, use_large: bool = False) -> Dict[str, np.ndarray]:
    """``{(name, idx): (enc_small, enc_large, detected, box)}`` -> ``{name: (n, 128)}``.

    Images where the face detector found no face are left out.
    """
    groups: Dict[str, List[np.ndarray]] = {}
    for (name, idx), value in sorted(encodings.items()):
        enc_small, enc_large, detected = value[0], value[1], value[2]
        enc = enc_large if use_large else enc_small
        if detected and enc is not None:
            groups.setdefault(name, []).append(np.asarray(enc, dtype=np.float64))
    return {k: np.stack(v) for k, v in groups.items()}


def _dist(template: np.ndarray, probes: np.ndarray) -> np.ndarray:
    return np.linalg.norm(np.atleast_2d(probes) - template, axis=1)


def genuine_trials(groups: Dict[str, np.ndarray], rng: np.random.Generator,
                   attempts: int = 3, max_probes: int = 10):
    """Per customer: enrol from one random photo, probe with the others.

    Returns ``single`` (list of per-customer distance arrays, at most ``max_probes``
    each, so people with hundreds of photos do not dominate) and ``multi`` (for
    customers with at least ``attempts`` other photos: the best of ``attempts``
    random probes).
    """
    single, multi = [], []
    for name in sorted(groups):
        X = groups[name]
        if len(X) < 2:
            continue
        order = rng.permutation(len(X))
        t, probes = X[order[0]], X[order[1:]]
        d = _dist(t, probes)
        single.append(d[:max_probes])
        if len(probes) >= attempts:
            multi.append(d[:attempts].min())
    return single, np.asarray(multi)


def thief_trials(groups: Dict[str, np.ndarray], rng: np.random.Generator,
                 per_victim: int = 20, attempts: int = 3):
    """Stolen card + PIN: a different person tries with ``attempts`` of their own photos.

    Victims: everyone with >= 2 photos (enrolled from one). Thieves: random other
    people with >= ``attempts`` photos. Returns (single-attempt distances, best of
    ``attempts`` distances), one entry per (victim, thief) trial.
    """
    names = sorted(groups)
    victims = [n for n in names if len(groups[n]) >= 2]
    thieves = [n for n in names if len(groups[n]) >= attempts]
    single, multi = [], []
    for v in victims:
        t = groups[v][rng.integers(len(groups[v]))]
        for _ in range(per_victim):
            th = thieves[rng.integers(len(thieves))]
            while th == v:
                th = thieves[rng.integers(len(thieves))]
            X = groups[th]
            d = _dist(t, X[rng.choice(len(X), size=attempts, replace=False)])
            single.append(d[0])
            multi.append(d.min())
    return np.asarray(single), np.asarray(multi)


def lookalike_trials(groups: Dict[str, np.ndarray], rng: np.random.Generator, pool: int = 1000):
    """Distance from each victim's template to the closest of ``pool`` other people.

    Each stranger contributes one random photo. This models a thief who searches a
    crowd of ``pool`` people for the best lookalike before using the stolen card.
    """
    names = sorted(groups)
    victims = [n for n in names if len(groups[n]) >= 2]
    one = np.stack([groups[n][rng.integers(len(groups[n]))] for n in names])
    idx = {n: i for i, n in enumerate(names)}
    out = []
    for v in victims:
        t = groups[v][rng.integers(len(groups[v]))]
        others = np.delete(np.arange(len(names)), idx[v])
        pick = rng.choice(others, size=min(pool, len(others)), replace=False)
        out.append(_dist(t, one[pick]).min())
    return np.asarray(out)


def acceptance(dists, tols: Iterable[float]) -> np.ndarray:
    d = np.asarray(dists, dtype=np.float64)
    return np.array([(d <= t).mean() for t in tols])


def macro_acceptance(per_person: Sequence[np.ndarray], tols: Iterable[float]) -> np.ndarray:
    """Mean over customers of each customer's own acceptance rate."""
    tols = list(tols)
    return np.array([np.mean([(d <= t).mean() for d in per_person]) for t in tols])


def pin_guess_probability(tries: int = 3, digits: int = 4, exclude_weak: bool = True) -> float:
    """Chance that a random guesser hits the PIN within ``tries`` attempts.

    Assumes the customer's PIN is uniformly random among the allowed PINs (the
    weak-PIN blocklist removes the most predictable ones). Real customers choose
    less uniformly than that, so treat this as optimistic for the bank.
    """
    n = 10 ** digits
    if exclude_weak:
        n -= sum(1 for p in crypto.WEAK_PINS if len(p) == digits)
        n -= sum(1 for i in range(10 ** digits)
                 if crypto._is_run(f"{i:0{digits}d}") and f"{i:0{digits}d}" not in crypto.WEAK_PINS)
    return min(1.0, tries / n)


def wilson(k: int, n: int, z: float = 1.96):
    """95% Wilson confidence interval for a proportion."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))
