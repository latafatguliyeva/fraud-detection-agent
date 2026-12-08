"""LangChain chat models for this desk. Local OpenAI-compatible API, no Dataiku.

The key is read from the environment variable OPENAI_API_KEY or from
.streamlit/secrets.toml. It is never written into the project.
"""

import json
import os
import re
import time
from pathlib import Path

os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("LANGSMITH_TRACING", "false")

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult

ROOT = Path(__file__).resolve().parents[3]
# Same split as the BirBank churn agent: terra answers the question, luna runs the
# orchestrator and writes the reply. Luna is also the fallback if terra fails.
MAIN_MODEL = "gpt-5.6-terra"
HELPER_MODEL = "gpt-5.6-luna"
FALLBACK_MODEL = "gpt-5.6-luna"
LAST_ERROR = ""


class LLMError(Exception):
    pass


# USD per 1M tokens (input, output). Longest name wins.
PRICES = {
    "gpt-5.6-terra": (2.00, 12.00),
    "gpt-5.6-luna": (0.20, 1.20),
    "gpt-5.6-sol": (4.00, 20.00),
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}


def cost_usd(model, tokens_in, tokens_out):
    name = model or ""
    match = next((key for key in sorted(PRICES, key=len, reverse=True)
                  if name == key or name.startswith(key)), None)
    if not match:
        return 0.0
    price_in, price_out = PRICES[match]
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


class LLMResult:
    def __init__(self, data, model, tokens_in, tokens_out, seconds):
        self.data, self.model = data, model
        self.tokens_in, self.tokens_out, self.seconds = tokens_in, tokens_out, seconds
        self.cost = cost_usd(model, tokens_in, tokens_out)


def _parse_json(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise LLMError("the model did not return JSON")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"invalid JSON from the model: {exc}")


def _usage(msg, system, user):
    usage = getattr(msg, "usage_metadata", None) or {}
    return int(usage.get("input_tokens") or (len(system) + len(user)) // 4), int(usage.get("output_tokens") or 0)


def _safe(err):
    text = re.sub(r"sk-[A-Za-z0-9_\-]+", "[key]", str(err))
    return f"{type(err).__name__}: {text[:160]}"


def load_env():
    """Read big-data-project/.env into the environment. Existing variables win."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            if line.startswith("sk-") and not os.environ.get("OPENAI_API_KEY"):
                os.environ["OPENAI_API_KEY"] = line
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and not os.environ.get(key):
            os.environ[key] = value


def _read_secret(name):
    path = ROOT / ".streamlit" / "secrets.toml"
    if not path.exists():
        return ""
    match = re.search(rf'^{re.escape(name)}\s*=\s*"([^"]*)"', path.read_text(encoding="utf-8"), re.M)
    if match:
        return match.group(1).strip()
    match = re.search(rf"^{re.escape(name)}\s*=\s*'([^']*)'", path.read_text(encoding="utf-8"), re.M)
    return match.group(1).strip() if match else ""


def api_key():
    load_env()
    return (os.environ.get("OPENAI_API_KEY") or _read_secret("OPENAI_API_KEY") or "").strip()


def model_name():
    return MAIN_MODEL


class OpenAIBackend:
    schema_in_prompt = False

    def __init__(self, key, base_url="", timeout=25):
        self.api_key, self.base_url, self.timeout = key, base_url, timeout
        self._models = {}

    def chat(self, model, reasoning_effort=None):
        key = (model, reasoning_effort or "")
        if key not in self._models:
            from langchain_openai import ChatOpenAI
            kw = dict(model=model, api_key=self.api_key, base_url=self.base_url or None,
                      timeout=self.timeout, max_retries=1, temperature=1)
            if reasoning_effort and reasoning_effort != "omit":
                kw["reasoning_effort"] = reasoning_effort
            try:
                self._models[key] = ChatOpenAI(**kw)
            except TypeError:
                kw.pop("reasoning_effort", None)
                self._models[key] = ChatOpenAI(**kw)
        return self._models[key]

    def invoke(self, model, messages, schema, max_tokens, reasoning_effort=None):
        response_format = {"type": "json_schema", "json_schema": {"name": "agent_output", "strict": True, "schema": schema}}
        effort = reasoning_effort
        while True:
            try:
                return self.chat(model, effort).bind(
                    response_format=response_format, max_completion_tokens=max_tokens).invoke(messages)
            except Exception as exc:
                if not effort or "reasoning" not in str(exc).lower():
                    raise
                effort = "low" if effort == "none" else None


class _FakeChatModel(BaseChatModel):
    fn: object
    model_name: str = "fake"

    @property
    def _llm_type(self):
        return "fake-json"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = next((m.content for m in messages if isinstance(m, SystemMessage)), "")
        user = next((m.content for m in messages if isinstance(m, HumanMessage)), "")
        schema = ((kwargs.get("response_format") or {}).get("json_schema") or {}).get("schema") or {}
        data = self.fn(system, user, schema)
        msg = AIMessage(content=json.dumps(data), usage_metadata={
            "input_tokens": (len(system) + len(user)) // 4, "output_tokens": 40,
            "total_tokens": (len(system) + len(user)) // 4 + 40,
        })
        return ChatResult(generations=[ChatGeneration(message=msg)])


class FakeBackend:
    schema_in_prompt = False

    def __init__(self, fn):
        self.fn = fn

    def invoke(self, model, messages, schema, max_tokens, reasoning_effort=None):
        fn = self.fn
        return _FakeChatModel(fn=lambda _s, _u, _schema: fn(_s, _u, schema), model_name=model).invoke(
            messages, response_format={"json_schema": {"schema": schema}})


class LLMClient:
    def __init__(self, backend, model, fallback_model=None, reasoning_effort=None):
        self.backend, self.model = backend, model
        self.fallback_model = fallback_model if fallback_model and fallback_model != model else None
        self.reasoning_effort = reasoning_effort

    def complete_json(self, system, user, schema, max_tokens=700):
        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        last = None
        for model in [self.model] + ([self.fallback_model] if self.fallback_model else []):
            start = time.time()
            try:
                msg = self.backend.invoke(model, messages, schema, max_tokens, self.reasoning_effort)
            except Exception as exc:
                last = exc
                continue
            if getattr(msg, "additional_kwargs", {}).get("refusal"):
                last = LLMError("the model refused")
                continue
            tokens_in, tokens_out = _usage(msg, system, user)
            return LLMResult(_parse_json(msg.content), model, tokens_in, tokens_out, time.time() - start)
        raise LLMError(_safe(last) if last else "the model did not answer")


def get_clients():
    """Terra for the extractor, luna for the orchestrator and the responder. None without a key."""
    global LAST_ERROR
    key = api_key()
    if not key:
        LAST_ERROR = ""
        return None
    try:
        base = (os.environ.get("OPENAI_BASE_URL") or _read_secret("OPENAI_BASE_URL") or "").strip()
        backend = OpenAIBackend(key, base)
        return {
            "main": LLMClient(backend, MAIN_MODEL, FALLBACK_MODEL, "low"),
            "helper": LLMClient(backend, HELPER_MODEL, None, "none"),
        }
    except Exception as exc:
        LAST_ERROR = _safe(exc)
        return None


def get_client():
    clients = get_clients()
    return clients["helper"] if clients else None


def enabled():
    return get_clients() is not None


def status_line():
    if api_key():
        return f"Language model: {MAIN_MODEL} · orchestrator and replies: {HELPER_MODEL}"
    return "Language model: off · put OPENAI_API_KEY in .env · keyword router"
