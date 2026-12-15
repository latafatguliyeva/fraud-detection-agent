"""Insights about a drawn sample, computed by code (the model never sees the rows).

Used for the reply (a few figures as placeholders) and for the insights block under the sample table.
"""

from paysim_analyst.rules import HIST_EDGES, HIST_LABELS


def _bucket(amount):
    label = HIST_LABELS[0]
    for edge, name in zip(HIST_EDGES, HIST_LABELS):
        if amount >= edge:
            label = name
    return label


def _median(values):
    vals = sorted(values)
    if not vals:
        return 0.0
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def sample_insights(rows, results=None):
    """Summary of a sample: counts by type, amount stats, hour/day spread, rule-1 hits, comparison with the ledger."""
    rows = rows or []
    n = len(rows)
    if not n:
        return None
    amounts = [r["amount"] for r in rows]
    fraud = sum(int(r["isFraud"]) for r in rows)
    by_type = {}
    for r in rows:
        t = by_type.setdefault(r["type"], {"type": r["type"], "rows": 0, "amount": 0.0, "fraud": 0})
        t["rows"] += 1
        t["amount"] += r["amount"]
        t["fraud"] += int(r["isFraud"])
    types = sorted(by_type.values(), key=lambda t: -t["rows"])
    hours = [0] * 24
    for r in rows:
        hours[int(r.get("hour") or 0) % 24] += 1
    bins = {label: 0 for label in HIST_LABELS}
    for a in amounts:
        bins[_bucket(a)] += 1
    p99 = ((results or {}).get("thresholds") or {}).get("p99_by_type") or {}
    if "rule_large" in rows[0]:
        large = sum(int(r.get("rule_large") or 0) for r in rows)
    else:
        large = sum(1 for r in rows if r["type"] in p99 and r["amount"] > p99[r["type"]])
    burst = sum(int(r.get("rule_burst") or 0) for r in rows)
    frequent = sum(int(r.get("rule_frequent") or 0) for r in rows)
    drain = sum(int(r.get("rule_drain") or 0) for r in rows)
    passes = sum(int(r.get("rule_pass") or 0) for r in rows)
    night = sum(int(r.get("rule_night") or 0) for r in rows)
    maxed = sum(int(r.get("rule_max") or 0) for r in rows)
    cols = ("rule_large", "rule_burst", "rule_frequent", "rule_drain", "rule_pass", "rule_night", "rule_max")
    any_rule = [r for r in rows if any(r.get(c) for c in cols)]
    caught = sum(int(r["isFraud"]) for r in any_rule)
    kpis = (results or {}).get("kpis") or {}
    ledger_avg = (kpis.get("amount") or 0) / kpis["transactions"] if kpis.get("transactions") else 0
    days = sorted({int(r.get("day") or 0) for r in rows})
    total_amount = sum(amounts)
    return {
        "rows": n, "fraud": fraud, "fraud_share": fraud / n,
        "amount_total": total_amount, "amount_avg": total_amount / n, "amount_median": _median(amounts),
        "amount_max": max(amounts), "ledger_avg": ledger_avg,
        "types": [dict(t, share=t["rows"] / n, value_share=(t["amount"] / total_amount if total_amount else 0))
                  for t in types],
        "hours": [{"hour": h, "rows": c} for h, c in enumerate(hours)],
        "peak_hour": max(range(24), key=lambda h: hours[h]),
        "bins": [{"label": k, "rows": v} for k, v in bins.items()],
        "large": large, "burst": burst, "frequent": frequent, "drain": drain, "pass": passes, "night": night, "max": maxed, "flagged": len(any_rule), "caught": caught,
        "has_rules": "rule_large" in rows[0], "days": (days[0], days[-1]) if days else (0, 0),
    }


def sample_values(ins):
    """Placeholders for the sample reply."""
    top = ins["types"][0]
    return {
        "top_type": top["type"], "top_share": f"{top['share']:.0%}",
        "median_amount": f"{ins['amount_median']:,.2f}", "large_n": f"{ins['large']:,}",
    }


def findings(ins):
    """Plain-language insights, every number from code."""
    out = []
    top = ins["types"][0]
    out.append(f"<b>{top['type']}</b> is the most common type in this sample: {top['rows']:,} rows "
               f"({top['share']:.0%}).")
    by_value = max(ins["types"], key=lambda t: t["amount"])
    out.append(f"<b>{by_value['type']}</b> moves the most money here: {by_value['value_share']:.0%} of the "
               f"sample's value.")
    if ins["ledger_avg"]:
        ratio = ins["amount_avg"] / ins["ledger_avg"]
        word = "higher" if ratio > 1.05 else ("lower" if ratio < 0.95 else "about the same")
        extra = f" ({ratio:.1f}× the ledger average)" if word != "about the same" else ""
        out.append(f"The average amount is <b>{ins['amount_avg']:,.0f}</b>, {word} than the whole ledger's "
                   f"{ins['ledger_avg']:,.0f}{extra}. The median is {ins['amount_median']:,.0f}.")
    if ins.get("has_rules"):
        out.append(f"<b>{ins['flagged']:,}</b> rows ({ins['flagged'] / ins['rows']:.0%}) are flagged by at least one "
                   f"rule: Rule 1 (large amount) {ins['large']:,}, Rule 2 (burst) {ins['burst']:,}, Rule 3 "
                   f"(frequent transfers) {ins['frequent']:,}, Rule 4 (account emptied) {ins['drain']:,}, Rule 5 "
                   f"(pass-through) {ins['pass']:,}, Rule 6 (night) {ins['night']:,}, Rule 7 (10M) {ins['max']:,}. "
                   "A row can match more than one rule.")
        if ins["fraud"]:
            out.append(f"Of the {ins['fraud']:,} isFraud rows here, <b>{ins['caught']:,}</b> "
                       f"({ins['caught'] / ins['fraud']:.0%}) are flagged by a rule.")
    else:
        out.append(f"<b>{ins['large']:,}</b> rows ({ins['large'] / ins['rows']:.0%}) are above their type's 99th "
                   "percentile, so Rule 1 (large amount) would flag them.")
    fraud_types = [t["type"] for t in ins["types"] if t["fraud"]]
    if ins["fraud"]:
        out.append(f"<b>{ins['fraud']:,}</b> rows ({ins['fraud_share']:.1%}) are marked isFraud, all of them "
                   f"{' or '.join(fraud_types)}. PaySim only labels those two types.")
    out.append(f"The busiest hour in the sample is <b>{ins['peak_hour']:02d}:00</b>; rows span days "
               f"{ins['days'][0]}–{ins['days'][1]}.")
    return out
