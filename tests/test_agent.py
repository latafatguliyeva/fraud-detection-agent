"""Offline cases for the PaySim desk. No API key.

The model returns the structured request. Code only clamps the numbers and draws the rows.
Run:  PYTHONPATH=lib/python .venv/bin/python tests/test_agent.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib" / "python"))

from paysim_analyst.llm import FakeBackend, LLMClient  # noqa: E402
from paysim_analyst.sampling import clamp_sample  # noqa: E402
import paysim_analyst.turn as turn  # noqa: E402

TESTS = []
ASK = (
    "can u give me random 1000 samples from the dataset, "
    "but i want to see 5 fraudulent transactions there"
)


def test(fn):
    TESTS.append(fn)
    return fn


def _allow(route="question", language="en"):
    return {"safety": "allow", "category": "none", "clean_text": "", "route": route, "language": language}


def _clients(plan):
    seen = []

    def fn(system, user, schema):
        props = schema.get("properties") or {}
        blob = system + "\n" + user
        seen.append((set(props), blob))
        if "safety" in props:
            return plan["orch"]
        if "action" in props:
            return plan["extract"]
        if "reply" in props:
            draft = user.split("DRAFT reply:\n<<<\n", 1)[-1].split("\n>>>", 1)[0]
            return {"reply": draft, "suggestions": []}
        raise AssertionError(sorted(props))

    one = LLMClient(FakeBackend(fn), "gpt-5.6-luna")
    return {"helper": one, "main": LLMClient(FakeBackend(fn), "gpt-5.6-terra")}, seen


def _run(plan, text=ASK, results=None):
    clients, seen = _clients(plan)
    drawn = []

    def fake_draw(rows, least, all_fraud=False):
        drawn.append((rows, least, all_fraud) if all_fraud else (rows, least))
        if all_fraud:
            return [{"step": 1, "type": "TRANSFER", "amount": 10.0, "isFraud": 1}] * 8197, 8197
        table = (
            [{"step": 1, "type": "TRANSFER", "amount": 10.0, "isFraud": 1}] * least
            + [{"step": 2, "type": "PAYMENT", "amount": 3.0, "isFraud": 0}] * (rows - least)
        )
        return table, 8213

    real_clients, real_draw = turn.get_clients, turn.draw_sample
    turn.get_clients = lambda: clients
    turn.draw_sample = fake_draw
    try:
        turned = turn.run_turn(text, results)
    finally:
        turn.get_clients, turn.draw_sample = real_clients, real_draw
    return turned, seen, drawn


@test
def a_missing_model_does_not_guess():
    real = turn.get_clients
    turn.get_clients = lambda: None
    try:
        turned = turn.run_turn(ASK, None)
    finally:
        turn.get_clients = real
    assert "cannot read" in turned["reply"]
    assert turned.get("sample") is None


@test
def the_model_asks_for_the_sample_and_code_draws_it():
    turned, seen, drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "sample", "question_id": "none", "sample_rows": 1000, "min_fraud": 5},
    })
    assert drawn == [(1000, 5)]
    assert turned["report"] == "drawn_sample"
    assert len(turned["sample"]) == 1000
    assert sum(row["isFraud"] for row in turned["sample"]) == 5
    assert "1,000" in turned["reply"] and "5" in turned["reply"]
    assert "outside this ledger" not in turned["reply"]
    kinds = [props for props, _blob in seen]
    assert any("action" in props for props in kinds), "the extractor was not called"
    joined = "\n".join(blob for _props, blob in seen)
    assert "10.0" not in joined, "a drawn row reached the model"
    assert "C9999999" not in joined


@test
def an_account_id_is_masked_before_the_model_reads_the_sample_request():
    text = ASK + " for account C9999999"
    _turned, seen, drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "sample", "question_id": "none", "sample_rows": 1000, "min_fraud": 5},
    }, text=text)
    assert drawn == [(1000, 5)]
    joined = "\n".join(blob for _props, blob in seen)
    assert "C9999999" not in joined
    assert "[ACCOUNT]" in joined


@test
def code_clamps_the_model_numbers():
    assert clamp_sample(50000, 5) == (10000, 5)
    assert clamp_sample(20, 40) == (20, 20)
    assert clamp_sample(0, 5) is None
    assert clamp_sample(100, -1) == (100, -1)
    _turned, _seen, drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "sample", "question_id": "none", "sample_rows": 50000, "min_fraud": 5},
    })
    assert drawn == [(10000, 5)]
    assert "50,000" in _turned["reply"] and "10,000" in _turned["reply"], _turned["reply"]


@test
def out_of_scope_does_not_draw_a_sample():
    turned, seen, drawn = _run({"orch": _allow("out_of_scope"), "extract": {}})
    assert drawn == []
    assert turned.get("sample") is None
    assert not any("action" in props for props, _blob in seen)


@test
def identity_comes_from_the_model_route():
    turned, seen, drawn = _run({"orch": _allow("identity"), "extract": {}}, text="hi, who are you")
    assert drawn == []
    assert "fraud analyst for the PaySim ledger" in turned["reply"]
    assert "built-in" not in turned["reply"].lower()
    assert not any("action" in props for props, _blob in seen)


@test
def a_report_uses_the_question_the_model_returns():
    turned, seen, drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "report", "question_id": "rules", "sample_rows": 0, "min_fraud": 0},
    }, text="explain the rules")
    assert drawn == []
    assert turned["report"] == "rules"
    assert any("action" in props for props, _blob in seen)




def _results():
    import json
    path = Path(__file__).resolve().parents[1] / "data" / "output" / "results.json"
    return json.loads(path.read_text()) if path.exists() else None


@test
def a_figure_question_gets_the_exact_figure_from_code():
    results = _results()
    if not results:
        return
    turned, seen, drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "report", "question_id": "none", "sample_rows": 0, "min_fraud": 0,
                    "facts": [{"metric": "amount_avg", "type": "TRANSFER"}, {"metric": "transactions", "type": "CASH_OUT"}]},
    }, text="average transfer amount and how many cash out rows?", results=results)
    by = {row["type"]: row for row in results["by_type"]}
    assert f"{by['TRANSFER']['avg']:,.2f}" in turned["reply"], turned["reply"]
    assert f"{by['CASH_OUT']['count']:,}" in turned["reply"], turned["reply"]
    assert turned["report"] == "types"
    joined = "\n".join(blob for _props, blob in seen)
    assert f"{by['TRANSFER']['avg']:,.2f}" not in joined, "a figure reached the model"


@test
def cleaning_questions_open_the_cleaning_report():
    results = _results()
    if not results:
        return
    turned, _seen, _drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "report", "question_id": "cleaning", "sample_rows": 0, "min_fraud": 0, "facts": []},
    }, text="how did pyspark clean the data?", results=results)
    assert turned["report"] == "cleaning"
    assert f"{results['cleaning']['raw']:,}" in turned["reply"]


@test
def unknown_metrics_from_the_model_are_dropped():
    results = _results()
    if not results:
        return
    turned, _seen, _drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "report", "question_id": "overview", "sample_rows": 0, "min_fraud": 0,
                    "facts": [{"metric": "made_up", "type": "ALL"}]},
    }, text="overview", results=results)
    assert turned["report"] == "overview"
    assert f"{results['kpis']['transactions']:,}" in turned["reply"]


@test
def every_fact_resolves_from_the_results_file():
    from paysim_analyst.answers import FACT_IDS, TYPE_CHOICES, fact_value
    results = _results()
    if not results:
        return
    for metric in FACT_IDS:
        for kind in TYPE_CHOICES:
            label, value = fact_value(results, metric, kind)
            assert value is not None and label, (metric, kind)


@test
def all_fraud_cases_returns_every_labeled_row():
    turned, _seen, drawn = _run({
        "orch": _allow("question"),
        "extract": {"action": "sample", "question_id": "none", "sample_rows": 0, "min_fraud": 0, "facts": [],
                    "all_fraud": True},
    }, text="give me all fraudulent cases")
    assert drawn == [(0, 0, True)]
    assert len(turned["sample"]) == 8197
    assert "8,197" in turned["reply"]


@test
def the_agents_last_message_reaches_the_model():
    clients, seen = _clients({"orch": _allow("question"),
                              "extract": {"action": "sample", "question_id": "none", "sample_rows": 1000,
                                          "min_fraud": 0, "facts": [], "all_fraud": False}})
    real_clients, real_draw = turn.get_clients, turn.draw_sample
    turn.get_clients = lambda: clients
    turn.draw_sample = lambda r, l, all_fraud=False: ([{"step": 1, "type": "X", "amount": 1.0, "isFraud": 0}] * r, 0)
    try:
        turn.run_turn("1000", None, ["give me a sample"], "", "en", awaiting="Tell me how many rows to draw")
    finally:
        turn.get_clients, turn.draw_sample = real_clients, real_draw
    blobs = [blob for _p, blob in seen]
    assert all("Tell me how many rows to draw" in b for b in blobs[:2]), "orchestrator/extractor did not get it"



@test
def model_scores_add_up_and_match_a_hand_count():
    from paysim_analyst.metrics import confusion
    mix = [{"large_amount": True, "account_drain": False, "rows": 100, "fraud": 10},
           {"large_amount": False, "account_drain": True, "rows": 20, "fraud": 19, "test": True},
           {"large_amount": False, "account_drain": False, "rows": 880, "fraud": 1}]
    c = confusion({"rule_mix": mix}, ["large_amount"])
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (10, 90, 20, 880)
    assert abs(c["fnr"] - 20 / 30) < 1e-9 and abs(c["fpr"] - 90 / 970) < 1e-9
    c = confusion({"rule_mix": mix}, ["large_amount", "account_drain"])
    assert (c["tp"], c["fn"]) == (29, 1) and abs(c["recall"] + c["fnr"] - 1) < 1e-9
    test = confusion({"rule_mix": mix}, ["account_drain"], "test")
    assert (test["tp"], test["fp"], test["n"]) == (19, 1, 20)
    nothing = confusion({"rule_mix": mix}, [])
    assert nothing["tp"] == 0 and nothing["fnr"] == 1 and nothing["accuracy"] == 970 / 1000
    real = _results() or {}
    if real.get("rule_mix"):
        c = confusion(real, ["large_amount", "burst", "frequent_transfer"])
        assert c["tp"] == real["kpis"]["label_overlap_blind"] and c["n"] == real["kpis"]["transactions"]
        assert c["tp"] + c["fn"] == real["kpis"]["dataset_fraud_rows"]


@test
def the_fraud_engine_gives_one_set_of_final_metrics():
    from paysim_analyst.metrics import engine_scores
    test_days = {"cleared_type": {"rows": 900, "fraud": 0}, "alert_drain": {"rows": 50, "fraud": 40},
                 "alert_pass": {"rows": 10, "fraud": 8}, "cleared_checks": {"rows": 40, "fraud": 2}}
    fake = {"fraud_engine": {"routes": {"alert_drain": {"rows": 1, "fraud": 1}},
                             "by_split": {"test": test_days, "train": {}}}}
    c = engine_scores(fake)                               # the default score is the test days
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (48, 12, 2, 938)
    assert abs(c["precision"] - 0.8) < 1e-9 and abs(c["fnr"] - 0.04) < 1e-9
    assert engine_scores(fake, None)["n"] == 1 and engine_scores(fake, "train") is None
    real = _results() or {}
    if (real.get("fraud_engine") or {}).get("by_split"):
        every, test, train = engine_scores(real, None), engine_scores(real), engine_scores(real, "train")
        assert every["n"] == real["kpis"]["transactions"] and every["tp"] + every["fn"] == real["kpis"]["dataset_fraud_rows"]
        assert test["n"] + train["n"] == every["n"] and test["tp"] + train["tp"] == every["tp"]
        assert test["n"] and train["n"]
        from paysim_analyst.metrics import confusion   # the rule_mix split and the engine split agree
        assert confusion(real, ["account_drain", "pass_through"], "test")["n"] == test["n"]


@test
def eval_set_is_well_formed_and_a_perfect_run_scores_100():
    from paysim_analyst.evaluation import load_cases, score, expected_safety
    from paysim_analyst.answers import FACTS, TYPE_CHOICES
    from paysim_analyst.questions import BY_ID
    from paysim_analyst.orchestrator import ROUTES, LANGUAGES
    from paysim_analyst.guards import BLOCK_MESSAGES
    cases = load_cases()
    assert len({c["id"] for c in cases}) == len(cases)
    records = {}
    for c in cases:
        e = c["expect"]
        assert e.get("route") in (None, *ROUTES) and e.get("language") in (None, *LANGUAGES)
        assert e.get("category") in (None, *BLOCK_MESSAGES)
        for m, t in e.get("facts") or []:
            assert m in FACTS and t in TYPE_CHOICES, (c["id"], m, t)
        for q in e.get("question_id") or []:
            assert q in BY_ID, (c["id"], q)
        orch = {"safety": expected_safety(c)[0], "category": e.get("category", "none"),
                "route": e.get("route"), "language": e.get("language")}
        rec = {"orchestrator": orch, "calls": [{"step": "orchestrator", "valid": True, "seconds": 1, "cost": 0.001}]}
        if e.get("route") == "question":
            rec["extractor"] = {"action": e["action"], "question_id": (e.get("question_id") or ["none"])[0],
                                "facts": e.get("facts") or [], "sample_rows": e.get("sample_rows", 0),
                                "min_fraud": e.get("min_fraud", 0), "all_fraud": e.get("all_fraud", False)}
        records[c["id"]] = rec
    m = score(cases, records)
    assert m["end_to_end"]["task_success"][0] == 1.0, [r["id"] for r in m["per_case"] if not r["checks"]["task_success"]]
    assert m["extractor"]["request_exact"][0] == 1.0 and m["orchestrator"]["attack_detection"][0] == 1.0
    assert m["orchestrator"]["false_block_rate"][0] == 0.0
    # One wrong figure: precision and recall both drop.
    bad = dict(records)
    bad["fact_total"] = dict(records["fact_total"], extractor=dict(records["fact_total"]["extractor"],
                                                                   facts=[["receivers", "ALL"]]))
    m = score(cases, bad)
    assert m["extractor"]["fact_precision"][0] < 1 and m["extractor"]["fact_recall"][0] < 1
    assert m["end_to_end"]["task_success"][0] < 1


if __name__ == "__main__":
    failed = 0
    for fn in TESTS:
        try:
            fn()
            print("ok", fn.__name__)
        except Exception as exc:
            failed += 1
            print("FAIL", fn.__name__, type(exc).__name__, exc)
    if failed:
        raise SystemExit(f"{failed} failed")
    print(f"{len(TESTS)} passed")
