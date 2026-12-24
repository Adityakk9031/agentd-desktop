"""What went wrong with a model, in words a person can act on. The raw text goes to the log."""
from __future__ import annotations

import re


def explain_error(exc: BaseException) -> str:
    text = str(exc)
    lowered = text.lower()
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if not isinstance(code, int):
        found = re.search(r"(?:error code|status(?: code)?|http)\D{0,3}(\d{3})\b", lowered) or re.match(r"\s*(\d{3})\b", text)
        code = int(found.group(1)) if found else None
    if "expired" in lowered and "key" in lowered:
        return "This API key has expired. Create a new key and try again."
    if code == 401 or re.search(r"invalid (x-)?api[- ]key|incorrect api key|api key not valid|unauthorized", lowered):
        return "The provider rejected this API key. Check that it was copied completely."
    if re.search(r"quota|insufficient|billing|credit balance", lowered) or code == 402:
        return "The key is valid but has no credit or quota left."
    if code == 429 or "rate limit" in lowered:
        return "The provider is limiting how fast this key may be used. Wait a minute and try again."
    if code in (500, 502, 503, 504, 529) or "overloaded" in lowered:
        return "The provider is busy or has a problem right now. Try again in a few minutes."
    if re.search(r"prompt is too long|context[_ ]length|maximum context|too many tokens", lowered):
        return "This conversation has become too long for the model. Start a new chat."
    if code == 404 or "does not exist" in lowered or "model not found" in lowered:
        return "The provider does not know this model name, or this key may not use it. Check the spelling."
    if "pip install" in lowered:
        return text
    if "connect" in lowered or "getaddrinfo" in lowered:
        return "Could not reach the provider. Check the internet connection (or that Ollama is running)."
    if "timeout" in type(exc).__name__.lower() or "timed out" in lowered:
        return "The provider did not answer in time. Try again."
    return f"{type(exc).__name__}: {text[:200]}"
