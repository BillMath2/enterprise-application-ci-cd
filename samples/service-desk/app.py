"""The sample service desk web app: a test fixture, not part of the pipeline.

It runs with a user-assigned managed identity that service-desk trusts, so it needs no secret.

- Sign-in uses OIDC: the authorization code flow with PKCE, through MSAL, Microsoft's supported
  library. Entra posts the code back in a form, so it never appears in an address. The managed
  identity's token is the app's credential when it redeems the code, and the authority is this
  tenant only. MSAL checks the state and the nonce; the app also checks the token's issuer,
  audience, and tenant itself.
- The roles in the token decide what a person may open: Agent or Administrator opens /agent,
  and only Administrator opens /admin.
- A session lasts an hour from when it starts, about as long as Entra's tokens, and a sign-in
  must be finished within ten minutes of starting. Signing out ends the session at once.
- /graph-access tries two Graph calls as service-desk itself, and reports only whether each was
  allowed. The app never returns what it read.

  GET /graph-access  ->  {"signIn": "ok", "users": "allowed", "groups": "refused"}

- /saml is saml-demo's own small SAML page, which saml_page.py describes. saml-demo is a separate
  application in Entra, with its own access, so a SAML sign-in opens only the /saml pages.
- /scim is where Entra provisions the app's accounts, as service-desk-scim. scim.py describes it.
  No sign-in opens it, and its tokens open nothing else.
- /tool is the test tool an AI agent calls, from Phase 10, with its agent identity's token.
  agent_tool.py describes what it refuses. An Administrator approves the calls that need it at
  /admin/approvals, and reads every call at /admin/agent-log. Until the setup script gives the
  app the tool's settings, the tool is closed.
"""

from __future__ import annotations

import http.cookies
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import agent_tool
import msal
import saml_page
import scim
import scim_store
import scim_token

TENANT = os.environ.get("IDAC_TENANT_ID", "")
CLIENT = os.environ.get("IDAC_CLIENT_ID", "")  # service-desk's client ID in this tenant
IDENTITY = os.environ.get("IDAC_IDENTITY_CLIENT_ID", "")  # The managed identity's client ID
# The thumbprints of saml-demo's signing certificates, which the SAML page trusts.
SAML_TRUSTED = saml_page.thumbprints(os.environ.get("IDAC_SAML_THUMBPRINTS", ""))
AUTHORITY = f"https://login.microsoftonline.com/{TENANT}"
GRAPH = "https://graph.microsoft.com/v1.0"
EXCHANGE = "api://AzureADTokenExchange"
# The table that keeps the accounts, and what Entra must present to provision them.
SCIM_TABLE = os.environ.get("IDAC_SCIM_TABLE", "")
CONNECTION = scim_token.Connection(
    os.environ.get("IDAC_SCIM_CLIENT", ""), os.environ.get("IDAC_SCIM_SECRET_HASH", "")
)

# Each call needs one application permission: users needs User.Read.All, groups Group.Read.All.
CALLS = {"users": "/users?$top=1&$select=id", "groups": "/groups?$top=1&$select=id"}
# The roles that open each page. service-desk's file defines the roles.
PAGES = {"/agent": {"Agent", "Administrator"}, "/admin": {"Administrator"}}
COOKIE = "sid"
LONGEST_FORM = 64 * 1024  # Entra's answer is far smaller.
SIGN_IN_TIME = 10 * 60  # Seconds from sending someone to Entra to taking its answer.
SESSION_TIME = 60 * 60  # Seconds a session lasts from when it starts, signed in or not.

# Sign-ins in progress and signed-in people, in memory: each browser's session, and when it
# started. The app runs as one replica at most, and everyone signs in again when it restarts.
SESSIONS: dict[str, tuple[float, dict]] = {}
LOCK = threading.Lock()


def clock() -> float:
    """Seconds, to time sessions and sign-ins. The tests move it on."""
    return time.monotonic()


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


def managed_token(resource: str) -> tuple[str, float]:
    """A token for one resource as the managed identity, and when it expires. Azure provides it."""
    endpoint, secret = os.environ.get("IDENTITY_ENDPOINT"), os.environ.get("IDENTITY_HEADER")
    if not (endpoint and secret):
        raise RuntimeError("no managed identity is available here")
    query = urllib.parse.urlencode(
        {"api-version": "2019-08-01", "resource": resource, "client_id": IDENTITY}
    )
    status, body = send(f"{endpoint}?{query}", headers={"X-IDENTITY-HEADER": secret})
    if status != 200:
        raise RuntimeError(f"the managed identity gave no token (HTTP {status})")
    return body["access_token"], float(body.get("expires_on") or 0)


def identity_token() -> str:
    """The managed identity's token that is good only for exchanging."""
    return managed_token(EXCHANGE)[0]


def entra_code(text: str) -> str:
    """Only Entra's error code, such as AADSTS50105, which names the reason."""
    found = re.search(r"AADSTS\d+", text or "")
    return found.group() if found else ""


def app_token() -> str:
    """A new token as service-desk, exchanged for the managed identity's."""
    form = {
        "client_id": CLIENT,
        "scope": "https://graph.microsoft.com/.default",
        "grant_type": "client_credentials",
        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
        "client_assertion": identity_token(),
    }
    status, body = send(f"{AUTHORITY}/oauth2/v2.0/token", urllib.parse.urlencode(form).encode())
    if status != 200:
        code = entra_code(body.get("error_description", ""))
        raise RuntimeError(f"Entra refused the sign-in (HTTP {status} {code})")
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


def claims_problem(claims: dict) -> str | None:
    """Why a signed-in person's token is not one this app accepts, or None if it is."""
    if claims.get("iss") != f"{AUTHORITY}/v2.0":
        return "the token was issued by another tenant or authority"
    if claims.get("aud") != CLIENT:
        return "the token is for another application"
    if claims.get("tid") != TENANT:
        return "the token is from another tenant"
    return None


def allowed(path: str, roles: list[str]) -> bool:
    return bool(PAGES[path] & set(roles))


def confidential() -> msal.ConfidentialClientApplication:
    """service-desk, with its managed identity's token as its credential."""
    return msal.ConfidentialClientApplication(
        CLIENT, authority=AUTHORITY, client_credential={"client_assertion": identity_token}
    )


def accounts() -> scim.Endpoint:
    """The SCIM endpoint. It is closed until this tenant's storage and connection are both set."""
    if not SCIM_TABLE:
        return scim.Endpoint(None, None)
    table = scim_store.Table(SCIM_TABLE, lambda: managed_token(scim_store.RESOURCE))
    gate = scim_token.Gate(CONNECTION, table) if CONNECTION.complete else None
    return scim.Endpoint(gate, table)


ACCOUNTS = accounts()
# The test tool for the AI agent. It gives the agent counts of the accounts, never who.
TOOL = agent_tool.from_settings(
    TENANT, os.environ.get("IDAC_AGENT_TOOL", ""), lambda: ACCOUNTS.summary().get("accounts", {})
)
ADMINISTRATOR = "Administrator"
TOOL_PAGES = ("/admin/approvals", "/admin/agent-log")


class Handler(BaseHTTPRequestHandler):
    cookie = ""  # A session this request started.
    ended = False  # Whether this request ended the browser's session.

    def do_GET(self) -> None:  # The name http.server calls.
        url = urllib.parse.urlsplit(self.path)
        if url.path.startswith("/scim"):
            return self.scim(b"")
        session = self.session()  # Only a sign-in starts a new one.
        if url.path == "/graph-access":
            return self.reply(200, graph_access())
        if url.path == "/":
            pages = ["/login", "/me", "/agent", "/admin", "/logout", "/graph-access"]
            pages += ["/saml", "/saml/login", "/saml/me", "/scim"]
            return self.reply(200, {"app": "service-desk sample", "pages": pages})
        if url.path == "/login":
            return self.login(session if session is not None else self.session(start=True))
        if url.path == "/saml":
            page = self.saml()
            return self.reply(
                200,
                {
                    "app": "saml-demo's SAML page",
                    "identifier": page.identifier,
                    "replyAddress": page.reply,
                    "signOnAddress": f"{self.base()}/saml/login",
                    "trusts": sorted(page.trusted),
                },
            )
        if url.path == "/saml/login":
            return self.saml_login(session if session is not None else self.session(start=True))
        if url.path == "/saml/me":
            saml_user = (session or {}).get("samlUser")
            if saml_user is None:
                return self.redirect("/saml/login")
            return self.reply(200, {"signedIn": True, "with": "SAML", **saml_user})
        if url.path == "/logout":
            self.end_session()
            back = urllib.parse.quote(f"{self.base()}/", safe="")
            return self.redirect(f"{AUTHORITY}/oauth2/v2.0/logout?post_logout_redirect_uri={back}")
        if url.path in TOOL_PAGES:
            return self.tool_page(url.path, session or {})
        if url.path in ("/me", *PAGES):
            user = (session or {}).get("user")
            if user is None:
                return self.redirect("/login")
            if url.path == "/me":
                return self.reply(200, {"signedIn": True, **user})
            if not allowed(url.path, user["roles"]):
                needed = " or ".join(sorted(PAGES[url.path]))
                return self.reply(403, {"page": url.path, "refused": f"needs the role {needed}"})
            return self.reply(200, {"page": url.path, "allowed": True})
        return self.reply(404, {"error": "not found"})

    def do_POST(self) -> None:  # Entra posts its answer to a sign-in here.
        path = urllib.parse.urlsplit(self.path).path
        provisioning = path.startswith("/scim")
        posted = ("/signin-oidc", "/saml/acs", "/tool", "/admin/approvals")
        if path not in posted and not provisioning:
            return self.reply(404, {"error": "not found"})
        if (body := self.body()) is None:
            return self.reply(413, {"refused": "the form is too large"})
        if provisioning:
            return self.scim(body)
        if path == "/tool":
            if TOOL is None:
                return self.reply(404, {"error": "not found"})
            return self.reply(*TOOL.call(self.headers.get("Authorization", ""), body))
        answer = dict(urllib.parse.parse_qsl(body.decode("utf-8", "replace")))
        if path == "/admin/approvals":
            return self.approve(self.session() or {}, answer)
        if path == "/saml/acs":
            return self.saml_signed_in(self.session() or {}, answer)
        self.signed_in(self.session() or {}, answer)

    def do_PATCH(self) -> None:  # Only provisioning updates or deletes anything.
        if (body := self.body()) is None:
            return self.reply(413, {"refused": "the request is too large"})
        self.scim(body)

    def do_DELETE(self) -> None:
        self.scim(b"")

    def tool_page(self, path: str, session: dict) -> None:
        """The tool's pages for an Administrator: the calls waiting, and every call so far."""
        user = session.get("user")
        if user is None:
            return self.redirect("/login")
        if ADMINISTRATOR not in user["roles"]:
            return self.reply(403, {"page": path, "refused": f"needs the role {ADMINISTRATOR}"})
        if TOOL is None:
            return self.reply(404, {"error": "not found"})
        if path == "/admin/agent-log":
            return self.reply(200, {"log": TOOL.recent()})
        text = agent_tool.page(TOOL.waiting(), session["form"]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        # Nothing on the page runs, loads, or can be framed, and its form posts only here.
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.finish_headers(len(text))
        self.wfile.write(text)

    def approve(self, session: dict, form: dict) -> None:
        """An Administrator approves one waiting call. The form must carry this session's own
        token, so that another site cannot post it with the session's cookie."""
        user = session.get("user")
        if user is None or ADMINISTRATOR not in user["roles"]:
            return self.reply(403, {"refused": f"needs the role {ADMINISTRATOR}"})
        if TOOL is None:
            return self.reply(404, {"error": "not found"})
        expected = session.get("form", "")
        if not expected or not secrets.compare_digest(form.get("form", ""), expected):
            return self.reply(403, {"refused": "the form did not come from this app"})
        if not session.get("oid"):
            return self.reply(403, {"refused": "the sign-in did not say who you are"})
        if not TOOL.approve(form.get("approval", ""), session["oid"]):
            return self.reply(404, {"refused": "no such call is waiting"})
        self.redirect("/admin/approvals")

    def body(self) -> bytes | None:
        """What was sent, or None if it is longer than anything Entra sends."""
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if 0 <= length <= LONGEST_FORM else None

    def scim(self, body: bytes) -> None:
        authorization = self.headers.get("Authorization", "")
        status, told, kind = ACCOUNTS.answer(
            self.command, self.path, self.base(), authorization, body
        )
        self.reply(status, told, kind)

    def base(self) -> str:
        # Container Apps passes the address it was asked for. Entra refuses any other.
        return f"https://{self.headers.get('Host', '')}"

    def saml(self) -> saml_page.Page:
        """saml-demo's identifier and reply address are this page's own addresses."""
        base = self.base()
        return saml_page.Page(TENANT, f"{base}/saml", f"{base}/saml/acs", SAML_TRUSTED)

    def saml_login(self, session: dict) -> None:
        request_id, address = self.saml().start()
        session["samlRequest"] = (request_id, clock())  # Entra's answer must name it, once.
        self.redirect(address)

    def saml_signed_in(self, session: dict, answer: dict) -> None:
        started = session.pop("samlRequest", None)
        if started is None:
            return self.reply(400, {"refused": "no SAML sign-in was started here"})
        request_id, at = started
        if clock() - at > SIGN_IN_TIME:
            return self.reply(400, {"refused": "the sign-in took too long: start it again"})
        try:
            user = self.saml().accept(answer.get("SAMLResponse", ""), request_id)
        except saml_page.Refused as reason:
            return self.reply(401, {"refused": str(reason)})
        session["samlUser"] = user
        self.redirect("/saml/me")

    def login(self, session: dict) -> None:
        flow = confidential().initiate_auth_code_flow(
            scopes=["User.Read"],
            redirect_uri=f"{self.base()}/signin-oidc",
            response_mode="form_post",
        )
        # The flow holds the state, the nonce, and the PKCE verifier.
        session["flow"] = (flow, clock())
        self.redirect(flow["auth_uri"])

    def signed_in(self, session: dict, answer: dict) -> None:
        started = session.pop("flow", None)
        if started is None:
            return self.reply(400, {"refused": "no sign-in was started here"})
        flow, at = started
        if clock() - at > SIGN_IN_TIME:
            return self.reply(400, {"refused": "the sign-in took too long: start it again"})
        try:
            result = confidential().acquire_token_by_auth_code_flow(flow, answer)
        except ValueError:
            return self.reply(400, {"refused": "the state did not match the sign-in started here"})
        if "error" in result:
            code = entra_code(result.get("error_description", ""))
            return self.reply(401, {"refused": result["error"], "code": code})
        claims = result.get("id_token_claims") or {}
        if problem := claims_problem(claims):
            return self.reply(401, {"refused": problem})
        session["user"] = {
            "roles": sorted(claims.get("roles", [])),
            "issuer": claims["iss"],
            "audience": claims["aud"],
            "tenant": claims["tid"],
        }
        # For the test tool's approvals: who approved, and a token the approval form must carry.
        session["oid"] = claims.get("oid")
        session["form"] = secrets.token_urlsafe(16)
        self.redirect("/me")

    def session(self, start: bool = False) -> dict | None:
        """This browser's session, or a new one when a sign-in starts.

        A session lasts SESSION_TIME from when it started, whatever it holds. Every request
        forgets the sessions that have expired, including sign-ins nobody finished.
        """
        key = self.session_key()
        with LOCK:
            now = clock()
            for old in [k for k, (began, _) in SESSIONS.items() if now - began > SESSION_TIME]:
                del SESSIONS[old]
            if key in SESSIONS:
                return SESSIONS[key][1]
            if not start:
                return None
            self.cookie = secrets.token_urlsafe(32)
            SESSIONS[self.cookie] = (now, {})
            return SESSIONS[self.cookie][1]

    def session_key(self) -> str:
        try:
            cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            cookie = http.cookies.SimpleCookie()
        return cookie[COOKIE].value if COOKIE in cookie else ""

    def end_session(self) -> None:
        """Forget this browser's session, and tell the browser to forget its cookie."""
        with LOCK:
            SESSIONS.pop(self.session_key(), None)
        self.ended = True

    def redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.finish_headers(0)

    def reply(self, status: int, body: dict | None, kind: str = "application/json") -> None:
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.finish_headers(len(data))
        self.wfile.write(data)

    def log_request(self, code: object = "-", size: object = "-") -> None:
        """The path only. What follows it can name a person, or carry a sign-in request."""
        self.log_message(
            "%s %s %s", self.command, urllib.parse.urlsplit(getattr(self, "path", "")).path, code
        )

    def finish_headers(self, length: int) -> None:
        self.send_header("Cache-Control", "no-store")
        if self.cookie:  # Only when this request started a session.
            # SameSite=None, so the browser sends it with Entra's posted answer. The state that
            # MSAL checks is what ties that answer to this sign-in.
            self.send_header(
                "Set-Cookie", f"{COOKIE}={self.cookie}; Path=/; Secure; HttpOnly; SameSite=None"
            )
        elif self.ended:
            self.send_header(
                "Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=None"
            )
        self.send_header("Content-Length", str(length))
        self.end_headers()


if __name__ == "__main__":
    # Container Apps sends requests to the port its setup names: 8000.
    port = int(os.environ.get("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
