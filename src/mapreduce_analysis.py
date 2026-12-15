#!/usr/bin/env python3
"""The same analysis as src/spark_analysis.py, written as classic MapReduce jobs, to compare the two.

    data/raw/paysim.csv -> data/mapreduce/<job>/part-*   (every job writes its full output to disk)
                        -> data/output/mapreduce_results.json

MapReduce has no joins or multi-step plans, so the pipeline is a chain of six jobs. Each one reads the previous
job's output from disk, groups it one way, and writes every row back to disk:

    1 clean   drop bad rows, remove exact duplicates            (key: the whole row)
    2 p99     Rule 1's limit per type, on the training days     (key: type)
    3 burst   Rule 2: rows per receiver per hour                 (key: nameDest, step)
    4 daily   Rule 3: transfers per receiver per day             (key: nameDest, day)
    5 pairs   Rule 5: a TRANSFER and a CASH_OUT of one amount    (key: step, amount)
    6 flag    Rules 1-5, the fraud engine, counts by split       (key: rule combination / route)

The jobs use mrjob's local runner: Hadoop's model (input splits, parallel map tasks, sort and shuffle, reduce,
output files) on this machine, without a Hadoop install. The same job files run on a Hadoop cluster with
-r hadoop. At the end the counts are checked against Spark's data/output/results.json.

    .venv/bin/python src/mapreduce_analysis.py            (about 10-20 minutes on the full file)
    .venv/bin/python src/mapreduce_analysis.py --rows 200000   (a quick run on the first rows; no Spark check)
"""

import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib" / "python"
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(ROOT / "src" / "mapreduce"))
os.environ["PAYSIM_LIB"] = str(LIB)

from mr_burst import BurstJob  # noqa: E402
from mr_clean import CleanJob  # noqa: E402
from mr_daily import DailyJob  # noqa: E402
from mr_flag import FlagJob  # noqa: E402
from mr_p99 import P99Job  # noqa: E402
from mr_pairs import PairsJob  # noqa: E402
from paysim_analyst.metrics import engine_scores  # noqa: E402
from paysim_analyst.rules import RULES  # noqa: E402

DATA = ROOT / "data" / "raw" / "paysim.csv"
WORK = ROOT / "data" / "mapreduce"
OUT = ROOT / "data" / "output" / "mapreduce_results.json"
SPARK = ROOT / "data" / "output" / "results.json"
RULE_IDS = [rule["id"] for rule in RULES]

JOBS = [
    ("clean", "Clean", "drop bad rows, remove exact duplicates", CleanJob),
    ("p99", "Rule 1 limits", "99th percentile per type, training days", P99Job),
    ("burst", "Rule 2 counts", "rows per receiver per hour", BurstJob),
    ("daily", "Rule 3 counts", "transfers per receiver per day", DailyJob),
    ("pairs", "Rule 5 pairs", "TRANSFER and CASH_OUT of one amount in one hour", PairsJob),
    ("flag", "Flag and score", "Rules 1-5, fraud engine, counts by split", FlagJob),
]


def parts(folder):
    return sorted(p for p in folder.glob("part-*") if p.is_file())


def size(paths):
    return sum(p.stat().st_size for p in paths)


def run_job(cls, inputs, out_dir, extra=()):
    shutil.rmtree(out_dir, ignore_errors=True)
    args = [str(p) for p in inputs] + ["-r", "local", "--output-dir", str(out_dir), "--no-output",
                                       "--num-cores", str(os.cpu_count() or 4), *extra]
    started = time.perf_counter()
    job = cls(args=args)
    with job.make_runner() as runner:
        runner.run()
        counters = runner.counters()
    return time.perf_counter() - started, counters


def read_lines(folder):
    for path in parts(folder):
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                yield line.rstrip("\n")


def check_against_spark(found):
    """Compare MapReduce's counts with the Spark job's. Every value must match exactly (limits to 1e-6)."""
    if not SPARK.exists():
        return {"available": False}
    spark = json.loads(SPARK.read_text(encoding="utf-8"))
    key = lambda m: tuple([bool(m.get("test"))] + [bool(m.get(r)) for r in RULE_IDS])  # noqa: E731
    spark_mix = {key(m): (m["rows"], m["fraud"]) for m in spark.get("rule_mix") or []}
    mr_mix = {key(m): (m["rows"], m["fraud"]) for m in found["rule_mix"]}
    spark_p99 = (spark.get("thresholds") or {}).get("p99_by_type") or {}
    checks = {
        "cleaning": all(found["cleaning"][k] == (spark.get("cleaning") or {}).get(k)
                        for k in ("raw", "missing_account", "bad_step", "bad_type", "non_positive_amount",
                                  "duplicates", "kept")),
        # results.json rounds the limits to 2 decimals
        "p99": set(spark_p99) == set(found["p99_by_type"])
               and all(abs(round(found["p99_by_type"][t], 2) - spark_p99[t]) < 1e-6 for t in spark_p99),
        "rule_mix": spark_mix == mr_mix,
        "engine": ((spark.get("fraud_engine") or {}).get("by_split") or {}) == found["fraud_engine"]["by_split"],
    }
    return {"available": True, "spark_generated_at": (spark.get("meta") or {}).get("generated_at"),
            "spark_runtime_sec": (spark.get("meta") or {}).get("runtime_sec"),
            **checks, "all": all(checks.values())}


def main():
    rows_limit = int(sys.argv[sys.argv.index("--rows") + 1]) if "--rows" in sys.argv else None
    if not DATA.exists():
        raise SystemExit(f"Expected the PaySim CSV at {DATA}.")
    WORK.mkdir(parents=True, exist_ok=True)
    source = DATA
    if rows_limit:
        source = WORK / "input_head.csv"
        with DATA.open(encoding="utf-8") as src, source.open("w", encoding="utf-8") as dst:
            for i, line in enumerate(src):
                if i > rows_limit:
                    break
                dst.write(line)

    jobs, total_started = [], time.perf_counter()
    previous = [source]
    p99_file = WORK / "p99.tsv"
    counters = {}
    for job_id, name, what, cls in JOBS:
        out_dir = WORK / job_id
        inputs = parts(WORK / "clean") if job_id == "p99" else previous     # p99 is a side branch off job 1
        extra = ["--p99", str(p99_file)] if job_id == "flag" else []        # job 6 gets the limits as side data
        print(f"Job {len(jobs) + 1}/6 · {name} …", flush=True)
        seconds, job_counters = run_job(cls, inputs, out_dir, extra)
        outputs = parts(out_dir)
        jobs.append({"id": job_id, "name": name, "what": what, "seconds": round(seconds, 1),
                     "read_bytes": size(inputs), "written_bytes": size(outputs)})
        print(f"   {seconds:,.1f} s · read {size(inputs) / 1e6:,.0f} MB · wrote {size(outputs) / 1e6:,.0f} MB",
              flush=True)
        for step in job_counters:
            for group, values in step.items():
                for counter, value in values.items():
                    counters.setdefault(group, {})[counter] = counters.get(group, {}).get(counter, 0) + value
        if job_id == "p99":
            with p99_file.open("w", encoding="utf-8") as handle:
                for line in read_lines(out_dir):
                    handle.write(line + "\n")
        elif job_id != "flag":
            previous = outputs
    total = time.perf_counter() - total_started

    clean = counters.get("clean", {})
    cleaning = {k: int(clean.get(k, 0)) for k in ("raw", "missing_account", "bad_step", "bad_type",
                                                  "non_positive_amount", "duplicates")}
    cleaning["kept"] = cleaning["raw"] - sum(v for k, v in cleaning.items() if k != "raw")
    p99 = {}
    for line in read_lines(WORK / "p99"):
        kind, value = line.split("\t")
        p99[kind] = float(value)
    rule_mix, by_split = [], {"train": {}, "test": {}}
    for line in read_lines(WORK / "flag"):
        key, value = line.split("\t")
        rows, fraud = (int(v) for v in value.split(","))
        bits = key.split("|")
        if bits[0] == "mix":
            flags = [b == "1" for b in bits[2:]]
            rule_mix.append({"test": bits[1] == "1", **dict(zip(RULE_IDS, flags)), "rows": rows, "fraud": fraud})
        else:
            by_split["test" if bits[1] == "1" else "train"][bits[2]] = {"rows": rows, "fraud": fraud}
    routes = {}
    for part in by_split.values():
        for route, r in part.items():
            total_r = routes.setdefault(route, {"rows": 0, "fraud": 0})
            total_r["rows"] += r["rows"]
            total_r["fraud"] += r["fraud"]
    found = {"cleaning": cleaning, "p99_by_type": p99, "rule_mix": rule_mix,
             "fraud_engine": {"routes": routes, "by_split": by_split}}
    scores = engine_scores(found)
    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "runner": "mrjob local runner (Hadoop MapReduce model, one machine)",
        "cores": os.cpu_count(),
        "input_rows": cleaning["raw"], "partial": bool(rows_limit),
        "jobs": jobs, "total_seconds": round(total, 1),
        "read_bytes": sum(j["read_bytes"] for j in jobs), "written_bytes": sum(j["written_bytes"] for j in jobs),
        **found,
        "scores": {k: scores[k] for k in ("precision", "recall", "f1", "tp", "fp", "fn")} if scores else None,
        "check": check_against_spark(found) if not rows_limit else {"available": False, "reason": "partial run"},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Wrote {OUT}")
    print(f"MapReduce: {len(jobs)} jobs, {total:,.1f} s, wrote {payload['written_bytes'] / 1e6:,.0f} MB to disk")
    if scores:
        print(f"Engine on test days: precision {scores['precision']:.1%}, recall {scores['recall']:.2%}")
    check = payload["check"]
    if check.get("available"):
        print("Matches Spark:", {k: check[k] for k in ("cleaning", "p99", "rule_mix", "engine", "all")})


if __name__ == "__main__":
    main()
