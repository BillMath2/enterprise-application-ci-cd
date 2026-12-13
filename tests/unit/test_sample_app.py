"""Setting up the sample web app, against an imitation of one tenant's Azure subscription."""

import json

import pytest

from entra_iac import sample_app
from entra_iac.bootstrap import NOT_FOUND, Result, Shell, Target

TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
SUB = "11111111-1111-1111-1111-111111111111"
DEV = Target("dev", TENANT, SUB)
MANIFEST = {"tenantId": TENANT, "customDomain": "dev.barndogcorp.com"}
IDENTITY = f"/subscriptions/{SUB}/resourceGroups/rg-idac-dev-sample/providers/x/id-service-desk"


class Azure(Shell):
    """A subscription that starts empty, and changes only as the commands say."""

    def __init__(self, apps=None):
        super().__init__()
        self.apps = apps if apps is not None else [{"c": "client", "n": "idac:service-desk"}]
        self.providers, self.group, self.plan = set(), False, False
        self.identity, self.web, self.deployed = None, None, False
        self.config, self.settings = {}, {}
        self.passwords = {"scm": True, "ftp": True}
        self.changes = []

    def run(self, tool, *args, env=None, cwd=None):
        args = [a for a in args if a not in ("--only-show-errors", "-o", "json", "none")]
        answer = self.answer(args)
        if answer is NOT_FOUND:
            return Result(NOT_FOUND, "", "not found")
        return Result(0, json.dumps(answer), "")

    def value(self, args, flag):
        return args[args.index(flag) + 1]

    def answer(self, args):
        verb = " ".join(args[:4])
        if args[:2] == ["account", "list"]:
            return [{"tenantId": TENANT, "id": SUB, "state": "Enabled"}]
        if args[:2] in (["account", "set"], ["account", "show"]):
            return {"tenantId": TENANT}
        if args[:3] == ["ad", "app", "list"]:
            return self.apps
        if args[:2] == ["provider", "show"]:
            found = self.value(args, "--namespace") in self.providers
            return {"registrationState": "Registered" if found else "NotRegistered"}
        if args[:2] == ["group", "exists"]:
            return self.group
        if args[:2] == ["identity", "show"]:
            return self.identity or NOT_FOUND
        if args[:3] == ["appservice", "plan", "show"]:
            return {"sku": "F1"} if self.plan else NOT_FOUND
        if args[:2] == ["webapp", "show"]:
            return self.web or NOT_FOUND
        if args[:2] == ["resource", "show"]:
            return {"properties": {"allow": self.passwords[self.value(args, "--name")]}}
        if args[:3] == ["webapp", "config", "show"]:
            return self.config
        if verb.startswith("webapp config appsettings list"):
            return [{"name": k, "value": v} for k, v in self.settings.items()]
        return self.change(args)

    def change(self, args):
        """Every other command changes something, as the real one would."""
        self.changes.append(tuple(args))
        verb = " ".join(args[:3])
        if args[:2] == ["provider", "register"]:
            self.providers.add(self.value(args, "--namespace"))
        elif args[:2] == ["group", "create"]:
            self.group = True
        elif args[:2] == ["identity", "create"]:
            self.identity = {"id": IDENTITY, "clientId": "mi-client", "principalId": "mi-principal"}
        elif verb == "appservice plan create":
            assert self.value(args, "--sku") == "F1" and "--is-linux" in args
            self.plan = True
        elif args[:2] == ["webapp", "create"]:
            self.web = {"httpsOnly": False, "identity": None}
        elif args[:2] == ["resource", "update"]:
            self.passwords[self.value(args, "--name")] = False
        elif args[:2] == ["webapp", "update"]:
            self.web["httpsOnly"] = True
        elif verb == "webapp config set":
            self.config = {
                "ftpsState": self.value(args, "--ftps-state"),
                "minTlsVersion": self.value(args, "--min-tls-version"),
                "appCommandLine": self.value(args, "--startup-file"),
            }
        elif verb == "webapp identity assign":
            # Only an identity that exists can be assigned.
            assert self.value(args, "--identities") == IDENTITY
            self.web["identity"] = {"userAssignedIdentities": {IDENTITY: {}}}
        elif verb == "webapp config appsettings":
            for item in args[args.index("--settings") + 1 :]:
                key, value = item.split("=", 1)
                self.settings[key] = value
        elif args[:2] == ["webapp", "deploy"]:
            self.deployed = True
        else:
            raise AssertionError(f"unexpected command: {args}")
        return {}


@pytest.fixture
def azure(monkeypatch):
    shell = Azure()
    monkeypatch.setattr(sample_app, "Shell", lambda: shell)
    return shell


def test_the_check_script_and_the_setup_agree_on_the_address(root):
    host = sample_app.names(DEV).host
    assert host == "service-desk-dev-bae113fe.azurewebsites.net"
    check = (root / "checks/service-desk/graph-access.py").read_text(encoding="utf-8")
    assert "service-desk-{environment}-{tenant[:8]}.azurewebsites.net" in check


def test_a_preview_changes_nothing(root, azure, capsys):
    assert sample_app.run(root, MANIFEST, "dev", apply=False) == 0
    assert azure.changes == []
    out = capsys.readouterr().out
    assert out.count("  missing ") == 14
    assert "This was a preview" in out


def test_a_new_tenant_gets_everything_in_order(root, azure, capsys):
    assert sample_app.run(root, MANIFEST, "dev", apply=True) == 0
    assert azure.deployed and azure.web["httpsOnly"]
    assert azure.passwords == {"scm": False, "ftp": False}
    assert azure.settings == {
        "IDAC_TENANT_ID": TENANT,
        "IDAC_CLIENT_ID": "client",
        "IDAC_IDENTITY_CLIENT_ID": "mi-client",
        "SCM_DO_BUILD_DURING_DEPLOYMENT": "false",
        "IDAC_CODE": sample_app.code_hash(root),
    }
    out = capsys.readouterr().out
    assert '"managedIdentity": "mi-principal" under environments.dev' in out
    # A second run finds everything ready, and changes nothing.
    azure.changes.clear()
    assert sample_app.run(root, MANIFEST, "dev", apply=True) == 0
    assert azure.changes == []


def test_changed_code_is_deployed_again(root, azure):
    sample_app.run(root, MANIFEST, "dev", apply=True)
    azure.settings["IDAC_CODE"] = "an older version"
    azure.changes.clear()
    sample_app.run(root, MANIFEST, "dev", apply=True)
    assert [c[:2] for c in azure.changes] == [("webapp", "deploy"), ("webapp", "config")]


@pytest.mark.parametrize(
    "apps", [[], [{"c": "x", "n": None}], [{"c": "a", "n": "idac:service-desk"}] * 2]
)
def test_service_desk_is_found_by_its_key_and_only_once(root, monkeypatch, capsys, apps):
    monkeypatch.setattr(sample_app, "Shell", lambda: Azure(apps))
    assert sample_app.run(root, MANIFEST, "dev", apply=True) == 1
    assert "expected one service-desk application" in capsys.readouterr().out


def test_a_step_that_does_not_take_effect_stops_the_run(root, azure, monkeypatch, capsys):
    monkeypatch.setattr(Azure, "change", lambda self, args: self.changes.append(tuple(args)) or {})
    assert sample_app.run(root, MANIFEST, "dev", apply=True) == 1
    assert "created, but not confirmed: turn on Microsoft.Web" in capsys.readouterr().out
    assert len(azure.changes) == 1


def test_names_never_reach_another_tenant():
    other = Target("test", "221d9498-364a-45f5-9eca-8bb5c5f517c1", SUB)
    assert sample_app.names(other).site == "service-desk-test-221d9498"
    assert sample_app.names(other).group == "rg-idac-test-sample"
