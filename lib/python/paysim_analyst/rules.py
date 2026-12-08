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

# Rule 4 was added after Rules 1-3 were compared with isFraud (see "added_after_label").
DRAIN_TYPES = ["CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER"]
DRAIN_TOLERANCE = 0.01

RULES.append({
    "id": "account_drain",
    "title": "Rule 4 · Account emptied",
    "question": "Does this transaction take out everything the sender had?",
    "plain": (
        "A transaction is flagged when it moves out the sender's entire balance: the amount equals the balance the "
        "sender had just before it, so the account is left at zero."
    ),
    "definition": (
        "Outgoing types only (CASH_OUT, DEBIT, PAYMENT, TRANSFER). A row is flagged when oldbalanceOrg > 0 and "
        f"|amount − oldbalanceOrg| ≤ {DRAIN_TOLERANCE}. CASH_IN is skipped because it adds money."
    ),
    "why": (
        "Emptying an account in one go is a classic sign of account takeover: whoever controls the account moves "
        "everything before the owner notices. This rule was added after Rules 1-3 were compared with isFraud, "
        "because that comparison showed the labeled fraud empties accounts. So its match with the label is "
        "expected and is not independent evidence."
    ),
    "code": f'rule_drain = type in OUTGOING and oldbalanceOrg > 0\n'
            f'             and abs(amount - oldbalanceOrg) <= {DRAIN_TOLERANCE}',
    "added_after_label": True,
})

RULE_BY_ID = {rule["id"]: rule for rule in RULES}
