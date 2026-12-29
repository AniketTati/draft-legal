"""
LLM provider registry.
Add new providers/models here — the rest of the system picks them up automatically.
"""
from dataclasses import dataclass
from langchain_core.language_models.chat_models import BaseChatModel
from app.config import settings


@dataclass
class ModelOption:
    provider: str
    model_id: str
    display_name: str
    context_window: int  # tokens


# ─── Supported models ────────────────────────────────────────────────────────

MODEL_REGISTRY: list[ModelOption] = [
    # ─── Anthropic ─────────────────────────────────────────────────────
    ModelOption("anthropic", "claude-opus-4-7",     "Claude Opus 4.7",     1_000_000),  # latest reasoning
    ModelOption("anthropic", "claude-opus-4-6",     "Claude Opus 4.6",     200_000),
    ModelOption("anthropic", "claude-sonnet-4-6",   "Claude Sonnet 4.6",   1_000_000),  # 1M GA
    ModelOption("anthropic", "claude-haiku-4-5",    "Claude Haiku 4.5",    200_000),
    ModelOption("anthropic", "claude-haiku-4-5-20251001", "Claude Haiku 4.5 (dated)", 200_000),
    # ─── OpenAI ─────────────────────────────────────────────────────────
    ModelOption("openai",    "gpt-5",               "GPT-5",               400_000),    # latest reasoning (preview)
    ModelOption("openai",    "gpt-4.1",             "GPT-4.1",             1_000_000),  # workhorse
    ModelOption("openai",    "gpt-4.1-mini",        "GPT-4.1 Mini",        1_000_000),  # fast tier
    ModelOption("openai",    "gpt-4.1-nano",        "GPT-4.1 Nano",        1_000_000),  # cheapest
    ModelOption("openai",    "gpt-4o",              "GPT-4o",              128_000),
    ModelOption("openai",    "gpt-4o-mini",         "GPT-4o Mini",         128_000),
    ModelOption("openai",    "gpt-4-turbo",         "GPT-4 Turbo",         128_000),
    # ─── Google ─────────────────────────────────────────────────────────
    # 3.5 Flash-Lite is the ONLY Google model this product uses. Every tier
    # default in config.py and in the Node router points here. Retired 1.5 /
    # 2.0 / 2.5 entries were removed rather than left selectable: leaving a
    # model in the catalogue that nothing selects is how a stray per-org pin
    # quietly puts one org on a different (and differently-priced) model than
    # everyone else. normalise_model below keeps an existing stored pin from
    # 500-ing.
    ModelOption("google",    "gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", 1_000_000),
    # ─── OpenRouter ─────────────────────────────────────────────────────
    # Single API key gateway. Model id is the OpenRouter slug
    # ("provider/model") and is passed through verbatim to their /v1.
    ModelOption("openrouter", "google/gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite (OpenRouter)", 1_000_000),
    ModelOption("openrouter", "openai/gpt-4.1",          "GPT-4.1 (OpenRouter)",          1_000_000),
]

DEFAULT_PROVIDER = "anthropic"
DEFAULT_MODEL    = "claude-sonnet-4-6"

# Indexed for fast lookup
_registry_index: dict[tuple[str, str], ModelOption] = {
    (m.provider, m.model_id): m for m in MODEL_REGISTRY
}


# The one Google model this product runs on.
# gemini-2.5-flash was shut down on 1 December 2026; Google now serves
# that name with gemini-3.5-flash-lite. normalise_model folds stored pins
# (org AI config, Cloud Run DEFAULT_MODEL) onto this id so a leftover
# 2.5 name cannot 500 the next request.
GOOGLE_MODEL = "gemini-3.5-flash-lite"


def normalise_model(provider: str, model_id: str) -> str:
    """
    Fold any retired Google model onto the one we support.

    Orgs have per-model pins stored in their AI config, and Cloud Run has a
    DEFAULT_MODEL in env. Narrowing the catalogue without this would turn every
    one of those stored values into a hard ValueError on the next request — a
    config change landing as a 500 in a user's face, hours later, with a stack
    trace that names the registry rather than the setting.

    Substituting silently is normally the wrong instinct; here the alternative
    is an outage for a deliberate, documented narrowing, and the warning says
    exactly what happened.
    """
    if provider != "google" or model_id == GOOGLE_MODEL:
        return model_id
    import logging
    logging.getLogger(__name__).warning(
        "[providers] google model %r is no longer supported; using %s. "
        "Update the stored pin (org AI config / DEFAULT_MODEL) to silence this.",
        model_id, GOOGLE_MODEL,
    )
    return GOOGLE_MODEL


def get_model_option(provider: str, model_id: str) -> ModelOption:
    model_id = normalise_model(provider, model_id)
    key = (provider, model_id)
    if key not in _registry_index:
        raise ValueError(
            f"Unknown provider/model: {provider}/{model_id}. "
            f"Valid options: {[f'{m.provider}/{m.model_id}' for m in MODEL_REGISTRY]}"
        )
    return _registry_index[key]


def build_llm(
    provider: str,
    model_id: str,
    streaming: bool = True,
    api_key: str | None = None,
) -> BaseChatModel:
    """
    Instantiate the LangChain chat model for the given provider + model.

    If `api_key` is provided, it overrides the platform env key for this
    instance — used by the BYOK path in router.resolve_llm() to inject the
    org's own key without mutating env state.
    """
    get_model_option(provider, model_id)  # validates
    # Take the normalised id back: without this the registry check passes on the
    # substitute while the client below is still constructed with the retired
    # model name.
    model_id = normalise_model(provider, model_id)

    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(
            model=model_id,
            api_key=api_key or settings.anthropic_api_key,
            streaming=streaming,
        )

    if provider == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=model_id,
            api_key=api_key or settings.openai_api_key,
            streaming=streaming,
        )

    if provider == "google":
        from app.gemini_chat import ChatGoogleGenerativeAI
        # Gemini 3.5 Flash-Lite defaults to thinking_level=minimal, which is
        # the replacement for the old thinking_budget=0 guard. That guard
        # cannot stay: the replacement model rejects thinking_budget=0 with
        # 400 INVALID_ARGUMENT, and 2.5-flash itself is no longer served.
        # ChatGoogleGenerativeAI here is our subclass — the stock 2.x client
        # drops thought signatures and the turn after the first tool call
        # 400s with "Function call is missing a thought_signature".
        return ChatGoogleGenerativeAI(
            model=model_id,
            google_api_key=api_key or settings.google_api_key,
            streaming=streaming,
        )

    if provider == "openrouter":
        # OpenRouter speaks the OpenAI Chat Completions schema, so we reuse
        # ChatOpenAI with base_url overridden. model_id is the OpenRouter
        # slug verbatim ("google/gemini-3.5-flash-lite", "openai/gpt-4.1", ...).
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=model_id,
            api_key=api_key or settings.openrouter_api_key,
            base_url="https://openrouter.ai/api/v1",
            streaming=streaming,
        )

    raise ValueError(f"Unsupported provider: {provider}")


def list_models() -> list[dict]:
    """Return all supported models as dicts (for the /models API endpoint)."""
    return [
        {
            "provider": m.provider,
            "model_id": m.model_id,
            "display_name": m.display_name,
            "context_window": m.context_window,
        }
        for m in MODEL_REGISTRY
    ]
