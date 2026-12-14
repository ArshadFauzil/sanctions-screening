"""The LLM layer: prompt, case input, cache, retries, token accounting (plan §6).

Everything provider-specific sits behind get_llm(); everything else talks to a
LangChain chat model through one call:

    chat.with_structured_output(Adjudication, include_raw=True).invoke(messages)

so tests substitute a fake model, and switching Gemini <-> Groq is configuration.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from common.names import normalize
from common.reference_tables import NICKNAME_MAP, TRANSLITERATION_MAP
from phase3_blocking.blocking import individual_score
from phase4_adjudication.profiles import CandidateProfile
from phase4_adjudication.rules import Customer, PrecheckResult
from phase4_adjudication.schemas import Adjudication

PROMPT_DIR = Path(__file__).parent / "prompts"
DEFAULT_PROMPT = "adjudicate_v1"
MAX_ALIASES = 5            # per candidate, closest to the customer name: bounds prompt length
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


# ---------------------------------------------------------------------------
# provider
# ---------------------------------------------------------------------------

def get_llm(role: str = "adjudicator"):
    """(chat model, model name) from configuration: LLM_PROVIDER = gemini | groq | ollama,
    LLM_MODEL to override the default model. Temperature 0 — which still does not make a
    hosted model deterministic (Phase 5 measures the flip rate)."""
    provider = os.environ.get("LLM_PROVIDER", "gemini").lower()
    model = os.environ.get("LLM_MODEL")
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        model = model or "gemini-2.5-flash"
        return ChatGoogleGenerativeAI(model=model, temperature=0), model
    if provider == "groq":
        from langchain_groq import ChatGroq
        model = model or "openai/gpt-oss-120b"
        return ChatGroq(model=model, temperature=0), model
    if provider == "ollama":
        from langchain_ollama import ChatOllama  # optional: uv add langchain-ollama
        model = model or "qwen2.5:3b"
        return ChatOllama(model=model, temperature=0), model
    raise ValueError(f"unknown LLM_PROVIDER {provider!r}: use gemini, groq or ollama")


# ---------------------------------------------------------------------------
# prompt and case input
# ---------------------------------------------------------------------------

def load_prompt(version: str = DEFAULT_PROMPT) -> tuple[str, str]:
    """(prompt text, first 12 hex of its SHA-256). The hash goes into every output
    record, so any result can be traced to the exact prompt that produced it."""
    text = (PROMPT_DIR / f"{version}.md").read_text(encoding="utf-8")
    return text, hashlib.sha256(text.encode()).hexdigest()[:12]


def _closest_names(customer_name: str, profile: CandidateProfile) -> list[str]:
    """Primary name first, then the MAX_ALIASES aliases most similar to the customer."""
    q = normalize(customer_name).split()
    primary, aliases = profile.names[0], profile.names[1:]
    ranked = sorted(aliases, key=lambda a: -individual_score(q, normalize(a).split()))  # stable sort
    return [primary] + ranked[:MAX_ALIASES]


def _name_facts(customer_name: str, names: list[str]) -> list[str]:
    """Table equivalences between a customer token and a listed token (plan §6:
    give the model facts instead of asking it to recall them)."""
    q = set(normalize(customer_name).split())
    listed = {t for n in names for t in normalize(n).split()}
    facts = set()
    for a in q:
        for b in listed - q:
            if b in NICKNAME_MAP.get(a, ()):
                facts.add(f"nickname: {a} = {b}")
            elif b in TRANSLITERATION_MAP.get(a, ()):
                facts.add(f"spelling variants: {a} = {b}")
    return sorted(facts)


YOB_WORDS = {"agree": "agrees", "absent": "not available", "disagree": "differs", "unknown": "not available"}


def build_case_input(customer: Customer, candidates: list[tuple[str, CandidateProfile, PrecheckResult]]) -> dict:
    """The JSON the model sees. Names, places and settled facts only — no labels,
    no uids, no outcomes (the uid would let a model 'recognise' a famous entry)."""
    if customer.subject_type == "individual":
        cust = {"name": customer.name, "type": "individual", "city": customer.city, "country": customer.country}
    else:
        cust = {"name": customer.name, "type": "entity", "registration_country": customer.registration_country}
    out = []
    for cid, prof, pre in candidates:
        names = _closest_names(customer.name, prof)
        c = {"id": cid, "entry_type": prof.entry_type, "names": names,
             "name_facts": _name_facts(customer.name, names)}
        if customer.subject_type == "individual":
            c["listed_places"] = [loc.text for loc in prof.locations]
            c["year_of_birth"] = ("several listed" if pre.n_birth_years > 1 else YOB_WORDS[pre.yob])
        out.append(c)
    return {"customer": cust, "candidates": out}


def render_messages(case: dict, errors: list[str] | None = None, prompt_version: str = DEFAULT_PROMPT):
    text, _ = load_prompt(prompt_version)
    body = "Input:\n```json\n" + json.dumps(case, ensure_ascii=False, indent=1) + "\n```"
    if errors:
        body += ("\n\nYour previous answer was rejected for these reasons. Answer again, fixing them:\n- "
                 + "\n- ".join(errors))
    return [SystemMessage(content=text), HumanMessage(content=body)]


# ---------------------------------------------------------------------------
# cache
# ---------------------------------------------------------------------------

def cache_key(model: str, prompt_sha: str, case: dict, errors: list[str] | None) -> str:
    blob = json.dumps([model, prompt_sha, case, errors or []], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


class ResponseCache:
    """SQLite file of validated-parse responses, keyed by cache_key(). A re-run of
    an unchanged case costs nothing and returns the same answer, which makes
    development reproducible. Phase 5 turns it off to measure run-to-run flips."""

    def __init__(self, path: Path | str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute("CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def get(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM responses WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO responses VALUES (?, ?)", (key, value))
        self.db.commit()


# ---------------------------------------------------------------------------
# the judge
# ---------------------------------------------------------------------------

class LLMUnavailable(Exception):
    """The provider could not be reached or refused (after retries). The graph
    turns this into possible_match + llm_unreliable — never false_positive."""


@dataclass
class JudgeResult:
    adjudication: Adjudication | None
    error: str | None = None
    meta: dict = field(default_factory=dict)


def _is_retryable(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if status is not None:
        return int(status) in RETRYABLE_STATUS
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    return any(s in text for s in ("rate limit", "resource exhausted", "resourceexhausted", "timeout",
                                   "temporarily unavailable", "429", "503"))


class LLMJudge:
    """Callable: case input (+ validation errors from a previous try) -> JudgeResult."""

    kind = "llm"

    def __init__(self, chat, model_name: str, cache: ResponseCache | None = None,
                 prompt_version: str = DEFAULT_PROMPT, max_tries: int = 5, sleep=time.sleep):
        self.structured = chat.with_structured_output(Adjudication, include_raw=True)
        self.model_name = model_name
        self.cache = cache
        self.prompt_version = prompt_version
        self.prompt_sha = load_prompt(prompt_version)[1]
        self.max_tries = max_tries
        self.sleep = sleep

    def __call__(self, case: dict, errors: list[str] | None = None) -> JudgeResult:
        meta = {"model": self.model_name, "prompt_sha": self.prompt_sha, "cache_hit": False,
                "input_tokens": 0, "output_tokens": 0, "latency_ms": 0}
        key = cache_key(self.model_name, self.prompt_sha, case, errors)
        if self.cache and (hit := self.cache.get(key)):
            return JudgeResult(Adjudication.model_validate_json(hit), None, meta | {"cache_hit": True})

        messages = render_messages(case, errors, self.prompt_version)
        t0 = time.monotonic()
        for attempt in range(1, self.max_tries + 1):
            try:
                out = self.structured.invoke(messages)
                break
            except Exception as exc:  # noqa: BLE001 - classify, then retry or give up
                if not _is_retryable(exc) or attempt == self.max_tries:
                    raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc
                self.sleep(float(2 ** (attempt - 1)))
        meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
        usage = getattr(out.get("raw"), "usage_metadata", None) or {}
        meta["input_tokens"] = usage.get("input_tokens", 0)
        meta["output_tokens"] = usage.get("output_tokens", 0)

        parsed = out.get("parsed")
        if parsed is None:
            return JudgeResult(None, f"output did not parse: {out.get('parsing_error')}", meta)
        if self.cache:
            self.cache.put(key, parsed.model_dump_json())
        return JudgeResult(parsed, None, meta)
