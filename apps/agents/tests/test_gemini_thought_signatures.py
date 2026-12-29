"""Gemini 3 rejects a tool-call follow-up whose functionCall has no thought signature.

langchain-google-genai 2.x drops that field, which is why every agent turn
that used a tool started 400ing after Google began serving gemini-2.5-flash
with gemini-3.5-flash-lite.
"""
from __future__ import annotations

import base64
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.gemini_chat import (
    SKIP_THOUGHT_SIGNATURE,
    THOUGHT_SIGNATURES_KEY,
    attach_signatures,
    inject_thought_signatures,
    signatures_from_candidate,
    signatures_from_message,
)
from app.providers import GOOGLE_MODEL, build_llm, normalise_model


def _candidate(parts):
    return SimpleNamespace(content=SimpleNamespace(parts=parts))


def _fc_part(name: str, signature: bytes | None, call_id: str | None = None):
    return SimpleNamespace(
        function_call=SimpleNamespace(name=name, id=call_id),
        thought_signature=signature,
    )


def test_signatures_are_read_off_function_call_parts():
    raw = b"thought-bytes"
    candidate = _candidate([
        SimpleNamespace(function_call=None, thought_signature=None, text="thinking"),
        _fc_part("contract_search", raw, "call_1"),
        _fc_part("renewal_advice", None, "call_2"),
    ])
    assert signatures_from_candidate(candidate) == [
        {"name": "contract_search", "id": "call_1", "signature": base64.b64encode(raw).decode("ascii")},
        {"name": "renewal_advice", "id": "call_2", "signature": None},
    ]


def test_attach_signatures_lands_on_additional_kwargs():
    message = AIMessage(content="", tool_calls=[{"id": "1", "name": "contract_search", "args": {}}])
    attach_signatures(message, [{"name": "contract_search", "id": "1", "signature": "abc"}])
    assert signatures_from_message(message)[0]["signature"] == "abc"
    assert message.additional_kwargs[THOUGHT_SIGNATURES_KEY][0]["name"] == "contract_search"


def test_inject_writes_the_captured_signature_onto_the_next_request():
    signature = base64.b64encode(b"real-signature").decode("ascii")
    part = SimpleNamespace(
        function_call=SimpleNamespace(name="contract_search"),
        thought_signature=None,
    )
    request = SimpleNamespace(contents=[
        SimpleNamespace(role="user", parts=[SimpleNamespace(function_call=None, text="how many?")]),
        SimpleNamespace(role="model", parts=[part]),
    ])
    messages = [
        HumanMessage(content="how many?"),
        AIMessage(
            content="",
            tool_calls=[{"id": "tc1", "name": "contract_search", "args": {}}],
            additional_kwargs={THOUGHT_SIGNATURES_KEY: [
                {"name": "contract_search", "id": "tc1", "signature": signature},
            ]},
        ),
        ToolMessage(content="{}", tool_call_id="tc1"),
    ]
    inject_thought_signatures(request, messages)
    assert part.thought_signature == signature


def test_inject_uses_the_skip_sentinel_when_history_has_no_signature():
    part = SimpleNamespace(
        function_call=SimpleNamespace(name="contract_search"),
        thought_signature=None,
    )
    request = SimpleNamespace(contents=[SimpleNamespace(role="model", parts=[part])])
    messages = [
        AIMessage(content="", tool_calls=[{"id": "tc1", "name": "contract_search", "args": {}}]),
    ]
    inject_thought_signatures(request, messages)
    assert part.thought_signature == SKIP_THOUGHT_SIGNATURE


def test_retired_google_models_fold_onto_the_current_one():
    assert GOOGLE_MODEL == "gemini-3.5-flash-lite"
    assert normalise_model("google", "gemini-2.5-flash") == GOOGLE_MODEL
    assert normalise_model("google", "gemini-2.5-pro") == GOOGLE_MODEL
    assert normalise_model("openai", "gpt-4.1") == "gpt-4.1"


def test_google_client_is_the_signature_preserving_subclass():
    llm = build_llm("google", "gemini-2.5-flash", streaming=False, api_key="test-key-not-used")
    assert llm.model.endswith(GOOGLE_MODEL)
    assert llm.__class__.__module__ == "app.gemini_chat"
    # thinking_budget=0 is invalid on the replacement model.
    assert llm.thinking_budget is None
