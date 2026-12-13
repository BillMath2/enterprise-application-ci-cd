"""The sample service desk web app: a test fixture, not part of the pipeline.

It signs in as the service-desk application with a user-assigned managed identity that
service-desk trusts, so it needs no secret. Then it tries two Microsoft Graph calls and reports
only whether each was allowed. It never returns what it read.

  GET /graph-access  ->  {"signIn": "ok", "users": "allowed", "groups": "refused"}

It gets a new token for every request, so a grant or a revocation shows as soon as Entra
issues tokens that reflect it. Python's standard library only, so nothing needs installing.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TENANT = os.environ.get("IDAC_TENANT_ID", "")
CLIENT = os.environ.get("IDAC_CLIENT_ID", "")  # service-desk's client ID in this tenant
IDENTITY = os.environ.get("IDAC_IDENTITY_CLIENT_ID", "")  # The managed identity's client ID
GRAPH = "https://graph.microsoft.com/v1.0"
EXCHANGE = "api://AzureADTokenExchange"

# Each call needs one application permission: users needs User.Read.All, groups Group.Read.All.
CALLS = {"users": "/users?$top=1&$select=id", "groups": "/groups?$top=1&$select=id"}


def send(url: str, data: bytes | None = None, headers: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}


def identity_token() -> str:
    """A token from the managed identity, good only for exchanging. Azure provides it."""
    endpoint, secret = os.environ.get("IDENTITY_ENDPOINT"), os.environ.get("IDENTITY_HEADER")
    if not (endpoint and secret):
        raise RuntimeError("no managed identity is available here")
    query = urllib.parse.urlencode(
        {"api-version": "2019-08-01", "resource": EXCHANGE, "client_id": IDENTITY}
    )
    status, body = send(f"{endpoint}?{query}", headers={"X-IDENTITY-HEADER": secret})
    if status != 200:
        raise RuntimeError(f"the managed identity gave no token (HTTP {status})")
    return body["access_token"]


def app_token() -> str:
    """A new token as service-desk, exchanged for the managed identity's."""
    form = {
        "client_id": CLIENT,
        "scope": "https://graph.microsoft.com/.default",
        "grant_type": "client_credentials",
        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
        "client_assertion": identity_token(),
    }
    status, body = send(
        f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token",
        urllib.parse.urlencode(form).encode(),
    )
    if status != 200:
        # Only Entra's error code, such as AADSTS70021, which names the reason.
        code = re.search(r"AADSTS\d+", body.get("error_description", ""))
        raise RuntimeError(
            f"Entra refused the sign-in (HTTP {status} {code.group() if code else ''})"
        )
    return body["access_token"]


def graph_access() -> dict:
    try:
        token = app_token()
    except (RuntimeError, OSError, KeyError) as error:
        return {"signIn": "refused", "reason": str(error)[:200]}
    result = {"signIn": "ok"}
    for name, path in CALLS.items():
        status, _ = send(GRAPH + path, headers={"Authorization": f"Bearer {token}"})
        result[name] = {200: "allowed", 403: "refused"}.get(status, f"HTTP {status}")
    return result


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # The name http.server calls.
        if self.path == "/graph-access":
            status, body = 200, graph_access()
        elif self.path == "/":
            status, body = 200, {"app": "service-desk sample", "try": "/graph-access"}
        else:
            status, body = 404, {"error": "not found"}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    # Container Apps sends requests to the port its setup names: 8000.
    port = int(os.environ.get("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
