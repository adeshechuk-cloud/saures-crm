"""DD-53 design rehearsal only. No CRM access, production samples or model evaluation."""
import hashlib
import json
from random import Random

CLASSES = ("Contact", "Company", "Lead", "Deal")
PROFILES = (600, 2100)
SEED = 22253
SUFFIXES = ("A", "-1", "01", "I")


def pairs(negatives):
    """One independent synthetic family per pair, one shared signal per family."""
    if negatives not in PROFILES:
        raise ValueError("Unknown DD-53 profile")
    rng = Random(SEED)
    family = 0
    for split, true, hard in (("train", 625, 625), ("calibration", 625, 625), ("holdout", 300, negatives)):
        for kind, signal in zip(CLASSES, ("switchboard", "domain", "buyer", "account")):
            labels = [True] * true + [False] * hard
            rng.shuffle(labels)
            for duplicate in labels:
                family += 1
                # Ground truth and partition keys are metadata, never model features.
                token = f"demo-{rng.getrandbits(64):016x}"
                suffix, other = rng.sample(SUFFIXES, 2)
                # Both matching and differing titles must occur in each class.
                same_title = rng.random() < (0.8 if duplicate else 0.2)
                variant = (suffix if same_title else other).casefold()
                yield (split, kind, family, duplicate,
                       {signal: token, "title": token.upper() + " " + suffix},
                       {signal: token, "title": token + " " + variant})


def plan(negatives):
    digest = hashlib.sha256()
    counts = {}
    for row in pairs(negatives):
        digest.update((json.dumps(row, sort_keys=True) + "\n").encode())
        split, kind, _, label = row[:4]
        counts.setdefault(split, {}).setdefault(kind, {"true": 0, "hard": 0})["true" if label else "hard"] += 1
    return dict(seed=SEED, counts=counts, sha256=digest.hexdigest(),
                zero_error_upper_95=1 - 0.05 ** (1 / negatives))


if __name__ == "__main__":
    print(json.dumps([plan(n) for n in PROFILES], indent=2))
