"""Classification metrics for the rules, scored against the file's isFraud label.

A rule set predicts "fraud" for a row when at least one of its rules fires. Everything is computed from
results["rule_mix"] (Spark's row count and isFraud count for every rule combination), so any subset of rules can
be scored exactly without another Spark run.

For a bank a missed fraud (false negative) costs more than a false alarm (false positive), so besides F1 we report
F2, which weights recall twice as much as precision, and FNR, the share of fraud the rules miss.
"""

MIX_KEY = {"large_amount": "large", "burst": "burst", "frequent_transfer": "frequent", "account_drain": "drain"}

RULE_SETS = [
    ("none", "Flag nothing (baseline)", []),
    ("blind", "Rules 1–3", ["large_amount", "burst", "frequent_transfer"]),
    ("all", "All 4 rules", ["large_amount", "burst", "frequent_transfer", "account_drain"]),
    ("r1", "Rule 1 only", ["large_amount"]),
    ("r4", "Rule 4 only", ["account_drain"]),
]


def _div(a, b):
    return a / b if b else 0.0


def confusion(results, rule_ids):
    """TP/FP/FN/TN and the metrics for the rule set 'at least one of rule_ids fires'."""
    mix = (results or {}).get("rule_mix") or []
    if not mix:
        return None
    keys = [MIX_KEY[r] for r in rule_ids if r in MIX_KEY]
    tp = fp = fn = tn = 0
    for m in mix:
        rows, fraud = int(m["rows"]), int(m["fraud"])
        if any(m.get(k) for k in keys):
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


def all_sets(results):
    return [(key, label, ids, confusion(results, ids)) for key, label, ids in RULE_SETS]
