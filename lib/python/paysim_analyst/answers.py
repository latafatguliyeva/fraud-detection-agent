"""Drafts and figures. Every number in a reply comes from data/output/results.json, never from the model.

Two kinds of draft:
  report draft   a short intro for one report, with figures as [[placeholders]]
  fact draft     the exact figures the user asked for ("average TRANSFER amount"), one placeholder each

The model only sees the drafts with placeholders. Code fills the values after the model has written the sentence.
"""

from paysim_analyst.rules import (BURST_MIN, DRAIN_LEFT_MAX, PERCENTILE, RULES,
                                  TRANSFER_DAY_MIN, TYPES)

ALL = "ALL"


def _n(value):
    return f"{int(value or 0):,}"


def _money(value):
    return f"{float(value or 0):,.2f}"


def _rate(part, whole):
    return f"{part / whole:.2%}" if whole else "0%"


def _types(results):
    return {row["type"]: row for row in (results or {}).get("by_type") or []}


def _rule(results, rule_id, field="transactions"):
    for row in (results or {}).get("rules") or []:
        if row.get("id") == rule_id:
            return row.get(field) or 0
    return 0


def _per_type_list(results, field, fmt):
    return "; ".join(f"{t} {fmt(row.get(field))}" for t, row in _types(results).items())


# ---------------------------------------------------------------------------------------------------------------
# Fact catalog: metric -> (label, report it belongs to, per-type field or None, whole-ledger function)
# A per-type field lets the user ask "for TRANSFER". The whole-ledger function answers for ALL types.
# ---------------------------------------------------------------------------------------------------------------
def _k(key):
    return lambda r: _n((r.get("kpis") or {}).get(key))


def _c(key):
    return lambda r: _n((r.get("cleaning") or {}).get(key))


def _s(key, fmt=str):
    return lambda r: fmt((r.get("signals") or {}).get(key))


def _avg_all(r):
    k = r.get("kpis") or {}
    return _money((k.get("amount") or 0) / k["transactions"]) if k.get("transactions") else "0"


def _removed(r):
    c = r.get("cleaning") or {}
    return _n((c.get("raw") or 0) - (c.get("kept") or 0))


def _hour(value):
    return f"{int(value or 0):02d}:00"


from paysim_analyst.metrics import engine_scores  # noqa: E402

FACTS = {
    "transactions": ("Transactions", "overview", "count", _k("transactions")),
    "amount_total": ("Total amount moved", "overview", "amount", lambda r: _money(r["kpis"]["amount"])),
    "amount_avg": ("Average amount", "types", "avg", _avg_all),
    "amount_median": ("Median amount", "types", "median", lambda r: _per_type_list(r, "median", _money)),
    "amount_p95": ("95th percentile of amount", "types", "p95", lambda r: _per_type_list(r, "p95", _money)),
    "amount_p99": ("99th percentile of amount", "large", "p99",
                   lambda r: _per_type_list(r, "p99", _money)),
    "amount_max": ("Largest amount", "large", "max",
                   lambda r: _money(max((row.get("max") or 0) for row in _types(r).values()) if _types(r) else 0)),
    "amount_min": ("Smallest amount", "types", "min",
                   lambda r: _money(min((row.get("min") or 0) for row in _types(r).values()) if _types(r) else 0)),
    "share_of_rows": ("Share of all rows", "types", None, None),
    "share_of_value": ("Share of all value moved", "types", None, None),
    "unusual_txns": ("Potentially unusual rows (match at least one rule)", "overview", "unusual", _k("unusual_txns")),
    "unusual_rate": ("Share of rows that are potentially unusual", "overview", None,
                     lambda r: _rate(r["kpis"]["unusual_txns"], r["kpis"]["transactions"])),
    "unusual_amount": ("Value in potentially unusual rows", "overview", None,
                       lambda r: _money(r["kpis"]["unusual_amount"])),
    "large_n": ("Large-amount rows", "large", "large", lambda r: _n(_rule(r, "large_amount"))),
    "burst_n": ("Burst rows", "frequent", "burst", lambda r: _n(_rule(r, "burst"))),
    "burst_receivers": ("Customer accounts with a burst", "frequent", None,
                        lambda r: _n(_rule(r, "burst", "accounts"))),
    "freq_n": ("Frequent-transfer rows", "frequent", "frequent", lambda r: _n(_rule(r, "frequent_transfer"))),
    "freq_receivers": ("Customer accounts receiving frequent transfers", "frequent", None,
                       lambda r: _n(_rule(r, "frequent_transfer", "accounts"))),
    "drain_n": ("Account-emptied rows (Rule 4)", "rules", "drain", lambda r: _n(_rule(r, "account_drain"))),
    "drain_senders": ("Senders whose account was emptied (Rule 4)", "rules", None,
                      lambda r: _n(_rule(r, "account_drain", "accounts"))),
    "pass_n": ("Pass-through rows (Rule 5)", "rules", "pass_through", lambda r: _n(_rule(r, "pass_through"))),
    "fraud_rows": ("Rows labeled isFraud in the file", "labels", "fraud", _k("dataset_fraud_rows")),
    "label_overlap": ("isFraud rows that also match a rule", "labels", "overlap", _k("label_overlap")),
    "overlap_rate": ("Share of isFraud rows any of the five rules catches", "labels", None,
                     lambda r: _rate(r["kpis"]["label_overlap"], r["kpis"]["dataset_fraud_rows"])),
    "label_overlap_blind": ("isFraud rows caught by Rules 1-3 alone (fixed before looking at the label)", "labels",
                            "overlap_blind", _k("label_overlap_blind")),
    "overlap_rate_blind": ("Share of isFraud rows Rules 1-3 alone catch", "labels", None,
                           lambda r: _rate(r["kpis"].get("label_overlap_blind") or 0, r["kpis"]["dataset_fraud_rows"])),
    "simulator_flagged": ("Rows PaySim marked isFlaggedFraud", "labels", None, _k("simulator_flagged")),
    "ledger_breaks": ("Rows whose sender balance does not add up", "labels", None, _k("ledger_breaks")),
    "senders": ("Distinct senders", "overview", None, _k("origins")),
    "senders_once": ("Senders that appear only once", "frequent", None, _k("senders_once")),
    "receivers": ("Distinct receivers", "overview", None, _k("destinations")),
    "peak_hour": ("Busiest simulated hour", "types", None, _s("peak_hour", _hour)),
    "peak_hour_count": ("Transactions in the busiest hour", "types", None, _s("peak_hour_count", _n)),
    "quiet_hour": ("Quietest simulated hour", "types", None, _s("quiet_hour", _hour)),
    "peak_day": ("Busiest simulated day", "overview", None, _s("peak_day")),
    "days_covered": ("Simulated days in the file", "overview", None, lambda r: _n(len(r.get("daily") or []))),
    "most_common_type": ("Most common transaction type", "types", None, _s("top_count_type")),
    "highest_value_type": ("Type that moves the most value", "types", None, _s("top_amount_type")),
    "rows_read": ("Rows read from the CSV", "cleaning", None, _c("raw")),
    "rows_kept": ("Rows kept after cleaning", "cleaning", None, _c("kept")),
    "rows_removed": ("Rows removed by cleaning", "cleaning", None, _removed),
    "removed_missing_account": ("Rows removed for a missing account id", "cleaning", None, _c("missing_account")),
    "removed_bad_step": ("Rows removed for a missing or out-of-range step", "cleaning", None, _c("bad_step")),
    "removed_bad_type": ("Rows removed for an unknown type", "cleaning", None, _c("bad_type")),
    "removed_non_positive": ("Rows removed for a zero or negative amount", "cleaning", None,
                             _c("non_positive_amount")),
    "removed_duplicates": ("Exact duplicate rows removed", "cleaning", None, _c("duplicates")),
    "runtime": ("Spark job runtime in seconds", "cleaning", None,
                lambda r: f"{(r.get('meta') or {}).get('runtime_sec', 0)}"),
    "partitions": ("Spark partitions the CSV was split into", "cleaning", None,
                   lambda r: _n((r.get("meta") or {}).get("partitions"))),
    "file_size_mb": ("CSV size in MB", "cleaning", None,
                     lambda r: f"{((r.get('meta') or {}).get('file_bytes') or 0) / 1e6:,.0f}"),
}
_SCORE_NAMES = {"precision": "Precision", "recall": "Recall", "f1": "F1 score", "f2": "F2 score (recall-weighted)",
                "accuracy": "Accuracy", "fpr": "False positive rate (FPR)", "fnr": "False negative rate (FNR, missed fraud)",
                "fn": "Missed fraud rows (false negatives)", "fp": "False alarms (false positives)"}


def _score(metric):
    def read(r):
        c = engine_scores(r)
        if c is None:
            raise KeyError(metric)
        v = c[metric]
        return _n(v) if metric in ("fn", "fp", "tp") else (f"{v:.3f}" if metric in ("f1", "f2") else f"{v:.2%}")
    return read


_SCORE_NAMES["tp"] = "Fraud caught (true positives)"
for _m, _name in _SCORE_NAMES.items():
    FACTS[f"engine_{_m}"] = (f"{_name} of the fraud engine vs. isFraud, on the test days (final metric)", "labels",
                             None, _score(_m))
FACT_IDS = list(FACTS)
# Figures about rule hits or the fraud label carry the "not confirmed fraud" caution.
CAUTION = {"unusual_txns", "unusual_rate", "unusual_amount", "large_n", "burst_n", "burst_receivers", "freq_n",
           "freq_receivers", "drain_n", "drain_senders", "label_overlap_blind", "overlap_rate_blind", *[f"engine_{m}" for m in ("precision", "recall", "f1", "f2", "accuracy", "fpr", "fnr", "fn", "fp", "tp")], "fraud_rows", "label_overlap", "overlap_rate", "simulator_flagged"}
TYPE_CHOICES = [ALL] + TYPES


def fact_value(results, metric, kind=ALL):
    """(label, value) for one fact; value is None when this analysis does not have it."""
    label, _report, field, whole = FACTS[metric]
    row = _types(results).get(kind) if kind in TYPES else None
    if metric in ("share_of_rows", "share_of_value"):
        rows = _types(results)
        key = "count" if metric == "share_of_rows" else "amount"
        total = sum(float(r.get(key) or 0) for r in rows.values())
        if row is not None:
            return f"{label} ({kind})", _rate(float(row.get(key) or 0), total)
        return label, "; ".join(f"{t} {_rate(float(r.get(key) or 0), total)}" for t, r in rows.items())
    if metric == "unusual_rate" and row is not None:
        return f"{label} ({kind})", _rate(row.get("unusual") or 0, row.get("count") or 0)
    if metric == "overlap_rate" and row is not None:
        return f"{label} ({kind})", _rate(row.get("overlap") or 0, row.get("fraud") or 0)
    if metric == "overlap_rate_blind" and row is not None:
        return f"{label} ({kind})", _rate(row.get("overlap_blind") or 0, row.get("fraud") or 0)
    if row is not None and field:
        fmt = _money if field in ("amount", "avg", "median", "p95", "p99", "max", "min") else _n
        return f"{label} ({kind})", fmt(row.get(field))
    if kind in TYPES and not field:
        label = f"{label} (all types; not split by type)"
    try:
        return label, whole(results)
    except (KeyError, TypeError, ZeroDivisionError):
        return label, None


def facts_draft(results, facts):
    """Draft + values for the requested facts. Returns (draft, values, report id)."""
    lines, values, report = [], {}, None
    for i, (metric, kind) in enumerate(facts, 1):
        label, value = fact_value(results, metric, kind)
        report = report or FACTS[metric][1]
        if value is None:
            lines.append(f"- {label}: not in this analysis")
            continue
        values[f"f{i}"] = value
        lines.append(f"- {label}: [[f{i}]]")
    draft = "From the cleaned PaySim ledger:\n" + "\n".join(lines)
    if any(m in CAUTION for m, _ in facts):
        draft += "\nA matching row is potentially unusual, not confirmed fraud."
    return draft, values, report


# ---------------------------------------------------------------------------------------------------------------
# Report drafts
# ---------------------------------------------------------------------------------------------------------------
WAITING = (
    "The ledger on this machine has not been profiled yet, so I can't quote a count. "
    "The note below is what to run locally. Then ask me again."
)


def question_draft(question_id, results):
    """What to say, with ledger figures left as placeholders. The model never receives the values."""
    from paysim_analyst.questions import NEEDS_DATA
    if question_id in NEEDS_DATA and not results:
        return WAITING
    signals = (results or {}).get("signals") or {}
    if question_id == "overview":
        return (
            "The cleaned ledger has [[transactions]] transactions over [[days]] simulated days. "
            "[[unusual_txns]] ([[unusual_rate]]) match a predefined rule. "
            "Those rows are potentially unusual, not confirmed fraud. The report breaks down volume, type and the rules."
        )
    if question_id == "dashboard":
        return (
            "Here is the dashboard. [[top_count_type]] is the most common type and [[top_amount_type]] moves the most "
            "value. [[unusual_rate]] of rows are potentially unusual, and the rules also catch [[overlap_rate]] of the "
            "rows the file labels isFraud. The charts break this down by type, hour and amount."
        )
    if question_id == "types":
        count_type, amount_type = signals.get("top_count_type"), signals.get("top_amount_type")
        if count_type and amount_type and count_type != amount_type:
            lead = "[[top_count_type]] is the most common type. [[top_amount_type]] carries the most value."
        else:
            lead = "[[top_count_type]] leads both the number of rows and the value moved."
        return lead + " The busiest simulated hour is [[peak_hour]]. The report has every type's amounts and percentiles."
    if question_id == "large":
        return (
            f"A row is large when its amount is above the {PERCENTILE:.0%} point of its own type. "
            "[[large_n]] transactions cross that line. The report has the percentile for each type."
        )
    if question_id == "frequent":
        return (
            "Almost every sender in PaySim appears only once ([[senders_once]] of [[senders]] senders), "
            "so the frequency rules watch customer accounts that receive money. "
            f"A burst is {BURST_MIN} or more transactions into one account in one simulated hour: [[burst_n]] rows. "
            f"A frequent transfer is {TRANSFER_DAY_MIN} or more transfers into one account on one simulated day: "
            "[[freq_n]] rows. Merchants are not flagged for being busy."
        )
    if question_id == "labels":
        return (
            "The file marks [[fraud_n]] rows with isFraud. The fraud engine sends every transaction through a type "
            "check, then 'account almost emptied', then 'pass-through'. Its checks were chosen on the odd simulated "
            "days and it is scored on the even days, which were not used to choose them. There it catches "
            "[[engine_tp]] of [[engine_fraud_n]] frauds (recall [[engine_recall]]) with precision "
            "[[engine_precision]] and FNR [[engine_fnr]]. Across all days, Rules 1-3 alone, set before "
            "looking at the label, catch only [[overlap_blind_n]] of the [[fraud_n]] ([[overlap_blind_rate]]). A match is a comparison, "
            "not a decision that the row is fraud."
        )
    if question_id == "flagged":
        return (
            "The table is a sample of flagged rows: the highest amounts, plus bursts and frequent transfers that were "
            "not already in that tail. The rule counts in the other reports are from the full ledger."
        )
    if question_id == "rules":
        return (
            "There are five rules. A transaction is potentially unusual if it matches at least one:\n"
            f"1. **Large amount**: the amount is above the {PERCENTILE:.0%} point of its own type, so bigger than 99% "
            "of transactions of that type.\n"
            f"2. **Burst**: the receiving customer account gets {BURST_MIN} or more transactions within the same hour.\n"
            f"3. **Frequent transfer**: the receiving customer account gets {TRANSFER_DAY_MIN} or more TRANSFERs "
            "on the same day.\n"
            f"4. **Account (almost) emptied**: a TRANSFER or CASH_OUT leaves the sender with at most {DRAIN_LEFT_MAX:.1%} "
            "of the balance.\n"
            "5. **Pass-through**: a TRANSFER and a CASH_OUT of exactly the same amount in the same hour.\n"
            "Rules 1-3 were fixed before looking at the isFraud label; they are the baseline. Rules 4-5 come from "
            "comparing fraud and normal rows on the odd simulated days, and they are the two checks of the fraud "
            "engine, which is scored on the even days. "
            "The report shows each definition with a real example."
        )
    if question_id == "cleaning":
        return (
            "PySpark read [[rows_read]] rows with a fixed schema, then dropped rows with a missing account, a bad step, "
            "an unknown type, a zero or negative amount, and exact duplicates. [[rows_removed]] rows were removed and "
            "[[rows_kept]] kept. The report shows each step, the code and what it removed."
        )
    if question_id == "code":
        return (
            "The files that produce this desk are below. "
            "The Spark program is the full local analysis. This chat only asks questions and draws the report."
        )
    return "Pick a question below."


def _engine_fraud(results):
    c = engine_scores(results)
    return (c["tp"] + c["fn"]) if c else 0


def values(results):
    """Figures for the report drafts. These replace placeholders after the model replies."""
    kpis = (results or {}).get("kpis") or {}
    signals = (results or {}).get("signals") or {}
    cleaning = (results or {}).get("cleaning") or {}
    transactions = int(kpis.get("transactions") or 0)
    unusual = int(kpis.get("unusual_txns") or 0)
    fraud = int(kpis.get("dataset_fraud_rows") or 0)
    overlap = int(kpis.get("label_overlap") or 0)
    return {
        "transactions": _n(transactions),
        "days": _n(len((results or {}).get("daily") or [])),
        "unusual_txns": _n(unusual),
        "unusual_rate": _rate(unusual, transactions),
        "large_n": _n(_rule(results, "large_amount")),
        "burst_n": _n(_rule(results, "burst")),
        "freq_n": _n(_rule(results, "frequent_transfer")),
        "fraud_n": _n(fraud),
        "overlap_n": _n(overlap),
        "overlap_rate": _rate(overlap, fraud),
        "overlap_blind_n": _n(kpis.get("label_overlap_blind")),
        **{f"engine_{m}": FACTS[f"engine_{m}"][3](results) if engine_scores(results) else "—"
           for m in ("tp", "recall", "precision", "fnr")},
        "engine_fraud_n": _n(_engine_fraud(results)),
        "overlap_blind_rate": _rate(int(kpis.get("label_overlap_blind") or 0), fraud),
        "drain_n": _n(_rule(results, "account_drain")),
        "senders": _n(kpis.get("origins")),
        "senders_once": _n(kpis.get("senders_once")),
        "top_count_type": str(signals.get("top_count_type") or "—"),
        "top_amount_type": str(signals.get("top_amount_type") or "—"),
        "peak_hour": _hour(signals.get("peak_hour")),
        "rows_read": _n(cleaning.get("raw")),
        "rows_kept": _n(cleaning.get("kept")),
        "rows_removed": _n((cleaning.get("raw") or 0) - (cleaning.get("kept") or 0)),
    }
