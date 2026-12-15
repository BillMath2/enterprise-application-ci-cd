"""The sample app's sign-in, run for real on a local port, with MSAL replaced by a stand-in."""

import http.client
import importlib.util
import json
import sys
import threading
import types
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
CLIENT = "7243425b-f1c1-4f02-a861-cbc4ee81debc"
GOOD = {
    "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
    "aud": CLIENT,
    "tid": TENANT,
    "roles": ["Agent"],
}


class Entra:
    """What MSAL would get from Entra: the claims of the next sign-in, or an error."""

    def __init__(self):
        self.result = {"id_token_claims": GOOD}
        self.credentials = []

    def application(self, client, authority, client_credential):
        entra = self
        entra.credentials.append(client_credential)

        class Application:
            def initiate_auth_code_flow(self, scopes, redirect_uri, response_mode):
                assert response_mode == "form_post"
                return {
                    "auth_uri": f"{authority}/oauth2/v2.0/authorize?client_id={client}&state=s1",
                    "state": "s1",
                    "redirect_uri": redirect_uri,
                    "scopes": scopes,
                }

            def acquire_token_by_auth_code_flow(self, flow, answer):
                if answer.get("state") != flow["state"]:
                    raise ValueError("state mismatch")
                return entra.result

        return Application()


@pytest.fixture
def server(monkeypatch):
    entra = Entra()
    monkeypatch.setitem(
        sys.modules, "msal", types.SimpleNamespace(ConfidentialClientApplication=entra.application)
    )
    monkeypatch.setenv("IDAC_TENANT_ID", TENANT)
    monkeypatch.setenv("IDAC_CLIENT_ID", CLIENT)
    path = Path(__file__).parents[2] / "samples" / "service-desk" / "app.py"
    monkeypatch.syspath_prepend(str(path.parent))  # The app imports its SAML page from there.
    spec = importlib.util.spec_from_file_location("sample_service_desk", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield module, entra, httpd.server_address[1]
    httpd.shutdown()


def get(port, path, cookie="", form=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Cookie": cookie} if cookie else {}
    if form is None:
        connection.request("GET", path, headers=headers)
    else:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection.request("POST", path, body=form, headers=headers)
    response = connection.getresponse()
    body = response.read()
    return response.status, dict(response.getheaders()), json.loads(body) if body else {}


def sign_in(port):
    status, headers, _ = get(port, "/login")
    cookie = headers["Set-Cookie"].split(";")[0]
    return cookie, get(port, "/signin-oidc", cookie, form="code=c1&state=s1")


def test_sign_in_starts_at_this_tenant_with_the_managed_identity_as_credential(server):
    module, entra, port = server
    status, headers, _ = get(port, "/login")
    assert status == 302
    assert headers["Location"].startswith(f"https://login.microsoftonline.com/{TENANT}/oauth2/")
    assert "Secure" in headers["Set-Cookie"] and "HttpOnly" in headers["Set-Cookie"]
    assert "SameSite=None" in headers["Set-Cookie"]
    # No secret: the credential is the managed identity's token, asked for when needed.
    assert entra.credentials == [{"client_assertion": module.identity_token}]


def test_an_assigned_person_sees_their_roles_and_the_pages_they_allow(server):
    _, _, port = server
    cookie, (status, headers, _) = sign_in(port)
    assert (status, headers["Location"]) == (302, "/me")
    status, _, me = get(port, "/me", cookie)
    assert status == 200
    assert me == {
        "signedIn": True,
        "roles": ["Agent"],
        "issuer": GOOD["iss"],
        "audience": CLIENT,
        "tenant": TENANT,
    }
    assert get(port, "/agent", cookie)[0] == 200


def test_a_role_that_does_not_open_a_page_is_refused(server):
    _, _, port = server
    cookie, _ = sign_in(port)
    status, _, answer = get(port, "/admin", cookie)
    assert status == 403
    assert answer["refused"] == "needs the role Administrator"


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        (
            {"iss": "https://login.microsoftonline.com/221d9498-364a-45f5-9eca-8bb5c5f517c1/v2.0"},
            "issued by another",
        ),
        ({"iss": f"https://sts.windows.net/{TENANT}/"}, "issued by another"),
        ({"aud": "00000000-0000-0000-0000-000000000001"}, "for another application"),
        ({"tid": "221d9498-364a-45f5-9eca-8bb5c5f517c1"}, "from another tenant"),
    ],
)
def test_a_token_from_the_wrong_issuer_audience_or_tenant_is_refused(server, changed, reason):
    _, entra, port = server
    entra.result = {"id_token_claims": {**GOOD, **changed}}
    cookie, (status, _, answer) = sign_in(port)
    assert status == 401 and reason in answer["refused"]
    assert get(port, "/me", cookie)[0] == 302  # Still not signed in.


def test_a_sign_in_that_does_not_match_its_state_is_refused(server):
    _, _, port = server
    _, headers, _ = get(port, "/login")
    cookie = headers["Set-Cookie"].split(";")[0]
    status, _, answer = get(port, "/signin-oidc", cookie, form="code=c1&state=forged")
    assert status == 400 and "state did not match" in answer["refused"]


def test_entras_refusal_shows_only_its_code(server):
    _, entra, port = server
    description = "AADSTS50105: Your administrator has configured ... Trace ID: 1234 Timestamp: x"
    entra.result = {"error": "invalid_grant", "error_description": description}
    _, (status, _, answer) = sign_in(port)
    assert (status, answer) == (401, {"refused": "invalid_grant", "code": "AADSTS50105"})


def test_a_sign_in_nobody_started_is_refused(server):
    _, _, port = server
    status, _, answer = get(port, "/signin-oidc", form="code=c1&state=s1")
    assert status == 400 and answer["refused"] == "no sign-in was started here"


def test_the_answer_comes_back_only_as_a_form(server):
    _, _, port = server
    cookie, _ = sign_in(port)
    assert get(port, "/signin-oidc?code=c1&state=s1", cookie)[0] == 404


def test_pages_ask_for_sign_in_and_start_no_session_on_their_own(server):
    module, _, port = server
    for path in ("/me", "/agent", "/admin"):
        status, headers, _ = get(port, path)
        assert (status, headers["Location"]) == (302, "/login")
        assert "Set-Cookie" not in headers
    assert get(port, "/")[0] == 200
    assert module.SESSIONS == {}


def test_signing_out_ends_the_session_and_goes_to_entra(server):
    module, _, port = server
    cookie, _ = sign_in(port)
    status, headers, _ = get(port, "/logout", cookie)
    assert status == 302
    assert headers["Location"].startswith(
        f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/logout"
    )
    assert "Max-Age=0" in headers["Set-Cookie"]  # The browser forgets its cookie,
    assert module.SESSIONS == {}  # and the app forgets the session.
    assert get(port, "/me", cookie)[0] == 302


class Clock:
    """The app's clock, which a test moves on."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(server, monkeypatch):
    module, _, _ = server
    moving = Clock()
    monkeypatch.setattr(module, "clock", moving)
    return moving


def test_a_session_lasts_an_hour_from_when_it_starts(server, clock):
    module, _, port = server
    cookie, _ = sign_in(port)
    clock.now += module.SESSION_TIME - 1
    assert get(port, "/me", cookie)[0] == 200
    clock.now += 2
    status, headers, _ = get(port, "/me", cookie)
    assert (status, headers["Location"]) == (302, "/login")
    assert module.SESSIONS == {}


def test_a_sign_in_must_be_finished_within_ten_minutes(server, clock):
    module, _, port = server
    _, headers, _ = get(port, "/login")
    cookie = headers["Set-Cookie"].split(";")[0]
    clock.now += module.SIGN_IN_TIME + 1
    status, _, answer = get(port, "/signin-oidc", cookie, form="code=c1&state=s1")
    assert (status, answer) == (400, {"refused": "the sign-in took too long: start it again"})
    assert get(port, "/me", cookie)[0] == 302


def test_sign_ins_nobody_finished_are_forgotten(server, clock):
    module, _, port = server
    get(port, "/login")
    assert len(module.SESSIONS) == 1
    clock.now += module.SESSION_TIME + 1
    get(port, "/")
    assert module.SESSIONS == {}
