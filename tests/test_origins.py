"""Other websites open in the user's browser cannot reach the server."""

import pytest

from agentd.server.origins import allowed_origins, refusal

HERE = "127.0.0.1:8000"


def ask(path="/api/submit", token=False, allowed="", **headers):
    names = {k.replace("_", "-"): v for k, v in headers.items()}
    return refusal(path, names, allowed_origins(allowed, token), token)


@pytest.mark.parametrize("headers", [
    {"host": HERE},  # curl, scripts, the command line
    {"host": HERE, "origin": f"http://{HERE}", "sec_fetch_site": "same-origin"},
    {"host": "localhost:8000", "origin": "http://localhost:8000"},
    {"host": "[::1]:8000", "origin": "http://[::1]:8000"},
    {"host": "192.168.1.5:8000", "origin": "http://192.168.1.5:8000"},
    {"host": HERE, "sec_fetch_site": "none"},  # typed into the address bar
])
def test_its_own_screens_and_programs_are_served(headers):
    assert ask(**headers) is None and ask(token=True, **headers) is None


@pytest.mark.parametrize("token", [False, True])
@pytest.mark.parametrize("headers", [
    {"host": HERE, "origin": "https://evil.example"},
    {"host": HERE, "origin": "null"},  # a sandboxed frame or a local file
    {"host": HERE, "origin": ""},
    {"host": HERE, "origin": "http://127.0.0.1:3000"},  # another program's page on this computer
    {"host": HERE, "origin": "http://127.0.0.1:8000.evil.example"},
    {"host": HERE, "origin": "https://evil.example/127.0.0.1:8000"},
    {"host": HERE, "sec_fetch_site": "cross-site"},  # an image or a link: no Origin
    {"host": HERE, "sec_fetch_site": "same-site"},
])
def test_other_websites_are_refused(headers, token):
    assert ask(token=token, **headers)


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "127.0.0.1.evil.example", "localhost.evil.example", "", "[bad"])
def test_a_website_posing_as_this_computer_is_refused(host):
    assert ask(host=host, origin=f"http://{host}")
    assert ask(path="/app/", host=host)


def test_a_link_from_another_site_may_open_the_screens():
    assert ask(path="/app/", host=HERE, sec_fetch_site="cross-site") is None


def test_allowed_origins_lets_your_own_page_in_and_only_that():
    mine = "http://localhost:3000, https://agent.home.example/"
    assert ask(allowed=mine, host=HERE, origin="http://localhost:3000") is None
    assert ask(allowed=mine, host="agent.home.example", origin="https://agent.home.example") is None
    assert ask(allowed=mine, host=HERE, origin="http://localhost:3001")


def test_a_star_needs_a_token():
    assert ask(allowed="*", host=HERE, origin="https://evil.example")
    assert ask(allowed="*", token=True, host=HERE, origin="https://evil.example") is None
