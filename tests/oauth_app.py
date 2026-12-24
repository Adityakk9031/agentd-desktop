"""A small app with its own sign-in, for test_connected_apps.py: a real MCP server with real OAuth, on this computer only.

python oauth_app.py PORT TOKEN_SECONDS. Its sign-in page says yes at once; /deny makes it say no from then on.
"""

import secrets
import sys
import time

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, OAuthAuthorizationServerProvider, RefreshToken,
                                      construct_redirect_uri)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.fastmcp import FastMCP
from mcp.shared.auth import OAuthToken
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse

PORT, SECONDS = int(sys.argv[1]), int(sys.argv[2])
URL = f"http://127.0.0.1:{PORT}"
state = {"deny": False, "sign_ins": 0, "renewals": 0, "connections": 0}


class Accounts(OAuthAuthorizationServerProvider):
    def __init__(self):
        self.clients, self.codes, self.access, self.refresh = {}, {}, {}, {}

    async def get_client(self, client_id):
        return self.clients.get(client_id)

    async def register_client(self, client_info):
        self.clients[client_info.client_id] = client_info

    async def authorize(self, client, params):
        back = str(params.redirect_uri)
        if state["deny"]:
            return construct_redirect_uri(back, error="access_denied", state=params.state)
        code = secrets.token_hex(16)
        self.codes[code] = AuthorizationCode(code=code, scopes=[], expires_at=time.time() + 60, client_id=client.client_id,
                                             code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
                                             redirect_uri_provided_explicitly=True)
        return construct_redirect_uri(back, code=code, state=params.state)

    def _tokens(self, client):
        access, refresh = secrets.token_hex(700), secrets.token_hex(700)  # long, as real ones are
        self.access[access] = AccessToken(token=access, client_id=client.client_id, scopes=[], expires_at=int(time.time() + SECONDS))
        self.refresh[refresh] = RefreshToken(token=refresh, client_id=client.client_id, scopes=[])
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=SECONDS, refresh_token=refresh)

    async def load_authorization_code(self, client, code):
        return self.codes.get(code)

    async def exchange_authorization_code(self, client, code):
        self.codes.pop(code.code)
        state["sign_ins"] += 1
        return self._tokens(client)

    async def load_refresh_token(self, client, token):
        return self.refresh.get(token)

    async def exchange_refresh_token(self, client, token, scopes):
        self.refresh.pop(token.token)
        state["renewals"] += 1
        return self._tokens(client)

    async def load_access_token(self, token):
        found = self.access.get(token)
        return found if found and found.expires_at > time.time() else None

    async def revoke_token(self, token):
        pass


accounts = Accounts()
app = FastMCP("diary", host="127.0.0.1", port=PORT, auth_server_provider=accounts, log_level="WARNING", auth=AuthSettings(
    issuer_url=URL, resource_server_url=URL + "/mcp", client_registration_options=ClientRegistrationOptions(enabled=True)))


@app.tool(annotations=ToolAnnotations(readOnlyHint=True))
def search(query: str) -> str:
    """Search the diary."""
    return f"found {query}"


@app.tool()
def write_page(text: str) -> str:
    """Write a page."""
    return "written"


@app.custom_route("/state", methods=["GET"])
async def show(_request):
    return JSONResponse(state)


@app.custom_route("/deny", methods=["GET"])
async def deny(_request):
    state["deny"] = True
    return JSONResponse(state)


@app.custom_route("/revoke", methods=["GET"])
async def revoke(_request):
    accounts.access.clear()
    accounts.refresh.clear()
    return JSONResponse(state)


app.run(transport="streamable-http")
