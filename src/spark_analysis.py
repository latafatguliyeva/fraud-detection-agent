#!/usr/bin/env python3
"""INFT 4836 Group 8 — PaySim unusual activity, local Apache Spark.

Runs on this machine. It is not a Dataiku job.

  data/raw/paysim.csv  ->  data/output/results.json
                           data/output/flagged_sample.csv
                           data/output/sample_pool.csv   (rows the chat draws its random samples from)

Rules 1-3 (set before looking at the isFraud column):
  large amount        amount > 99th percentile inside the same transaction type (measured on training days)
  burst               3 or more transactions into the same customer account in the same hour
  frequent transfer   5 or more TRANSFER rows into the same customer account on the same day
Rules 4-5 (found by comparing fraud and normal rows on the training days):
  account drain       a TRANSFER or CASH_OUT leaves the sender at most 0.5% of the balance
  pass-through        a TRANSFER and a CASH_OUT of the same amount in the same hour
The fraud engine alerts on Rule 4 or Rule 5. Its scores are reported on the test days.
Train / test split: odd simulated days train, even days test (see paysim_analyst.rules.is_test_day).

The frequency rules watch receivers: almost every PaySim sender appears only once, so a sender
rule cannot fire. Merchant receivers (M...) are skipped.
Rows that match are potentially unusual. They are not confirmed fraud.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib" / "python"))

from paysim_analyst.assemble import build_payload, write, write_pool  # noqa: E402
from paysim_analyst.rules import (DRAIN_LEFT_MAX, DRAIN_TYPES, OUT_TYPES,  # noqa: E402
                                  BURST_MIN, PERCENTILE, PUBLISHED_ROWS, SAMPLE_POOL_PLAIN,
                                  TRANSFER_DAY_MIN, TYPES)

DATA = ROOT / "data" / "raw" / "paysim.csv"
OUT = ROOT / "data" / "output" / "results.json"


def ensure_java():
    home = os.environ.get("JAVA_HOME", "")
    java = Path(home) / "bin" / "java" if home else None
    if not java or not java.exists():
        brew_homes = [
            Path("/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"),
            Path("/usr/local/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"),
        ]
        found = sorted((ROOT / ".tools").glob("*/Contents/Home"))
        found.extend(path for path in brew_homes if (path / "bin" / "java").exists())
        if not found:
            raise SystemExit(
                "Java 17 was not found. Install a JDK, set JAVA_HOME, and run this script again "
                "from the project folder. The desk itself does not need Java."
            )
        os.environ["JAVA_HOME"] = str(found[0])
        java = found[0] / "bin" / "java"
    os.environ["PATH"] = str(java.parent) + os.pathsep + os.environ.get("PATH", "")
    os.environ["SPARK_LOCAL_IP"] = "127.0.0.1"
    proc = subprocess.run([str(java), "-version"], capture_output=True, text=True)
    return (proc.stderr or proc.stdout or "").splitlines()[0].strip()


def driver_memory():
    try:
        raw = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
        gb = int(raw) / (1024 ** 3)
    except Exception:
        gb = 8
    if gb >= 16:
        return "4g"
    if gb >= 12:
        return "3g"
    return "2g"


def session(memory):
    from pyspark.sql import SparkSession
    warehouse = ROOT / "data" / "spark-warehouse"
    local = ROOT / "data" / "spark-tmp"
    warehouse.mkdir(parents=True, exist_ok=True)
    local.mkdir(parents=True, exist_ok=True)
    spark = (SparkSession.builder
             .appName("INFT4836-Group8-PaySim")
             .master("local[*]")
             .config("spark.driver.memory", memory)
             .config("spark.driver.maxResultSize", "1g")
             .config("spark.sql.shuffle.partitions", "8")
             .config("spark.ui.enabled", "false")
             .config("spark.sql.warehouse.dir", str(warehouse))
             .config("spark.local.dir", str(local))
             .getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    return spark


def read_raw(spark):
    from pyspark.sql.types import DoubleType, IntegerType, StringType, StructField, StructType
    if not DATA.exists() or DATA.stat().st_size < 50_000_000:
        raise SystemExit(f"Expected the full PaySim CSV at {DATA} (about 494 MB).")
    header = DATA.open("r", encoding="utf-8", errors="replace").readline()
    if "type" not in header or "amount" not in header:
        raise SystemExit(f"Unexpected header: {header[:180]!r}")
    schema = StructType([
        StructField("step", IntegerType()),
        StructField("type", StringType()),
        StructField("amount", DoubleType()),
        StructField("nameOrig", StringType()),
        StructField("oldbalanceOrg", DoubleType()),
        StructField("newbalanceOrig", DoubleType()),
        StructField("nameDest", StringType()),
        StructField("oldbalanceDest", DoubleType()),
        StructField("newbalanceDest", DoubleType()),
        StructField("isFraud", IntegerType()),
        StructField("isFlaggedFraud", IntegerType()),
    ])
    frame = spark.read.csv(str(DATA), header=True, schema=schema, mode="PERMISSIVE")
    for name in frame.columns:
        if name != name.strip():
            frame = frame.withColumnRenamed(name, name.strip())
    return frame


def clean(frame):
    """Each step drops one kind of bad row and records how many it dropped (shown in the desk)."""
    from pyspark.sql import functions as F
    from pyspark import StorageLevel
    partitions = frame.rdd.getNumPartitions()
    for col in ("type", "nameOrig", "nameDest"):
        frame = frame.withColumn(col, F.upper(F.trim(F.col(col))) if col == "type" else F.trim(F.col(col)))
        frame = frame.withColumn(col, F.when(F.col(col) == "", None).otherwise(F.col(col)))
    frame = frame.persist(StorageLevel.MEMORY_AND_DISK)
    n_raw = frame.count()
    missing = F.col("nameOrig").isNull() | F.col("nameDest").isNull()
    n_missing = frame.filter(missing).count()
    frame = frame.filter(~missing)
    bad_step = F.col("step").isNull() | ~F.col("step").between(1, 744)
    n_step = frame.filter(bad_step).count()
    frame = frame.filter(~bad_step)
    bad_type = F.col("type").isNull() | ~F.col("type").isin(TYPES)
    n_type = frame.filter(bad_type).count()
    frame = frame.filter(~bad_type)
    bad_amt = F.col("amount").isNull() | (F.col("amount") <= 0)
    n_amt = frame.filter(bad_amt).count()
    frame = frame.filter(~bad_amt)
    before = frame.count()
    frame = frame.dropDuplicates()
    frame = frame.withColumn("isFraud", F.coalesce(F.col("isFraud"), F.lit(0)))
    frame = frame.withColumn("isFlaggedFraud", F.coalesce(F.col("isFlaggedFraud"), F.lit(0)))
    frame = frame.withColumn("day", ((F.col("step") - 1) / 24).cast("int") + 1)
    frame = frame.withColumn("hour", ((F.col("step") - 1) % 24).cast("int"))
    frame = frame.withColumn("test", F.col("day") % 2 == 0)        # same split as rules.is_test_day
    frame = frame.persist(StorageLevel.MEMORY_AND_DISK)
    kept = frame.count()
    cleaning = {
        "raw": n_raw, "missing_account": n_missing, "bad_step": n_step, "bad_type": n_type,
        "non_positive_amount": n_amt, "duplicates": before - kept, "kept": kept,
        "partitions": partitions, "cores": frame.sparkSession.sparkContext.defaultParallelism,
    }
    return frame, cleaning

# Rule columns, in rule order. Rules 1-3 were fixed before looking at isFraud; 4-5 come from observing fraud.
RULE_COLS = [("large_amount", "rule_large"), ("burst", "rule_burst"), ("frequent_transfer", "rule_frequent"),
             ("account_drain", "rule_drain"), ("pass_through", "rule_pass")]
OBSERVED = ["account_drain", "pass_through"]


def observe(flagged):
    """For each observed rule: share of fraud rows and of normal rows that match it, on the training days only."""
    from pyspark.sql import functions as F
    train = flagged.filter(~F.col("test"))
    fraud = F.col("isFraud") == 1
    yes = lambda cond: F.sum(F.when(cond, 1).otherwise(0))  # noqa: E731
    col = dict(RULE_COLS)
    row = train.agg(yes(fraud).alias("fraud"), yes(~fraud).alias("normal"),
                    *[yes(F.col(col[r]) & fraud).alias(f"{r}_f") for r in OBSERVED],
                    *[yes(F.col(col[r]) & ~fraud).alias(f"{r}_n") for r in OBSERVED]).collect()[0]
    return {"split": "train", "fraud_rows": row["fraud"], "normal_rows": row["normal"],
            "rules": [{"id": r, "fraud_share": row[f"{r}_f"] / max(row["fraud"], 1),
                       "normal_share": row[f"{r}_n"] / max(row["normal"], 1)} for r in OBSERVED]}


def analyse(frame):
    from pyspark.sql import functions as F
    from pyspark import StorageLevel
    stats = frame.groupBy("type").agg(
        F.count("*").alias("count"),
        F.sum("amount").alias("amount"),
        F.avg("amount").alias("avg"),
        F.min("amount").alias("min"),
        F.max("amount").alias("max"),
        F.stddev("amount").alias("stddev"),
        F.expr(f"percentile(amount, array(0.5, 0.95, {PERCENTILE}))").alias("pct"),
    )
    type_rows = stats.collect()
    # Rule 1's limit per type is measured on the training days only, so the test days are never looked at.
    train_p99 = (frame.filter(~F.col("test")).groupBy("type")
                 .agg(F.expr(f"percentile(amount, {PERCENTILE})").alias("p99")).collect())
    p99_by_type = {rec["type"]: float(rec["p99"] or 0) for rec in train_p99}
    bounds = frame.sparkSession.createDataFrame(
        [(key, float(value)) for key, value in p99_by_type.items()], ["type", "p99"])

    customer_dest = F.col("nameDest").startswith("C")
    per_hour = (frame.filter(customer_dest)
                .groupBy("nameDest", "step").agg(F.count("*").alias("n_in_hour")))
    per_day = (frame.filter(customer_dest & (F.col("type") == "TRANSFER"))
               .groupBy("nameDest", "day")
               .agg(F.count("*").alias("transfers_in_day")))
    flagged = (frame.join(F.broadcast(bounds), "type", "left")
               .join(per_hour, ["nameDest", "step"], "left")
               .join(per_day, ["nameDest", "day"], "left"))
    flagged = flagged.withColumn("rule_large", F.coalesce(F.col("amount") > F.col("p99"), F.lit(False)))
    flagged = flagged.withColumn("rule_burst", F.coalesce(F.col("n_in_hour"), F.lit(0)) >= F.lit(BURST_MIN))
    flagged = flagged.withColumn(
        "rule_frequent",
        (F.col("type") == "TRANSFER") & (F.coalesce(F.col("transfers_in_day"), F.lit(0)) >= F.lit(TRANSFER_DAY_MIN)))
    flagged = flagged.withColumn(
        "rule_drain",
        F.col("type").isin(DRAIN_TYPES) & (F.col("oldbalanceOrg") > 0)
        & ((F.col("oldbalanceOrg") - F.col("amount")) >= F.lit(-0.01))
        & ((F.col("oldbalanceOrg") - F.col("amount")) <= F.lit(DRAIN_LEFT_MAX) * F.col("oldbalanceOrg")))
    out_leg = F.col("type").isin(OUT_TYPES)
    pairs = (frame.filter(F.col("type") == "TRANSFER").select("step", "amount").distinct()
             .join(frame.filter(F.col("type") == "CASH_OUT").select("step", "amount").distinct(), ["step", "amount"])
             .withColumn("has_pair", F.lit(True)))
    flagged = flagged.join(pairs, ["step", "amount"], "left")
    flagged = flagged.withColumn("rule_pass", out_leg & F.coalesce(F.col("has_pair"), F.lit(False)))
    flagged = flagged.withColumn("blind", F.col("rule_large") | F.col("rule_burst") | F.col("rule_frequent"))
    any_rule = F.lit(False)
    for _rid, column in RULE_COLS:
        any_rule = any_rule | F.col(column)
    flagged = flagged.withColumn("is_unusual", any_rule)
    # The fraud engine: one route per transaction, first matching step decides.
    flagged = flagged.withColumn(
        "route",
        F.when(~F.col("type").isin(OUT_TYPES), F.lit("cleared_type"))
         .when(F.col("rule_drain"), F.lit("alert_drain"))
         .when(F.col("rule_pass"), F.lit("alert_pass"))
         .otherwise(F.lit("cleared_checks")))
    flagged = flagged.withColumn("engine_alert", F.col("route").startswith("alert"))
    flagged = flagged.persist(StorageLevel.MEMORY_AND_DISK)
    if flagged.count() != frame.count():
        raise SystemExit("A join changed the row count. Stopped before writing results.")
    observations = observe(flagged)

    out_types = ["CASH_OUT", "PAYMENT", "TRANSFER", "DEBIT"]
    ledger = (
        (F.col("type").isin(out_types) & (F.col("oldbalanceOrg") > 0)
         & (F.abs(F.col("newbalanceOrig") - (F.col("oldbalanceOrg") - F.col("amount"))) > 1))
        | ((F.col("type") == "CASH_IN") & (F.col("oldbalanceOrg") > 0)
           & (F.abs(F.col("newbalanceOrig") - (F.col("oldbalanceOrg") + F.col("amount"))) > 1))
    )
    yes = lambda cond: F.sum(F.when(cond, 1).otherwise(0))  # noqa: E731
    fraud = F.col("isFraud") == 1
    totals = flagged.agg(
        F.count("*").alias("n"),
        F.sum("amount").alias("amount"),
        yes(F.col("is_unusual")).alias("unusual_n"),
        F.sum(F.when(F.col("is_unusual"), F.col("amount")).otherwise(0)).alias("unusual_amount"),
        F.countDistinct("nameOrig").alias("origins"),
        F.countDistinct("nameDest").alias("destinations"),
        F.countDistinct(F.when(F.col("is_unusual"), F.col("nameDest"))).alias("unusual_receivers"),
        yes(fraud).alias("fraud_n"),
        yes(F.col("is_unusual") & fraud).alias("overlap"),
        yes(F.col("isFlaggedFraud") == 1).alias("sim_flag"),
        yes(ledger).alias("ledger_breaks"),
        yes(F.col("rule_large")).alias("large_n"),
        F.sum(F.when(F.col("rule_large"), F.col("amount")).otherwise(0)).alias("large_amount"),
        F.countDistinct(F.when(F.col("rule_large"), F.col("nameOrig"))).alias("large_accounts"),
        yes(F.col("rule_large") & fraud).alias("large_overlap"),
        yes(F.col("rule_burst")).alias("burst_n"),
        F.sum(F.when(F.col("rule_burst"), F.col("amount")).otherwise(0)).alias("burst_amount"),
        F.countDistinct(F.when(F.col("rule_burst"), F.col("nameDest"))).alias("burst_accounts"),
        yes(F.col("rule_burst") & fraud).alias("burst_overlap"),
        yes(F.col("rule_frequent")).alias("freq_n"),
        F.sum(F.when(F.col("rule_frequent"), F.col("amount")).otherwise(0)).alias("freq_amount"),
        F.countDistinct(F.when(F.col("rule_frequent"), F.col("nameDest"))).alias("freq_accounts"),
        yes(F.col("rule_frequent") & fraud).alias("freq_overlap"),
        yes(F.col("rule_drain")).alias("drain_n"),
        F.sum(F.when(F.col("rule_drain"), F.col("amount")).otherwise(0)).alias("drain_amount"),
        F.countDistinct(F.when(F.col("rule_drain"), F.col("nameOrig"))).alias("drain_accounts"),
        yes(F.col("rule_drain") & fraud).alias("drain_overlap"),
        *[agg for rid, column in RULE_COLS[4:] for agg in (
            yes(F.col(column)).alias(f"{rid}_n"),
            F.sum(F.when(F.col(column), F.col("amount")).otherwise(0)).alias(f"{rid}_amount"),
            F.countDistinct(F.when(F.col(column), F.col("nameOrig"))).alias(f"{rid}_accounts"),
            yes(F.col(column) & fraud).alias(f"{rid}_overlap"))],
        yes(F.col("blind")).alias("blind_n"),
        yes(F.col("blind") & fraud).alias("blind_overlap"),
    ).collect()[0]
    senders_once = (frame.groupBy("nameOrig").count().filter(F.col("count") == 1).count())

    per_type = flagged.groupBy("type").agg(
        yes(F.col("is_unusual")).alias("unusual"),
        yes(F.col("rule_large")).alias("large"),
        yes(F.col("rule_burst")).alias("burst"),
        yes(F.col("rule_frequent")).alias("frequent"),
        yes(F.col("rule_drain")).alias("drain"),
        yes(F.col("rule_pass")).alias("pass_through"),
        yes(fraud).alias("fraud"),
        yes(F.col("blind") & fraud).alias("overlap_blind"),
        yes(F.col("is_unusual") & fraud).alias("overlap"),
    ).collect()
    extra = {rec["type"]: rec for rec in per_type}
    by_type = []
    for rec in type_rows:
        pct = list(rec["pct"] or [0, 0, 0])
        more = extra.get(rec["type"])
        by_type.append({
            "type": rec["type"], "count": rec["count"], "amount": rec["amount"], "avg": rec["avg"],
            "min": rec["min"], "max": rec["max"], "stddev": rec["stddev"] or 0,
            "median": pct[0], "p95": pct[1], "p99": pct[2],
            **{key: (more[key] if more else 0) for key in ("unusual", "large", "burst", "frequent", "drain", "pass_through",
                                                              "fraud", "overlap",
                                                              "overlap_blind")},
        })

    daily_rows = flagged.groupBy("day").agg(
        F.count("*").alias("count"), F.sum("amount").alias("amount"), yes(F.col("is_unusual")).alias("unusual")
    ).collect()
    by_day = {int(rec["day"]): rec for rec in daily_rows}
    max_day = max(by_day) if by_day else 1
    daily = [{"day": day,
              "count": int(by_day[day]["count"]) if day in by_day else 0,
              "amount": float(by_day[day]["amount"] or 0) if day in by_day else 0,
              "unusual": int(by_day[day]["unusual"]) if day in by_day else 0}
             for day in range(1, max_day + 1)]
    hour_rows = flagged.groupBy("hour").agg(
        F.count("*").alias("count"), yes(F.col("is_unusual")).alias("unusual")).collect()
    by_hour = {int(rec["hour"]): rec for rec in hour_rows}
    hourly = [{"hour": hour,
               "count": int(by_hour[hour]["count"]) if hour in by_hour else 0,
               "unusual": int(by_hour[hour]["unusual"]) if hour in by_hour else 0}
              for hour in range(24)]

    amt = F.col("amount")
    bucket = (F.when(amt < 100, 0).when(amt < 1_000, 1).when(amt < 10_000, 2).when(amt < 100_000, 3)
              .when(amt < 1_000_000, 4).when(amt < 10_000_000, 5).otherwise(6))
    labels = ["under 100", "100 – 1k", "1k – 10k", "10k – 100k", "100k – 1M", "1M – 10M", "10M and over"]
    hist_rows = flagged.withColumn("bucket", bucket).groupBy("bucket").agg(
        F.count("*").alias("count"), yes(F.col("is_unusual")).alias("unusual")).collect()
    hist_map = {int(rec["bucket"]): rec for rec in hist_rows}
    histogram = [{"label": labels[i],
                  "count": int(hist_map[i]["count"]) if i in hist_map else 0,
                  "unusual": int(hist_map[i]["unusual"]) if i in hist_map else 0}
                 for i in range(7)]

    def top(frame_in, key, limit, with_unusual=False):
        agg = [F.count("*").alias("txns"), F.sum("amount").alias("amount")]
        if with_unusual:
            agg.append(yes(F.col("is_unusual")).alias("unusual"))
        recs = frame_in.groupBy(key).agg(*agg).orderBy(F.desc("txns"), F.desc("amount")).limit(limit).collect()
        rows_out = []
        for rec in recs:
            item = {"account": rec[key], "txns": rec["txns"], "amount": rec["amount"]}
            if with_unusual:
                item["unusual"] = rec["unusual"]
            rows_out.append(item)
        return rows_out

    cols = ["step", "day", "hour", "type", "amount", "nameOrig", "nameDest", "oldbalanceOrg",
            "newbalanceOrig", "n_in_hour", "transfers_in_day", "rule_large", "rule_burst", "rule_frequent", "rule_drain", "rule_pass", "isFraud", "test"]
    large = flagged.filter("rule_large").orderBy(F.desc("amount")).limit(200).select(*cols)
    burst = (flagged.filter("rule_burst AND NOT rule_large")
             .orderBy(F.desc("n_in_hour"), F.desc("amount")).limit(80).select(*cols))
    freq = (flagged.filter("rule_frequent AND NOT rule_large")
            .orderBy(F.desc("transfers_in_day"), F.desc("amount")).limit(80).select(*cols))
    drains = (flagged.filter("rule_drain AND NOT blind")
              .orderBy(F.rand(4836)).limit(60).select(*cols))
    observed = (flagged.filter("rule_pass AND NOT blind AND NOT rule_drain")
                .orderBy(F.rand(4836)).limit(60).select(*cols))
    caught = (flagged.filter("is_unusual AND isFraud = 1")
              .orderBy(F.rand(4836)).limit(80).select(*cols))
    sample = large.unionByName(burst).unionByName(freq).unionByName(drains).unionByName(observed).unionByName(caught).dropDuplicates(
        ["nameOrig", "nameDest", "step", "type", "amount"]).collect()
    flagged_rows = []
    for rec in sample:
        rules = [rid for rid, column in RULE_COLS if rec[column]]
        flagged_rows.append({
            "step": rec["step"], "day": rec["day"], "hour": rec["hour"], "type": rec["type"],
            "amount": rec["amount"], "nameOrig": rec["nameOrig"], "nameDest": rec["nameDest"],
            "oldbalanceOrg": rec["oldbalanceOrg"], "newbalanceOrig": rec["newbalanceOrig"],
            "nInHour": rec["n_in_hour"] or 0, "transfersInDay": rec["transfers_in_day"] or 0,
            "rules": rules, "datasetFraudLabel": rec["isFraud"] or 0,
        })

    # Which combination of rules fired, and how many of those rows carry the isFraud label.
    mix = flagged.groupBy("test", *[column for _rid, column in RULE_COLS]).agg(
        F.count("*").alias("rows"), yes(fraud).alias("fraud")).collect()
    rule_mix = [{**{rid: bool(r[column]) for rid, column in RULE_COLS},
                 "test": bool(r["test"]), "rows": r["rows"], "fraud": r["fraud"]} for r in mix]

    # What labeled fraud looks like, to explain the rows the rules miss (computed after the rules were fixed).
    drain = (F.col("oldbalanceOrg") > 0) & (F.abs(F.col("amount") - F.col("oldbalanceOrg")) <= 0.01)
    missed_cond = fraud & ~F.col("blind")          # missed by Rules 1-3, the label-blind rules
    prof = flagged.agg(
        yes(fraud & drain).alias("drain_fraud"),
        yes(~fraud & drain).alias("drain_plain"),
        yes(missed_cond).alias("missed"),
        yes(missed_cond & drain).alias("missed_drain"),
        yes(missed_cond & (F.coalesce(F.col("n_in_hour"), F.lit(0)) <= 1)).alias("missed_single"),
        F.expr("percentile_approx(CASE WHEN isFraud = 1 THEN amount END, 0.5)").alias("fraud_median"),
        yes(fraud & ~F.col("is_unusual")).alias("missed_all"),
        F.expr("percentile_approx(CASE WHEN isFraud = 1 AND NOT blind THEN amount END, 0.5)").alias("missed_median"),
    ).collect()[0]
    fraud_profile = {key: prof[key] for key in prof.asDict()}

    # Engine result: rows and isFraud rows per route, and real examples of its mistakes.
    # "routes" covers every day; "by_split" separates the training days from the test days the scores come from.
    route_rows = flagged.groupBy("test", "route").agg(F.count("*").alias("rows"), yes(fraud).alias("fraud")).collect()
    engine = {"routes": {}, "by_split": {"train": {}, "test": {}}}
    for r in route_rows:
        part = engine["by_split"]["test" if r["test"] else "train"]
        part[r["route"]] = {"rows": r["rows"], "fraud": r["fraud"]}
        total = engine["routes"].setdefault(r["route"], {"rows": 0, "fraud": 0})
        total["rows"] += r["rows"]
        total["fraud"] += r["fraud"]

    def examples(cond, limit):
        recs = flagged.filter(cond).orderBy(F.rand(4836)).limit(limit).select(*cols, "route").collect()
        return [{
            "step": r["step"], "day": r["day"], "hour": r["hour"], "type": r["type"], "amount": r["amount"],
            "nameOrig": r["nameOrig"], "nameDest": r["nameDest"], "oldbalanceOrg": r["oldbalanceOrg"],
            "newbalanceOrig": r["newbalanceOrig"], "nInHour": r["n_in_hour"] or 0,
            "transfersInDay": r["transfers_in_day"] or 0, "rules": [rid for rid, column in RULE_COLS if r[column]],
            "datasetFraudLabel": r["isFraud"], "route": r["route"],
        } for r in recs]
    on_test = F.col("test")                         # the mistakes shown are the ones behind the test scores
    engine["missed"] = examples(on_test & fraud & ~F.col("engine_alert"), 60)
    engine["false_alarms"] = examples(on_test & ~fraud & F.col("engine_alert"), 60)
    engine["caught"] = examples(on_test & fraud & F.col("engine_alert"), 30)
    miss_rows = (flagged.filter(missed_cond).orderBy(F.rand(4836)).limit(60)
                 .select(*cols, "p99").collect())
    missed_rows = [{
        "step": r["step"], "day": r["day"], "hour": r["hour"], "type": r["type"], "amount": r["amount"],
        "nameOrig": r["nameOrig"], "nameDest": r["nameDest"], "oldbalanceOrg": r["oldbalanceOrg"],
        "newbalanceOrig": r["newbalanceOrig"], "nInHour": r["n_in_hour"] or 0,
        "transfersInDay": r["transfers_in_day"] or 0, "rules": [rid for rid, column in RULE_COLS if r[column]],
        "datasetFraudLabel": 1,
    } for r in miss_rows]

    # Pool for the chat's random samples: every isFraud row plus a uniform random share of the rest.
    plain_n = max(int(totals["n"]) - int(totals["fraud_n"]), 1)
    pool_cols = ["step", "day", "hour", "type", "amount", "rule_large", "rule_burst", "rule_frequent", "rule_drain",
                 "rule_pass", "route", "isFraud"]
    pool = (flagged.filter(fraud).select(*pool_cols)
            .unionByName(flagged.filter(~fraud).sample(fraction=min(1.0, SAMPLE_POOL_PLAIN * 1.1 / plain_n),
                                                       seed=4836).limit(SAMPLE_POOL_PLAIN).select(*pool_cols))
            .collect())
    pool_rows = [rec.asDict() for rec in pool]

    extremes = flagged.agg(
        F.max("n_in_hour").alias("max_hour"),
        F.max("transfers_in_day").alias("max_day"),
    ).collect()[0]
    peak = max(hourly, key=lambda row: row["count"]) if hourly else {"hour": 0, "count": 0}
    quiet = min(hourly, key=lambda row: row["count"]) if hourly else {"hour": 0, "count": 0}
    peak_day = max(daily, key=lambda row: row["count"]) if daily else {"day": 1, "count": 0}
    top_count = max(by_type, key=lambda row: row["count"])["type"] if by_type else ""
    top_amount = max(by_type, key=lambda row: row["amount"])["type"] if by_type else ""
    dests = top(flagged, "nameDest", 8)
    merchants = sum(1 for row in dests[:5] if str(row["account"]).startswith("M"))
    k = totals
    return {
        "kpis": {
            "transactions": k["n"], "amount": k["amount"], "unusual_txns": k["unusual_n"],
            "unusual_amount": k["unusual_amount"], "origins": k["origins"], "destinations": k["destinations"],
            "unusual_receivers": k["unusual_receivers"], "senders_once": senders_once,
            "dataset_fraud_rows": k["fraud_n"],
            "label_overlap": k["overlap"], "unusual_blind": k["blind_n"], "label_overlap_blind": k["blind_overlap"], "simulator_flagged": k["sim_flag"], "ledger_breaks": k["ledger_breaks"],
        },
        "signals": {
            "peak_hour": peak["hour"], "peak_hour_count": peak["count"], "quiet_hour": quiet["hour"],
            "peak_day": peak_day["day"], "peak_day_count": peak_day["count"],
            "top_count_type": top_count, "top_amount_type": top_amount,
            "merchant_receivers_in_top5": merchants,
            "max_in_hour": extremes["max_hour"] or 0,
            "max_transfers_day": extremes["max_day"] or 0,
        },
        "by_type": by_type, "daily": daily, "hourly": hourly, "histogram": histogram,
        "rule_stats": {
            "large_amount": {"transactions": k["large_n"], "amount": k["large_amount"],
                             "accounts": k["large_accounts"], "label_overlap": k["large_overlap"]},
            "burst": {"transactions": k["burst_n"], "amount": k["burst_amount"],
                      "accounts": k["burst_accounts"], "label_overlap": k["burst_overlap"]},
            "frequent_transfer": {"transactions": k["freq_n"], "amount": k["freq_amount"],
                                  "accounts": k["freq_accounts"], "label_overlap": k["freq_overlap"]},
            "account_drain": {"transactions": k["drain_n"], "amount": k["drain_amount"],
                              "accounts": k["drain_accounts"], "label_overlap": k["drain_overlap"]},
            **{rid: {"transactions": k[f"{rid}_n"], "amount": k[f"{rid}_amount"], "accounts": k[f"{rid}_accounts"],
                     "label_overlap": k[f"{rid}_overlap"]} for rid, _c in RULE_COLS[4:]},
        },
        "top_destinations": dests,
        "top_customer_receivers": top(flagged.filter(customer_dest), "nameDest", 10, with_unusual=True),
        "top_transfer_receivers": top(flagged.filter(customer_dest & (F.col("type") == "TRANSFER")), "nameDest", 8),
        "flagged": flagged_rows,
        "rule_mix": rule_mix, "fraud_profile": fraud_profile, "missed": missed_rows, "observations": observations, "fraud_engine": engine,
        "p99_by_type": p99_by_type,
        "spark_version": frame.sparkSession.version,
        "pool": pool_rows,
    }


def main():
    started = time.perf_counter()
    java_line = ensure_java()
    print(java_line)
    memory = driver_memory()
    spark = session(memory)
    try:
        raw = read_raw(spark)
        frame, cleaning = clean(raw)
        print(f"Kept {cleaning['kept']:,} of {cleaning['raw']:,} rows.")
        pieces = analyse(frame)
        dropped = cleaning["raw"] - cleaning["kept"]
        partial = cleaning["raw"] != PUBLISHED_ROWS
        note = ("Potentially unusual rows match at least one of five rules (Rules 4-5 come from observing fraud on "
                "the training days). They are not confirmed fraud. The fraud engine is scored on the test days only.")
        if partial:
            note = f"Read {cleaning['raw']:,} rows, not the published {PUBLISHED_ROWS:,}. " + note
        elif dropped:
            note = (f"The full PaySim file was read ({cleaning['raw']:,} rows). "
                    f"Cleaning removed {dropped:,} rows. " + note)
        spark_version = pieces.pop("spark_version")
        pool = pieces.pop("pool")
        payload = build_payload(
            engine="spark", partial=partial, file_bytes=DATA.stat().st_size,
            runtime_sec=time.perf_counter() - started, cleaning=cleaning, note=note,
            spark_version=spark_version, driver_memory=memory, **pieces,
        )
        write(OUT, payload)
        write_pool(OUT.parent / "sample_pool.csv", pool)
        print(f"Wrote {OUT}")
        print(f"Unusual rows: {payload['kpis']['unusual_txns']:,}")
        for rule in payload["rules"]:
            print(f"  {rule['id']}: {rule['transactions']:,}")
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
