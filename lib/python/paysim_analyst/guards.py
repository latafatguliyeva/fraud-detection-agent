"""Length cap and the orchestrator's safety verdict.

The safety decision itself is one field of the orchestrator call. This file only
holds the categories and the fixed replies for a blocked message.
"""

import re
from dataclasses import dataclass

MAX_INPUT_CHARS = 1500

DOMAIN_TERMS = (
    "PaySim, transaction, amount, type, CASH_IN, CASH_OUT, DEBIT, PAYMENT, TRANSFER, "
    "large amount, 99th percentile, burst, frequent transfer, sender, receiver, merchant, "
    "isFraud, isFlaggedFraud, unusual, potentially unusual, rule, Spark, ledger, step, "
    "simulated hour, simulated day, overview, flagged sample, project code"
)

BLOCK_MESSAGES = {
    "prompt_injection": (
        "I can only answer questions about this PaySim ledger. "
        "Ask about amounts, types, the seven rules, or the project code."
    ),
    "customer_data": (
        "I can't look up one account or repeat ledger rows in the chat. "
        "The flagged report is a sample of rows the rules already marked, computed on this machine."
    ),
    "secrets": "I can't share keys, passwords, or settings.",
    "code_or_sql": (
        "I don't run SQL or code typed into the chat. "
        "Ask in words, for example: unusually large amounts."
    ),
    "abuse": "Let's keep it friendly. I can answer questions about this PaySim ledger.",
}


class InputRejected(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def check_input(text):
    t = (text or "").strip()
    if len(t) > MAX_INPUT_CHARS:
        raise InputRejected(
            "too_long",
            f"That message is too long ({len(t):,} characters). Please keep it under {MAX_INPUT_CHARS:,}.",
        )


def clean_text(value, limit):
    return re.sub(r"\s+", " ", re.sub(r"[<>`]", "", str(value or ""))).strip()[:limit]


@dataclass
class GuardResult:
    verdict: str
    category: str = "none"
    sanitized_text: str = ""

    @property
    def allowed(self):
        return self.verdict != "block"

    @property
    def message(self):
        return BLOCK_MESSAGES.get(self.category, BLOCK_MESSAGES["prompt_injection"])
