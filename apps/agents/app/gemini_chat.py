"""Gemini chat client that keeps thought signatures on tool-call turns.

Google shut down gemini-2.5-flash on 1 December 2026. Requests that still
name it are served by gemini-3.5-flash-lite. Gemini 3 requires every
functionCall part in the current turn to carry the thought_signature the
model returned with that call. langchain-google-genai 2.x drops the field
when it converts the response into an AIMessage, so the follow-up request
after the first tool result 400s with:

    Function call is missing a thought_signature in functionCall parts.

This module patches response parsing so the signature rides on
AIMessage.additional_kwargs, then writes it back onto the next request.
When a signature is missing (history restored from before this fix),
Google's documented skip sentinel is sent so the turn can still complete.
"""
from __future__ import annotations

import base64
from typing import Any, Sequence

from langchain_core.messages import AIMessage, BaseMessage
from langchain_google_genai import ChatGoogleGenerativeAI as _ChatGoogleGenerativeAI
from langchain_google_genai import chat_models as _chat_models

THOUGHT_SIGNATURES_KEY = "gemini_thought_signatures"
SKIP_THOUGHT_SIGNATURE = "skip_thought_signature_validator"

_PARSE_PATCHED = False


def _signature_to_wire(value: Any) -> str | None:
    """Normalise a proto/bytes/base64 signature to the REST base64 string."""
    if value is None or value == b"" or value == "":
        return None
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    return str(value)


def signatures_from_candidate(candidate: Any) -> list[dict[str, Any]]:
    """Read function-call thought signatures off a Gemini response candidate."""
    content = getattr(candidate, "content", None)
    parts = getattr(content, "parts", None) or []
    out: list[dict[str, Any]] = []
    for part in parts:
        function_call = getattr(part, "function_call", None)
        name = getattr(function_call, "name", None) if function_call is not None else None
        if not name:
            continue
        out.append({
            "name": name,
            "id": getattr(function_call, "id", None) or None,
            "signature": _signature_to_wire(getattr(part, "thought_signature", None)),
        })
    return out


def attach_signatures(message: AIMessage, signatures: list[dict[str, Any]]) -> AIMessage:
    if not signatures:
        return message
    kwargs = dict(message.additional_kwargs or {})
    kwargs[THOUGHT_SIGNATURES_KEY] = signatures
    message.additional_kwargs = kwargs
    return message


def signatures_from_message(message: AIMessage) -> list[dict[str, Any]]:
    raw = (message.additional_kwargs or {}).get(THOUGHT_SIGNATURES_KEY) or []
    return [item for item in raw if isinstance(item, dict)]


def _patch_response_parser() -> None:
    """Keep thought signatures when 2.x converts a candidate into an AIMessage."""
    global _PARSE_PATCHED
    if _PARSE_PATCHED:
        return
    original = _chat_models._parse_response_candidate

    def _parse_response_candidate(response_candidate: Any, streaming: bool = False) -> AIMessage:
        message = original(response_candidate, streaming=streaming)
        return attach_signatures(message, signatures_from_candidate(response_candidate))

    _chat_models._parse_response_candidate = _parse_response_candidate
    _PARSE_PATCHED = True


def _function_call_parts(content: Any) -> list[Any]:
    parts = []
    for part in getattr(content, "parts", None) or []:
        function_call = getattr(part, "function_call", None)
        if function_call is not None and getattr(function_call, "name", None):
            parts.append(part)
    return parts


def inject_thought_signatures(request: Any, messages: Sequence[BaseMessage]) -> None:
    """Write captured signatures back onto functionCall parts of the next request.

    History restore rebuilds AIMessage(tool_calls=…) without the original
    model parts, so the signature has to be copied from additional_kwargs
    (or from the persisted tool-call record that filled those kwargs).
    """
    ai_with_tools = [
        message for message in messages
        if isinstance(message, AIMessage) and message.tool_calls
    ]
    model_turns = [
        content for content in (getattr(request, "contents", None) or [])
        if _function_call_parts(content)
    ]
    for message, content in zip(ai_with_tools, model_turns):
        signatures = signatures_from_message(message)
        for index, part in enumerate(_function_call_parts(content)):
            if getattr(part, "thought_signature", None):
                continue
            signature = None
            if index < len(signatures):
                signature = signatures[index].get("signature")
            # Parallel calls carry the signature on the first functionCall
            # part only. A missing signature on that first part is what 400s.
            if not signature and index == 0:
                signature = SKIP_THOUGHT_SIGNATURE
            if signature:
                part.thought_signature = signature
    # Any function-call turn the zip did not cover (parser/history drift)
    # still needs a signature on its first call or Gemini 3 rejects it.
    paired = min(len(ai_with_tools), len(model_turns))
    for content in model_turns[paired:]:
        parts = _function_call_parts(content)
        if parts and not getattr(parts[0], "thought_signature", None):
            parts[0].thought_signature = SKIP_THOUGHT_SIGNATURE


class ChatGoogleGenerativeAI(_ChatGoogleGenerativeAI):
    """ChatGoogleGenerativeAI that round-trips Gemini 3 thought signatures."""

    def __init__(self, **kwargs: Any) -> None:
        _patch_response_parser()
        super().__init__(**kwargs)

    def _prepare_request(self, messages: list[BaseMessage], **kwargs: Any) -> Any:
        request = super()._prepare_request(messages, **kwargs)
        inject_thought_signatures(request, messages)
        return request


_patch_response_parser()
