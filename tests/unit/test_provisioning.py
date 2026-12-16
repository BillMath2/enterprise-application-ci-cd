"""Connecting Entra's provisioning to the sample app, against imitations of Azure, Entra, and the
app. Entra's follows what the real one did in Dev: a save replaces every setting, and a secret is
shown only as "*"."""

import hashlib
import json
import urllib.parse

import pytest
from test_sample_app import FQDN, MANIFEST, SUB, TENANT, Azure

from entra_iac import provisioning, sample_app

SCIM, ADMIN = f"https://{FQDN}/scim", "administrator"  # ADMIN: the administrator's Graph token
GRAPH = "https://graph.microsoft.com/v1.0/servicePrincipals/sp-scim/synchronization"


class Tenant(Azure):
    def __init__(self):
        super().__init__(
            [
                {"c": "client", "n": "idac:service-desk"},
                {"c": "saml-client", "n": "idac:saml-demo"},
                {"c": "scim-client", "n": "idac:service-desk-scim"},
            ]
        )
        self.saved, self.presented = {}, None  # Entra's settings, and the secret it holds
        self.restarting = 0  # How many times the app does not answer yet
        self.entra_refuses = False
        self.seen = []  # Every command and request, to look for the secret in

    def answer(self, args):
        self.seen.append(json.dumps(args))
        if args[:2] == ["account", "get-access-token"]:
            assert self.value(args, "--subscription") == SUB
            return ADMIN
        if args[:3] == ["ad", "app", "list"]:
            key = self.value(args, "--display-name")
            return [a for a in self.apps if a["n"] == f"idac:{key}"]
        if args[:3] == ["ad", "sp", "show"] and self.value(args, "--id") == "scim-client":
            return "sp-scim"
        return super().answer(args)

    def setting(self, name):
        found = [e["value"] for e in self.container()["env"] if e["name"] == name]
        return found[0] if found else None

    def takes(self, client, secret):
        right = hashlib.sha256(secret.encode()).hexdigest() == self.setting("IDAC_SCIM_SECRET_HASH")
        return right and client == self.setting("IDAC_SCIM_CLIENT")

    def call(self, method, url, token="", data=None, **headers):
        if url.startswith(SCIM):
            assert token == ""  # The administrator's token is for Graph alone.
            if self.restarting:
                self.restarting -= 1
                raise TimeoutError
            if method == "GET":
                return 200, b"{}"
            form = dict(urllib.parse.parse_qsl(data.decode()))
            return (200 if self.takes(form["client_id"], form["client_secret"]) else 401), b"{}"
        assert token == ADMIN and url.startswith(GRAPH)
        path, sent = url.removeprefix(f"{GRAPH}/"), json.loads(data or b"{}")
        if (method, path) == ("GET", "secrets"):
            shown = {k: "*" if "Secret" in k else v for k, v in self.saved.items()}
            return 200, json.dumps({"value": [{"key": k, "value": shown[k]} for k in shown]})
        if (method, path) == ("PUT", "secrets"):
            self.changes.append(("PUT", "secrets"))
            self.saved = {s["key"]: s["value"] for s in sent["value"]}
            return 204, b""
        assert (method, path, sent["templateId"]) == ("POST", "jobs/validateCredentials", "scim")
        given = self.saved
        if not sent.get("useSavedCredentials"):
            given = {c["key"]: c["value"] for c in sent["credentials"]}
        works = given.get("BaseAddress") == SCIM and self.takes(
            given.get("Oauth2ClientId"), given.get("Oauth2ClientSecret", "")
        )
        if works and not self.entra_refuses:
            return 204, b""
        error = {"message": "Not reachable.", "innerError": {"message": "HTTP/401\r\n was sent"}}
        return 400, json.dumps({"error": error}).encode()


@pytest.fixture
def tenant(monkeypatch, tmp_path):
    (tmp_path / "checks" / "service-desk").mkdir(parents=True)
    shell = Tenant()
    monkeypatch.setattr(sample_app, "Shell", lambda: shell)
    monkeypatch.setattr(provisioning, "Shell", lambda: shell)
    monkeypatch.setattr(provisioning.signin, "call", shell.call)
    monkeypatch.setattr(provisioning, "sleep", lambda seconds: None)
    assert sample_app.run(tmp_path, MANIFEST, "dev", apply=True) == 0
    shell.changes.clear()
    shell.root = tmp_path
    return shell


def connect(apply=True, new_secret=False):
    return provisioning.run(MANIFEST, "dev", apply, new_secret)


def test_a_preview_changes_nothing(tenant, capsys):
    assert connect(apply=False) == 0
    assert tenant.changes == [] and tenant.saved == {}
    out = capsys.readouterr().out
    assert "missing Entra provisions into the sample app" in out
    assert "the app has no secret to expect" in out and "This was a preview" in out


def test_both_sides_get_the_secret_and_nobody_else_sees_it(tenant, capsys):
    tenant.restarting = 2  # The app takes a moment to start with its new settings.
    assert connect() == 0
    secret = tenant.saved["Oauth2ClientSecret"]
    assert len(secret) == 43
    limit = json.loads(tenant.saved["SyncNotificationSettings"])
    assert limit["DeleteThresholdEnabled"] is True and limit["DeleteThresholdValue"] == 2
    assert tenant.saved == {
        "BaseAddress": SCIM,
        "Oauth2TokenExchangeUri": f"{SCIM}/token",
        "Oauth2ClientId": "service-desk-scim",
        "Oauth2ClientSecret": secret,
        "SyncAll": "false",  # Assigned users only.
        "SyncNotificationSettings": tenant.saved["SyncNotificationSettings"],
    }
    # The app holds only the hash, and keeps the settings it had.
    assert tenant.setting("IDAC_SCIM_SECRET_HASH") == hashlib.sha256(secret.encode()).hexdigest()
    assert tenant.setting("IDAC_TENANT_ID") == TENANT
    out = capsys.readouterr().out
    assert secret not in out and secret not in "".join(tenant.seen)
    # Neither setup finds anything to do a second time.
    tenant.changes.clear()
    assert connect() == 0 and "  ready   " in capsys.readouterr().out
    assert sample_app.run(tenant.root, MANIFEST, "dev", apply=True) == 0
    assert tenant.changes == []


def test_a_new_secret_replaces_one_that_works(tenant):
    connect()
    old = tenant.saved["Oauth2ClientSecret"]
    assert connect(apply=False, new_secret=True) == 0
    assert tenant.saved["Oauth2ClientSecret"] == old
    assert connect(new_secret=True) == 0
    assert tenant.saved["Oauth2ClientSecret"] != old
    assert not tenant.takes("service-desk-scim", old)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"SyncAll": "true"}, "other settings for SyncAll"),
        ({"BaseAddress": "https://elsewhere/scim"}, "other settings for BaseAddress"),
        (
            {"SyncNotificationSettings": '{"DeleteThresholdEnabled": false}'},
            "other settings for Enabled, DeleteThresholdEnabled, DeleteThresholdValue",
        ),
        ({"Oauth2ClientSecret": "another"}, "the connection test failed"),
        ({"Oauth2ClientSecret": None}, "Entra has no secret to present"),
    ],
)
def test_a_changed_setting_is_found_and_put_right(tenant, capsys, change, reason):
    connect()
    tenant.saved = {k: v for k, v in {**tenant.saved, **change}.items() if v is not None}
    capsys.readouterr()
    assert connect(apply=False) == 0
    assert reason in capsys.readouterr().out
    assert connect() == 0
    assert tenant.saved["SyncAll"] == "false" and tenant.saved["BaseAddress"] == SCIM


def test_an_app_that_lost_its_settings_is_connected_again(tenant):
    connect()
    tenant.container()["env"] = [
        e for e in tenant.container()["env"] if not e["name"].startswith("IDAC_SCIM_SECRET")
    ]
    assert connect() == 0
    assert tenant.takes("service-desk-scim", tenant.saved["Oauth2ClientSecret"])


def test_nothing_is_saved_in_entra_unless_its_test_passes(tenant, capsys):
    tenant.entra_refuses = True
    assert connect() == 1
    out = capsys.readouterr().out
    assert "the connection test failed, so nothing was saved in Entra" in out
    assert "Entra answered HTTP 400: HTTP/401 was sent" in out
    assert tenant.saved == {}


def test_nothing_is_saved_in_entra_if_the_app_never_takes_the_secret(tenant, capsys):
    tenant.restarting = 1000
    assert connect() == 1
    assert "does not take its new secret, so nothing was saved" in capsys.readouterr().out
    assert tenant.saved == {}


def test_the_sample_app_must_exist_first(tenant, capsys):
    tenant.app = None
    assert connect() == 1
    assert "Run: bootstrap dev sample-app" in capsys.readouterr().out


def test_graph_not_answering_stops_the_run(tenant, monkeypatch, capsys):
    def gone(*args, **kwargs):
        raise TimeoutError

    connect()
    monkeypatch.setattr(provisioning.signin, "call", gone)
    assert connect() == 1
    assert "Microsoft Graph did not answer" in capsys.readouterr().out
