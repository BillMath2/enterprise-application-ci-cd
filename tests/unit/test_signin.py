import base64
import json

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
