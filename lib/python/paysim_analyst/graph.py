"""LangGraph flow for one message.

    masking → orchestrator → extractor (only when the route is a ledger question) → post_processing

The responder is called by turn.py after this graph, the same split as the churn assistant.
No checkpointer. The client object stays in memory for this call only.
"""

import operator
import time
from typing import Annotated, Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from paysim_analyst.extractor import extract
from paysim_analyst.guards import check_input, InputRejected
from paysim_analyst.orchestrator import orchestrate
from paysim_analyst.privacy import redact


def _merge(left, right):
    out = dict(left or {})
    out.update(right or {})
    return out


class AgentState(TypedDict, total=False):
    text: str
    history: List[str]
    active: str
    awaiting: str                      # the agent's last message (often a question the user is now answering)
    prev_language: str
    clients: Dict[str, Any]
    masked: str
    redacted: List[str]
    masked_history: List[str]
    rejected: Optional[tuple]
    guard: Any
    query: str
    route: Optional[str]
    route_error: Optional[str]
    language: Optional[str]
    question_id: Optional[str]
    facts: List[tuple]
    action: Optional[str]
    sample_rows: Optional[int]
    min_fraud: Optional[int]
    all_fraud: Optional[bool]
    usage: Annotated[List[tuple], operator.add]
    step_seconds: Annotated[Dict[str, float], _merge]


def _timed(name, fn, *args):
    started = time.time()
    try:
        res = fn(*args)
        result = res[-1] if isinstance(res, tuple) else res
        usage = [(result.tokens_in, result.tokens_out, getattr(result, "cost", 0.0), getattr(result, "seconds", 0.0))]
    except Exception as exc:
        res, usage = exc, []
    return res, usage, {name: round(time.time() - started, 2)}


def masking_node(state: AgentState):
    try:
        check_input(state["text"])
    except InputRejected as exc:
        return {"rejected": (exc.code, exc.message), "masked": "", "redacted": []}
    masked, found = redact(state["text"])
    history = [redact(item)[0][:300] for item in (state.get("history") or []) if item][-6:]
    awaiting = redact(state.get("awaiting") or "")[0][:400]
    return {"masked": masked, "query": masked, "redacted": found, "masked_history": history, "rejected": None,
            "awaiting": awaiting}


def orchestrator_node(state: AgentState):
    res, usage, secs = _timed(
        "orchestrator", orchestrate, state["clients"]["helper"], state["masked"],
        state["masked_history"], state.get("active") or "", state.get("prev_language") or "en",
        state.get("awaiting") or "",
    )
    if isinstance(res, Exception):
        return {"guard": None, "route": None, "route_error": f"{type(res).__name__}: {str(res)[:140]}",
                "usage": usage, "step_seconds": secs}
    route, language, guard, _result = res
    update = {"guard": guard, "route": route, "language": language, "usage": usage, "step_seconds": secs}
    if guard.verdict == "sanitize":
        update["query"] = guard.sanitized_text
    return update


def extractor_node(state: AgentState):
    res, usage, secs = _timed(
        "extractor", extract, state["clients"].get("main") or state["clients"]["helper"], state["query"],
        state["masked_history"], state.get("active") or "", state.get("awaiting") or "",
    )
    if isinstance(res, Exception):
        return {"question_id": None, "route_error": f"{type(res).__name__}: {str(res)[:140]}",
                "usage": usage, "step_seconds": secs}
    action, qid, facts, rows, least, all_fraud, _result = res
    return {"action": action, "question_id": qid, "facts": facts, "sample_rows": rows, "min_fraud": least,
            "all_fraud": all_fraud,
            "usage": usage, "step_seconds": secs}


def post_processing_node(state: AgentState):
    return {}


def _after_masking(state: AgentState):
    return "post_processing" if state.get("rejected") else "orchestrator"


def _after_orchestrator(state: AgentState):
    guard = state.get("guard")
    if guard is None or guard.verdict == "block":
        return "post_processing"
    return "extractor" if state.get("route") == "question" else "post_processing"


def build_graph():
    graph = StateGraph(AgentState)
    for name, fn in (
        ("masking", masking_node), ("orchestrator", orchestrator_node),
        ("extractor", extractor_node), ("post_processing", post_processing_node),
    ):
        graph.add_node(name, fn)
    graph.add_edge(START, "masking")
    graph.add_conditional_edges("masking", _after_masking, ["orchestrator", "post_processing"])
    graph.add_conditional_edges("orchestrator", _after_orchestrator, ["extractor", "post_processing"])
    graph.add_edge("extractor", "post_processing")
    graph.add_edge("post_processing", END)
    return graph.compile()


APP = build_graph()
