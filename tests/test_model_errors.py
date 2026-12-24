"""A model that fails says why in words a person can act on."""
import pytest

from agentd.models.errors import explain_error


class Failure(Exception):
    def __init__(self, text, status_code=None):
        super().__init__(text)
        self.status_code = status_code


@pytest.mark.parametrize("error, expected", [
    (Failure("Error code: 401 - {'error': {'type': 'authentication_error', 'message': 'invalid x-api-key'}, 'request_id': 'req_529'}", 401), "rejected this API key"),
    (Failure("Incorrect API key provided: sk-1"), "rejected this API key"),
    (Failure("API key expired. Please renew the API key."), "has expired"),
    (Failure("Error code: 400 - Your credit balance is too low to access the Anthropic API.", 400), "no credit"),
    (Failure("Error code: 429 - You exceeded your current quota, please check your plan and billing details.", 429), "no credit"),
    (Failure("Error code: 429 - rate_limit_error", 429), "Wait a minute"),
    (Failure("Error code: 529 - Overloaded", 529), "busy"),
    (Failure("Error code: 404 - model: claude-x", 404), "does not know this model"),
    (Failure("prompt is too long: 210000 tokens > 200000 maximum", 400), "Start a new chat"),
    (Failure("Connection error."), "Check the internet connection"),
    (TimeoutError("Request timed out."), "did not answer in time"),
])
def test_known_failures_are_explained(error, expected):
    text = explain_error(error)
    assert expected in text and "request_id" not in text and "Error code" not in text


def test_an_unknown_failure_keeps_its_text():
    assert explain_error(ValueError("the agent returned an empty report")) == "ValueError: the agent returned an empty report"
