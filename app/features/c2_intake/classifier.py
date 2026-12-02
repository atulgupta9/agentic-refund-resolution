"""C2-01 intake: the OpenAI model turns the customer's reason text into a typed reason code.

Before every call (ADR-1) the text goes through guard.guard_text: the injection check refuses it,
or personal data is masked. The model's answer is constrained to the
reason codes by a strict JSON schema and checked again in code. Anything that is not a valid code
(an API error, a timeout, no key, a bad answer) gives no code: the customer picks a chip instead.
The model never guesses for the customer, and `reason_label_gt` is never read here.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional

import yaml

from app.features.c2_intake.guard import guard_text
from app.features.c2_intake.reasons import REASON_CODES

log = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parents[3] / "prompts" / "intake_reason" / "v1.yaml"
MAX_TEXT = 1000

Source = Literal["llm", "refused", "fallback"]


@dataclass(frozen=True)
class ReasonResult:
    code: Optional[str]          # None means: show the chips
    source: Source
    prompt: str                  # "intake_reason v1.0.0"
    model: Optional[str] = None
    flags: tuple[str, ...] = ()  # injection flags when refused
    detail: str = ""             # why there is no code (never the customer's text)
    masked: bool = False         # redaction changed the text before the call

    @property
    def ask_chips(self) -> bool:
        return self.code is None


@dataclass(frozen=True)
class Prompt:
    id: str
    version: str
    system: str
    user_template: str
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.id} v{self.version}"


def load_prompt(path: Path = PROMPT_PATH) -> Prompt:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    codes = "\n".join(f"  - {c}: {d}" for c, d in REASON_CODES.items())
    params = dict(raw.get("model_params") or {})
    params.pop("response_format", None)  # built in code below
    return Prompt(id=raw["id"], version=str(raw["version"]),
                  system=raw["system"].format(codes=codes),
                  user_template=raw["user_template"], params=params)


def _schema() -> dict[str, Any]:
    return {"name": "intake_reason", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": ["reason_code"],
        "properties": {"reason_code": {"type": "string", "enum": list(REASON_CODES)}}}}


def _is_reasoning_model(model: str) -> bool:
    return model.startswith(("gpt-5", "o1", "o3", "o4"))


class ReasonClassifier:
    """`client` is an OpenAI client (or a fake with the same `chat.completions.create`)."""

    def __init__(self, client: Any = None, model: Optional[str] = None,
                 prompt: Optional[Prompt] = None) -> None:
        self.client = client
        self.model = model or os.environ.get("OPENAI_MODEL") or "gpt-5-mini"
        self.prompt = prompt or load_prompt()

    def _result(self, code: Optional[str], source: Source, called: bool = False, **kw: Any) -> ReasonResult:
        """`called`: the model was called, so the model name goes on the result."""
        return ReasonResult(code=code, source=source, prompt=self.prompt.label,
                            model=self.model if called else None, **kw)

    def _request(self, text: str) -> dict[str, Any]:
        params = dict(self.prompt.params)
        if not _is_reasoning_model(self.model):
            params.pop("reasoning_effort", None)
            params["temperature"] = 0
        return dict(model=self.model,
                    messages=[{"role": "system", "content": self.prompt.system},
                              {"role": "user", "content": self.prompt.user_template.format(reason_text=text)}],
                    response_format={"type": "json_schema", "json_schema": _schema()}, **params)

    def classify(self, text: str) -> ReasonResult:
        text = (text or "").strip()
        if not text:
            return self._result(None, "fallback", detail="empty text")
        if len(text) > MAX_TEXT:
            return self._result(None, "fallback", detail=f"text longer than {MAX_TEXT} characters")
        g = guard_text(text, "chat")
        if g.blocked_by == "masking_unavailable":
            return self._result(None, "fallback", detail="PII masking unavailable, so the text was not sent")
        if not g.allowed:
            return self._result(None, "refused", flags=g.flags, detail="injection check refused the text")
        masked = g.text
        if self.client is None:
            return self._result(None, "fallback", detail="no OpenAI client configured (OPENAI_API_KEY unset)")
        try:
            resp = self.client.chat.completions.create(**self._request(masked))
            content = resp.choices[0].message.content or ""
            code = json.loads(content).get("reason_code")
        except Exception as e:  # API error, timeout, bad JSON: the chips take over
            log.warning("intake classifier failed: %s", type(e).__name__)
            return self._result(None, "fallback", called=True, masked=masked != text,
                                detail=f"model call failed ({type(e).__name__})")
        if code not in REASON_CODES:
            return self._result(None, "fallback", called=True, masked=masked != text,
                                detail="model answer is not a reason code")
        return self._result(code, "llm", called=True, masked=masked != text)


def openai_client_from_env() -> Any:
    """The OpenAI client for every C2/C3/C5 model call. When LangSmith tracing is on (O2-01), it is
    wrapped so each call shows up with its prompt, reply, tokens and cost. Only guarded, masked
    text is ever sent, so only that is traced."""
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        return None
    from openai import OpenAI

    from app.features.o2_observability.tracing import tracing_enabled
    client = OpenAI(timeout=float(os.environ.get("OPENAI_TIMEOUT_S", "15")), max_retries=1)
    if tracing_enabled():
        from langsmith.wrappers import wrap_openai
        client = wrap_openai(client)
    return client


def llm_trace(case_id: str, step: str):
    """Tags the model calls made inside it with the case, so LangSmith groups a return's graph runs
    and model calls in one thread (`thread_id` is the key the graph's runs use too). A no-op when
    tracing is off."""
    from app.features.o2_observability.tracing import project_name, tracing_enabled
    if not tracing_enabled():
        return contextlib.nullcontext()
    from langsmith import tracing_context
    return tracing_context(project_name=project_name(), tags=["cartnova", "llm", step],
                           metadata={"case_id": case_id, "thread_id": case_id, "step": step})


@lru_cache(maxsize=1)
def get_reason_classifier() -> ReasonClassifier:
    return ReasonClassifier(client=openai_client_from_env())
