"""Row format shared by the MapReduce jobs in src/mapreduce/.

MapReduce passes plain text lines from one job to the next through files on disk, so every job reads a row,
parses it, and writes it back as one comma-separated line. Each annotation job appends one column.

    clean row:      step,type,amount,nameOrig,oldbalanceOrg,newbalanceOrig,nameDest,isFraud,day,hour,test
    after burst:    ... ,n_in_hour
    after daily:    ... ,transfers_in_day
    after pairs:    ... ,has_pair
"""

from paysim_analyst.rules import TYPES, is_test_day

CLEAN_FIELDS = ["step", "type", "amount", "nameOrig", "oldbalanceOrg", "newbalanceOrig", "nameDest", "isFraud",
                "day", "hour", "test"]
RAW_FIELDS = ["step", "type", "amount", "nameOrig", "oldbalanceOrg", "newbalanceOrig", "nameDest",
              "oldbalanceDest", "newbalanceDest", "isFraud", "isFlaggedFraud"]


def _num(text, kind=float):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return kind(text)
    except ValueError:
        return None


def parse_raw(line):
    """One CSV line of paysim.csv -> (drop_reason or None, dedup_key, clean_row). Same checks, same order, as the
    Spark job's clean(): missing account, bad step, bad type, non-positive amount. Duplicates are removed in the
    reducer, keyed on every column."""
    parts = line.rstrip("\r\n").split(",")
    if len(parts) != len(RAW_FIELDS):
        parts = (parts + [""] * len(RAW_FIELDS))[:len(RAW_FIELDS)]
    raw = dict(zip(RAW_FIELDS, parts))
    name_orig, name_dest = raw["nameOrig"].strip() or None, raw["nameDest"].strip() or None
    kind = raw["type"].strip().upper() or None
    step = _num(raw["step"], int)
    amount = _num(raw["amount"])
    if name_orig is None or name_dest is None:
        return "missing_account", None, None
    if step is None or not 1 <= step <= 744:
        return "bad_step", None, None
    if kind is None or kind not in TYPES:
        return "bad_type", None, None
    if amount is None or amount <= 0:
        return "non_positive_amount", None, None
    nums = {k: _num(raw[k]) for k in ("oldbalanceOrg", "newbalanceOrig", "oldbalanceDest", "newbalanceDest")}
    flags = {k: _num(raw[k], int) for k in ("isFraud", "isFlaggedFraud")}
    show = lambda v: "" if v is None else repr(v)  # noqa: E731
    key = "|".join([str(step), kind, repr(amount), name_orig, show(nums["oldbalanceOrg"]),
                    show(nums["newbalanceOrig"]), name_dest, show(nums["oldbalanceDest"]),
                    show(nums["newbalanceDest"]), show(flags["isFraud"]), show(flags["isFlaggedFraud"])])
    day, hour = (step - 1) // 24 + 1, (step - 1) % 24
    row = ",".join([str(step), kind, repr(amount), name_orig, show(nums["oldbalanceOrg"]),
                    show(nums["newbalanceOrig"]), name_dest, str(flags["isFraud"] or 0), str(day), str(hour),
                    "1" if is_test_day(day) else "0"])
    return None, key, row


def split(row):
    """A clean (possibly annotated) row -> dict with typed values."""
    p = row.rstrip("\t\r\n").split(",")
    out = {
        "step": int(p[0]), "type": p[1], "amount": float(p[2]), "nameOrig": p[3],
        "oldbalanceOrg": float(p[4]) if p[4] else None, "newbalanceOrig": float(p[5]) if p[5] else None,
        "nameDest": p[6], "isFraud": int(p[7]), "day": int(p[8]), "hour": int(p[9]), "test": p[10] == "1",
        "amount_key": p[2],
    }
    for i, name in enumerate(("n_in_hour", "transfers_in_day", "has_pair"), start=11):
        if len(p) > i:
            out[name] = int(p[i])
    return out
