import base64
import io
import json
import urllib.error

import pytest

from entra_iac import signin

MANIFEST = {"tenantId": "tenant", "clientIds": {"read": "client"}}
ENV = {
    "AZURE_TENANT_ID": "tenant",
    "AZURE_CLIENT_ID": "client",
    "STATE_STORAGE_ACCOUNT": "account",
    "GITHUB_RUN_ID": "1",
    "GITHUB_RUN_ATTEMPT": "1",
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://github.example/token?x=1",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request",
}
CLAIMS = base64.urlsafe_b64encode(json.dumps({"sub": "repo:o@1/r@2:environment:dev-read"}).encode())
JWT = f"header.{CLAIMS.decode().rstrip('=')}.signature"


def fake(overrides=None):
    """A correctly configured tenant, unless a test overrides one answer."""
    evidence = []

    def call(method, url, token="", data=None, **headers):
        for part, status in (overrides or {}).items():
            if part in f"{method} {url}":
                return status, b'{"error_description": "AADSTS700213: no match\\nTrace ID: x"}'
        if "github.example" in url:
            return 200, json.dumps({"value": JWT}).encode()
        if "oauth2" in url:
            return 200, b'{"access_token": "SECRET-TOKEN"}'
        if method == "GET":
            return 200, b"{}"
        if method == "PUT" and "/evidence/" in url:
            evidence.append(url)
            return (201 if len(evidence) == 1 else 409), b""
        return 403, b""

    return call


def test_passes_and_never_prints_a_token(monkeypatch, capsys):
    monkeypatch.setattr(signin, "call", fake())
    assert signin.run(MANIFEST, ENV) == 0
    out = capsys.readouterr().out
    assert "environment:dev-read" in out
    assert "SECRET-TOKEN" not in out and JWT not in out


@pytest.mark.parametrize(
    ("overrides", "label"),
    [
        ({"PATCH": 204}, "cannot change an application: got HTTP 204"),
        ({"PATCH": 404}, "cannot change an application: got HTTP 404"),
        ({"/state-deploy/": 201}, "cannot write state"),
        ({"/evidence/": 201}, "cannot change evidence"),
        ({"GET https://graph": 403}, "can read applications"),
    ],
)
def test_wrong_access_fails(monkeypatch, capsys, overrides, label):
    monkeypatch.setattr(signin, "call", fake(overrides))
    assert signin.run(MANIFEST, ENV) == 1
    assert f"FAIL  {label}" in capsys.readouterr().out


def test_refused_sign_in_gives_the_reason_only(monkeypatch, capsys):
    monkeypatch.setattr(signin, "call", fake({"oauth2": 401}))
    assert signin.run(MANIFEST, ENV) == 1
    out = capsys.readouterr().out
    assert "AADSTS700213" in out and "Trace ID" not in out


@pytest.mark.parametrize("name", ["AZURE_TENANT_ID", "AZURE_CLIENT_ID"])
def test_settings_must_match_the_manifest(monkeypatch, name):
    def unexpected(*args, **kwargs):
        raise AssertionError("must stop before any request")

    monkeypatch.setattr(signin, "call", unexpected)
    assert signin.run(MANIFEST, {**ENV, name: "other"}) == 1
    assert signin.run({"tenantId": "tenant"}, ENV) == 1


class Response:
    status = 200

    def read(self):
        return b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def answers(monkeypatch, *replies):
    """Answer each request with the next (status, Retry-After) pair, as urllib would."""
    replies, methods, waits = list(replies), [], []

    def urlopen(request, timeout):
        methods.append(request.get_method())
        status, retry_after = replies.pop(0)
        if status == 200:
            return Response()
        headers = {"Retry-After": retry_after} if retry_after else {}
        raise urllib.error.HTTPError(request.full_url, status, "error", headers, io.BytesIO(b"{}"))

    monkeypatch.setattr(signin.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(signin, "sleep", waits.append)
    return methods, waits


def test_a_request_waits_as_long_as_microsoft_asks(monkeypatch):
    methods, waits = answers(monkeypatch, (429, "7"), (200, None))
    assert signin.call("GET", "https://graph.example")[0] == 200
    assert waits == [7.0]


def test_a_read_tries_again_when_the_service_is_briefly_down(monkeypatch):
    methods, waits = answers(monkeypatch, (503, None), (200, None))
    assert signin.call("GET", "https://graph.example")[0] == 200
    assert waits == [2.0]


def test_a_longer_wait_than_allowed_stops_instead_of_trying_too_soon(monkeypatch):
    methods, waits = answers(monkeypatch, (429, "120"))
    assert signin.call("GET", "https://graph.example")[0] == 429
    assert (methods, waits) == (["GET"], [])


def test_tries_are_limited(monkeypatch):
    methods, waits = answers(monkeypatch, *[(503, None)] * signin.TRIES)
    assert signin.call("GET", "https://graph.example")[0] == 503
    assert waits == [2.0, 4.0, 8.0]


def test_a_write_is_not_repeated_after_a_timeout(monkeypatch):
    methods, waits = answers(monkeypatch, (504, None))
    assert signin.call("POST", "https://graph.example", data=b"{}")[0] == 504
    assert (methods, waits) == (["POST"], [])
