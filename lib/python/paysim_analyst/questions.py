"""The reports the desk can open, and the figures (facts) it can quote.

The extractor (a model call) picks a report and up to four facts from these catalogs. Code reads every
value from data/output/results.json. Nothing here reads the user's words: there is no keyword router.
"""

QUESTIONS = [
    {
        "id": "overview",
        "label": "Overview of the ledger",
        "about": "size of the ledger, value moved, how many rows match a rule, volume by day",
        "next": ["Insights dashboard", "Transaction types", "Unusually large amounts", "How the data was cleaned"],
    },
    {
        "id": "types",
        "label": "Transaction types",
        "about": "CASH_IN / CASH_OUT / DEBIT / PAYMENT / TRANSFER: counts, amounts, averages, percentiles, "
                 "the hour-of-day pattern, the busiest receivers",
        "next": ["Overview of the ledger", "Unusually large amounts", "Frequent transfers", "Show flagged transactions"],
    },
    {
        "id": "dashboard",
        "label": "Insights dashboard",
        "about": "a mini dashboard of statistics and breakdowns: share of rows and value by type, unusual share by "
                 "type, hour and amount, isFraud by type, volume by hour",
        "next": ["Overview of the ledger", "Unusually large amounts", "Frequent transfers", "How the data was cleaned"],
    },
    {
        "id": "large",
        "label": "Unusually large amounts",
        "about": "the large-amount rule, the 99th percentile of each type, the biggest transactions, amount bins",
        "next": ["Show flagged transactions", "Frequent transfers", "Compare with the fraud label", "Explain the rules"],
    },
    {
        "id": "frequent",
        "label": "Frequent transfers",
        "about": "the burst and frequent-transfer rules (repeated money into one customer account), busiest "
                 "receivers, why the rules watch receivers and not senders",
        "next": ["Show flagged transactions", "Unusually large amounts", "Compare with the fraud label", "Explain the rules"],
    },
    {
        "id": "labels",
        "label": "Compare with the fraud label",
        "about": "the isFraud column, how many labeled rows the rules also catch, the rules scored as a fraud model "
                 "the fraud engine (type check, then account almost emptied, then pass-through) and its final "
                 "metrics (precision, recall, F1, F2, accuracy, FPR, FNR, confusion matrix), isFlaggedFraud, ledger breaks",
        "next": ["Explain the rules", "Show flagged transactions", "Overview of the ledger", "How the data was cleaned"],
    },
    {
        "id": "flagged",
        "label": "Show flagged transactions",
        "about": "a table of flagged rows to review (the highest amounts, bursts, frequent transfers)",
        "next": ["Unusually large amounts", "Frequent transfers", "Compare with the fraud label", "Explain the rules"],
    },
    {
        "id": "rules",
        "label": "Explain the rules",
        "about": "what the five rules are (large amount, burst, frequent transfer, account emptied, pass-through), "
                 "their thresholds, how Rules 4-5 were observed on the training days, the train/test split by "
                 "simulated day, why Rules 1-3 alone are not a fraud model",
        "next": ["Overview of the ledger", "Unusually large amounts", "Frequent transfers", "How the data was cleaned"],
    },
    {
        "id": "cleaning",
        "label": "How the data was cleaned",
        "about": "how PySpark read, cleaned and processed the file: schema, each cleaning step and how many rows "
                 "it removed, partitions, runtime, the Spark pipeline",
        "next": ["Overview of the ledger", "Explain the rules", "Show the project code", "Compare with the fraud label"],
    },
    {
        "id": "code",
        "label": "Show the project code",
        "about": "the source files of the Spark job, the agent and this desk",
        "next": ["How the data was cleaned", "Explain the rules", "Overview of the ledger", "Transaction types"],
    },
]

BY_ID = {q["id"]: q for q in QUESTIONS}
START_CHIPS = ["Overview of the ledger", "Insights dashboard", "Unusually large amounts", "How the data was cleaned"]
NEEDS_DATA = {"overview", "dashboard", "types", "large", "frequent", "labels", "flagged", "cleaning"}

IDENTITY = (
    "I am the fraud analyst for the PaySim ledger, 6.3 million synthetic mobile-money transactions. "
    "I answer questions about this ledger: its size, the transaction types, amounts and percentiles, "
    "unusually large amounts, frequent transfers, how PySpark cleaned the file, and how the rules compare "
    "with the file's fraud label. A matching row is potentially unusual, not confirmed fraud."
)
