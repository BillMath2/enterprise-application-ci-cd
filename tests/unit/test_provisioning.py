"""Connecting Entra's provisioning to the sample app, against imitations of Azure, Entra, and the
app. Entra's follows what the real one did in Dev: a save replaces every setting, a secret is shown
only as "*", the method must be named, and a replaced secret is still used for a moment."""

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
        self.saved = {}  # Entra's settings, with the secret it holds
        self.restarting = 0  # How many times the app does not answer yet
        self.entra_says = None  # An error Entra gives instead of testing the connection
        self.app_says = 200  # What the app answers when it is not asked for a token
        self.issued = 0  # How many tokens the app has given
        self.tested = 0  # How many times Entra was asked to test a connection
        self.before, self.lag = {}, 0  # The settings saved before, and tests still to use them
        self.slow = 2  # How many tests use the old settings after a save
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
        """The app gives a token for the right secret, whoever asks."""
        hashed = hashlib.sha256(secret.encode()).hexdigest()
        right = (client, hashed) == tuple(
            self.setting(name) for name in ("IDAC_SCIM_CLIENT", "IDAC_SCIM_SECRET_HASH")
        )
        self.issued += right
        return right

    def call(self, method, url, token="", data=None, **headers):
        if url.startswith(SCIM):
            assert token == ""  # The administrator's token is for Graph alone.
            if self.restarting:
                self.restarting -= 1
                raise TimeoutError
            if method == "GET" or self.app_says != 200:
                return self.app_says, b"{}"
            form = dict(urllib.parse.parse_qsl(data.decode()))
            return (200 if self.takes(form["client_id"], form["client_secret"]) else 401), b"{}"
        assert token == ADMIN and url.startswith(GRAPH)
        path, sent = url.removeprefix(f"{GRAPH}/"), json.loads(data or b"{}")
        if (method, path) == ("GET", "secrets"):
            shown = {k: "*" if "Secret" in k else v for k, v in self.saved.items()}
            return 200, json.dumps({"value": [{"key": k, "value": shown[k]} for k in shown]})
        if (method, path) == ("PUT", "secrets"):
            self.changes.append(("PUT", "secrets"))
            self.before, self.lag = self.saved, self.slow if self.saved else 0
            self.saved = {s["key"]: s["value"] for s in sent["value"]}
            return 204, b""
        assert (method, path, sent["templateId"]) == ("POST", "jobs/validateCredentials", "scim")
        self.tested += 1
        if not sent.get("useSavedCredentials"):
            given = {c["key"]: c["value"] for c in sent["credentials"]}
        elif self.lag:
            given, self.lag = self.before, self.lag - 1
        else:
            given = self.saved
        named = given.get("AuthenticationType") == "OAuth2ClientCredentialsGrant"
        works = (named and given.get("BaseAddress") == SCIM) and self.takes(
            given.get("Oauth2ClientId"), given.get("Oauth2ClientSecret", "")
        )
        if works and not self.entra_says:
            return 204, b""
        # The worst case: an error that repeats everything it was sent.
        error = {"code": "CredentialValidationUnavailable", "message": f"{token} {data}"}
        return self.entra_says or 400, json.dumps({"error": error}).encode()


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


def test_a_preview_of_a_connected_tenant_changes_nothing_either(tenant, capsys):
    """Testing the connection makes the app issue a token, so a preview does not test it."""
    connect()
    tenant.changes.clear()
    issued, tenant.restarting = tenant.issued, 1000  # Nor does it need the app to answer.
    assert connect(apply=False) == 0
    assert tenant.changes == [] and tenant.issued == issued
    assert "(tested only with --apply)" in capsys.readouterr().out


def test_both_sides_get_the_secret_and_nobody_else_sees_it(tenant, capsys):
    tenant.restarting = 2  # The app takes a moment to start with its new settings.
    assert connect() == 0
    secret = tenant.saved["Oauth2ClientSecret"]
    assert len(secret) == 43
    limit = json.loads(tenant.saved["SyncNotificationSettings"])
    assert limit["DeleteThresholdEnabled"] is True and limit["DeleteThresholdValue"] == 2
    assert tenant.saved == {
        "AuthenticationType": "OAuth2ClientCredentialsGrant",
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
    assert connect(new_secret=True) == 0  # Entra's first tests still use the old secret.
    assert tenant.lag == 0 and tenant.saved["Oauth2ClientSecret"] != old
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
        ({"Oauth2ClientSecret": None}, "Entra has no secret to present"),
        # The pipeline refuses it and points here, so this must put it right too.
        ({"SkipOutOfScopeDeletions": "True"}, "other settings for SkipOutOfScopeDeletions"),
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
    assert "SkipOutOfScopeDeletions" not in tenant.saved


def test_a_secret_that_stopped_working_is_replaced_only_when_asked(tenant, capsys):
    connect()
    tenant.saved["Oauth2ClientSecret"] = "another"
    tenant.changes.clear()
    assert connect() == 1
    assert "replace the secret with --new-secret" in capsys.readouterr().out
    assert tenant.changes == [] and tenant.saved["Oauth2ClientSecret"] == "another"
    assert connect(new_secret=True) == 0
    assert tenant.takes("service-desk-scim", tenant.saved["Oauth2ClientSecret"])


@pytest.mark.parametrize(
    ("down", "reason"),
    [
        # The app is up and the secret is right, but Entra cannot say what went wrong.
        ({"entra_says": 400}, "Entra answered HTTP 400 CredentialValidationUnavailable"),
        ({"entra_says": 429}, "Entra answered HTTP 429"),
        ({"entra_says": 503}, "Entra answered HTTP 503"),
        ({"app_says": 503}, "the app answered HTTP 503"),
        ({"restarting": 1000}, "the connection test failed"),
    ],
)
def test_a_failed_test_never_replaces_the_secret(tenant, capsys, down, reason):
    connect()
    saved = dict(tenant.saved)
    tenant.changes.clear()
    for name, value in down.items():
        setattr(tenant, name, value)
    assert connect() == 1
    assert reason in capsys.readouterr().out
    assert tenant.changes == [] and tenant.saved == saved


def test_an_app_that_lost_its_settings_is_connected_again(tenant):
    connect()
    tenant.container()["env"] = [
        e for e in tenant.container()["env"] if not e["name"].startswith("IDAC_SCIM_SECRET")
    ]
    assert connect() == 0
    assert tenant.takes("service-desk-scim", tenant.saved["Oauth2ClientSecret"])


def test_nothing_is_saved_in_entra_unless_its_test_passes(tenant, monkeypatch, capsys):
    monkeypatch.setattr(provisioning.secrets, "token_urlsafe", lambda size: "made-up-secret")
    tenant.entra_says = 400
    assert connect() == 1
    out = capsys.readouterr().out
    assert "the connection test failed, so nothing was saved in Entra" in out
    assert "Entra answered HTTP 400 CredentialValidationUnavailable" in out
    # Entra's error repeated the request, and none of that is shown.
    assert "made-up-secret" not in out and ADMIN not in out
    assert tenant.saved == {}


@pytest.mark.parametrize(("then", "tries"), [(None, 12), (429, 2)])
def test_entra_never_using_the_new_secret_stops_the_run(tenant, monkeypatch, capsys, then, tries):
    connect()
    tenant.slow, waits = 1000, []

    def wait(seconds):
        waits.append(seconds)
        tenant.entra_says = then  # Asked to slow down for longer, it does not try again.

    monkeypatch.setattr(provisioning, "sleep", wait)
    assert connect(new_secret=True) == 1
    assert len(waits) == tries - 1
    assert "the settings are right, but the connection test failed" in capsys.readouterr().out


def test_an_app_that_asks_to_wait_after_the_save_is_left_alone(tenant, monkeypatch, capsys):
    check, waits = provisioning.Connection.check, []

    def busy(self, tries):
        tenant.app_says = 429
        check(self, tries)

    monkeypatch.setattr(provisioning.Connection, "check", busy)
    monkeypatch.setattr(provisioning, "sleep", waits.append)
    assert connect() == 1
    assert "the app answered HTTP 429" in capsys.readouterr().out
    assert tenant.tested == 1 and waits == []  # Only the test before the save.


def test_an_unexpected_error_code_is_not_shown(tenant, monkeypatch, capsys):
    answer = b'{"error": {"code": "made_up_secret_1", "message": "x"}}'
    connect()
    monkeypatch.setattr(provisioning.signin, "call", lambda *a, **k: (403, answer))
    assert connect() == 1
    assert "STOPPED  Entra answered HTTP 403\n" in capsys.readouterr().out


@pytest.mark.parametrize("trouble", [{"restarting": 1000}, {"app_says": 429}])
def test_nothing_is_saved_in_entra_if_the_app_never_takes_the_secret(
    tenant, monkeypatch, capsys, trouble
):
    waits = []
    monkeypatch.setattr(provisioning, "sleep", waits.append)
    for name, value in trouble.items():
        setattr(tenant, name, value)
    assert connect() == 1
    # Asked to slow down for longer than the script waits, it stops at once.
    assert len(waits) == (0 if "app_says" in trouble else provisioning.TRIES - 1)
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
