"""Classification metrics for the rules, scored against the file's isFraud label.

A rule set predicts "fraud" for a row when at least one of its rules fires. Everything is computed from
results["rule_mix"] (Spark's row count and isFraud count for every combination of rules, split into training days
and test days), so any subset of rules can be scored exactly without another Spark run.

For a bank a missed fraud (false negative) costs more than a false alarm (false positive), so besides F1 we report
F2, which weights recall twice as much as precision, and FNR, the share of fraud the rules miss.
"""

RULE_SETS = [
    ("none", "Flag nothing (baseline)", []),
    ("blind", "Rules 1–3 (set before looking)", ["large_amount", "burst", "frequent_transfer"]),
    ("r4", "Rule 4 · almost emptied", ["account_drain"]),
    ("r5", "Rule 5 · pass-through", ["pass_through"]),
    ("best", "Rules 4 + 5 (the engine's checks)", ["account_drain", "pass_through"]),
    ("all", "All 5 rules", ["large_amount", "burst", "frequent_transfer", "account_drain", "pass_through"]),
]
BEST = ["account_drain", "pass_through"]


def _div(a, b):
    return a / b if b else 0.0


def confusion(results, rule_ids, split=None):
    """TP/FP/FN/TN and the metrics for the rule set 'at least one of rule_ids fires'.
    split: None = every row, "test" = the even days the scores are reported on, "train" = the odd days the
    rules were checked on."""
    mix = (results or {}).get("rule_mix") or []
    if split:
        mix = [m for m in mix if bool(m.get("test")) == (split == "test")]
    if not mix:
        return None
    tp = fp = fn = tn = 0
    for m in mix:
        rows, fraud = int(m["rows"]), int(m["fraud"])
        if any(m.get(r) for r in rule_ids):
            tp += fraud
            fp += rows - fraud
        else:
            fn += fraud
            tn += rows - fraud
    precision, recall = _div(tp, tp + fp), _div(tp, tp + fn)
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": tp + fp + fn + tn,
        "precision": precision, "recall": recall,
        "accuracy": _div(tp + tn, tp + fp + fn + tn),
        "f1": _div(2 * precision * recall, precision + recall),
        "f2": _div(5 * precision * recall, 4 * precision + recall),
        "fpr": _div(fp, fp + tn), "fnr": _div(fn, fn + tp),
    }


def has_split(results):
    return any(m.get("test") for m in (results or {}).get("rule_mix") or [])


def all_sets(results, split=None):
    return [(key, label, ids, confusion(results, ids, split)) for key, label, ids in RULE_SETS]


def engine_scores(results, split="test"):
    """Final metrics of the fraud engine: one decision per transaction (alert or clear) against isFraud.
    split: "test" (default, the honest score), "train", or None for every day. A results file written before the
    split existed has only the all-days routes; then None is the only answer and "test"/"train" give None."""
    engine = (results or {}).get("fraud_engine") or {}
    routes = engine.get("routes") if split is None else (engine.get("by_split") or {}).get(split)
    routes = routes or {}
    if not routes:
        return None
    tp = fp = fn = tn = 0
    for route, r in routes.items():
        rows, fraud = int(r["rows"]), int(r["fraud"])
        if route.startswith("alert"):
            tp, fp = tp + fraud, fp + rows - fraud
        else:
            fn, tn = fn + fraud, tn + rows - fraud
    precision, recall = _div(tp, tp + fp), _div(tp, tp + fn)
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": tp + fp + fn + tn,
        "precision": precision, "recall": recall,
        "accuracy": _div(tp + tn, tp + fp + fn + tn),
        "f1": _div(2 * precision * recall, precision + recall),
        "f2": _div(5 * precision * recall, 4 * precision + recall),
        "fpr": _div(fp, fp + tn), "fnr": _div(fn, fn + tp),
    }
