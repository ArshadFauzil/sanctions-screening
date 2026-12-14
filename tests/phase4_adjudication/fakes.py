"""Test doubles for the LLM layer.

FakeChatModel imitates the one LangChain call llm.py makes:
    chat.with_structured_output(Adjudication, include_raw=True).invoke(messages)
which returns {"raw": AIMessage, "parsed": Adjudication | None, "parsing_error": ...}.
Each scripted item is either such a result, an Adjudication (wrapped for you),
or an Exception to raise — so retries, rate limits and malformed output can all
be exercised without a network or an API key.
"""

from __future__ import annotations

from langchain_core.messages import AIMessage

from phase4_adjudication.schemas import Adjudication


class HTTPError(Exception):
    def __init__(self, status_code: int, msg: str = "error"):
        super().__init__(f"{status_code} {msg}")
        self.status_code = status_code


def ok(adj: Adjudication, input_tokens: int = 1000, output_tokens: int = 200) -> dict:
    raw = AIMessage(content=adj.model_dump_json(), usage_metadata={
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens})
    return {"raw": raw, "parsed": adj, "parsing_error": None}


def malformed(text: str = "{not json") -> dict:
    return {"raw": AIMessage(content=text), "parsed": None, "parsing_error": ValueError("invalid JSON")}


class FakeChatModel:
    def __init__(self, script):
        self.script = list(script)
        self.calls: list = []
        self.schema = None

    def with_structured_output(self, schema, include_raw=False):
        self.schema = schema
        assert include_raw, "llm.py must ask for the raw message (token counts)"
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, Adjudication):
            return ok(item)
        return item
