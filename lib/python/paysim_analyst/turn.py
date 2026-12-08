"""Run one chat turn.

The model decides the route and the request. Code reads the figures, draws the sample and fills the
placeholders. If the model is off, the desk says so and does not guess the intent.
"""

from paysim_analyst.answers import FACTS, facts_draft, question_draft, values
from paysim_analyst.graph import APP
from paysim_analyst.llm import get_clients
from paysim_analyst.questions import BY_ID, IDENTITY, NEEDS_DATA, START_CHIPS
from paysim_analyst.responder import fill, respond
from paysim_analyst.insights import sample_insights, sample_values
from paysim_analyst.sampling import MAX_SAMPLE, clamp_sample, draw_sample

SCOPE = ("its size, the transaction types, amounts and percentiles, unusually large amounts, frequent transfers, "
         "how PySpark cleaned the file, the rules, and how they compare with the fraud label")
CONVERSATION = {
    "greeting": "Hi. I am the fraud analyst for the PaySim ledger. Ask about this ledger and I will answer and open a "
                "report under the answer. A matching row is potentially unusual, not confirmed fraud.",
    "identity": IDENTITY,
    "thanks": "Anytime. Ask about the ledger whenever you want the next report.",
    "goodbye": "Goodbye. The reports stay on this machine.",
    "small_talk": f"I stay on this PaySim ledger: {SCOPE}.",
    "out_of_scope": f"That is outside what this desk does. I can answer about this PaySim ledger: {SCOPE}.",
    "unknown": f"I don't have that figure in this analysis. I can answer about {SCOPE}.",
}


def _empty_usage():
    return {"in": 0, "out": 0, "cost": 0.0, "seconds": 0.0, "calls": 0}


def _usage_from(state, extra=None):
    total = _empty_usage()
    for item in (state or {}).get("usage") or []:
        total["in"] += int(item[0] or 0)
        total["out"] += int(item[1] or 0)
        total["cost"] += float(item[2] or 0) if len(item) > 2 else 0
        total["seconds"] += float(item[3] or 0) if len(item) > 3 else 0
        total["calls"] += 1
    if extra is not None:
        total["in"] += int(extra.tokens_in or 0)
        total["out"] += int(extra.tokens_out or 0)
        total["cost"] += float(extra.cost or 0)
        total["seconds"] += float(extra.seconds or 0)
        total["calls"] += 1
    return total


def _unavailable(detail):
    return _package(
        "The language model is off or did not answer, so I cannot read that message. Please try again.",
        None, START_CHIPS, None, [{"name": "Model", "detail": detail}], "en", _empty_usage(),
    )


def _package(reply, report, chips, title, trace, language, usage, note=""):
    if note:
        reply = reply.rstrip() + "\n\n" + note
    return {
        "reply": reply, "report": report, "chips": chips, "title": title,
        "trace": trace, "language": language, "usage": usage,
    }


def _speak(client, draft, text, situation, language):
    try:
        reply, result = respond(client, draft, text, situation, language)
        how = "numbers filled by code" if "[[" in draft else "wording"
        return reply, how, result
    except Exception:
        return draft, "draft kept", None


SAMPLE_DRAFT = (
    "Here is a random sample of [[sample_n]] transactions from this ledger. "
    "[[fraud_n]] of them are marked isFraud in the file. "
    "Most are [[top_type]] ([[top_share]]), the median amount is [[median_amount]], and [[large_n]] rows would be "
    "flagged by the large-amount rule. The insights are under the table. "
    "The label belongs to the dataset. It is not a decision that the row is fraud."
)
CAPPED = "You asked for [[asked_n]] rows; [[why]], so the table has [[sample_n]]. "



ALL_FRAUD_DRAFT = (
    "Here are all [[sample_n]] transactions the file marks isFraud. "
    "Most are [[top_type]] ([[top_share]]), the median amount is [[median_amount]], and [[large_n]] rows would be "
    "flagged by the large-amount rule. The insights are under the table. "
    "The label belongs to the dataset. It is not a decision by this desk."
)


def _drawn(helper, rows, least, text, lang, mask, orch, state, note, all_fraud=False, results=None):
    table, available = draw_sample(rows, least, all_fraud=all_fraud) if all_fraud else draw_sample(rows, least)
    if not table:
        reply = "The sample pool is not on this machine yet. Run ./run_analysis.sh, then ask again."
        return _package(reply, None, START_CHIPS, None, [mask, orch], lang, _usage_from(state), note)
    marked = sum(row["isFraud"] for row in table)
    asked = int(state.get("sample_rows") or 0)
    draft = ALL_FRAUD_DRAFT if all_fraud else SAMPLE_DRAFT
    why = ""
    if not all_fraud and asked > len(table):
        why = (f"the desk draws at most {MAX_SAMPLE:,}" if asked > MAX_SAMPLE
               else "the file does not have that many matching rows")
        draft = CAPPED + draft
    figures = {"sample_n": f"{len(table):,}", "fraud_n": f"{marked:,}", "asked_n": f"{asked:,}", "why": why,
               **sample_values(sample_insights(table, results))}
    reply_template, how, spoken = _speak(helper, draft, text, "sample", lang)
    reply = fill(reply_template, figures)
    out = _package(reply, "drawn_sample", ["Compare with the fraud label", "Unusually large amounts", "Explain the rules"],
                   "Ledger sample",
                   [mask, orch, {"name": "Extractor", "detail": f"sample {rows}/{least}"},
                    {"name": "Responder", "detail": how}],
                   lang, _usage_from(state, spoken), note)
    out["sample"] = table
    return out


def run_turn(text, results, history=None, active="", language="en", awaiting=""):
    clients = get_clients()
    if clients is None:
        return _unavailable("off")
    helper = clients["helper"]
    try:
        state = APP.invoke({
            "text": text, "history": list(history or []), "active": active or "",
            "prev_language": language or "en", "clients": clients, "awaiting": awaiting or "",
        })
    except Exception:
        return _unavailable("unavailable")

    if state.get("rejected"):
        return _package(state["rejected"][1], None, START_CHIPS, None,
                        [{"name": "Mask", "detail": "message too long"}], language, _empty_usage())

    found = state.get("redacted") or []
    note = "Identifiers in that message were removed before the model read it." if found else ""
    mask = {"name": "Mask", "detail": f"{len(found)} identifier(s) removed" if found else "clean"}
    lang = state.get("language") or language or "en"
    guard = state.get("guard")

    if guard is None:
        return _unavailable("orchestrator unavailable")
    if guard.verdict == "block":
        return _package(
            guard.message, None, START_CHIPS, None,
            [mask, {"name": "Orchestrator", "detail": f"blocked · {guard.category}"}], lang,
            _usage_from(state), note,
        )

    route = state.get("route")
    orch = {"name": "Orchestrator", "detail": f"{route} · {lang}" + (" · sanitized" if guard.verdict == "sanitize" else "")}
    if route != "question":
        draft = CONVERSATION.get(route, CONVERSATION["unknown"])
        reply, how, spoken = _speak(helper, draft, text, route, lang)
        return _package(reply, None, START_CHIPS, None, [mask, orch, {"name": "Responder", "detail": how}],
                        lang, _usage_from(state, spoken), note)

    if state.get("route_error") and not state.get("action"):
        reply, how, spoken = _speak(
            helper, "I could not finish reading that, so I did not open a report. Please ask again.",
            text, "unavailable", lang,
        )
        return _package(reply, None, START_CHIPS, None,
                        [mask, orch, {"name": "Extractor", "detail": "call failed"},
                         {"name": "Responder", "detail": how}],
                        lang, _usage_from(state, spoken), note)

    if state.get("action") == "sample" and state.get("all_fraud"):
        return _drawn(helper, 0, 0, text, lang, mask, orch, state, note, all_fraud=True, results=results)
    if state.get("action") == "sample":
        spec = clamp_sample(state.get("sample_rows"), state.get("min_fraud"))
        if spec:
            return _drawn(helper, spec[0], spec[1], text, lang, mask, orch, state, note, results=results)
        reply, how, spoken = _speak(
            helper,
            "Tell me how many rows to draw from this ledger (up to 10,000), and how many of them should be marked isFraud.",
            text, "sample", lang,
        )
        return _package(reply, None, START_CHIPS, None,
                        [mask, orch, {"name": "Extractor", "detail": "sample, no size"},
                         {"name": "Responder", "detail": how}],
                        lang, _usage_from(state, spoken), note)

    qid = state.get("question_id")
    facts = state.get("facts") or []
    if facts and results:
        draft, fact_values, fact_report = facts_draft(results, facts)
        qid = qid if qid in BY_ID else fact_report
        detail = ", ".join(f"{m}/{t}" for m, t in facts)
        reply_template, how, spoken = _speak(helper, draft, text, "figures", lang)
        reply = fill(reply_template, fact_values)
        question = BY_ID[qid]
        return _package(reply, qid, question["next"], question["label"],
                        [mask, orch, {"name": "Extractor", "detail": f"{qid} · {detail}"},
                         {"name": "Responder", "detail": how}],
                        lang, _usage_from(state, spoken), note)

    if facts and qid not in BY_ID:
        qid = FACTS[facts[0][0]][1]                     # no results yet: open the report that will hold it
    if not qid or qid == "none":
        reply, how, spoken = _speak(helper, CONVERSATION["unknown"], text, "unknown", lang)
        return _package(
            reply, None, START_CHIPS, None,
            [mask, orch, {"name": "Extractor", "detail": "none"}, {"name": "Responder", "detail": how}],
            lang, _usage_from(state, spoken), note,
        )

    question = BY_ID[qid]
    draft = question_draft(qid, results)
    reply_template, how, spoken = _speak(helper, draft, text, qid, lang)
    reply = fill(reply_template, values(results) if "[[" in draft else {})
    report = "waiting" if qid in NEEDS_DATA and not results else qid
    return _package(
        reply, report, question["next"], question["label"],
        [mask, orch, {"name": "Extractor", "detail": qid}, {"name": "Responder", "detail": how}],
        lang, _usage_from(state, spoken), note,
    )
