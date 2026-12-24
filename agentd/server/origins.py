"""Which web pages may talk to this server: its own screens, and nobody else's.

The server listens on this computer, and so does every browser on it: without
these checks any website the user has open could send the agent tasks. Browsers
say which page a request comes from, and pages cannot change that:

- ``Origin`` names the page. It must be this server or one in ALLOWED_ORIGINS.
- ``Sec-Fetch-Site`` marks requests from other pages that carry no Origin.
- ``Host`` is the address the browser believes it is talking to. A website can
  point its own name at 127.0.0.1 and so pass as "the same site" (DNS
  rebinding), but the name still shows here. With an API token this is not
  checked: a page cannot know the token.

Programs that are not browsers send none of the first two and are not affected.
"""

import ipaddress
import logging
from typing import Mapping, Optional, Set
from urllib.parse import urlsplit

logger = logging.getLogger("agentd.server.origins")


def allowed_origins(raw: str, has_token: bool) -> Set[str]:
    """The extra origins from ALLOWED_ORIGINS. "*" counts only together with an API token."""
    origins = {o.strip().rstrip("/").lower() for o in (raw or "").split(",") if o.strip()}
    if "*" in origins and not has_token:
        logger.warning("ALLOWED_ORIGINS=* is ignored without AGENTD_API_TOKEN: any website could control this computer.")
        origins.discard("*")
    return origins


def _host_name(host: str) -> str:
    try:
        return (urlsplit(f"//{host}").hostname or "").lower()
    except ValueError:
        return ""


def _is_local_name(name: str) -> bool:
    """Names no website can own: localhost and plain IP addresses."""
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def refusal(path: str, headers: Mapping[str, str], allowed: Set[str], has_token: bool) -> Optional[str]:
    """Why this request must not be served, or None when it is fine."""
    host = headers.get("host", "").strip().lower()
    if not has_token:
        name = _host_name(host)
        if not _is_local_name(name) and name not in {_host_name(urlsplit(o).netloc) for o in allowed}:
            return "Open agentd at http://127.0.0.1 or http://localhost, or add this address to ALLOWED_ORIGINS."
    origin = headers.get("origin")
    if origin is not None:
        origin = origin.strip().lower()
        if "*" in allowed or origin in allowed or (host and urlsplit(origin).netloc == host):
            return None
        return "Other websites may not use agentd. To allow one of your own, add it to ALLOWED_ORIGINS."
    if path.startswith("/api") and headers.get("sec-fetch-site", "none").lower() in ("cross-site", "same-site"):
        return "Other websites may not use agentd."
    return None
