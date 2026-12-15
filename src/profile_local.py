#!/usr/bin/env python3
"""Local preview of the PaySim file on this machine.

Reads data/raw/paysim.csv if it is there, otherwise the partial download
data/raw/paysim.csv.part. Writes data/output/results.json in the same shape
the Spark job writes. A partial file is labeled partial and is not described
as the published 6,362,620-row ledger.

Does not replace a finished Spark result unless you pass --force.
"""

import io
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib" / "python"))

from paysim_analyst.assemble import build_payload, write, write_pool  # noqa: E402
from paysim_analyst.rules import (DRAIN_LEFT_MAX, DRAIN_TYPES, OUT_TYPES,  # noqa: E402
                                  BURST_MIN, HIST_EDGES, HIST_LABELS, PERCENTILE,
                                  PUBLISHED_ROWS, SAMPLE_POOL_PLAIN, TRANSFER_DAY_MIN, TYPES, is_test_day)

OUT = ROOT / "data" / "output" / "results.json"
CANDIDATES = [ROOT / "data" / "raw" / "paysim.csv", ROOT / "data" / "raw" / "paysim.csv.part"]


def find_source():
    for path in CANDIDATES:
        if path.exists() and path.stat().st_size > 1000:
            return path
    raise SystemExit("No PaySim file in data/raw/. Expected paysim.csv or paysim.csv.part.")


def load_bytes(path):
    raw = path.read_bytes()
    partial = path.name.endswith(".part") or not raw.endswith(b"\n")
    if not raw.endswith(b"\n"):
        cut = raw.rfind(b"\n")
        if cut <= 0:
            raise SystemExit("The file has no complete row.")
        raw = raw[:cut + 1]
        partial = True
    if path.stat().st_size < 400_000_000:
        partial = True
    frame = pd.read_csv(io.BytesIO(raw))
    frame.columns = [str(c).strip() for c in frame.columns]
    return frame, len(raw), partial


def clean(df):
    work = df.copy()
    n_raw = len(work)
    for col in ("type", "nameOrig", "nameDest"):
        work[col] = work[col].astype("string").str.strip()
        work.loc[work[col].fillna("").eq(""), col] = pd.NA
    work["type"] = work["type"].str.upper()
    for col in ("step", "amount", "oldbalanceOrg", "newbalanceOrig", "isFraud", "isFlaggedFraud"):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")

    missing = work["nameOrig"].isna() | work["nameDest"].isna()
    n_missing = int(missing.sum())
    work = work.loc[~missing]

    bad_step = work["step"].isna() | ~work["step"].between(1, 744)
    n_step = int(bad_step.sum())
    work = work.loc[~bad_step]

    bad_type = work["type"].isna() | ~work["type"].isin(TYPES)
    n_type = int(bad_type.sum())
    work = work.loc[~bad_type]

    bad_amt = work["amount"].isna() | (work["amount"] <= 0)
    n_amt = int(bad_amt.sum())
    work = work.loc[~bad_amt]

    before = len(work)
    work = work.drop_duplicates()
    n_dup = before - len(work)

    work["step"] = work["step"].astype(int)
    work["day"] = (work["step"] - 1) // 24 + 1
    work["hour"] = (work["step"] - 1) % 24
    work["test"] = work["day"].map(is_test_day).astype(bool)
    work["isFraud"] = work["isFraud"].fillna(0).astype(int) if "isFraud" in work.columns else 0
    work["isFlaggedFraud"] = work["isFlaggedFraud"].fillna(0).astype(int) if "isFlaggedFraud" in work.columns else 0
    cleaning = {
        "raw": n_raw, "missing_account": n_missing, "bad_step": n_step, "bad_type": n_type,
        "non_positive_amount": n_amt, "duplicates": n_dup, "kept": len(work),
    }
    return work.reset_index(drop=True), cleaning


def _rules_of(row):
    found = []
    if row.rule_large:
        found.append("large_amount")
    if row.rule_burst:
        found.append("burst")
    if row.rule_frequent:
        found.append("frequent_transfer")
    if row.rule_drain:
        found.append("account_drain")
    if row.rule_pass:
        found.append("pass_through")
    return found


def analyse(df):
    quant = df.groupby("type")["amount"].quantile([0.5, 0.95, PERCENTILE]).unstack().sort_index(axis=1)
    median, p95, p99 = quant.iloc[:, 0], quant.iloc[:, 1], quant.iloc[:, 2]
    stats = df.groupby("type")["amount"].agg(count="size", amount="sum", avg="mean", min="min", max="max", stddev="std")
    # Rule 1's limit per type is measured on the training days only, as in the Spark job.
    p99_map = df.loc[~df["test"]].groupby("type")["amount"].quantile(PERCENTILE).to_dict()
    df = df.copy()
    df["p99"] = df["type"].map(p99_map)
    df["rule_large"] = df["amount"] > df["p99"]
    customer = df["nameDest"].str.startswith("C").fillna(False)
    df["n_in_hour"] = df.loc[customer].groupby(["nameDest", "step"])["amount"].transform("size")
    df["n_in_hour"] = df["n_in_hour"].fillna(0).astype(int)
    df["rule_burst"] = df["n_in_hour"] >= BURST_MIN
    transfers = (df.loc[customer & df["type"].eq("TRANSFER")].groupby(["nameDest", "day"]).size()
                 .rename("transfers_in_day"))
    df = df.join(transfers, on=["nameDest", "day"])
    df["transfers_in_day"] = df["transfers_in_day"].fillna(0).astype(int)
    df["rule_frequent"] = df["type"].eq("TRANSFER") & (df["transfers_in_day"] >= TRANSFER_DAY_MIN)
    left = df["oldbalanceOrg"] - df["amount"]
    df["rule_drain"] = (df["type"].isin(DRAIN_TYPES) & (df["oldbalanceOrg"] > 0)
                        & (left >= -0.01) & (left <= DRAIN_LEFT_MAX * df["oldbalanceOrg"]))
    out_leg = df["type"].isin(OUT_TYPES)
    pairs = (df.loc[df["type"].eq("TRANSFER"), ["step", "amount"]].drop_duplicates()
             .merge(df.loc[df["type"].eq("CASH_OUT"), ["step", "amount"]].drop_duplicates(), on=["step", "amount"]))
    has_pair = pd.MultiIndex.from_frame(df[["step", "amount"]]).isin(pd.MultiIndex.from_frame(pairs))
    df["rule_pass"] = out_leg & pd.Series(has_pair, index=df.index)
    df["blind"] = df["rule_large"] | df["rule_burst"] | df["rule_frequent"]
    df["is_unusual"] = df["blind"] | df["rule_drain"] | df["rule_pass"]
    # The fraud engine, as in the Spark job: one route per transaction, first matching step decides.
    df["route"] = "cleared_checks"
    df.loc[df["rule_pass"], "route"] = "alert_pass"
    df.loc[df["rule_drain"], "route"] = "alert_drain"
    df.loc[~df["type"].isin(OUT_TYPES), "route"] = "cleared_type"

    out_types = {"CASH_OUT", "PAYMENT", "TRANSFER", "DEBIT"}
    ledger = (
        (df["type"].isin(out_types) & (df["oldbalanceOrg"] > 0)
         & ((df["newbalanceOrig"] - (df["oldbalanceOrg"] - df["amount"])).abs() > 1))
        | (df["type"].eq("CASH_IN") & (df["oldbalanceOrg"] > 0)
           & ((df["newbalanceOrig"] - (df["oldbalanceOrg"] + df["amount"])).abs() > 1))
    )

    def rule_block(mask, who="nameDest"):
        part = df.loc[mask]
        return {
            "transactions": int(mask.sum()),
            "amount": float(part["amount"].sum()) if len(part) else 0,
            "accounts": int(part[who].nunique()) if len(part) else 0,
            "label_overlap": int((mask & df["isFraud"].eq(1)).sum()),
        }

    by_type = []
    for name, row in stats.iterrows():
        part = df.loc[df["type"].eq(name)]
        by_type.append({
            "type": name,
            "count": int(row["count"]),
            "amount": float(row["amount"]),
            "avg": float(row["avg"]),
            "min": float(row["min"]),
            "max": float(row["max"]),
            "stddev": float(row["stddev"] or 0),
            "median": float(median.get(name, 0)),
            "p95": float(p95.get(name, 0)),
            "p99": float(p99.get(name, 0)),
            "unusual": int(part["is_unusual"].sum()),
            "large": int(part["rule_large"].sum()),
            "burst": int(part["rule_burst"].sum()),
            "frequent": int(part["rule_frequent"].sum()),
            "drain": int(part["rule_drain"].sum()),
            "pass_through": int(part["rule_pass"].sum()),
            "fraud": int(part["isFraud"].eq(1).sum()),
            "overlap_blind": int((part["blind"] & part["isFraud"].eq(1)).sum()),
            "overlap": int((part["is_unusual"] & part["isFraud"].eq(1)).sum()),
        })

    daily_g = df.groupby("day").agg(count=("amount", "size"), amount=("amount", "sum"), unusual=("is_unusual", "sum"))
    max_day = int(daily_g.index.max()) if len(daily_g) else 1
    daily = []
    for day in range(1, max_day + 1):
        if day in daily_g.index:
            rec = daily_g.loc[day]
            daily.append({"day": day, "count": int(rec["count"]), "amount": float(rec["amount"]), "unusual": int(rec["unusual"])})
        else:
            daily.append({"day": day, "count": 0, "amount": 0, "unusual": 0})

    hour_g = df.groupby("hour").agg(count=("amount", "size"), unusual=("is_unusual", "sum"))
    hourly = []
    for hour in range(24):
        if hour in hour_g.index:
            rec = hour_g.loc[hour]
            hourly.append({"hour": hour, "count": int(rec["count"]), "unusual": int(rec["unusual"])})
        else:
            hourly.append({"hour": hour, "count": 0, "unusual": 0})

    bins = HIST_EDGES + [float("inf")]
    df["bucket"] = pd.cut(df["amount"], bins=bins, labels=HIST_LABELS, right=False)
    hist_g = df.groupby("bucket", observed=False).agg(count=("amount", "size"), unusual=("is_unusual", "sum"))
    histogram = [{"label": label, "count": int(hist_g.loc[label, "count"]) if label in hist_g.index else 0,
                  "unusual": int(hist_g.loc[label, "unusual"]) if label in hist_g.index else 0}
                 for label in HIST_LABELS]

    receivers = (df.loc[customer].groupby("nameDest")
                 .agg(txns=("amount", "size"), amount=("amount", "sum"), unusual=("is_unusual", "sum"))
                 .sort_values(["txns", "amount"], ascending=False).head(10).reset_index())
    dests = (df.groupby("nameDest").agg(txns=("amount", "size"), amount=("amount", "sum"))
             .sort_values("txns", ascending=False).head(8).reset_index())
    transfer_receivers = (df.loc[customer & df["type"].eq("TRANSFER")]
                          .groupby("nameDest").agg(txns=("amount", "size"), amount=("amount", "sum"))
                          .sort_values(["txns", "amount"], ascending=False).head(8).reset_index())

    large = df.loc[df["rule_large"]].nlargest(200, "amount")
    burst = df.loc[df["rule_burst"] & ~df["rule_large"]].sort_values(["n_in_hour", "amount"], ascending=False).head(80)
    frequent = df.loc[df["rule_frequent"] & ~df["rule_large"]].sort_values(["transfers_in_day", "amount"], ascending=False).head(80)
    sample = pd.concat([large, burst, frequent], ignore_index=True)
    sample = sample.drop_duplicates(subset=["nameOrig", "nameDest", "step", "type", "amount"])
    flagged = []
    for rec in sample.itertuples(index=False):
        flagged.append({
            "step": int(rec.step), "day": int(rec.day), "hour": int(rec.hour), "type": rec.type,
            "amount": float(rec.amount), "nameOrig": rec.nameOrig, "nameDest": rec.nameDest,
            "oldbalanceOrg": float(rec.oldbalanceOrg), "newbalanceOrig": float(rec.newbalanceOrig),
            "nInHour": int(rec.n_in_hour), "transfersInDay": int(rec.transfers_in_day),
            "rules": _rules_of(rec), "datasetFraudLabel": int(rec.isFraud),
        })

    peak = max(hourly, key=lambda row: row["count"])
    quiet = min(hourly, key=lambda row: row["count"])
    peak_day = max(daily, key=lambda row: row["count"])
    top_count = max(by_type, key=lambda row: row["count"])["type"]
    top_amount = max(by_type, key=lambda row: row["amount"])["type"]
    top5 = dests.head(5)
    merchants = int(sum(str(a).startswith("M") for a in top5["nameDest"])) if len(top5) else 0

    kpis = {
        "transactions": len(df),
        "amount": float(df["amount"].sum()),
        "unusual_txns": int(df["is_unusual"].sum()),
        "unusual_amount": float(df.loc[df["is_unusual"], "amount"].sum()),
        "origins": int(df["nameOrig"].nunique()),
        "destinations": int(df["nameDest"].nunique()),
        "unusual_receivers": int(df.loc[df["is_unusual"], "nameDest"].nunique()),
        "senders_once": int(df["nameOrig"].value_counts().eq(1).sum()),
        "dataset_fraud_rows": int(df["isFraud"].eq(1).sum()),
        "label_overlap": int((df["is_unusual"] & df["isFraud"].eq(1)).sum()),
        "unusual_blind": int(df["blind"].sum()),
        "label_overlap_blind": int((df["blind"] & df["isFraud"].eq(1)).sum()),
        "simulator_flagged": int(df["isFlaggedFraud"].eq(1).sum()),
        "ledger_breaks": int(ledger.sum()),
    }
    return {
        "kpis": kpis,
        "signals": {
            "peak_hour": peak["hour"], "peak_hour_count": peak["count"], "quiet_hour": quiet["hour"],
            "peak_day": peak_day["day"], "peak_day_count": peak_day["count"],
            "top_count_type": top_count, "top_amount_type": top_amount,
            "merchant_receivers_in_top5": merchants,
            "max_in_hour": int(df["n_in_hour"].max() or 0),
            "max_transfers_day": int(df.loc[df["type"].eq("TRANSFER"), "transfers_in_day"].max() or 0),
        },
        "by_type": by_type, "daily": daily, "hourly": hourly, "histogram": histogram,
        "rule_stats": {
            "large_amount": rule_block(df["rule_large"], "nameOrig"),
            "burst": rule_block(df["rule_burst"]),
            "frequent_transfer": rule_block(df["rule_frequent"]),
            "account_drain": rule_block(df["rule_drain"], "nameOrig"),
            "pass_through": rule_block(df["rule_pass"], "nameOrig"),
        },
        "top_destinations": dests.rename(columns={"nameDest": "account"}).to_dict("records"),
        "top_customer_receivers": receivers.rename(columns={"nameDest": "account"}).to_dict("records"),
        "top_transfer_receivers": transfer_receivers.rename(columns={"nameDest": "account"}).to_dict("records"),
        "pool": _pool(df),
        "rule_mix": [{"test": bool(k[0]), "large_amount": k[1], "burst": k[2], "frequent_transfer": k[3],
                      "account_drain": k[4], "pass_through": k[5], "rows": int(g["n"]), "fraud": int(g["f"])}
                     for k, g in df.assign(n=1, f=df["isFraud"].eq(1).astype(int))
                     .groupby(["test", "rule_large", "rule_burst", "rule_frequent", "rule_drain", "rule_pass"])
                     [["n", "f"]].sum().iterrows()],
        "observations": _observations(df),
        "fraud_engine": _engine(df),
        "flagged": flagged,
        "p99_by_type": {key: float(value) for key, value in p99_map.items()},
    }


def _routes(part):
    g = part.assign(f=part["isFraud"].eq(1).astype(int)).groupby("route")["f"].agg(["size", "sum"])
    return {route: {"rows": int(r["size"]), "fraud": int(r["sum"])} for route, r in g.iterrows()}


def _engine(df):
    return {"routes": _routes(df),
            "by_split": {"train": _routes(df.loc[~df["test"]]), "test": _routes(df.loc[df["test"]])}}


def _observations(df):
    """Share of fraud and of normal rows matching Rules 4-5, on the training days only."""
    train = df.loc[~df["test"]]
    fraud = train["isFraud"].eq(1)
    rules = [("account_drain", "rule_drain"), ("pass_through", "rule_pass")]
    return {"split": "train", "fraud_rows": int(fraud.sum()), "normal_rows": int((~fraud).sum()),
            "rules": [{"id": rid, "fraud_share": float((train[col] & fraud).sum() / max(fraud.sum(), 1)),
                       "normal_share": float((train[col] & ~fraud).sum() / max((~fraud).sum(), 1))}
                      for rid, col in rules]}


def _pool(df):
    cols = ["step", "day", "hour", "type", "amount", "rule_large", "rule_burst", "rule_frequent", "rule_drain", "rule_pass",
            "route", "isFraud"]
    fraud = df.loc[df["isFraud"].eq(1), cols]
    plain = df.loc[~df["isFraud"].eq(1), cols]
    plain = plain.sample(n=min(SAMPLE_POOL_PLAIN, len(plain)), random_state=4836)
    return pd.concat([fraud, plain]).to_dict("records")


def main():
    force = "--force" in sys.argv
    if OUT.exists() and not force:
        import json
        current = json.loads(OUT.read_text(encoding="utf-8"))
        meta = current.get("meta") or {}
        if meta.get("engine") == "spark" and not meta.get("partial"):
            print("A full Spark result is already in data/output/results.json. Pass --force to overwrite it.")
            return
    started = time.perf_counter()
    source = find_source()
    print(f"Reading {source} …")
    frame, nbytes, partial = load_bytes(source)
    print(f"Parsed {len(frame):,} rows ({nbytes / 1e6:.1f} MB on disk).")
    frame, cleaning = clean(frame)
    print(f"Kept {cleaning['kept']:,} rows after cleaning.")
    pieces = analyse(frame)
    pool = pieces.pop("pool")
    dropped = cleaning["raw"] - cleaning["kept"]
    if partial or cleaning["raw"] != PUBLISHED_ROWS:
        note = (f"Local preview of {cleaning['kept']:,} rows from {source.name}. "
                f"The published PaySim file has {PUBLISHED_ROWS:,} rows. "
                "This is not the full ledger. Run src/spark_analysis.py when the full CSV and a JDK are on this machine.")
        partial = True
    elif dropped:
        note = (f"Pandas profile of the full file ({cleaning['raw']:,} rows). "
                f"Cleaning removed {dropped:,} rows. The Spark program is the course job.")
    else:
        note = "Profiled locally with pandas. The Spark program is the full-job path for the course."
    payload = build_payload(
        engine="pandas", partial=partial, file_bytes=source.stat().st_size,
        runtime_sec=time.perf_counter() - started, cleaning=cleaning, note=note, **pieces,
    )
    write(OUT, payload)
    write_pool(OUT.parent / "sample_pool.csv", pool)
    print(f"Wrote {OUT}")
    print(f"Unusual rows: {payload['kpis']['unusual_txns']:,} of {payload['kpis']['transactions']:,}")


if __name__ == "__main__":
    main()
