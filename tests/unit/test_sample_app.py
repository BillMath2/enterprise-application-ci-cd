"""Setting up the sample web app, against an imitation of one tenant's Azure subscription."""

import base64
import json

import pytest

from entra_iac import sample_app
from entra_iac.bootstrap import NOT_FOUND, Result, Shell, Target

TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
SUB = "11111111-1111-1111-1111-111111111111"
DEV = Target("dev", TENANT, SUB)
MANIFEST = {"tenantId": TENANT, "customDomain": "dev.barndogcorp.com"}
IDENTITY = f"/subscriptions/{SUB}/resourceGroups/rg-idac-dev-sample/providers/x/id-service-desk"
COMMIT = "c" * 40
FQDN = "service-desk.calm-sky-1234.eastus.azurecontainerapps.io"
GROUP_ID = f"/subscriptions/{SUB}/resourceGroups/rg-idac-dev-sample"
ENV_ID = f"{GROUP_ID}/providers/Microsoft.App/managedEnvironments/cae-idac-dev-sample"
ACCOUNT = "stidacdevbae113feapp"
TABLE_ID = (
    f"{GROUP_ID}/providers/Microsoft.Storage/storageAccounts/{ACCOUNT}"
    "/tableServices/default/tables/scim"
)
SAFE = {
    "allowBlobPublicAccess": False,
    "allowSharedKeyAccess": False,
    "allowCrossTenantReplication": False,
    "enableHttpsTrafficOnly": True,
    "minimumTlsVersion": "TLS1_2",
}
OLD, NEW = "6D1B0132C0A75BD44DB0A9E8E10681E80B66527C", "4C3847EE5241CC88F8C3C5F163B217028AC624AA"


def certificate(thumbprint):
    """A SAML signing certificate's two keys on an enterprise application, as Graph lists them."""
    found = base64.b64encode(bytes.fromhex(thumbprint)).decode()
    return [{"usage": u, "customKeyIdentifier": found} for u in ("Sign", "Verify")]


class Azure(Shell):
    """A subscription that starts empty, and changes only as the commands say."""

    def __init__(self, apps=None, commit=COMMIT):
        super().__init__()
        self.apps = (
            apps
            if apps is not None
            else [
                {"c": "client", "n": "idac:service-desk"},
                {"c": "saml-client", "n": "idac:saml-demo"},
            ]
        )
        self.commit = commit
        self.saml_keys = certificate(OLD)  # saml-demo's, with one certificate
        self.providers, self.group, self.environment = set(), False, False
        self.logs = None  # Where the environment sends logs; None for nowhere
        self.identity, self.app = None, None
        self.account, self.table, self.roles = None, False, []
        self.changes = []

    def run(self, tool, *args, env=None, cwd=None):
        if tool == "git":
            return Result(0, self.commit, "")
        # Leave out how the answer is printed, which every command adds at its end.
        if "-o" in args:
            args = args[: args.index("-o")]
        args = [a for a in args if a != "--only-show-errors"]
        answer = self.answer(list(args))
        if answer is NOT_FOUND and args[0] == "containerapp":
            # As the real CLI answers: a general error that names the reason.
            return Result(1, "", "ERROR: (ResourceNotFound) The Resource ... was not found.")
        if answer is NOT_FOUND:
            return Result(NOT_FOUND, "", "not found")
        return Result(0, json.dumps(answer), "")

    @staticmethod
    def value(args, flag):
        return args[args.index(flag) + 1]

    @staticmethod
    def trailing(args, flag):
        """Every value after a flag that takes several, up to the next flag."""
        values = []
        for item in args[args.index(flag) + 1 :]:
            if item.startswith("--"):
                break
            values.append(item)
        return values

    def answer(self, args):
        if args[:2] == ["account", "list"]:
            return [{"tenantId": TENANT, "id": SUB, "state": "Enabled"}]
        if args[:2] in (["account", "set"], ["account", "show"]):
            return {"tenantId": TENANT}
        if args[:3] == ["ad", "app", "list"]:
            return self.apps
        if args[:3] == ["ad", "sp", "show"]:
            assert self.value(args, "--id") == "saml-client"
            return self.saml_keys
        if args[:2] == ["provider", "show"]:
            found = self.value(args, "--namespace") in self.providers
            return {"registrationState": "Registered" if found else "NotRegistered"}
        if args[:2] == ["group", "exists"]:
            return self.group
        if args[:2] == ["identity", "show"]:
            return self.identity or NOT_FOUND
        if args[:3] == ["storage", "account", "show"]:
            assert self.value(args, "--name") == ACCOUNT
            return self.account or NOT_FOUND
        if args[:2] == ["resource", "show"]:
            assert self.value(args, "--ids") == TABLE_ID
            return {"id": TABLE_ID} if self.table else NOT_FOUND
        if args[:3] == ["role", "assignment", "list"]:
            wanted = [self.value(args, f) for f in ("--assignee", "--role", "--scope")]
            return [role for role in self.roles if role == wanted]
        if args[:3] == ["containerapp", "env", "show"]:
            if not self.environment:
                return NOT_FOUND
            return {
                "id": ENV_ID,
                "properties": {"appLogsConfiguration": {"destination": self.logs}},
            }
        if args[:2] == ["containerapp", "show"]:
            return self.app or NOT_FOUND
        return self.change(args)

    def change(self, args):
        """Every other command changes something, as the real one would."""
        self.changes.append(tuple(args))
        if args[:2] == ["provider", "register"]:
            self.providers.add(self.value(args, "--namespace"))
        elif args[:2] == ["group", "create"]:
            self.group = True
        elif args[:2] == ["identity", "create"]:
            self.identity = {"id": IDENTITY, "clientId": "mi-client", "principalId": "mi-principal"}
        elif args[:3] == ["storage", "account", "create"]:
            assert self.value(args, "--allow-shared-key-access") == "false"
            self.account = dict(SAFE)
        elif args[:2] == ["resource", "create"]:
            assert self.account and self.value(args, "--id") == TABLE_ID
            self.table = True
        elif args[:3] == ["role", "assignment", "create"]:
            flags = ("--assignee-object-id", "--role", "--scope")
            self.roles.append([self.value(args, f) for f in flags])
        elif args[:3] == ["containerapp", "env", "create"]:
            assert self.value(args, "--logs-destination") == "none"
            self.environment = True
        elif args[:3] == ["containerapp", "env", "update"]:
            assert self.value(args, "--logs-destination") == "none"
            self.logs = None
        elif args[:2] == ["containerapp", "create"]:
            # Only an identity that exists can be given to the app.
            assert self.value(args, "--user-assigned") == IDENTITY
            self.app = {
                "identity": {"userAssignedIdentities": {IDENTITY: {}}},
                "properties": {
                    "managedEnvironmentId": ENV_ID,
                    "configuration": {
                        "ingress": {
                            "external": self.value(args, "--ingress") == "external",
                            "targetPort": int(self.value(args, "--target-port")),
                            "allowInsecure": False,
                            "fqdn": FQDN,
                        }
                    },
                    "template": {
                        "containers": [
                            {
                                "image": self.value(args, "--image"),
                                "env": self.env(self.trailing(args, "--env-vars")),
                                "resources": {
                                    "cpu": float(self.value(args, "--cpu")),
                                    "memory": self.value(args, "--memory"),
                                },
                            }
                        ],
                        "scale": {
                            "minReplicas": int(self.value(args, "--min-replicas")),
                            "maxReplicas": int(self.value(args, "--max-replicas")),
                        },
                    },
                },
            }
        elif args[:2] == ["containerapp", "update"] and "--image" in args:
            self.container()["image"] = self.value(args, "--image")
        elif args[:2] == ["containerapp", "update"] and "--set-env-vars" in args:
            # The real command keeps every setting it is not given.
            held = {e["name"]: e for e in self.container()["env"]}
            held |= {e["name"]: e for e in self.env(self.trailing(args, "--set-env-vars"))}
            self.container()["env"] = list(held.values())
        elif args[:2] == ["containerapp", "update"]:
            self.app["properties"]["template"]["scale"] = {
                "minReplicas": int(self.value(args, "--min-replicas")),
                "maxReplicas": int(self.value(args, "--max-replicas")),
            }
        elif args[:3] == ["containerapp", "identity", "assign"]:
            self.app["identity"] = {"userAssignedIdentities": {IDENTITY: {}}}
        elif args[:3] == ["containerapp", "ingress", "enable"]:
            ingress = self.app["properties"]["configuration"]["ingress"]
            ingress.update(external=True, targetPort=int(self.value(args, "--target-port")))
        else:
            raise AssertionError(f"unexpected command: {args}")
        return {}

    def container(self):
        return self.app["properties"]["template"]["containers"][0]

    @staticmethod
    def env(pairs):
        return [{"name": p.split("=", 1)[0], "value": p.split("=", 1)[1]} for p in pairs]


@pytest.fixture
def azure(monkeypatch):
    shell = Azure()
    monkeypatch.setattr(sample_app, "Shell", lambda: shell)
    return shell


@pytest.fixture
def folder(tmp_path):
    """Where the setup records the app's address, instead of the real file."""
    (tmp_path / "checks" / "service-desk").mkdir(parents=True)
    return tmp_path


def test_a_preview_changes_nothing(folder, azure, capsys):
    assert sample_app.run(folder, MANIFEST, "dev", apply=False) == 0
    assert azure.changes == []
    out = capsys.readouterr().out
    assert out.count("  missing ") == 17
    assert "This was a preview" in out
    assert not (folder / sample_app.ADDRESSES).exists()


def test_a_new_tenant_gets_everything_in_order(folder, azure, capsys):
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 0
    container = azure.container()
    assert container["image"] == f"ghcr.io/billmath2/service-desk-sample:{COMMIT}"
    assert {e["name"]: e["value"] for e in container["env"]} == {
        "IDAC_TENANT_ID": TENANT,
        "IDAC_CLIENT_ID": "client",
        "IDAC_IDENTITY_CLIENT_ID": "mi-client",
        "IDAC_SAML_THUMBPRINTS": OLD,
        "IDAC_SCIM_TABLE": f"https://{ACCOUNT}.table.core.windows.net/scim",
    }
    # The app's identity gets one role, on its one table.
    assert azure.roles == [["mi-principal", "Storage Table Data Contributor", TABLE_ID]]
    assert azure.app["properties"]["template"]["scale"] == {"minReplicas": 0, "maxReplicas": 1}
    # The app's own check finds it at the address the setup records.
    addresses = json.loads((folder / sample_app.ADDRESSES).read_text(encoding="utf-8"))
    assert addresses == {"dev": f"https://{FQDN}"}
    out = capsys.readouterr().out
    assert '"managedIdentity": "mi-principal" under environments.dev' in out
    # A second run finds everything ready, and changes nothing.
    azure.changes.clear()
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 0
    assert azure.changes == []


def test_a_new_commit_of_the_app_runs_its_own_image(folder, azure):
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    azure.changes.clear()
    azure.commit = "d" * 40
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    assert azure.changes == [
        (
            *("containerapp", "update", "--name", "service-desk"),
            *("--resource-group", "rg-idac-dev-sample", "--subscription", SUB),
            *("--image", f"ghcr.io/billmath2/service-desk-sample:{'d' * 40}"),
        )
    ]


def test_the_saml_page_trusts_each_certificate_saml_demo_has(folder, azure):
    """A rollover's second step: saml-demo gains a certificate, and the page trusts both."""
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    azure.changes.clear()
    azure.saml_keys = certificate(OLD) + certificate(NEW)
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    assert len(azure.changes) == 1
    assert f"IDAC_SAML_THUMBPRINTS={NEW},{OLD}" in azure.changes[0]
    # Once the old one is removed, the page stops trusting it.
    azure.saml_keys = certificate(NEW)
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    assert f"IDAC_SAML_THUMBPRINTS={NEW}" in azure.changes[1]


def test_saml_demo_is_found_by_its_key(folder, monkeypatch, capsys):
    monkeypatch.setattr(
        sample_app, "Shell", lambda: Azure([{"c": "client", "n": "idac:service-desk"}])
    )
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 1
    assert "expected one saml-demo application" in capsys.readouterr().out


def test_other_tenants_addresses_are_kept(folder, azure):
    path = folder / sample_app.ADDRESSES
    path.write_text(json.dumps({"test": "https://elsewhere"}), encoding="utf-8")
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "dev": f"https://{FQDN}",
        "test": "https://elsewhere",
    }


@pytest.mark.parametrize(
    "apps", [[], [{"c": "x", "n": None}], [{"c": "a", "n": "idac:service-desk"}] * 2]
)
def test_service_desk_is_found_by_its_key_and_only_once(folder, monkeypatch, capsys, apps):
    monkeypatch.setattr(sample_app, "Shell", lambda: Azure(apps))
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 1
    assert "expected one service-desk application" in capsys.readouterr().out


def test_a_commit_that_cannot_be_read_stops_the_run(folder, monkeypatch, capsys):
    monkeypatch.setattr(sample_app, "Shell", lambda: Azure(commit=""))
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 1
    assert "which commit last changed the sample app" in capsys.readouterr().out


def test_a_step_that_does_not_take_effect_stops_the_run(folder, azure, monkeypatch, capsys):
    monkeypatch.setattr(Azure, "change", lambda self, args: self.changes.append(tuple(args)) or {})
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 1
    assert "created, but not confirmed: turn on Microsoft.App" in capsys.readouterr().out
    assert len(azure.changes) == 1


def test_each_tenant_gets_its_own_names():
    other = Target("test", "221d9498-364a-45f5-9eca-8bb5c5f517c1", SUB)
    assert sample_app.names(other) == sample_app.Names(
        "rg-idac-test-sample",
        "id-service-desk",
        "cae-idac-test-sample",
        "service-desk",
        "stidactest221d9498app",
    )
    # Storage names are at most 24 characters, and the app never uses the pipeline's account.
    for environment in ("dev", "test", "prod"):
        target = Target(environment, TENANT, SUB)
        assert len(sample_app.names(target).account) <= 24
        assert sample_app.names(target).account != target.account


def test_an_app_set_up_before_provisioning_gains_only_its_storage(folder, azure):
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    azure.account, azure.table, azure.roles = None, False, []
    azure.container()["env"] = [
        e for e in azure.container()["env"] if e["name"] != "IDAC_SCIM_TABLE"
    ]
    azure.changes.clear()
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 0
    assert [c[:3] for c in azure.changes] == [
        ("storage", "account", "create"),
        ("resource", "create", "--id"),
        ("role", "assignment", "create"),
        ("containerapp", "update", "--name"),
    ]


def test_an_account_that_accepts_keys_stops_the_run(folder, azure, capsys):
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    azure.account["allowSharedKeyAccess"] = True  # Turned on by hand, after the setup.
    azure.changes.clear()
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 1
    assert f"{ACCOUNT} exists with unsafe settings: allowSharedKey" in capsys.readouterr().out
    assert azure.changes == []


def test_any_other_container_apps_error_stops_the_run(folder, azure, monkeypatch, capsys):
    usual = Azure.run

    def failing(self, tool, *args, env=None, cwd=None):
        if args[:3] == ("containerapp", "env", "show"):
            return Result(1, "", "ERROR: (AuthorizationFailed) not allowed")
        return usual(self, tool, *args, env=env, cwd=cwd)

    monkeypatch.setattr(Azure, "run", failing)
    azure.group = True
    assert sample_app.run(folder, MANIFEST, "dev", apply=False) == 1
    assert (
        "az containerapp env show failed: ERROR: (AuthorizationFailed)" in capsys.readouterr().out
    )


def test_an_environment_that_keeps_logs_is_put_right(folder, azure):
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    azure.logs = "log-analytics"  # Turned on by hand, after the setup.
    azure.changes.clear()
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 0
    assert [c[:3] for c in azure.changes] == [("containerapp", "env", "update")]
    azure.changes.clear()
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 0
    assert azure.changes == []


def test_an_app_in_another_environment_stops_the_run(folder, azure, capsys):
    sample_app.run(folder, MANIFEST, "dev", apply=True)
    azure.app["properties"]["managedEnvironmentId"] = ENV_ID.replace("cae-idac", "elsewhere")
    capsys.readouterr()
    assert sample_app.run(folder, MANIFEST, "dev", apply=True) == 1
    assert "runs in another environment" in capsys.readouterr().out


# The test tool's settings, from Phase 10


def test_the_test_tool_gets_its_rules_from_the_files_and_opens_only_with_an_agent(
    sandbox, monkeypatch
):
    shell = Shell()
    found = {"blueprint": "ba", "identity": "ia"}
    monkeypatch.setattr(sample_app, "agent_ids", lambda shell, key, client: found)
    monkeypatch.setattr(sample_app, "application_client_id", lambda shell, key: f"{key}-client")
    manifest = {"clientIds": {"agent": "a"}}
    assert sample_app.tool_settings(shell, sandbox.root, "dev", manifest) is None
    sandbox.edit("agents/ai-agent.json", lambda a: a.update(environments=["dev"]))
    settings = json.loads(sample_app.tool_settings(shell, sandbox.root, "dev", manifest))
    assert settings["client"] == "agent-tool-client"
    assert settings["role"] == "Tools.Use"
    assert settings["tools"]["tickets.close"] == {"needsApproval": True}
    assert settings["agents"] == {
        "ia": {
            "key": "ai-agent",
            "tools": ["tickets.read", "tickets.comment", "tickets.close"],
            "reviewBy": "2027-03-31",
            "expires": "2027-04-30",
        }
    }
    # An agent no release has made yet gets nothing.
    monkeypatch.setattr(sample_app, "agent_ids", lambda shell, key, client: None)
    assert (
        json.loads(sample_app.tool_settings(shell, sandbox.root, "dev", manifest))["agents"] == {}
    )
