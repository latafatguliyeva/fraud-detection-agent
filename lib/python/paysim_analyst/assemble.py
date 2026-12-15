"""One results document for both the local preview and the Spark job."""

import csv
import json
from datetime import datetime, timezone

from paysim_analyst.course import COURSE, DATASET, DATASET_URL, TEAM, TERM, UNIVERSITY
from paysim_analyst.rules import BURST_MIN, PERCENTILE, PUBLISHED_ROWS, RULES, SPLIT_TEXT, TRANSFER_DAY_MIN, TYPES


def _num(value, places=2):
    if value is None:
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if number != number:  # NaN
        return 0
    return round(number, places)


def _int(value):
    if value is None:
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if number != number:
        return 0
    return int(round(number))


def build_payload(*, engine, partial, file_bytes, runtime_sec, cleaning, kpis, signals,
                  by_type, daily, hourly, histogram, rule_stats, top_destinations,
                  top_customer_receivers, top_transfer_receivers, flagged, p99_by_type,
                  rule_mix=None, fraud_profile=None, missed=None, observations=None, fraud_engine=None,
                  spark_version=None, driver_memory=None, note=""):
    rank = {name: i for i, name in enumerate(TYPES)}
    types = sorted(by_type, key=lambda row: rank.get(row["type"], 99))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows_raw = _int(cleaning.get("raw"))
    rows_clean = _int(cleaning.get("kept"))
    payload = {
        "meta": {
            "university": UNIVERSITY,
            "course": COURSE,
            "term": TERM,
            "team": TEAM,
            "dataset": DATASET,
            "source": DATASET_URL,
            "local": True,
            "engine": engine,
            "spark_version": spark_version,
            "driver_memory": driver_memory,
            "partitions": _int(cleaning.get("partitions")),
            "cores": _int(cleaning.get("cores")),
            "partial": bool(partial),
            "file_bytes": _int(file_bytes),
            "rows_raw": rows_raw,
            "rows_clean": rows_clean,
            "matches_published_rows": rows_raw == PUBLISHED_ROWS and not partial,
            "published_rows": PUBLISHED_ROWS,
            "runtime_sec": _num(runtime_sec, 1),
            "generated_at": now,
            "note": note,
            "split": SPLIT_TEXT,
        },
        "cleaning": {key: _int(cleaning.get(key)) for key in (
            "raw", "missing_account", "bad_step", "bad_type", "non_positive_amount", "duplicates", "kept")},
        "kpis": {
            "transactions": _int(kpis.get("transactions")),
            "amount": _num(kpis.get("amount")),
            "unusual_txns": _int(kpis.get("unusual_txns")),
            "unusual_amount": _num(kpis.get("unusual_amount")),
            "origins": _int(kpis.get("origins")),
            "destinations": _int(kpis.get("destinations")),
            "unusual_receivers": _int(kpis.get("unusual_receivers")),
            "senders_once": _int(kpis.get("senders_once")),
            "dataset_fraud_rows": _int(kpis.get("dataset_fraud_rows")),
            "label_overlap": _int(kpis.get("label_overlap")),
            "unusual_blind": _int(kpis.get("unusual_blind")),
            "label_overlap_blind": _int(kpis.get("label_overlap_blind")),
            "simulator_flagged": _int(kpis.get("simulator_flagged")),
            "ledger_breaks": _int(kpis.get("ledger_breaks")),
        },
        "signals": {
            "peak_hour": _int(signals.get("peak_hour")),
            "peak_hour_count": _int(signals.get("peak_hour_count")),
            "quiet_hour": _int(signals.get("quiet_hour")),
            "peak_day": _int(signals.get("peak_day")),
            "peak_day_count": _int(signals.get("peak_day_count")),
            "top_count_type": signals.get("top_count_type") or "",
            "top_amount_type": signals.get("top_amount_type") or "",
            "merchant_receivers_in_top5": _int(signals.get("merchant_receivers_in_top5")),
            "max_in_hour": _int(signals.get("max_in_hour")),
            "max_transfers_day": _int(signals.get("max_transfers_day")),
        },
        "thresholds": {
            "percentile": PERCENTILE,
            "burst_min": BURST_MIN,
            "transfers_per_day": TRANSFER_DAY_MIN,
            "p99_by_type": {key: _num(value) for key, value in (p99_by_type or {}).items()},
        },
        "rules": [
            {
                "id": rule["id"],
                "transactions": _int(rule_stats.get(rule["id"], {}).get("transactions")),
                "amount": _num(rule_stats.get(rule["id"], {}).get("amount")),
                "accounts": _int(rule_stats.get(rule["id"], {}).get("accounts")),
                "label_overlap": _int(rule_stats.get(rule["id"], {}).get("label_overlap")),
            }
            for rule in RULES
        ],
        "by_type": [
            {
                "type": row["type"],
                "count": _int(row.get("count")),
                "amount": _num(row.get("amount")),
                "avg": _num(row.get("avg")),
                "min": _num(row.get("min")),
                "max": _num(row.get("max")),
                "stddev": _num(row.get("stddev")),
                "median": _num(row.get("median")),
                "p95": _num(row.get("p95")),
                "p99": _num(row.get("p99")),
                "unusual": _int(row.get("unusual")),
                "large": _int(row.get("large")),
                "burst": _int(row.get("burst")),
                "frequent": _int(row.get("frequent")),
                "drain": _int(row.get("drain")),
                "pass_through": _int(row.get("pass_through")),
                "fraud": _int(row.get("fraud")),
                "overlap": _int(row.get("overlap")),
                "overlap_blind": _int(row.get("overlap_blind")),
            }
            for row in types
        ],
        "daily": [
            {"day": _int(row["day"]), "count": _int(row["count"]), "amount": _num(row["amount"]),
             "unusual": _int(row["unusual"])}
            for row in daily
        ],
        "hourly": [
            {"hour": _int(row["hour"]), "count": _int(row["count"]), "unusual": _int(row["unusual"])}
            for row in hourly
        ],
        "histogram": [
            {"label": row["label"], "count": _int(row["count"]), "unusual": _int(row["unusual"])}
            for row in histogram
        ],
        "top_destinations": [_account(row, unusual=False) for row in top_destinations],
        "top_customer_receivers": [_account(row, unusual=True) for row in top_customer_receivers],
        "top_transfer_receivers": [_account(row, unusual=False) for row in top_transfer_receivers],
        "flagged": [_flag(row) for row in flagged],
        "rule_mix": [
            {**{rule["id"]: bool(row.get(rule["id"])) for rule in RULES},
             "test": bool(row.get("test")), "rows": _int(row["rows"]), "fraud": _int(row["fraud"])}
            for row in rule_mix or []
        ],
        "fraud_profile": {key: _num(value) for key, value in (fraud_profile or {}).items()},
        "missed": [_flag(row) for row in missed or []],
        "observations": observations or {},
        "fraud_engine": {
            "routes": _routes((fraud_engine or {}).get("routes")),
            "by_split": {part: _routes(((fraud_engine or {}).get("by_split") or {}).get(part))
                         for part in ("train", "test")},
            **{part: [dict(_flag(row), route=str(row.get("route") or "")) for row in (fraud_engine or {}).get(part) or []]
               for part in ("missed", "false_alarms", "caught")},
        },
    }
    return payload


def _routes(routes):
    return {key: {"rows": _int(v.get("rows")), "fraud": _int(v.get("fraud"))} for key, v in (routes or {}).items()}


def _account(row, unusual):
    item = {
        "account": str(row.get("account") or ""),
        "txns": _int(row.get("txns")),
        "amount": _num(row.get("amount")),
    }
    if unusual:
        item["unusual"] = _int(row.get("unusual"))
    return item


def _flag(row):
    rules = row.get("rules") or []
    if isinstance(rules, str):
        rules = [part for part in rules.split("|") if part]
    return {
        "step": _int(row.get("step")),
        "day": _int(row.get("day")),
        "hour": _int(row.get("hour")),
        "type": str(row.get("type") or ""),
        "amount": _num(row.get("amount")),
        "nameOrig": str(row.get("nameOrig") or ""),
        "nameDest": str(row.get("nameDest") or ""),
        "oldbalanceOrg": _num(row.get("oldbalanceOrg")),
        "newbalanceOrig": _num(row.get("newbalanceOrig")),
        "nInHour": _int(row.get("nInHour")),
        "transfersInDay": _int(row.get("transfersInDay")),
        "rules": list(rules),
        "datasetFraudLabel": _int(row.get("datasetFraudLabel")),
    }


def write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)
    csv_path = path.parent / "flagged_sample.csv"
    fields = ["step", "day", "hour", "type", "amount", "nameOrig", "nameDest",
              "oldbalanceOrg", "newbalanceOrig", "nInHour", "transfersInDay", "rules", "datasetFraudLabel"]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in payload["flagged"]:
            out = dict(row)
            out["rules"] = "|".join(row["rules"])
            writer.writerow(out)
    return path


POOL_FIELDS = ["step", "day", "hour", "type", "amount", "rule_large", "rule_burst", "rule_frequent", "rule_drain",
               "rule_pass", "route", "isFraud"]


def write_pool(path, rows):
    """Rows the chat draws its random samples from: every isFraud row plus a uniform random share of the rest.
    No account ids are kept."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=POOL_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: (int(value) if isinstance(value, bool) else value) for key, value in row.items()})
    tmp.replace(path)
    return path
