"""Prove that a GitHub job can sign in as idac-read, and that it can only read.

Logs are public, so this prints results and never a token.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from email.utils import formatdate

AUDIENCE = "api://AzureADTokenExchange"
GRAPH = "https://graph.microsoft.com"

# When Microsoft asks a caller to slow down, wait exactly as long as it says. If it asks for
# longer than LONGEST_WAIT, stop instead of trying again too soon.
TRIES = 4
LONGEST_WAIT = 30  # seconds
sleep = time.sleep  # Replaced in tests.


def call(method: str, url: str, token: str = "", data: bytes | None = None, **headers) -> tuple:
    """Return the HTTP status and the decoded body.

    Tries again when asked to slow down (429). Reads also try again when the service is briefly
    unavailable. Writes do not, because a write that timed out may still have happened.
    """
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if "x_ms_version" in headers:
        headers["x_ms_date"] = formatdate(usegmt=True)  # Storage needs the time.
    headers = {k.replace("_", "-"): v for k, v in headers.items()}
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    attempt = 1
    while True:
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            again = error.code == 429 or (method == "GET" and error.code in (503, 504))
            wait = wait_seconds(error.headers.get("Retry-After"), attempt) if again else None
            if wait is None or attempt == TRIES:
                return error.code, error.read()
            sleep(wait)
            attempt += 1


def wait_seconds(retry_after: str | None, attempt: int) -> float | None:
    """How long to wait before trying again, or None to stop.

    Microsoft's Retry-After, in seconds, is followed exactly, unless it is longer than
    LONGEST_WAIT. Without one, the wait doubles each time, up to LONGEST_WAIT.
    """
    try:
        wanted = float(retry_after or "")
    except ValueError:
        return min(2.0**attempt, LONGEST_WAIT)
    return max(wanted, 1.0) if wanted <= LONGEST_WAIT else None


def settings_problem(manifest: dict, env: Mapping[str, str], identity: str) -> str | None:
    """The GitHub environment and the manifest must agree before anything signs in."""
    if env.get("AZURE_TENANT_ID") != manifest["tenantId"]:
        return "the GitHub environment has a different tenant ID from the manifest"
    recorded = manifest.get("clientIds", {}).get(identity)
    if not recorded or env.get("AZURE_CLIENT_ID") != recorded:
        return "the GitHub environment has a different client ID from the manifest"
    return None


def github_token(env: Mapping[str, str]) -> str:
    url = f"{env['ACTIONS_ID_TOKEN_REQUEST_URL']}&audience={urllib.parse.quote(AUDIENCE)}"
    status, body = call("GET", url, env["ACTIONS_ID_TOKEN_REQUEST_TOKEN"])
    if status != 200:
        raise RuntimeError(f"GitHub did not issue a token (HTTP {status})")
    return json.loads(body)["value"]


def subject(token: str) -> str:
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["sub"]


def exchange(assertion: str, env: Mapping[str, str], resource: str) -> str:
    form = {
        "client_id": env["AZURE_CLIENT_ID"],
        "grant_type": "client_credentials",
        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
        "client_assertion": assertion,
        "scope": f"{resource}/.default",
    }
    url = f"https://login.microsoftonline.com/{env['AZURE_TENANT_ID']}/oauth2/v2.0/token"
    status, body = call("POST", url, data=urllib.parse.urlencode(form).encode())
    if status != 200:
        # The first line names the reason, such as AADSTS700213. The rest holds trace IDs.
        reason = json.loads(body).get("error_description", "").splitlines()[:1]
        raise RuntimeError(f"Entra refused the sign-in (HTTP {status}): {' '.join(reason)}")
    return json.loads(body)["access_token"]


def checks(graph: str, storage: str, env: Mapping[str, str]) -> list[tuple[str, int, int]]:
    """Return each check with the HTTP status it got and the one it must get.

    Every write must be refused, and none could damage anything if it were not.
    """
    account = f"https://{env['STATE_STORAGE_ACCOUNT']}.blob.core.windows.net"
    name = f"signin-test/{env['GITHUB_RUN_ID']}-{env['GITHUB_RUN_ATTEMPT']}.txt"
    blob = {"x_ms_version": "2021-12-02", "x_ms_blob_type": "BlockBlob"}

    def put(container: str) -> int:
        return call("PUT", f"{account}/{container}/{name}", storage, b"sign-in test\n", **blob)[0]

    # Try to write this identity's own notes back unchanged. The object must be real, because
    # Graph can report a made-up ID as missing before it considers permission.
    me = f"https://graph.microsoft.com/v1.0/applications(appId='{env['AZURE_CLIENT_ID']}')"
    read, body = call("GET", f"{me}?$select=notes", graph)
    same = json.dumps({"notes": json.loads(body).get("notes")}).encode() if read == 200 else b"{}"
    write = call("PATCH", me, graph, same, Content_Type="application/json")[0]
    listing = f"{account}/state-deploy?restype=container&comp=list&maxresults=1"
    state = call("GET", listing, storage, x_ms_version="2021-12-02")[0]
    return [
        ("can read applications", read, 200),
        ("cannot change an application", write, 403),
        ("can read state", state, 200),
        ("cannot write state", put("state-deploy"), 403),
        ("can add evidence", put("evidence"), 201),
        ("cannot change evidence", put("evidence"), 409),
    ]


def run(manifest: dict, env: Mapping[str, str] = os.environ) -> int:
    if problem := settings_problem(manifest, env, "read"):
        print(f"FAIL  {problem}")
        return 1
    try:
        assertion = github_token(env)
        print(f"GitHub identifies this job as: {subject(assertion)}")
        graph = exchange(assertion, env, "https://graph.microsoft.com")
        storage = exchange(assertion, env, "https://storage.azure.com")
    except (RuntimeError, OSError) as error:
        print(f"FAIL  {error}")
        return 1
    print("PASS  signed in with no stored secret")
    results = checks(graph, storage, env)
    for label, status, wanted in results:
        if status == wanted:
            print(f"PASS  {label}")
        else:
            print(f"FAIL  {label}: got HTTP {status}, expected {wanted}")
    return 0 if all(status == wanted for _, status, wanted in results) else 1
