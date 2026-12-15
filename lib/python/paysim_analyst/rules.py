"""Predefined rules for potentially unusual PaySim activity.

Fixed before any look at the isFraud column. Rows that match are candidates for review.
They are not confirmed fraud.

Why the frequency rules watch receivers: in PaySim almost every sender id appears once
(6,343,993 of 6,353,291 senders in the cleaned file have exactly one row), so a "same sender, many rows" rule can
never fire. Receivers do repeat. Merchant receivers (ids starting with M) are skipped, because a
busy merchant is normal.
"""

TYPES = ["CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER"]

# Strictly above this percentile of amount, inside each transaction type.
PERCENTILE = 0.99
# Same customer receiver, same simulated hour (one PaySim step), any type.
BURST_MIN = 3
# Same customer receiver, TRANSFER only, same simulated day.
TRANSFER_DAY_MIN = 5

# Published PaySim CSV: 6,362,620 data rows, about 494 MB.
PUBLISHED_ROWS = 6_362_620

# Rows kept for the chat's random samples: every isFraud row plus about this many other rows.
SAMPLE_POOL_PLAIN = 20_000

HIST_EDGES = [0, 100, 1_000, 10_000, 100_000, 1_000_000, 10_000_000]
HIST_LABELS = [
    "under 100",
    "100 – 1k",
    "1k – 10k",
    "10k – 100k",
    "100k – 1M",
    "1M – 10M",
    "10M and over",
]

RULES = [
    {
        "id": "large_amount",
        "title": "Rule 1 · Large amount",
        "question": "Is this transaction much bigger than normal for its type?",
        "plain": (
            "A transaction is flagged when its amount is bigger than 99% of all transactions of the same type. "
            "Each type has its own line, so a payment is compared with payments and a transfer with transfers."
        ),
        "definition": (
            "For each type (CASH_IN, CASH_OUT, DEBIT, PAYMENT, TRANSFER), Spark computes the 99th percentile of "
            "amount over the whole cleaned file. A row is flagged when amount > that type's 99th percentile."
        ),
        "why": (
            "Types differ by orders of magnitude (a typical PAYMENT is about 10 thousand, a typical TRANSFER about "
            "half a million), so one global limit would flag almost only transfers. The top 1% of each type is a "
            "standard cut-off for 'unusually large'."
        ),
        "code": 'p99 = percentile(amount, 0.99) per type\nrule_large = amount > p99',
    },
    {
        "id": "burst",
        "title": "Rule 2 · Burst of incoming payments",
        "question": "Is one account suddenly receiving many transactions at once?",
        "plain": (
            f"A transaction is flagged when the customer account that receives it gets {BURST_MIN} or more "
            "transactions (any type) within the same hour. Every transaction in that hour is flagged."
        ),
        "definition": (
            "PaySim time is the step column: 1 step = 1 simulated hour (744 steps = 31 days). Spark groups rows by "
            f"(nameDest, step) and counts them. A row is flagged when its group has {BURST_MIN} or more rows. Only "
            "customer receivers count (nameDest starting with C); merchants (M...) are skipped."
        ),
        "why": (
            "Money arriving in quick succession into one account is a classic sign of collection or mule activity. "
            f"Most receivers get 1 or 2 transactions in an hour; {BURST_MIN} or more is rare. Senders cannot be used: "
            "almost every sender in PaySim appears only once."
        ),
        "code": f'n_in_hour = count(*) per (nameDest, step)   # C... receivers only\nrule_burst = n_in_hour >= {BURST_MIN}',
    },
    {
        "id": "frequent_transfer",
        "title": "Rule 3 · Frequent incoming transfers",
        "question": "Is one account receiving many transfers in a single day?",
        "plain": (
            f"A TRANSFER is flagged when the customer account that receives it gets {TRANSFER_DAY_MIN} or more "
            "TRANSFER transactions on the same day. Every transfer into that account that day is flagged."
        ),
        "definition": (
            "Day = (step − 1) div 24 + 1. Spark keeps only TRANSFER rows, groups them by (nameDest, day) and counts "
            f"them. A TRANSFER row is flagged when its group has {TRANSFER_DAY_MIN} or more rows. Only customer "
            "receivers count (nameDest starting with C)."
        ),
        "why": (
            "Transfers move the most money in PaySim (about 42% of all value). Many transfers landing in the same "
            "account on one day suggests funds being gathered before cash-out, a pattern often seen before fraud."
        ),
        "code": f'transfers_in_day = count(*) per (nameDest, day)   # TRANSFER, C... receivers\n'
                f'rule_frequent = type == "TRANSFER" and transfers_in_day >= {TRANSFER_DAY_MIN}',
    },
]

DRAIN_TYPES = ["TRANSFER", "CASH_OUT"]
DRAIN_LEFT_MAX = 0.005        # "almost emptied": at most 0.5% of the balance is left

RULES.append({
    "id": "account_drain",
    "title": "Rule 4 · Account (almost) emptied",
    "question": "Does this transaction take out (almost) everything the sender had?",
    "plain": (
        "A TRANSFER or CASH_OUT is flagged when it leaves the sender with at most "
        f"{DRAIN_LEFT_MAX:.1%} of the balance they had just before it: the account is (almost) cleared out."
    ),
    "definition": (
        "type in (TRANSFER, CASH_OUT), oldbalanceOrg > 0 and 0 ≤ oldbalanceOrg − amount ≤ "
        f"{DRAIN_LEFT_MAX} × oldbalanceOrg."
    ),
    "why": (
        "Almost every fraud row clears out the sender's account, while normal customers rarely leave so little. "
        "The 0.5% margin is deliberate: matching the balance to the cent only works on simulated data, and a small "
        "margin keeps the rule usable when a thief leaves a few units behind."
    ),
    "code": f'left = oldbalanceOrg - amount\n'
            f'rule_drain = type in (TRANSFER, CASH_OUT) and oldbalanceOrg > 0\n'
            f'             and 0 <= left <= {DRAIN_LEFT_MAX} * oldbalanceOrg',
    "observed": True,
})

# Rules 4-7 come from comparing fraud and normal rows. They are scored on the whole ledger.
NIGHT_END_HOUR = 6            # 00:00-05:59
MAX_TRANSFER = 10_000_000     # the largest single TRANSFER PaySim allows
OUT_TYPES = ["TRANSFER", "CASH_OUT"]

RULES += [
    {
        "id": "pass_through",
        "title": "Rule 5 · Pass-through",
        "question": "Does the same amount go in by TRANSFER and straight out by CASH_OUT in the same hour?",
        "plain": (
            "A TRANSFER or CASH_OUT is flagged when, in the same hour, there is both a TRANSFER and a CASH_OUT of "
            "exactly the same amount: money passes through an account and is withdrawn at once."
        ),
        "definition": (
            "Spark lists the (step, amount) pairs that occur as a TRANSFER and the pairs that occur as a CASH_OUT, "
            "and joins them. A TRANSFER or CASH_OUT row is flagged when its (step, amount) is in both lists."
        ),
        "why": (
            "Almost every fraud row has this matching second leg; normal rows rarely do. "
            "It is the mule pattern: stolen money is moved to a second account and cashed out immediately."
        ),
        "code": 'pairs = transfers(step, amount) ∩ cash_outs(step, amount)\n'
                'rule_pass = type in (TRANSFER, CASH_OUT) and (step, amount) in pairs',
        "observed": True,
    },
    {
        "id": "night_out",
        "title": "Rule 6 · Night-time money out",
        "question": "Is money moved out at night?",
        "plain": f"A TRANSFER or CASH_OUT between 00:00 and {NIGHT_END_HOUR - 1:02d}:59 is flagged.",
        "definition": f"hour = (step − 1) mod 24. Flag type in (TRANSFER, CASH_OUT) and hour < {NIGHT_END_HOUR}.",
        "why": (
            "A large share of fraud happens at night, while normal customers sleep. "
            "Fraud runs around the clock."
        ),
        "code": f'rule_night = type in (TRANSFER, CASH_OUT) and hour < {NIGHT_END_HOUR}',
        "observed": True,
    },
    {
        "id": "max_transfer",
        "title": "Rule 7 · Maximum-size transfer",
        "question": "Is this a TRANSFER of exactly the largest amount allowed?",
        "plain": f"A TRANSFER of exactly {MAX_TRANSFER:,} is flagged.",
        "definition": f"type == TRANSFER and amount == {MAX_TRANSFER}.",
        "why": (
            "Fraud rows hit the cap far more often than normal rows: large thefts are split into several transfers at the cap."
        ),
        "code": f'rule_max = type == "TRANSFER" and amount == {MAX_TRANSFER}',
        "observed": True,
    },
]

RULE_BY_ID = {rule["id"]: rule for rule in RULES}

# ---- The fraud engine: one fixed pipeline, one decision per transaction ------------------------------------
# Every transaction goes through these steps in order and leaves at the first one that decides.
ENGINE_ROUTES = [
    {"id": "cleared_type", "step": "1 · Type check", "decision": "clear",
     "text": "CASH_IN, PAYMENT or DEBIT: money coming in or paying a merchant. Cleared; the checks below do not apply."},
    {"id": "alert_drain", "step": "2 · Check A: account almost emptied", "decision": "alert",
     "text": f"TRANSFER or CASH_OUT that leaves the sender at most {DRAIN_LEFT_MAX:.1%} of the balance. Fraud alert."},
    {"id": "alert_pass", "step": "3 · Check B: pass-through", "decision": "alert",
     "text": "TRANSFER or CASH_OUT with a matching TRANSFER/CASH_OUT of exactly the same amount in the same hour. "
             "Fraud alert."},
    {"id": "cleared_checks", "step": "4 · Passed both checks", "decision": "clear",
     "text": "TRANSFER or CASH_OUT that matched neither check. Cleared."},
]
ENGINE_CHECKS = ["account_drain", "pass_through"]      # Rule 4 is check A, Rule 5 is check B
