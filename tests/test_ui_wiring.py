"""Static wiring checks: the screens only use page elements and server routes that exist.

These read the UI files as text, so they catch a renamed id or endpoint
without starting a browser.
"""

import re
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "agentd" / "server" / "ui"
JS = (UI / "app.js").read_text(encoding="utf-8")
HTML = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "styles.css").read_text(encoding="utf-8")
BAR_JS = (UI / "bar.js").read_text(encoding="utf-8")
BAR_HTML = (UI / "bar.html").read_text(encoding="utf-8")
SHARED = (UI / "common.js").read_text(encoding="utf-8") + (UI / "voice.js").read_text(encoding="utf-8")
SERVER = (UI.parent / "app.py").read_text(encoding="utf-8")


def test_every_element_the_code_uses_exists_on_the_page():
    used = set(re.findall(r'\$\("([\w-]+)"\)', JS))
    present = set(re.findall(r'\bid="([\w-]+)"', HTML))
    assert used - present == set(), f"app.js uses ids missing from index.html: {sorted(used - present)}"


def test_the_bar_uses_only_elements_it_has_and_never_raw_html():
    used = set(re.findall(r'\$\("([\w-]+)"\)', BAR_JS))
    present = set(re.findall(r'\bid="([\w-]+)"', BAR_HTML))
    assert used - present == set()
    for code in (BAR_JS, SHARED):
        assert "innerHTML" not in code and "insertAdjacentHTML" not in code
    assert "default-src 'self'" in BAR_HTML and not re.search(r'(src|href)="https?://', BAR_HTML)
    for page in (HTML, BAR_HTML):
        assert page.index('src="common.js"') < page.index('src="voice.js"')


def test_the_bar_window_is_named_so_the_agent_will_not_control_it():
    from agentd.computer.desktop import OWN_TITLES

    assert OWN_TITLES.search(re.search(r"<title>(.*?)</title>", BAR_HTML)[1])


def test_the_desktop_app_ships_every_file_it_loads():
    desktop = UI.parent.parent.parent / "desktop"
    import json

    shipped = json.loads((desktop / "package.json").read_text(encoding="utf-8"))["build"]["files"]
    main = (desktop / "main.js").read_text(encoding="utf-8")
    for name in re.findall(r'__dirname, "([\w.-]+)"', main):
        if name != "..":
            assert name in shipped, name


def test_every_view_the_menu_opens_exists():
    views = set(re.findall(r'data-view="([\w-]+)"', HTML))
    sections = set(re.findall(r'id="view-([\w-]+)"', HTML))
    assert views <= sections, f"menu points at missing views: {sorted(views - sections)}"
    loaders = set(re.findall(r"(\w+): load\w+", JS[JS.index("const loaders"):JS.index("const loaders") + 200]))
    assert loaders <= sections


def _server_routes():
    routes = set()
    for method, path in re.findall(r'@app\.(get|post|put|patch|delete)\("([^"]+)"', SERVER):
        routes.add((method.upper(), re.sub(r"\{[^}]+\}", "{}", path)))
    return routes


def test_every_request_the_code_sends_has_a_server_route():
    routes = _server_routes()
    calls = set()
    # api("/path", { method: "POST" ... }) and api(`/path/${id}/x`, ...)
    for match in re.finditer(r'api\(\s*([`"])(/api/[^`"]*)\1([^;]*?)\)\s*[;,)\n]', JS, re.S):
        path = re.sub(r"\$\{[^}]+\}", "{}", match.group(2)).split("?")[0]
        method = re.search(r'method:\s*"(\w+)"', match.group(3))
        calls.add(((method.group(1) if method else "GET"), path))
    # paths built with string concatenation, e.g. "/api/settings/catalog" + (...)
    for path in re.findall(r'api\("(/api/[\w/]+)"\s*\+', JS):
        calls.add(("GET", path))
    assert calls, "no API calls found; the pattern needs updating"
    missing = {c for c in calls if c not in routes}
    assert missing == set(), f"app.js calls routes the server does not have: {sorted(missing)}"
    for method, path in (("GET", "/api/voice"), ("POST", "/api/voice/prepare"), ("POST", "/api/voice/transcribe")):
        assert (method, path) in routes and path in SHARED
    assert ("POST", "/api/runs/{}/say") in routes and all("/say`" in code for code in (JS, BAR_JS))


def test_page_loads_only_local_files():
    # The content-security policy forbids anything else; keep it that way.
    assert "default-src 'self'" in HTML
    assert not re.search(r'(src|href)="https?://', HTML)
    assert "innerHTML" not in JS, "agent text must be inserted as text, never as HTML"


def test_stylesheet_is_balanced():
    assert CSS.count("{") == CSS.count("}")


def test_markdown_renderer_never_inserts_raw_html():
    md = (UI / "markdown.js").read_text(encoding="utf-8")
    code = "\n".join(line for line in md.splitlines() if not line.strip().startswith("//"))
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert unsafe not in code, unsafe
    assert r'SAFE_LINK = /^(https?:\/\/|mailto:)/i' in md  # only web and mail links become links
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert html.index('src="markdown.js"') < html.index('src="app.js"')


def test_board_styles_do_not_leak_onto_chat_messages():
    """Team-board rows once shared the .agent class with every agent message and squeezed answers to 18px."""
    for line in CSS.splitlines():
        rule = line.split("{")[0]
        for selector in rule.split(","):
            selector = selector.strip()
            if re.match(r"^\.agent\b", selector):
                raise AssertionError(f"unscoped .agent rule: {selector}")


def test_lists_that_refresh_themselves_keep_the_first_click_on_delete():
    """The page was drawn anew between the two clicks, and nothing was deleted."""
    assert JS.count("inUse(list)") == 2 and "button.dataset.armed" in JS
    assert "setTimeout(loadAutomations, 2000, true)" in JS
