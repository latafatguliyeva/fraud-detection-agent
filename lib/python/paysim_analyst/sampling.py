"""Draw a random ledger sample on this machine. The model never sees the rows.

The extractor decides the size; this file clamps it. Rows come from data/output/sample_pool.csv, written by the
Spark job: every isFraud row plus a uniform random sample of the other rows. Drawing from that pool is instant
and is still a uniform random draw from the ledger. No account ids are in the pool.
"""

import random
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
POOL = ROOT / "data" / "output" / "sample_pool.csv"
MAX_SAMPLE = 10_000


def clamp_sample(rows, least, limit=MAX_SAMPLE):
    """Keep a model number inside what this desk will draw. It does not read the user's words."""
    try:
        rows = int(rows)
        least = int(least)
    except (TypeError, ValueError):
        return None
    if rows < 1:
        return None
    rows = min(rows, limit)
    least = -1 if least < 0 else min(least, rows)      # -1: not specified, a plain random draw
    return rows, least


def _fraud_share():
    """isFraud rows / all rows in the cleaned ledger, from the Spark results (0.13% in PaySim)."""
    try:
        import json
        k = json.loads((ROOT / "data" / "output" / "results.json").read_text())["kpis"]
        return k["dataset_fraud_rows"] / k["transactions"]
    except Exception:
        return 0.0


def draw_sample(rows, least, seed=None, all_fraud=False):
    """Returns (table rows, isFraud rows available in the pool). A new random draw each time.
    all_fraud: every isFraud row in the ledger (the pool holds all of them), nothing else."""
    if not POOL.exists():
        return None, 0
    pool = pd.read_csv(POOL)
    rng = random.Random(seed)
    records = pool.to_dict("records")
    fraud = [r for r in records if int(r["isFraud"]) == 1]
    plain = [r for r in records if int(r["isFraud"]) != 1]
    if all_fraud:
        table = list(fraud)
    else:
        if least < 0:                                   # plain random draw: the ledger's own isFraud share
            share = _fraud_share()
            least = sum(1 for _ in range(rows) if rng.random() < share)
        table = rng.sample(fraud, min(least, len(fraud))) + rng.sample(plain, min(rows - least, len(plain)))
    rng.shuffle(table)
    return [{"step": int(r["step"]), "day": int(r["day"]), "hour": int(r["hour"]), "type": str(r["type"]),
             "amount": float(r["amount"]), "rule_large": int(r.get("rule_large", 0) or 0),
             "rule_burst": int(r.get("rule_burst", 0) or 0), "rule_frequent": int(r.get("rule_frequent", 0) or 0),
             "rule_drain": int(r.get("rule_drain", 0) or 0),
             "rule_pass": int(r.get("rule_pass", 0) or 0), "rule_night": int(r.get("rule_night", 0) or 0),
             "rule_max": int(r.get("rule_max", 0) or 0),
             "engine": "alert" if str(r.get("route", "")).startswith("alert") else "clear",
             "isFraud": int(r["isFraud"])} for r in table], len(fraud)
