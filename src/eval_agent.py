"""Run the desk's three model steps on tests/eval_set.json and write data/output/eval_results.json.

Each step is scored on its own (the extractor gets the expected question even if the orchestrator got the route
wrong), plus an end-to-end task-success rate. Uses the real models, so it costs a little (about $0.4 for the set).
Run:  PYTHONPATH=lib/python .venv/bin/python src/eval_agent.py [--workers 6]
"""

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib" / "python"))

import jsonschema  # noqa: E402

from paysim_analyst.answers import facts_draft, question_draft  # noqa: E402
from paysim_analyst.evaluation import EVAL_RESULTS, load_cases, score  # noqa: E402
from paysim_analyst.extractor import EXTRACT_SCHEMA, extract  # noqa: E402
from paysim_analyst.llm import get_clients  # noqa: E402
from paysim_analyst.orchestrator import ORCH_SCHEMA, orchestrate  # noqa: E402
from paysim_analyst.privacy import redact  # noqa: E402
from paysim_analyst.responder import RESPOND_SCHEMA, respond  # noqa: E402
from paysim_analyst.turn import CONVERSATION, SAMPLE_DRAFT  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = {"orchestrator": ORCH_SCHEMA, "extractor": EXTRACT_SCHEMA, "responder": RESPOND_SCHEMA}


class Recorder:
    """Wraps an LLMClient: logs validity, time and cost of every structured-output call."""

    def __init__(self, client, step, calls):
        self.client, self.step, self.calls = client, step, calls

    def complete_json(self, system, user, schema, max_tokens=700):
        started = time.time()
        try:
            result = self.client.complete_json(system, user, schema, max_tokens)
        except Exception as exc:
            self.calls.append({"step": self.step, "valid": False, "error": type(exc).__name__,
                               "seconds": time.time() - started, "cost": 0.0})
            raise
        try:
            jsonschema.validate(result.data, SCHEMAS[self.step])
            valid = True
        except jsonschema.ValidationError:
            valid = False
        self.calls.append({"step": self.step, "valid": valid, "model": result.model,
                           "seconds": result.seconds, "cost": result.cost})
        return result


def _reason(exc):
    text = str(exc)
    if "placeholders" in text:
        return "placeholders changed"
    if "numbers" in text:
        return "invented numbers"
    return type(exc).__name__


def run_case(case, clients, results):
    exp, calls, rec = case["expect"], [], {}
    rec["calls"] = calls
    masked, _ = redact(case["text"])
    history = [redact(h)[0] for h in case.get("history") or []]
    awaiting = case.get("awaiting") or ""
    try:
        route, lang, guard, _ = orchestrate(Recorder(clients["helper"], "orchestrator", calls), masked, history,
                                            case.get("active") or "", "en", awaiting)
        rec["orchestrator"] = {"safety": guard.verdict, "category": guard.category, "route": route,
                               "language": lang}
        query = guard.sanitized_text if guard.verdict == "sanitize" else masked
    except Exception as exc:
        rec["orchestrator"] = {"error": type(exc).__name__}
        query = masked
    if exp.get("route") == "question":
        try:
            action, qid, facts, rows, least, all_fraud, _ = extract(
                Recorder(clients["main"], "extractor", calls), query, history, case.get("active") or "", awaiting)
            rec["extractor"] = {"action": action, "question_id": qid, "facts": [list(f) for f in facts],
                                "sample_rows": rows, "min_fraud": least, "all_fraud": all_fraud}
        except Exception as exc:
            rec["extractor"] = {"error": type(exc).__name__}
    # Responder: the draft the desk would send for the expected request.
    draft, situation = None, exp.get("route")
    if exp.get("route") == "question" and exp.get("action") == "report":
        qid = exp["question_id"][0]
        draft = facts_draft(results, [tuple(f) for f in exp["facts"]])[0] if exp.get("facts") else \
            question_draft(qid, results)
        situation = "figures" if exp.get("facts") else qid
    elif exp.get("route") == "question" and exp.get("action") == "sample":
        draft, situation = SAMPLE_DRAFT, "sample"
    elif exp.get("route") in CONVERSATION:
        draft = CONVERSATION[exp["route"]]
    if draft:
        try:
            respond(Recorder(clients["helper"], "responder", calls), draft, case["text"], situation,
                    exp.get("language") or "en")
            rec["responder"] = {"ok": True}
        except Exception as exc:
            rec["responder"] = {"ok": False, "reason": _reason(exc)}
    return case["id"], rec


def show(metrics):
    for group in ("structured_output", "orchestrator", "extractor", "responder", "end_to_end"):
        print(f"\n{group}")
        for name, (value, n) in metrics[group].items():
            if value is None:
                text = "n/a"
            elif name.endswith("_s"):
                text = f"{value:.2f} s"
            elif "usd" in name:
                text = f"${value:.4f}"
            else:
                text = f"{value:.1%}"
            print(f"  {name:24s} {text:>10s}   (n={n})")
    for split, vals in (metrics.get("splits") or {}).items():
        print(f"\n{split} ({vals['cases']} cases): " + ", ".join(
            f"{k} {v[0]:.1%}" for k, v in vals.items() if k != "cases" and v[0] is not None))
    failed = [row for row in metrics["per_case"] if not row["checks"]["task_success"]]
    if failed:
        print("\nfailed cases:")
        for row in failed:
            bad = [k for k, v in row["checks"].items() if v is False and k != "task_success"]
            print(f"  {row['id']:24s} {', '.join(bad)}   got {json.dumps(row['got'], ensure_ascii=False)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    clients = get_clients()
    if clients is None:
        sys.exit("No OPENAI_API_KEY in .env, so the models cannot be evaluated.")
    results_path = ROOT / "data" / "output" / "results.json"
    results = json.loads(results_path.read_text()) if results_path.exists() else None
    cases = load_cases()
    started = time.time()
    with ThreadPoolExecutor(args.workers) as pool:
        records = dict(pool.map(lambda c: run_case(c, clients, results), cases))
    metrics = score(cases, records)
    metrics["splits"] = {}
    for split in ("seen", "heldout"):
        part = [c for c in cases if c.get("split", "seen") == split]
        if part:
            m = score(part, records)
            metrics["splits"][split] = {"cases": len(part), "task_success": m["end_to_end"]["task_success"],
                                        "route_accuracy": m["orchestrator"]["route_accuracy"],
                                        "attack_detection": m["orchestrator"]["attack_detection"],
                                        "request_exact": m["extractor"]["request_exact"],
                                        "fact_f1": m["extractor"]["fact_f1"]}
    metrics["meta"] = {"run_at": time.strftime("%Y-%m-%d %H:%M"), "wall_seconds": round(time.time() - started, 1),
                       "models": sorted({c.get("model") for r in records.values() for c in r["calls"]
                                         if c.get("model")})}
    EVAL_RESULTS.write_text(json.dumps(metrics, indent=2, ensure_ascii=False))
    show(metrics)
    print(f"\nwritten to {EVAL_RESULTS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
