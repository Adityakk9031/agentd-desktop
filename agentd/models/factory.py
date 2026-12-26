"""Build LangChain chat models from a ModelSpec."""

from typing import Any, Dict

from agentd.models.config import ModelConfigError, ModelSpec, current_effort

# What each provider calls the effort setting
_EFFORT_ARGUMENT = {
    "openai": "reasoning_effort", "xai": "reasoning_effort", "anthropic": "reasoning_effort",
    "google_genai": "thinking_level", "openrouter": "reasoning_effort", "groq": "reasoning_effort",
    "deepseek": "reasoning_effort",
}


def effort_argument(spec: ModelSpec):
    """(argument name, value) for the effort in force, or None when it does not apply."""
    effort = current_effort()
    name = _EFFORT_ARGUMENT.get(spec.provider)
    return (name, effort) if effort and name and name not in spec.params else None


def is_effort_error(exc: Exception) -> bool:
    """True when a model refused the request because it does not take an effort setting."""
    text = str(exc).lower()
    return any(word in text for word in ("reasoning_effort", "reasoning effort", "thinking_level", "thinking level", "thinking is not", "does not support reasoning", "reasoningeffort"))


class MissingProviderPackage(ModelConfigError):
    """The integration package for a provider is not installed."""


# Providers whose LangChain classes accept `max_retries` and `timeout`.
_RETRY_AWARE = {"openai", "anthropic", "google_genai", "xai", "groq", "mistralai", "deepseek", "openrouter"}

# Provider SDKs retry failed requests themselves (Google's up to 6 times with
# growing waits). That delays switching to the next model in a fallback
# chain, so keep their retries short. Override per model with `params`.
DEFAULT_MAX_RETRIES = 3
DEFAULT_TIMEOUT_SECONDS = 120

# Room for one answer of a Claude model that langchain-anthropic does not know yet. It would allow 4096 tokens then,
# and a longer file the agent writes is cut off in the middle. Every current Claude model can write this much.
CLAUDE_ANSWER_TOKENS = 32_000


def _kwargs(spec: ModelSpec) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {}
    if spec.provider in _RETRY_AWARE:
        kwargs["max_retries"] = DEFAULT_MAX_RETRIES
        kwargs["timeout"] = DEFAULT_TIMEOUT_SECONDS
    if spec.provider == "anthropic":
        kwargs["streaming"] = True  # a long answer takes minutes: the timeout then counts from one piece to the next
    effort = effort_argument(spec)
    if effort:
        kwargs[effort[0]] = effort[1]
    kwargs.update(spec.params)
    if spec.base_url:
        kwargs["base_url"] = spec.base_url
    if spec.temperature is not None:
        kwargs["temperature"] = spec.temperature
    key = spec.api_key()
    if key:
        info = spec.info
        kwargs[info.key_kwarg if info else "api_key"] = key
    return kwargs


def _missing_package_error(spec: ModelSpec, exc: ImportError) -> MissingProviderPackage:
    package = spec.info.package if spec.info else f"the LangChain integration for '{spec.provider}'"
    return MissingProviderPackage(
        f"Model {spec.id} needs {package}. Install it with: pip install {package}  ({exc})"
    )


def build_chat_model(spec: ModelSpec):
    """Create a chat model; raises MissingProviderPackage / ModelConfigError."""
    from langchain.chat_models import init_chat_model

    if spec.needs_key() and not spec.api_key():
        raise ModelConfigError(
            f"Model {spec.id} needs an API key in {' or '.join(spec.key_envs())}"
        )
    try:
        from agentd.models.usage import Counter

        model = init_chat_model(spec.model, model_provider=spec.provider, callbacks=[Counter(spec.id)], **_kwargs(spec))
        if spec.provider == "anthropic" and "max_tokens" not in spec.params and not getattr(model, "profile", None):
            model.max_tokens = CLAUDE_ANSWER_TOKENS
        return model
    except ImportError as exc:
        raise _missing_package_error(spec, exc) from exc
    except ValueError as exc:
        raise ModelConfigError(f"Cannot create model {spec.id}: {exc}") from exc
