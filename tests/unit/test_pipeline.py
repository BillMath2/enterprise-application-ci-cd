import base64
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from entra_iac import agents, grants, packages, pipeline, plan_rules, repository, synchronization
from entra_iac.bootstrap import Result, Shell
from entra_iac.pipeline import Job, PipelineError

NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)
NEW, OLD = "a" * 40, "b" * 40
# Every grant the files ask for, and no other: what verify expects to read back.
GRANTED = grants.State(
    None,
    {},
    {
        "saml-demo": grants.NOTHING,
        "service-desk": grants.Found({"User.Read.All": "a1"}, "g1", frozenset({"User.Read"})),
        "service-desk-scim": grants.NOTHING,
    },
    [],
)
CREATE = {
    "address": 'module.application["service-desk"].azuread_application.this',
    "mode": "managed",
    "type": "azuread_application",
    "change": {
        "actions": ["create"],
        "before": None,
        "after": {"display_name": "service-desk", "notes": "idac:service-desk"},
        "after_unknown": {},
    },
}


EMERGENCY = "00000000-0000-0000-0000-0000000000e1"
AGENT_CLIENT = "00000000-0000-0000-0000-0000000000a6"
REPORT_ONLY = "enabledForReportingButNotEnforced"


def policy_change(actions=("create",), state=REPORT_ONLY, excluded=(EMERGENCY,), **change):
    """A planned change to a Conditional Access policy, as Terraform's plan shows it."""
    return {
        "address": 'module.policy["require-mfa"].azuread_conditional_access_policy.this',
        "mode": "managed",
        "type": change.pop("type", "azuread_conditional_access_policy"),
        "change": {
            "actions": list(actions),
            "before": change.pop("before", None),
            "after": {
                "display_name": "idac:require-mfa",
                "state": state,
                "conditions": [{"users": [{"excluded_groups": list(excluded)}]}],
            },
            "after_unknown": {},
        },
    }


POLICY = policy_change()


class FakeShell(Shell):
    """Plans "changes" in the deploy stack and "policies" in the policy stack."""

    def __init__(self, changes, ancestor=True, apply_code=0, policies=()):
        super().__init__()
        self.changes, self.ancestor, self.apply_code = changes, ancestor, apply_code
        self.policies = list(policies)
        self.commands, self.folders = [], []

    def run(self, tool, *args, env=None, cwd=None):
        self.commands.append((tool, *args))
        self.folders.append(cwd.name if cwd else None)
        if tool == "git":
            return Result(0 if self.ancestor else 1, "", "")
        if args[0] == "show":
            found = self.policies if cwd.name == "policy" else self.changes
            return Result(0, json.dumps({"resource_changes": found}), "")
        if args[0] == "apply" and self.apply_code:
            return Result(1, "", "Error: SECRET DETAIL")
        return Result(0, "", "")

    def ran(self, step):
        return any(c[:2] == ("terraform", step) for c in self.commands)


class FakeEvidence:
    def __init__(self, *names):
        self.saved = {n: {} for n in names}

    def add(self, name, content):
        assert name not in self.saved, "evidence is never replaced"
        self.saved[name] = content

    def names(self, prefix):
        return [n for n in self.saved if n.startswith(prefix)]


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    seen = []
    monkeypatch.setattr(pipeline, "sleep", seen.append)
    return seen


@pytest.fixture
def make(root, tmp_path, monkeypatch):
    repo, _ = repository.load(root)
    dev = repo.environments["dev"]
    # Until the bootstrap records it, give the consent identity a stand-in client ID.
    dev["clientIds"].setdefault("consent", "00000000-0000-0000-0000-00000000c0c0")
    # And idac-agent, from Phase 10, which the bootstrap makes only once a tenant has an agent.
    dev["clientIds"].setdefault("agent", AGENT_CLIENT)
    dev.setdefault("groups", {"emergency": EMERGENCY})
    # The tests' own SAML certificate, whatever saml-demo's file lists today, so that a rollover
    # or an undo of that file does not break them.
    repo.applications["saml-demo"].update(
        signOn={"mode": "saml"},
        signingCertificates=[{"name": "2026-12", "expires": "2027-12-01", "active": True}],
    )
    # Provisioning is tested on its own, so the files ask for none unless a test gives answers.
    scim = repo.applications["service-desk-scim"]
    mapped = scim.pop("provisioning")
    endpoint = scim["environments"]["dev"]["provisioning"]
    for settings in scim["environments"].values():
        settings.pop("provisioning", None)

    def build(
        identity="deploy",
        changes=(CREATE,),
        evidence=None,
        existing=(),
        env=None,
        state=GRANTED,
        activations=(),
        outputs=None,
        provisioning=None,
        **shell,
    ):
        saved = evidence or FakeEvidence()
        made: list = []
        if provisioning is not None:
            # Each answer is what Job.provisioning returns, in turn; the last one repeats.
            scim["provisioning"] = mapped
            scim["environments"]["dev"]["provisioning"] = endpoint
            answers = list(provisioning)
            monkeypatch.setattr(
                Job, "provisioning", lambda self: answers.pop(0) if len(answers) > 1 else answers[0]
            )
            monkeypatch.setattr(Job, "provision", lambda self, todo, found: made.append(todo))
        monkeypatch.setattr(Job, "evidence", property(lambda self: saved))
        monkeypatch.setattr(Job, "applications", lambda self: list(existing))
        states = state if isinstance(state, list) else [state]
        monkeypatch.setattr(
            Job, "grant_state", lambda self: states.pop(0) if len(states) > 1 else states[0]
        )
        # Unless a test says otherwise, idac-deploy alone owns what grants go to.
        monkeypatch.setattr(Job, "owners", lambda self, target: ([DEPLOY], [DEPLOY]))
        # And no SAML certificate is waiting to become active.
        monkeypatch.setattr(Job, "sign_on_changes", lambda self: list(activations))
        monkeypatch.setattr(Job, "outputs", lambda self: dict(outputs or {}))
        found = plan_rules.changes({"resource_changes": [CREATE]})
        values = {
            "AZURE_TENANT_ID": dev["tenantId"],
            "AZURE_CLIENT_ID": dev["clientIds"][identity],
            "STATE_STORAGE_ACCOUNT": "account",
            "GITHUB_SHA": NEW,
            "GITHUB_RUN_ID": "1",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            "DEPLOY_DIGEST": plan_rules.digest(found),
            "CONSENT_DIGEST": states[0].digest,
            "CONSENT_TARGETS": json.dumps(states[0].bound()),
            "PLANNED_AT": NOW.isoformat(),
            "PLAN_RESULT": "success",
            "DEPLOY_RESULT": "success",
            "DEPLOY_CHANGES": "true",
            "CONSENT_RESULT": "skipped",
            "CONSENT_CHANGES": "false",
            "POLICY_DIGEST": plan_rules.digest(
                plan_rules.changes({"resource_changes": list(shell.get("policies", ()))})
            ),
            "POLICY_RESULT": "skipped",
            "POLICY_CHANGES": "false",
            "AGENT_RESULT": "skipped",
            "AGENT_CHANGES": "false",
            **(env or {}),
        }
        job = Job(root, repo, "dev", identity, values, FakeShell(list(changes), **shell), NOW)
        job.made = made  # What Job.provision was asked to change, when a test gives answers.
        return job, saved

    return build


NO_POLICIES = {
    "POLICY_RESULT": "skipped",
    "POLICY_CHANGES": "false",
    "AGENT_RESULT": "skipped",
    "AGENT_CHANGES": "false",
}


def output(tmp_path):
    file = tmp_path / "output"
    return dict(x.split("=", 1) for x in file.read_text().splitlines()) if file.exists() else {}


def test_plan_records_and_passes_on_the_digest(make, tmp_path, capsys):
    job, saved = make("read")
    pipeline.plan(job)
    result = output(tmp_path)
    assert result["deploy_changes"] == "true"
    assert result["deploy_digest"] == saved.saved["plans/1-1/deploy.json"]["digest"]
    assert "create module.application" in capsys.readouterr().out
    assert ("terraform", "plan", "-no-color", "-out=current.tfplan", "-lock=false") in (
        job.shell.commands
    )


def test_nothing_to_do_skips_the_deploy_job(make, tmp_path):
    pipeline.plan(make("read", changes=())[0])
    assert output(tmp_path)["deploy_changes"] == "false"


def test_refused_plan_passes_nothing_on(make, tmp_path):
    job, _ = make("read", existing=[{"displayName": "service-desk", "notes": None}])
    with pytest.raises(PipelineError, match="already exists"):
        pipeline.plan(job)
    assert output(tmp_path) == {}


def test_deploy_applies_the_compared_file_and_records_it(make):
    job, saved = make()
    pipeline.deploy(job)
    assert ("terraform", "apply", "-no-color", "current.tfplan") in job.shell.commands
    assert list(saved.saved) == [
        f"deployments/{NEW}/1-1/started.json",
        f"deployments/{NEW}/1-1/finished.json",
    ]


CHANGED = json.loads(json.dumps(CREATE).replace("idac:service-desk", "idac:other"))


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"changes": [CHANGED]}, "changed after it was made"),
        ({"changes": []}, "changed after it was made"),
        ({"env": {"DEPLOY_DIGEST": ""}}, "changed after it was made"),
        ({"env": {"PLANNED_AT": (NOW - timedelta(hours=25)).isoformat()}}, "24 hours"),
        ({"env": {"PLANNED_AT": (NOW + timedelta(hours=1)).isoformat()}}, "24 hours"),
        ({"ancestor": False, "evidence": ("deployments", OLD)}, "newer or unrelated"),
        ({"ancestor": False, "evidence": ("policies", OLD)}, "newer or unrelated"),
        ({"evidence": ("deployments", "surprise")}, "unexpected name"),
        ({"existing": [{"displayName": "service-desk", "notes": None}]}, "already exists"),
    ],
)
def test_deploy_refuses_before_changing_anything(make, options, reason):
    if "evidence" in options:
        folder, commit = options["evidence"]
        options = {**options, "evidence": FakeEvidence(f"{folder}/{commit}/1-1/started.json")}
    job, saved = make(**options)
    before = list(saved.saved)
    with pytest.raises(PipelineError, match=reason):
        pipeline.deploy(job)
    assert not job.shell.ran("apply")
    assert list(saved.saved) == before


def test_terraform_finding_a_duplicate_points_to_the_runbook(make):
    job, saved = make("read")
    job.shell.run = lambda *args, **kwargs: Result(1, "", "found and `prevent_duplicate_names`")
    with pytest.raises(PipelineError, match="already exists. See docs/runbooks"):
        pipeline.plan(job)
    assert "errors/1-1/read-init.txt" in saved.saved


def test_failed_apply_keeps_details_private(make):
    job, saved = make(apply_code=1)
    with pytest.raises(PipelineError) as error:
        pipeline.deploy(job)
    assert "SECRET DETAIL" not in str(error.value)
    assert "SECRET DETAIL" in saved.saved["errors/1-1/deploy-apply.txt"]
    # The start is recorded, so an older release cannot run over a half-finished one.
    assert f"deployments/{NEW}/1-1/started.json" in saved.saved


@pytest.mark.parametrize(
    ("plan", "deploy", "changes", "passes"),
    [
        ("success", "success", "true", True),
        ("success", "skipped", "false", True),
        ("success", "skipped", "true", False),
        ("success", "failure", "true", False),
        ("success", "cancelled", "true", False),
        ("failure", "skipped", "", False),
        ("cancelled", "skipped", "", False),
        ("skipped", "skipped", "", False),
    ],
)
def test_verify_only_trusts_the_right_results(plan, deploy, changes, passes):
    env = {"PLAN_RESULT": plan, "DEPLOY_RESULT": deploy, "DEPLOY_CHANGES": changes}
    env |= {"CONSENT_RESULT": "skipped", "CONSENT_CHANGES": "false"} | NO_POLICIES
    assert (pipeline.jobs_problem(env) is None) is passes


def test_verify_fails_while_changes_remain(make, tmp_path):
    with pytest.raises(PipelineError, match="changes remain"):
        pipeline.verify(make("read")[0])
    assert output(tmp_path) == {}


def graph(monkeypatch, **changed):
    app = {"signInAudience": "AzureADMyOrg", "passwordCredentials": [], "keyCredentials": []}

    def call(method, url, token, **headers):
        if "servicePrincipals?$filter=" in url:
            client = url.split("%20eq%20'")[1].split("'")[0]
            usual = [{**ENTERPRISE, "id": f"s{client[1:]}"}]
            found = changed.get("enterprise_of", {}).get(client, changed.get("enterprise", usual))
            return 200, json.dumps({"value": found}).encode()
        if "/servicePrincipals/" in url and url.endswith("/owners?$select=id"):
            owners = changed.get("enterprise_owners", [{"id": DEPLOY}])
            return 200, json.dumps({"value": owners}).encode()
        if url.endswith("/owners?$select=id"):
            return 200, json.dumps({"value": changed.get("owners", [{"id": DEPLOY}])}).encode()
        if url.endswith("/federatedIdentityCredentials"):
            item = url.split("/applications/")[1].split("/")[0]
            trusts = changed.get("trusts_of", {}).get(item, changed.get("trusts", []))
            return 200, json.dumps({"value": trusts}).encode()
        return 200, json.dumps({**app, **changed.get("app", {})}).encode()

    monkeypatch.setattr(pipeline.signin, "call", call)
    monkeypatch.setattr(Job, "token", lambda self, resource: "token")


DEPLOY = "71aeccec-4784-4b19-b609-76f825274398"
ENTERPRISE = {
    "appRoleAssignmentRequired": True,
    "passwordCredentials": [],
    "keyCredentials": [],
    "tags": [pipeline.LISTED],
}
# One application for each file in applications/, as a tenant would hold them.
ALL = [
    {"id": str(n), "appId": f"c{n}", "displayName": key, "notes": f"idac:{key}"}
    for n, key in enumerate(["saml-demo", "service-desk", "service-desk-scim"], start=1)
]
FOUND = ALL[1]


def test_verify_passes_for_correct_applications(make, monkeypatch, tmp_path, capsys):
    graph(monkeypatch)
    pipeline.verify(make("read", changes=(), existing=ALL)[0])
    result = output(tmp_path)
    assert result["verified"] == "true"
    # The applications' own checks get these IDs, because their job cannot sign in to look.
    ids = json.loads(result["applications"])
    assert ids["service-desk"] == {"application": "2", "client": "c2", "enterprise": "s2"}
    assert sorted(ids) == ["saml-demo", "service-desk", "service-desk-scim"]
    out = capsys.readouterr().out
    assert "service-desk: application 2, client c2, enterprise s2" in out
    assert out.count("its enterprise application is listed and requires access to be given") == 3
    assert "service-desk: granted User.Read (delegated), User.Read.All (application)" in out
    assert "saml-demo: granted no Graph permissions" in out


IDENTITY = "00000000-0000-0000-0000-0000000000ee"
TRUST = {
    "issuer": "https://login.microsoftonline.com/bae113fe-c5a7-4575-8bc6-83b53fc19e4d/v2.0",
    "subject": IDENTITY,
    "audiences": ["api://AzureADTokenExchange"],
}


def trusting(make, **options):
    job = make("read", changes=(), existing=ALL, **options)[0]
    job.repo.applications["service-desk"]["environments"]["dev"]["managedIdentity"] = IDENTITY
    return job


def test_an_application_may_trust_the_managed_identity_its_file_names(
    make, monkeypatch, tmp_path, capsys
):
    graph(monkeypatch, trusts_of={"2": [TRUST]})
    pipeline.verify(trusting(make))
    assert output(tmp_path)["verified"] == "true"
    assert (
        "service-desk: trusts only the managed identity its file names" in capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "trusts",
    [
        [{**TRUST, "subject": "00000000-0000-0000-0000-0000000000ff"}],
        [{**TRUST, "issuer": "https://token.actions.githubusercontent.com"}],
        [{**TRUST, "issuer": TRUST["issuer"].replace("bae113fe", "221d9498")}],
        [{**TRUST, "audiences": ["api://AzureADTokenExchange", "api://other"]}],
        [TRUST, {**TRUST, "subject": "00000000-0000-0000-0000-0000000000ff"}],
    ],
)
def test_any_other_trust_is_refused(make, monkeypatch, tmp_path, trusts):
    graph(monkeypatch, trusts_of={"2": trusts})
    with pytest.raises(PipelineError, match="service-desk: trusts an outside identity"):
        pipeline.verify(trusting(make))
    assert output(tmp_path) == {}


def test_an_application_whose_file_names_no_identity_trusts_none(make, monkeypatch, tmp_path):
    graph(monkeypatch, trusts_of={"1": [TRUST]})
    with pytest.raises(PipelineError, match="saml-demo: trusts an outside identity"):
        pipeline.verify(trusting(make))


# Grants

GRANT = grants.change("service-desk", "grant", "application", "User.Read.All")
GRAPH_SP = grants.Graph("g", {"User.Read.All": "r1"}, {"User.Read": "u1"})
TARGET = grants.Target("s2", "c2", "2")
PLANNED = grants.State(
    GRAPH_SP,
    {"service-desk": TARGET},
    {**GRANTED.found, "service-desk": grants.Found({}, "g1", frozenset({"User.Read"}))},
    [GRANT],
)


def test_verify_fails_while_grants_differ_from_the_files(make, monkeypatch, tmp_path):
    graph(monkeypatch)
    with pytest.raises(PipelineError, match="grants differ .*: grant service-desk: User.Read.All"):
        pipeline.verify(make("read", changes=(), existing=ALL, state=PLANNED)[0])
    assert output(tmp_path) == {}


@pytest.mark.parametrize(
    ("result", "changes", "passes"),
    [
        ("success", "true", True),
        ("skipped", "false", True),
        ("skipped", "true", False),
        ("failure", "true", False),
        ("cancelled", "true", False),
    ],
)
def test_verify_needs_the_consent_job_to_have_done_its_part(result, changes, passes):
    env = {"PLAN_RESULT": "success", "DEPLOY_RESULT": "skipped", "DEPLOY_CHANGES": "false"}
    env |= {"CONSENT_RESULT": result, "CONSENT_CHANGES": changes} | NO_POLICIES
    assert (pipeline.jobs_problem(env) is None) is passes


def test_plan_passes_on_the_grants_to_make(make, tmp_path, capsys):
    job, saved = make("read", state=PLANNED)
    pipeline.plan(job)
    result = output(tmp_path)
    assert result["consent_changes"] == "true"
    assert result["consent_digest"] == PLANNED.digest
    assert saved.saved["plans/1-1/consent.json"]["changes"] == [
        {
            "api": "Microsoft Graph",
            **GRANT,
            "tier": "sensitive",
            "justification": "Look up the person who raised a request",
            "reviewBy": "2027-06-30",
        }
    ]
    assert "grant service-desk: User.Read.All (application), sensitive" in capsys.readouterr().out


def test_no_grants_to_make_skips_the_consent_job(make, tmp_path):
    pipeline.plan(make("read", changes=())[0])
    assert output(tmp_path)["consent_changes"] == "false"


def test_a_failed_read_of_any_grant_stops_the_plan(make, tmp_path, monkeypatch):
    job, _ = make("read")

    def unreadable(self):
        raise grants.GrantError(
            "could not read delegated grants (HTTP 403), so the plan is incomplete"
        )

    monkeypatch.setattr(Job, "grant_state", unreadable)
    with pytest.raises(grants.GrantError, match="the plan is incomplete"):
        pipeline.plan(job)
    assert output(tmp_path) == {}
    # It stops the run like any other refusal: GrantError is a RuntimeError.
    assert issubclass(grants.GrantError, RuntimeError)


def consent_job(make, monkeypatch, states, **options):
    """The consent job, with what it would send to Entra recorded instead."""
    applied = []

    def apply(token, state, record):
        for item in state.changes:
            record(item)
            applied.append(item)

    monkeypatch.setattr(pipeline.grants, "apply", apply)
    monkeypatch.setattr(Job, "token", lambda self, resource: "token")
    if "evidence" in options:
        folder, commit = options["evidence"]
        options["evidence"] = FakeEvidence(f"{folder}/{commit}/1-1/started.json")
    job, saved = make("consent", state=states, **options)
    return job, saved, applied


def test_consent_grants_what_was_planned_and_reads_it_back(make, monkeypatch, capsys):
    job, saved, applied = consent_job(make, monkeypatch, [PLANNED, GRANTED])
    pipeline.consent(job)
    assert applied == [GRANT]
    record = f"consents/{NEW}/1-1"
    assert list(saved.saved) == [f"{record}/{n}.json" for n in ("started", "journal", "finished")]
    # Every request records the API, permission, type, reason, and review date.
    [entry] = saved.saved[f"{record}/journal.json"]
    assert entry["api"] == "Microsoft Graph" and entry["reviewBy"] == "2027-06-30"
    assert "grant service-desk: User.Read.All (application)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"env": {"CONSENT_DIGEST": "other"}}, "changed after the plan"),
        # The plan saw service-desk's grants going to other objects than the ones found now.
        (
            {
                "env": {
                    "CONSENT_DIGEST": grants.digest(PLANNED.changes, {"service-desk": "9/s9"}),
                    "CONSENT_TARGETS": '{"service-desk": "9/s9"}',
                }
            },
            "the objects they go to changed after the plan",
        ),
        ({"env": {"PLANNED_AT": (NOW - timedelta(hours=25)).isoformat()}}, "24 hours"),
        ({"ancestor": False, "evidence": ("consents", OLD)}, "newer or unrelated"),
        ({"ancestor": False, "evidence": ("deployments", OLD)}, "newer or unrelated"),
    ],
)
def test_consent_refuses_before_granting_anything(make, monkeypatch, options, reason):
    job, saved, applied = consent_job(make, monkeypatch, [PLANNED], **options)
    with pytest.raises(PipelineError, match=reason):
        pipeline.consent(job)
    assert applied == []
    assert not [n for n in saved.saved if n.startswith(f"consents/{NEW}")]


@pytest.mark.parametrize(
    ("permission", "reason"),
    [
        ("AppRoleAssignment.ReadWrite.All", "is blocked"),
        ("Sites.FullControl.All", "is not on the allowlist"),
    ],
)
def test_consent_refuses_what_ci_should_have_refused(make, monkeypatch, permission, reason):
    asked = grants.change("service-desk", "grant", "application", permission)
    state = grants.State(GRAPH_SP, PLANNED.targets, PLANNED.found, [asked])
    job, _, applied = consent_job(make, monkeypatch, [state])
    with pytest.raises(PipelineError, match=f"permission {permission} .*{reason}"):
        pipeline.consent(job)
    assert applied == []


def test_a_revocation_is_never_refused_by_the_allowlist(make, monkeypatch):
    revoke = grants.change("service-desk", "revoke", "application", "Group.ReadWrite.All")
    state = grants.State(GRAPH_SP, PLANNED.targets, PLANNED.found, [revoke])
    job, _, applied = consent_job(make, monkeypatch, [state, GRANTED])
    pipeline.consent(job)
    assert applied == [revoke]


def test_consent_never_grants_to_the_pipelines_own_identities(make, monkeypatch, root):
    deploy_client = repository.load(root)[0].environments["dev"]["clientIds"]["deploy"]
    own = {"service-desk": grants.Target("s2", deploy_client, "2")}
    state = grants.State(GRAPH_SP, own, PLANNED.found, [GRANT])
    job, _, applied = consent_job(make, monkeypatch, [state])
    with pytest.raises(PipelineError, match="one of the pipeline's identities"):
        pipeline.consent(job)
    assert applied == []


def test_consent_keeps_its_record_when_entra_refuses(make, monkeypatch):
    job, saved, _ = consent_job(make, monkeypatch, [PLANNED])

    def refused(token, state, record):
        record(GRANT)
        raise grants.GrantError("Entra refused to grant service-desk: User.Read.All (HTTP 403)")

    monkeypatch.setattr(pipeline.grants, "apply", refused)
    with pytest.raises(grants.GrantError):
        pipeline.consent(job)
    assert saved.saved[f"consents/{NEW}/1-1/journal.json"][0]["permission"] == "User.Read.All"
    assert f"consents/{NEW}/1-1/finished.json" not in saved.saved


def test_a_grant_that_cannot_be_read_back_fails(make, monkeypatch, waits):
    job, saved, _ = consent_job(make, monkeypatch, [PLANNED])
    with pytest.raises(PipelineError, match="not confirmed: grant service-desk: User.Read.All"):
        pipeline.consent(job)
    assert sum(waits) <= 60
    assert f"consents/{NEW}/1-1/finished.json" not in saved.saved


@pytest.mark.parametrize(
    ("existing", "changed", "reason"),
    [
        ([a for a in ALL if a is not FOUND], {}, "service-desk: expected one application, found 0"),
        ([*ALL, FOUND], {}, "service-desk: expected one application, found 2"),
        (ALL, {"owners": [{"id": DEPLOY}, {"id": "x"}]}, "has an owner other than"),
        (ALL, {"owners": []}, "has an owner other than"),
        (ALL, {"trusts": [{}]}, "trusts an outside identity"),
        (ALL, {"app": {"passwordCredentials": [{}]}}, "has a secret or certificate"),
        (ALL, {"app": {"signInAudience": "AzureADMultipleOrgs"}}, "other tenants"),
        (ALL, {"enterprise": []}, "expected one enterprise application, found 0"),
        (
            ALL,
            {"enterprise": [ENTERPRISE, ENTERPRISE]},
            "expected one enterprise application, found 2",
        ),
        (ALL, {"enterprise_owners": []}, "its enterprise application has an owner other than"),
        (
            ALL,
            {"enterprise_owners": [{"id": DEPLOY}, {"id": "x"}]},
            "its enterprise application has an owner other than",
        ),
        (
            ALL,
            {"enterprise": [{**ENTERPRISE, "id": "s", "appRoleAssignmentRequired": False}]},
            "lets people in without being given access",
        ),
        (
            ALL,
            {"enterprise": [{**ENTERPRISE, "id": "s", "keyCredentials": [{}]}]},
            "its enterprise application has a secret or certificate",
        ),
        (
            ALL,
            {"enterprise": [{**ENTERPRISE, "id": "s", "tags": []}]},
            "its enterprise application is not listed under Enterprise applications",
        ),
        (
            ALL,
            {
                "enterprise": [
                    {
                        **ENTERPRISE,
                        "id": "s",
                        "tags": ["WindowsAzureActiveDirectoryCustomSingleSignOnApplication"],
                    }
                ]
            },
            "its enterprise application is not listed under Enterprise applications",
        ),
    ],
)
def test_verify_checks_the_real_applications(
    make, monkeypatch, tmp_path, existing, changed, reason
):
    graph(monkeypatch, **changed)
    with pytest.raises(PipelineError, match=reason):
        pipeline.verify(make("read", changes=(), existing=existing)[0])
    assert output(tmp_path) == {}


def test_verify_waits_for_a_new_enterprise_application_to_appear(
    make, monkeypatch, tmp_path, waits
):
    graph(monkeypatch)
    usual = pipeline.signin.call
    answers = iter([[], [{**ENTERPRISE, "id": "s2"}]])

    def call(method, url, token, **headers):
        if "appId%20eq%20'c2'" in url:
            return 200, json.dumps({"value": next(answers)}).encode()
        return usual(method, url, token, **headers)

    monkeypatch.setattr(pipeline.signin, "call", call)
    pipeline.verify(make("read", changes=(), existing=ALL)[0])
    assert output(tmp_path)["verified"] == "true"
    assert waits == [10]


def test_a_job_cannot_use_the_wrong_identity(make):
    with pytest.raises(PipelineError, match="different client ID"):
        make("deploy", env={"AZURE_CLIENT_ID": "ab2c42bb-13b4-4476-bcd9-2284cfe32d61"})


def test_verify_waits_for_a_new_application_to_appear(make, monkeypatch, tmp_path, waits):
    graph(monkeypatch)
    job = make("read", changes=())[0]
    answers = iter([[], [], ALL])
    monkeypatch.setattr(Job, "applications", lambda self: next(answers))
    pipeline.verify(job)
    assert output(tmp_path)["verified"] == "true"
    assert waits == [10, 10]


def test_verify_waits_about_a_minute_at_most(make, monkeypatch, tmp_path, waits):
    graph(monkeypatch)
    with pytest.raises(PipelineError, match="found 0"):
        pipeline.verify(make("read", changes=())[0])
    assert sum(waits) <= 60


# Adopting an application that already exists

APP_ID, CLIENT, SP = "1" * 8 + "-0000-0000-0000-" + "0" * 12, "c" * 8, "s" * 8
ADOPT = {
    **CREATE,
    "change": {
        "actions": ["update"],
        "importing": {"id": f"/applications/{APP_ID}"},
        "before": {
            "object_id": APP_ID,
            "client_id": CLIENT,
            "notes": "idac:service-desk",
            "owners": [DEPLOY],
        },
        "after": {"object_id": APP_ID, "notes": "idac:service-desk", "owners": [DEPLOY]},
        "after_unknown": {},
    },
}


def tenant(monkeypatch, app=None, trusts=(), enterprise=None, owners=(DEPLOY,)):
    """Answer Graph as a tenant holding the application to adopt would."""
    seen = []

    def call(method, url, token, *args, **headers):
        seen.append(url)
        if f"servicePrincipals(appId='{CLIENT}')" in url:
            if enterprise is None:
                return 404, b'{"error": {"code": "Request_ResourceNotFound"}}'
            return 200, json.dumps({"id": SP, **enterprise}).encode()
        if url.endswith(f"servicePrincipals/{SP}/owners?$select=id"):
            return 200, json.dumps({"value": [{"id": o} for o in owners]}).encode()
        if url.endswith("/federatedIdentityCredentials"):
            return 200, json.dumps({"value": list(trusts)}).encode()
        empty = {
            "createdDateTime": "2026-12-11T18:26:25Z",
            "passwordCredentials": [],
            "keyCredentials": [],
        }
        return 200, json.dumps({**empty, **(app or {})}).encode()

    monkeypatch.setattr(pipeline.signin, "call", call)
    monkeypatch.setattr(Job, "token", lambda self, resource: "token")
    return seen


NO_CREDENTIALS = {"passwordCredentials": [], "keyCredentials": []}


@pytest.mark.parametrize("enterprise", [None, NO_CREDENTIALS])
def test_a_prepared_application_can_be_adopted(make, monkeypatch, tmp_path, enterprise):
    tenant(monkeypatch, enterprise=enterprise)
    pipeline.plan(make("read", changes=[ADOPT])[0])
    assert output(tmp_path)["deploy_changes"] == "true"


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ({"app": {"createdDateTime": "2026-12-01T09:00:00Z"}}, "older than the tenant's rule"),
        ({"app": {"createdDateTime": "2026-12-10T00:00:00Z"}}, "older than the tenant's rule"),
        ({"app": {"createdDateTime": None}}, "older than the tenant's rule"),
        ({"app": {"passwordCredentials": [{}]}}, "to adopt has a secret or certificate"),
        ({"app": {"keyCredentials": [{}]}}, "to adopt has a secret or certificate"),
        ({"trusts": [{}]}, "trusts an outside identity"),
        ({"enterprise": NO_CREDENTIALS, "owners": ()}, "only owner of its enterprise application"),
        (
            {"enterprise": NO_CREDENTIALS, "owners": (DEPLOY, "someone")},
            "only owner of its enterprise application",
        ),
        (
            {"enterprise": {**NO_CREDENTIALS, "keyCredentials": [{}]}},
            "enterprise application has a secret",
        ),
    ],
)
def test_an_unprepared_application_is_not_adopted(make, monkeypatch, tmp_path, answers, reason):
    tenant(monkeypatch, **answers)
    with pytest.raises(PipelineError, match=reason):
        pipeline.plan(make("read", changes=[ADOPT])[0])
    assert output(tmp_path) == {}


def test_only_the_plan_job_reads_objects_the_pipeline_does_not_own(make, monkeypatch):
    seen = tenant(monkeypatch)
    job, _ = make("deploy", changes=[ADOPT])
    job.refuse_unsafe(plan_rules.changes({"resource_changes": [ADOPT]}))
    assert seen == []


# What an approval covers: each grant, and the objects it goes to

NEW_APP = grants.State(GRAPH_SP, {"service-desk": None}, {}, [GRANT])


def test_an_application_this_release_made_is_granted_to_once_it_exists(make, monkeypatch):
    # The plan saw no objects for it, so it recorded none.
    env = {"CONSENT_DIGEST": NEW_APP.digest, "CONSENT_TARGETS": json.dumps(NEW_APP.bound())}
    job, _, applied = consent_job(make, monkeypatch, [PLANNED, GRANTED], env=env)
    pipeline.consent(job)
    assert applied == [GRANT]


@pytest.mark.parametrize(
    ("owners", "reason"),
    [
        (([DEPLOY], [DEPLOY, "someone"]), "must be the only owner of both"),
        ((["someone"], [DEPLOY]), "must be the only owner of both"),
        (([], [DEPLOY]), "must be the only owner of both"),
    ],
)
def test_grants_go_only_to_objects_idac_deploy_alone_owns(make, monkeypatch, owners, reason):
    job, _, applied = consent_job(make, monkeypatch, [PLANNED])
    monkeypatch.setattr(Job, "owners", lambda self, target: owners)
    with pytest.raises(PipelineError, match=reason):
        pipeline.consent(job)
    assert applied == []


def test_an_application_protected_by_its_object_id_is_never_granted_to(make, monkeypatch):
    job, _, applied = consent_job(make, monkeypatch, [PLANNED])
    job.repo.policies["protected-objects"]["environments"]["dev"].append({"id": "2"})
    with pytest.raises(PipelineError, match="is protected"):
        pipeline.consent(job)
    assert applied == []


def test_a_grant_with_nothing_to_go_to_is_refused(make, monkeypatch):
    job, _, applied = consent_job(make, monkeypatch, [NEW_APP])
    with pytest.raises(PipelineError, match="has no enterprise application"):
        pipeline.consent(job)
    assert applied == []


def test_the_plan_passes_on_the_objects_each_grant_goes_to(make, tmp_path):
    job, saved = make("read", state=PLANNED)
    pipeline.plan(job)
    assert json.loads(output(tmp_path)["consent_targets"]) == {"service-desk": "2/s2"}
    assert saved.saved["plans/1-1/consent.json"]["targets"] == {"service-desk": "2/s2"}


# Which SAML signing certificate is active

ACTIVATE = {"key": "saml-demo", "activate": "2026-12"}
THUMB = "AB" * 20


def test_a_certificate_to_activate_is_a_deploy_change(make, tmp_path, capsys):
    job, saved = make("read", changes=(), activations=[ACTIVATE])
    pipeline.plan(job)
    result = output(tmp_path)
    assert result["deploy_changes"] == "true"
    assert result["deploy_digest"] == pipeline.deploy_digest([], [ACTIVATE], [])
    assert saved.saved["plans/1-1/deploy.json"]["activations"] == [ACTIVATE]
    assert "activate saml-demo: signing certificate 2026-12" in capsys.readouterr().out


def test_deploy_activates_after_terraform_and_reads_it_back(make, monkeypatch):
    digest = pipeline.deploy_digest([], [ACTIVATE], [])
    job, saved = make(changes=(), env={"DEPLOY_DIGEST": digest})
    answers = [[ACTIVATE], []]  # Waiting before Terraform runs, and done after.
    monkeypatch.setattr(Job, "sign_on_changes", lambda self: answers.pop(0))
    order = []
    monkeypatch.setattr(Job, "activate", lambda self, changes: order.append(("activate", changes)))
    usual = job.shell.run

    def run(tool, *args, **kwargs):
        if args[:1] == ("apply",):
            order.append(("apply",))
        return usual(tool, *args, **kwargs)

    job.shell.run = run
    pipeline.deploy(job)
    assert order == [("apply",), ("activate", [ACTIVATE])]
    assert f"deployments/{NEW}/1-1/finished.json" in saved.saved


def test_deploy_waits_for_entra_to_show_the_new_active_certificate(make, monkeypatch, waits):
    # Run 49156841666: Entra still showed no active certificate straight after the change.
    digest = pipeline.deploy_digest([], [ACTIVATE], [])
    job, saved = make(changes=(), env={"DEPLOY_DIGEST": digest})
    answers = [[ACTIVATE], [ACTIVATE], [ACTIVATE], []]
    monkeypatch.setattr(Job, "sign_on_changes", lambda self: answers.pop(0))
    monkeypatch.setattr(Job, "activate", lambda self, changes: None)
    pipeline.deploy(job)
    assert waits == [10, 10]
    assert f"deployments/{NEW}/1-1/finished.json" in saved.saved


def test_an_activation_that_does_not_take_is_an_error(make, monkeypatch, waits):
    job, saved = make(changes=(), env={"DEPLOY_DIGEST": pipeline.deploy_digest([], [ACTIVATE], [])})
    monkeypatch.setattr(Job, "sign_on_changes", lambda self: [ACTIVATE])
    monkeypatch.setattr(Job, "activate", lambda self, changes: None)
    with pytest.raises(PipelineError, match="not confirmed: activate saml-demo"):
        pipeline.deploy(job)
    assert f"deployments/{NEW}/1-1/finished.json" not in saved.saved
    assert sum(waits) <= 60


def made(**certificates):
    return {
        "saml-demo": {
            "client_id": "c1",
            "service_principal_object_id": "sp1",
            "signing_certificates": certificates,
        }
    }


@pytest.mark.parametrize(
    ("certificates", "answer", "reason"),
    [
        ({"2026-12": THUMB}, 204, None),
        ({}, 204, "Terraform did not make it"),
        ({"2026-12": THUMB}, 403, "Entra refused to activate saml-demo"),
    ],
)
def test_activating_names_the_thumbprint_terraform_recorded(
    make, monkeypatch, certificates, answer, reason
):
    job, _ = make("deploy", outputs=made(**certificates))
    monkeypatch.setattr(Job, "token", lambda self, resource: "token")
    sent = []

    def call(method, url, token, data=None, **headers):
        sent.append((method, url.split("/v1.0/")[1], json.loads(data)))
        return answer, b""

    monkeypatch.setattr(pipeline.signin, "call", call)
    if reason is None:
        job.activate([ACTIVATE])
        assert sent == [
            ("PATCH", "servicePrincipals/sp1", {"preferredTokenSigningKeyThumbprint": THUMB})
        ]
    else:
        with pytest.raises(PipelineError, match=reason):
            job.activate([ACTIVATE])


def test_verify_refuses_while_a_certificate_waits_to_become_active(make, monkeypatch):
    graph(monkeypatch)
    with pytest.raises(PipelineError, match="changes remain: activate saml-demo"):
        pipeline.verify(make("read", changes=(), existing=ALL, activations=[ACTIVATE])[0])


def signing_credentials(thumbprint):
    """A certificate's three credentials, as Entra makes them."""
    identifier = base64.b64encode(bytes.fromhex(thumbprint)).decode()
    return {
        "keyCredentials": [
            {"customKeyIdentifier": identifier, "usage": "Sign", "keyId": "k1"},
            {"customKeyIdentifier": identifier, "usage": "Verify", "keyId": "k2"},
        ],
        "passwordCredentials": [{"customKeyIdentifier": identifier, "keyId": "k1"}],
    }


def test_verify_accepts_the_credentials_of_the_listed_certificate(
    make, monkeypatch, tmp_path, capsys
):
    sp = {**ENTERPRISE, "id": "s1", **signing_credentials(THUMB)}
    graph(monkeypatch, enterprise_of={"c1": [sp]})
    pipeline.verify(make("read", changes=(), existing=ALL, outputs=made(**{"2026-12": THUMB}))[0])
    assert output(tmp_path)["verified"] == "true"
    out = capsys.readouterr().out
    assert "saml-demo: signs in with SAML, signing with certificate 2026-12, which" in out


def test_verify_refuses_a_certificate_that_has_lost_its_signing_key(make, monkeypatch):
    sp = {**ENTERPRISE, "id": "s1", **signing_credentials(THUMB)}
    sp["keyCredentials"] = sp["keyCredentials"][1:]  # Entra could no longer sign with it.
    graph(monkeypatch, enterprise_of={"c1": [sp]})
    with pytest.raises(PipelineError, match="2026-12 does not have exactly its signing key"):
        pipeline.verify(
            make("read", changes=(), existing=ALL, outputs=made(**{"2026-12": THUMB}))[0]
        )


def test_verify_refuses_any_other_credential_on_a_saml_application(make, monkeypatch):
    sp = {**ENTERPRISE, "id": "s1", **signing_credentials("CD" * 20)}
    graph(monkeypatch, enterprise_of={"c1": [sp]})
    with pytest.raises(
        PipelineError, match="saml-demo: its enterprise application has 3 credential"
    ):
        pipeline.verify(
            make("read", changes=(), existing=ALL, outputs=made(**{"2026-12": THUMB}))[0]
        )


def test_verify_warns_before_the_certificate_expires(make, monkeypatch, tmp_path, capsys):
    graph(monkeypatch)
    job = make("read", changes=(), existing=ALL)[0]
    certificate = job.repo.applications["saml-demo"]["signingCertificates"][0]
    certificate["expires"] = "2027-01-15"
    pipeline.verify(job)
    assert output(tmp_path)["verified"] == "true"
    out = capsys.readouterr().out
    name = certificate["name"]
    assert f"saml-demo: warning: signing certificate {name} expires in 35 days, within 60" in out


# Provisioning. What it reads and changes is tested in test_synchronization.py; these tests check
# how the pipeline's steps use it.

SCIM = "service-desk-scim"
SENDS = {"Group": {"enabled": False}, "User": {"enabled": True, "attributes": {"userName": []}}}
TODO = [
    {"key": SCIM, "enterprise": "e3", "provision": "make"},
    {"key": SCIM, "enterprise": "e3", "provision": "map", "job": None, "sends": SENDS},
    {"key": SCIM, "enterprise": "e3", "provision": "start", "job": None},
]
RUNNING = synchronization.Found(
    "e3",
    [{"id": "j1", "schedule": {"state": "Active", "interval": "PT40M"}, "status": {"code": "x"}}],
    schema={
        "synchronizationRules": [
            {
                "objectMappings": [
                    {
                        "sourceObjectName": "User",
                        "enabled": True,
                        "attributeMappings": [
                            {"targetAttributeName": "userName", "matchingPriority": 1},
                            {"targetAttributeName": "displayName", "matchingPriority": 0},
                        ],
                    }
                ]
            }
        ]
    },
)
MAKING = (TODO, [], {SCIM: synchronization.Found("e3")})
DONE = ([], [], {SCIM: RUNNING})


def digest_with(todo, changes=(CREATE,)):
    return pipeline.deploy_digest(plan_rules.changes({"resource_changes": list(changes)}), [], todo)


def test_plan_covers_provisioning_in_the_approval(make, tmp_path, capsys):
    job, saved = make("read", changes=(), provisioning=[MAKING])
    pipeline.plan(job)
    result, record = output(tmp_path), saved.saved["plans/1-1/deploy.json"]
    assert result["deploy_changes"] == "true"
    assert result["deploy_digest"] == record["digest"] == digest_with(TODO, changes=())
    assert record["provisioning"] == TODO
    out = capsys.readouterr().out
    assert "provision service-desk-scim: test the connection, then start the job" in out


def test_without_provisioning_the_digest_is_terraforms_alone():
    found = plan_rules.changes({"resource_changes": [CREATE]})
    assert pipeline.deploy_digest(found, [], []) == plan_rules.digest(found)
    assert digest_with(TODO) != plan_rules.digest(found)


def test_plan_refuses_what_provisioning_cannot_change(make, tmp_path):
    problem = f"{SCIM}: it would provision every user, not only those given access"
    job, saved = make("read", provisioning=[([], [problem], {})])
    with pytest.raises(PipelineError, match="refused: .*every user"):
        pipeline.plan(job)
    assert output(tmp_path) == {}
    assert saved.saved == {}


def test_deploy_provisions_after_terraform_and_confirms_it(make, monkeypatch, capsys):
    job, saved = make(provisioning=[MAKING, DONE], env={"DEPLOY_DIGEST": digest_with(TODO)})
    applied = []
    monkeypatch.setattr(
        Job, "provision", lambda self, todo, found: applied.append((todo, self.shell.ran("apply")))
    )
    pipeline.deploy(job)
    assert applied == [(TODO, True)]  # Terraform had already applied.
    assert saved.saved[f"deployments/{NEW}/1-1/started.json"]["changes"] == 4
    assert f"deployments/{NEW}/1-1/finished.json" in saved.saved
    assert "provision service-desk-scim: make its job, not started" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        # The tenant changed after the plan: a job appeared, and only its start remains.
        ((TODO[2:], [], {}), "changed after it was made"),
        # The settings changed after the plan, so this job's own check refuses them.
        ((TODO, [f"{SCIM}: Entra has no secret to connect with"], {}), "refused: .*no secret"),
    ],
)
def test_deploy_refuses_provisioning_before_changing_anything(make, answer, reason):
    job, saved = make(provisioning=[answer], env={"DEPLOY_DIGEST": digest_with(TODO)})
    with pytest.raises(PipelineError, match=reason):
        pipeline.deploy(job)
    assert not job.shell.ran("apply")
    assert job.made == []
    assert saved.saved == {}


def test_provisioning_that_cannot_be_read_back_fails(make, waits):
    job, saved = make(provisioning=[MAKING, MAKING], env={"DEPLOY_DIGEST": digest_with(TODO)})
    with pytest.raises(PipelineError, match="not confirmed: provision service-desk-scim"):
        pipeline.deploy(job)
    assert len(waits) == pipeline.LOOKS - 1
    assert f"deployments/{NEW}/1-1/finished.json" not in saved.saved


def verifying(make, monkeypatch, answer):
    graph(monkeypatch)
    return make("read", changes=(), existing=ALL, provisioning=[answer])[0]


def test_verify_describes_provisioning(make, monkeypatch, tmp_path, capsys):
    pipeline.verify(verifying(make, monkeypatch, DONE))
    assert output(tmp_path)["verified"] == "true"
    assert (
        f"{SCIM}: provisions only users given access, sending 8 attributes and no groups, "
        "matched on userName; its job runs (PT40M) and stops above 2 deletions"
    ) in capsys.readouterr().out


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (MAKING, "changes remain: provision service-desk-scim: make its job"),
        (([], [f"{SCIM}: has 2 provisioning jobs, and must have one"], {}), "2 provisioning jobs"),
        (
            (
                [],
                [],
                {
                    SCIM: synchronization.Found(
                        "e3",
                        [{**RUNNING.jobs[0], "status": {"code": "Quarantine"}}],
                        schema=RUNNING.schema,
                    )
                },
            ),
            "in quarantine",
        ),
    ],
)
def test_verify_fails_unless_provisioning_matches_and_runs(
    make, monkeypatch, tmp_path, answer, reason
):
    with pytest.raises(PipelineError, match=reason):
        pipeline.verify(verifying(make, monkeypatch, answer))
    assert output(tmp_path) == {}


def test_provisioning_is_read_from_the_enterprise_application_terraform_made(
    make, root, monkeypatch
):
    job, _ = make("read", outputs={SCIM: {"service_principal_object_id": "e9"}})
    job.repo, _ = repository.load(root)
    job.repo.applications[SCIM]["environments"]["dev"].pop("provisioning")  # Off in Dev.
    asked = []

    def ask(method, path, body=None):
        asked.append((method, path))
        job = {"id": "j1", "schedule": {"state": "Active"}}
        return {"value": [job]}

    monkeypatch.setattr(Job, "graph", lambda self: ask)
    todo, problems, found = job.provisioning()
    assert asked == [("GET", "servicePrincipals/e9/synchronization/jobs")]
    assert problems == []
    assert todo == [{"key": SCIM, "enterprise": "e9", "provision": "pause", "jobs": ["j1"]}]
    assert found[SCIM].enterprise == "e9"


def test_provisioning_with_no_enterprise_application_is_refused(make, root, monkeypatch):
    job, _ = make("read")
    job.repo, _ = repository.load(root)
    monkeypatch.setattr(Job, "graph", lambda self: None)
    todo, problems, _ = job.provisioning()
    assert todo == []
    assert problems == [f"{SCIM}: has no enterprise application to provision with yet in dev"]


def test_graph_requests_show_only_the_status_and_code(make, monkeypatch):
    sent = []

    def call(method, url, token, data=None, **headers):
        sent.append((method, url, data, headers))
        if method == "PUT":
            return 204, b""
        return 403, b'{"error": {"code": "Authorization_RequestDenied", "message": "x s3cret"}}'

    monkeypatch.setattr(pipeline.signin, "call", call)
    monkeypatch.setattr(Job, "token", lambda self, resource: "token")
    ask = make("read")[0].graph()
    assert ask("PUT", "servicePrincipals/e/synchronization/jobs/j/schema", {"a": 1}) == {}
    assert sent[0] == (
        "PUT",
        "https://graph.microsoft.com/v1.0/servicePrincipals/e/synchronization/jobs/j/schema",
        b'{"a": 1}',
        {"Content_Type": "application/json"},
    )
    with pytest.raises(synchronization.GraphError) as error:
        ask("GET", "servicePrincipals/e/synchronization/secrets")
    assert str(error.value) == "Microsoft Graph answered HTTP 403 Authorization_RequestDenied"
    assert sent[1][3] == {}


def test_a_tenant_with_nothing_to_read_never_signs_in(make, monkeypatch, capsys, tmp_path):
    graph(monkeypatch)
    signed_in = []
    monkeypatch.setattr(Job, "token", lambda self, resource: signed_in.append(resource) or "t")
    job, _ = make("read", changes=(), existing=ALL)
    assert job.provisioning() == ([], [], {SCIM: synchronization.Found(None)})
    assert signed_in == []
    pipeline.verify(job)
    assert f"{SCIM}: provisioning is off here; it has no job" in capsys.readouterr().out


# Conditional Access policies


def in_policy_stack(job, step):
    return [
        c
        for c, f in zip(job.shell.commands, job.shell.folders, strict=True)
        if f == "policy" and c[1] == step
    ]


def test_plan_plans_the_policies_without_a_lock_and_passes_on_their_digest(make, tmp_path, capsys):
    job, saved = make("read", policies=[POLICY])
    pipeline.plan(job)
    result = output(tmp_path)
    assert result["policy_changes"] == "true"
    assert result["policy_digest"] == saved.saved["plans/1-1/policy.json"]["digest"]
    assert in_policy_stack(job, "plan")[0][-1] == "-lock=false"
    assert f"none to {REPORT_ONLY}" in capsys.readouterr().out


def test_no_policy_changes_skip_the_policy_job(make, tmp_path):
    pipeline.plan(make("read")[0])
    assert output(tmp_path)["policy_changes"] == "false"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (policy_change(state="enabled"), "would create a policy already on"),
        (policy_change(actions=("delete", "create"), state="enabled"), "already on"),
        (policy_change(excluded=()), "does not exclude the emergency group"),
        (policy_change(type="azuread_group"), "manages only Conditional Access policies"),
        (policy_change(actions=("delete",), before={"object_id": "p1"}), "not approved in advance"),
    ],
)
def test_plan_refuses_an_unsafe_policy_change(make, tmp_path, change, reason):
    with pytest.raises(PipelineError, match=reason):
        pipeline.plan(make("read", policies=[change])[0])
    assert output(tmp_path) == {}


def test_turning_a_policy_on_is_allowed_and_shown(make, capsys):
    change = policy_change(actions=("update",), state="enabled", before={"state": REPORT_ONLY})
    pipeline.plan(make("read", policies=[change])[0])
    assert f"{REPORT_ONLY} to enabled" in capsys.readouterr().out


def test_a_policy_gets_the_client_ids_of_the_applications_it_names(make):
    job, _ = make("read", outputs={"service-desk": {"client_id": "c9"}})
    job.repo.conditional_access["service-desk-passkey"]["environments"]["dev"] = "report-only"
    found = replace(job, stack="policy").variables
    assert json.loads(found["TF_VAR_applications"]) == {"service-desk": "c9"}
    assert json.loads(found["TF_VAR_groups"]) == {"emergency": EMERGENCY}


def test_a_policy_cannot_name_an_application_no_earlier_release_made(make):
    job, _ = make("read")
    job.repo.conditional_access["service-desk-passkey"]["environments"]["dev"] = "report-only"
    with pytest.raises(PipelineError, match="names service-desk, which an earlier release"):
        pipeline.plan(job)


def test_policy_job_applies_the_compared_plan_and_records_it(make):
    job, saved = make("policy", policies=[POLICY])
    pipeline.policy(job)
    assert in_policy_stack(job, "apply") == [("terraform", "apply", "-no-color", "current.tfplan")]
    assert list(saved.saved) == [
        f"policies/{NEW}/1-1/started.json",
        f"policies/{NEW}/1-1/finished.json",
    ]


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"env": {"POLICY_DIGEST": "other"}}, "changed after the plan"),
        ({"env": {"PLANNED_AT": (NOW - timedelta(hours=25)).isoformat()}}, "24 hours"),
        (
            {"ancestor": False, "evidence": FakeEvidence(f"deployments/{OLD}/1-1/started.json")},
            "newer",
        ),
    ],
)
def test_policy_job_refuses_before_changing_anything(make, options, reason):
    job, saved = make("policy", policies=[POLICY], **options)
    before = list(saved.saved)
    with pytest.raises(PipelineError, match=reason):
        pipeline.policy(job)
    assert not job.shell.ran("apply")
    assert list(saved.saved) == before


def test_verify_fails_while_policy_changes_remain(make):
    with pytest.raises(PipelineError, match="changes remain: create module.policy"):
        pipeline.verify(make("read", changes=(), policies=[POLICY])[0])


@pytest.mark.parametrize(
    ("result", "changes", "passes"),
    [("success", "true", True), ("skipped", "false", True), ("skipped", "true", False)],
)
def test_verify_needs_the_policy_job_to_have_done_its_part(result, changes, passes):
    env = {"PLAN_RESULT": "success", "DEPLOY_RESULT": "skipped", "DEPLOY_CHANGES": "false"}
    env |= {"CONSENT_RESULT": "skipped", "CONSENT_CHANGES": "false"}
    env |= {"POLICY_RESULT": result, "POLICY_CHANGES": changes}
    env |= {"AGENT_RESULT": "skipped", "AGENT_CHANGES": "false"}
    assert (pipeline.jobs_problem(env) is None) is passes


# What If

POLICY_IDS = {"require-mfa": "p1", "service-desk-passkey": "p2"}
USERS = {"admin": "u0", "emergency": "u1", "test1": "u2", "test2": "u3"}
PORTAL = "c44b4083-3bb0-49c1-b47d-974e53cbdf3c"


def entra(question, more=()):
    """What Entra answers when Dev evaluates require-mfa and service-desk's policy: the first
    covers everyone but the emergency account, and the second test1 opening service-desk."""
    user = question["signInIdentity"]["userId"]
    app = question["signInContext"]["includeApplications"]
    found = [] if user == USERS["emergency"] else ["p1"]
    found += ["p2"] if user == USERS["test1"] and app == ["c2"] else []
    return [{"id": i, "displayName": "x", "policyApplies": True} for i in found] + list(more)


def asking(make, monkeypatch, answer=entra, state="report-only"):
    """A verify job in a Dev that has both policies, and the questions it asks What If."""
    graph(monkeypatch)
    usual, asked = pipeline.signin.call, []

    def call(method, url, token, data=None, **headers):
        if url.endswith("/v1.0/identity/conditionalAccess/evaluate"):
            asked.append(json.loads(data))
            return 200, json.dumps({"value": answer(asked[-1])}).encode()
        return usual(method, url, token, **headers)

    monkeypatch.setattr(pipeline.signin, "call", call)
    job = make("read", changes=(), existing=ALL)[0]
    deployed = {"service-desk": {"client_id": "c2"}}
    monkeypatch.setattr(
        Job, "outputs", lambda self: dict(POLICY_IDS if self.stack == "policy" else deployed)
    )
    job.manifest["users"] = dict(USERS)
    for key in POLICY_IDS:
        job.repo.conditional_access[key]["environments"]["dev"] = state
    return job, asked


def test_verify_asks_what_if_about_each_sign_in(make, monkeypatch, tmp_path, capsys):
    job, asked = asking(make, monkeypatch)
    pipeline.verify(job)
    assert output(tmp_path)["verified"] == "true"
    # Every sign-in in the file but Prod's synced account, by object ID and client ID.
    assert len(asked) == 6
    assert asked[0] == {
        "signInIdentity": {"@odata.type": "#microsoft.graph.userSignIn", "userId": "u2"},
        "signInContext": {
            "@odata.type": "#microsoft.graph.applicationContext",
            "includeApplications": ["c2"],
        },
        "signInConditions": {"clientAppType": "browser"},
        "appliedPoliciesOnly": True,
    }
    assert asked[1]["signInContext"]["includeApplications"] == [PORTAL]
    assert asked[3]["signInConditions"] == {
        "clientAppType": "mobileAppsAndDesktopClients",
        "authenticationFlow": {"transferMethod": "deviceCodeFlow"},
    }
    out = capsys.readouterr().out
    assert "What If: test1 opens service-desk in a browser: idac:require-mfa, " in out
    assert "idac:service-desk-passkey" in out
    assert "What If: an emergency account signs in to the Azure portal: no policy" in out


@pytest.mark.parametrize(
    ("user", "applies", "reason"),
    [
        ("u1", ["p1"], "emergency account signs in to the Azure portal: expected no policy, "),
        ("u2", ["p1"], "service-desk in a browser: expected idac:require-mfa, idac:service-desk"),
    ],
)
def test_verify_fails_unless_what_if_finds_the_expected_policies(
    make, monkeypatch, tmp_path, user, applies, reason
):
    def answer(question):
        if question["signInIdentity"]["userId"] == user:
            return [{"id": i, "policyApplies": True} for i in applies]
        return entra(question)

    with pytest.raises(PipelineError, match=reason):
        pipeline.verify(asking(make, monkeypatch, answer)[0])
    assert output(tmp_path) == {}


def test_policies_made_elsewhere_are_shown_not_judged(make, monkeypatch, capsys):
    managed = {"id": "m1", "displayName": "Microsoft-managed policy", "policyApplies": True}
    job, _ = asking(make, monkeypatch, lambda q: entra(q, [managed]))
    pipeline.verify(job)
    out = capsys.readouterr().out
    assert "signs in to the Azure portal: no policy; also Microsoft-managed policy" in out


def test_a_tenant_whose_policies_are_off_asks_nothing(make, monkeypatch, tmp_path):
    job, asked = asking(make, monkeypatch, state="off")
    pipeline.verify(job)
    assert output(tmp_path)["verified"] == "true"
    assert asked == []


# Access packages

AGENT = "service-desk-agent"
PACKAGE = {
    "key": AGENT,
    "displayName": "Service desk agent",
    "purpose": "Agents of the sample service desk",
    "roles": [{"application": "service-desk", "role": "Agent"}],
    "requestors": ["test1"],
    "approvers": ["admin"],
    "expiresAfter": "P1D",
    "review": {"every": "week", "reviewers": ["admin"]},
    "environments": ["dev"],
}
MAKE_AGENT = [
    {
        "key": AGENT,
        "action": "create",
        "displayName": "Service desk agent",
        "description": "Agents of the sample service desk (idac:service-desk-agent)",
    }
]
PACKAGES_TODO = packages.State("catalog", {}, {}, MAKE_AGENT)
PACKAGES_DONE = packages.State("catalog", {}, {}, [])
TERRAFORM = plan_rules.changes({"resource_changes": [CREATE]})


def answering(monkeypatch, *states):
    """Job.package_state gives each state in turn, and the last one repeats. Returns what
    Job.make_packages was asked to change, and whether Terraform had applied by then."""
    answers, made = list(states), []
    monkeypatch.setattr(
        Job, "package_state", lambda self: answers.pop(0) if len(answers) > 1 else answers[0]
    )

    def make_packages(self, state, record):
        made.append((state.changes, self.shell.ran("apply")))
        record({**state.changes[0], "status": 201})

    monkeypatch.setattr(Job, "make_packages", make_packages)
    return made


def test_plan_covers_packages_in_the_approval(make, monkeypatch, tmp_path, capsys):
    answering(monkeypatch, PACKAGES_TODO)
    job, saved = make("read", changes=())
    pipeline.plan(job)
    result, record = output(tmp_path), saved.saved["plans/1-1/deploy.json"]
    assert result["deploy_changes"] == "true"
    assert result["deploy_digest"] == record["digest"]
    assert record["digest"] == pipeline.deploy_digest([], [], [], PACKAGES_TODO)
    assert record["packages"] == MAKE_AGENT
    assert record["packageTargets"] == {AGENT: ""}  # It does not exist yet.
    assert "create service-desk-agent" in capsys.readouterr().out


def test_without_package_changes_the_digest_is_terraforms_alone():
    assert pipeline.deploy_digest(TERRAFORM, [], [], PACKAGES_DONE) == plan_rules.digest(TERRAFORM)
    assert pipeline.deploy_digest(TERRAFORM, [], [], PACKAGES_TODO) != plan_rules.digest(TERRAFORM)


def test_deploy_makes_packages_after_terraform_and_confirms_them(make, monkeypatch, capsys):
    made = answering(monkeypatch, PACKAGES_TODO, PACKAGES_DONE)
    digest = pipeline.deploy_digest(TERRAFORM, [], [], PACKAGES_TODO)
    job, saved = make(env={"DEPLOY_DIGEST": digest})
    pipeline.deploy(job)
    assert made == [(MAKE_AGENT, True)]  # Terraform had already applied.
    record = f"deployments/{NEW}/1-1"
    assert saved.saved[f"{record}/started.json"]["changes"] == 2
    assert saved.saved[f"{record}/packages.json"] == [{**MAKE_AGENT[0], "status": 201}]
    assert f"{record}/finished.json" in saved.saved
    assert "create service-desk-agent" in capsys.readouterr().out


def test_deploy_refuses_packages_that_changed_after_the_plan(make, monkeypatch):
    other = packages.State("catalog", {}, {}, [{**MAKE_AGENT[0], "displayName": "Other"}])
    made = answering(monkeypatch, other)
    job, saved = make(
        env={"DEPLOY_DIGEST": pipeline.deploy_digest(TERRAFORM, [], [], PACKAGES_TODO)}
    )
    with pytest.raises(PipelineError, match="changed after it was made"):
        pipeline.deploy(job)
    assert not job.shell.ran("apply")
    assert made == []
    assert saved.saved == {}


def test_packages_that_cannot_be_read_back_fail(make, monkeypatch, waits):
    answering(monkeypatch, PACKAGES_TODO)
    job, saved = make(
        env={"DEPLOY_DIGEST": pipeline.deploy_digest(TERRAFORM, [], [], PACKAGES_TODO)}
    )
    with pytest.raises(PipelineError, match="not confirmed: create service-desk-agent"):
        pipeline.deploy(job)
    assert len(waits) == pipeline.LOOKS - 1
    assert f"deployments/{NEW}/1-1/packages.json" in saved.saved
    assert f"deployments/{NEW}/1-1/finished.json" not in saved.saved


def test_a_refused_package_change_keeps_its_record(make, monkeypatch):
    answering(monkeypatch, PACKAGES_TODO)

    def refused(self, state, record):
        record({**state.changes[0], "status": 403})
        raise packages.PackageError("Entra refused to create service-desk-agent (HTTP 403)")

    monkeypatch.setattr(Job, "make_packages", refused)
    job, saved = make(
        env={"DEPLOY_DIGEST": pipeline.deploy_digest(TERRAFORM, [], [], PACKAGES_TODO)}
    )
    with pytest.raises(packages.PackageError, match="HTTP 403"):
        pipeline.deploy(job)
    assert saved.saved[f"deployments/{NEW}/1-1/packages.json"] == [{**MAKE_AGENT[0], "status": 403}]
    assert f"deployments/{NEW}/1-1/finished.json" not in saved.saved


def test_verify_fails_while_packages_differ_from_the_files(make, monkeypatch, tmp_path):
    graph(monkeypatch)
    answering(monkeypatch, PACKAGES_TODO)
    job, _ = make("read", changes=(), existing=ALL)
    with pytest.raises(
        PipelineError, match="packages differ from the files: create service-desk-agent"
    ):
        pipeline.verify(job)
    assert output(tmp_path) == {}


def test_verify_describes_each_package(make, monkeypatch, tmp_path, capsys):
    graph(monkeypatch)
    answering(monkeypatch, PACKAGES_DONE)
    job, _ = make("read", changes=(), existing=ALL)
    job.repo.access_packages = {
        AGENT: {**PACKAGE, "incompatibleWith": ["service-desk-administrator"]}
    }
    pipeline.verify(job)
    assert output(tmp_path)["verified"] == "true"
    assert (
        "service-desk-agent: grants service-desk Agent; asked for by test1, approved by admin, "
        "lasts P1D, reviewed every week by admin; nobody may also hold service-desk-administrator"
    ) in capsys.readouterr().out


def test_a_tenant_no_package_lists_never_reads_the_catalog(make, monkeypatch):
    signed_in = []
    monkeypatch.setattr(Job, "token", lambda self, resource: signed_in.append(resource) or "t")
    job, _ = make("read")
    assert job.package_state() is None
    assert signed_in == []


def test_a_tenant_with_packages_needs_its_catalog(make):
    job, _ = make("read")
    job.repo.access_packages = {AGENT: PACKAGE}
    with pytest.raises(PipelineError, match="records no catalogId"):
        job.package_state()


def test_packages_are_read_with_the_enterprise_applications_terraform_made(make, monkeypatch):
    seen = []
    monkeypatch.setattr(pipeline.packages, "read_state", lambda *a: seen.append(a) or PACKAGES_DONE)
    monkeypatch.setattr(Job, "token", lambda self, resource: "t")
    made = {"service-desk": {"service_principal_object_id": "s2"}, "saml-demo": {}}
    job, _ = make("read", outputs=made)
    job.repo.access_packages = {AGENT: PACKAGE}
    job.manifest["catalogId"] = "catalog"
    assert job.package_state() is PACKAGES_DONE
    assert seen == [("t", job.repo, "dev", "catalog", {"service-desk": "s2"})]


def test_a_tenant_with_a_catalog_reads_it_once_its_package_files_have_gone(make, monkeypatch):
    """Phase 9: so that a package whose file went with a retired application is deleted. That
    application has left Terraform's outputs, so it is known by its recorded original."""
    seen = []
    monkeypatch.setattr(pipeline.packages, "read_state", lambda *a: seen.append(a) or PACKAGES_DONE)
    monkeypatch.setattr(Job, "token", lambda self, resource: "t")
    monkeypatch.setattr(pipeline.guardrails, "RETIREMENT_STARTED", True)
    monkeypatch.setattr(pipeline.lifecycle, "originals", lambda job, key: ("a1", "s1"))
    job, _ = make("read", outputs={"service-desk-scim": {"service_principal_object_id": "s3"}})
    job.repo.applications["service-desk"]["lifecycle"] = "retired"
    job.manifest["catalogId"] = "catalog"
    assert job.package_state() is PACKAGES_DONE
    assert seen[0][-1] == {"service-desk-scim": "s3", "service-desk": "s1"}


# AI agents, from Phase 10

WANT = {"sponsor": "admin", "on": True, "why": "active"}
MAKE_BLUEPRINT = [{"action": "create-blueprint", "key": "ai-agent", "sponsor": "admin", "id": "u"}]
AGENT_TODO = agents.State({"ai-agent": WANT}, {"ai-agent": agents.NOTHING}, MAKE_BLUEPRINT)
AGENT_DONE = agents.State({"ai-agent": WANT}, {"ai-agent": agents.NOTHING}, [])


def agent_answers(monkeypatch, *states):
    """Job.agent_state gives each state in turn, and the last one repeats. Returns what
    agents.apply was asked to change."""
    answers, made = list(states), []
    monkeypatch.setattr(
        Job, "agent_state", lambda self: answers.pop(0) if len(answers) > 1 else answers[0]
    )
    monkeypatch.setattr(Job, "graph", lambda self: "ask")

    def apply(ask, state, record, now):
        made.append(state.changes)
        record({**state.changes[0], "status": "done"})

    monkeypatch.setattr(pipeline.agents, "apply", apply)
    return made


def test_a_tenant_no_agent_lists_never_reads_agent_id(make, monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline.signin, "github_token", lambda env: pytest.fail("signed in"))
    job, saved = make("read")
    assert job.agent_state() is None
    pipeline.plan(job)
    result = output(tmp_path)
    assert (result["agent_changes"], result["agent_digest"]) == ("false", "")
    assert "plans/1-1/agent.json" not in saved.saved


def test_agents_are_read_with_this_repositorys_github_name_and_idac_agent(make, monkeypatch):
    claims = base64.urlsafe_b64encode(
        json.dumps({"sub": "repo:o@1/r@2:environment:dev-read"}).encode()
    )
    monkeypatch.setattr(pipeline.signin, "github_token", lambda env: f"h.{claims.decode()}.s")
    seen = []
    monkeypatch.setattr(pipeline.agents, "read_state", lambda *a: seen.append(a) or AGENT_DONE)
    job, _ = make("read")
    job.repo.agents["ai-agent"]["environments"] = ["dev"]
    assert job.agent_state() is AGENT_DONE
    assert seen[0][2:] == ("dev", "repo:o@1/r@2", AGENT_CLIENT, NOW.date())


def test_plan_covers_agents_in_their_own_approval(make, monkeypatch, tmp_path, capsys):
    agent_answers(monkeypatch, AGENT_TODO)
    job, saved = make("read", changes=())
    pipeline.plan(job)
    result, record = output(tmp_path), saved.saved["plans/1-1/agent.json"]
    assert result["agent_changes"] == "true"
    assert result["agent_digest"] == record["digest"] == AGENT_TODO.digest
    assert record["changes"] == MAKE_BLUEPRINT
    assert record["objects"] == {"ai-agent": {"blueprint": "", "identity": ""}}
    assert "create-blueprint ai-agent, sponsor admin" in capsys.readouterr().out


def test_the_agent_job_makes_the_changes_and_confirms_them(make, monkeypatch, capsys):
    made = agent_answers(monkeypatch, AGENT_TODO, AGENT_DONE)
    job, saved = make("agent", env={"AGENT_DIGEST": AGENT_TODO.digest})
    pipeline.agent(job)
    assert made == [MAKE_BLUEPRINT]
    record = f"agents/{NEW}/1-1"
    assert saved.saved[f"{record}/started.json"]["changes"] == 1
    assert saved.saved[f"{record}/journal.json"] == [{**MAKE_BLUEPRINT[0], "status": "done"}]
    assert f"{record}/finished.json" in saved.saved
    assert "create-blueprint ai-agent" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("states", "env"),
    [
        ((replace(AGENT_TODO, changes=[{**MAKE_BLUEPRINT[0], "sponsor": "test1"}]),), {}),
        ((AGENT_TODO,), {"AGENT_DIGEST": "other"}),
        ((None,), {}),
    ],
)
def test_the_agent_job_refuses_what_changed_after_the_plan(make, monkeypatch, states, env):
    made = agent_answers(monkeypatch, *states)
    job, saved = make("agent", env={"AGENT_DIGEST": AGENT_TODO.digest, **env})
    with pytest.raises(PipelineError, match="changed after the plan"):
        pipeline.agent(job)
    assert made == []
    assert saved.saved == {}


def test_agent_changes_that_cannot_be_read_back_fail(make, monkeypatch, waits):
    agent_answers(monkeypatch, AGENT_TODO)
    job, saved = make("agent", env={"AGENT_DIGEST": AGENT_TODO.digest})
    with pytest.raises(PipelineError, match="not confirmed: create-blueprint ai-agent"):
        pipeline.agent(job)
    assert len(waits) == pipeline.LOOKS - 1
    assert f"agents/{NEW}/1-1/journal.json" in saved.saved
    assert f"agents/{NEW}/1-1/finished.json" not in saved.saved


def test_an_older_agent_run_cannot_follow_a_newer_one(make, monkeypatch):
    agent_answers(monkeypatch, AGENT_TODO)
    evidence = FakeEvidence(f"agents/{OLD}/1-1/started.json")
    job, _ = make(
        "agent", env={"AGENT_DIGEST": AGENT_TODO.digest}, evidence=evidence, ancestor=False
    )
    with pytest.raises(PipelineError, match="newer or unrelated"):
        pipeline.agent(job)


def test_verify_fails_while_agents_differ_from_the_files(make, monkeypatch, tmp_path):
    graph(monkeypatch)
    agent_answers(monkeypatch, AGENT_TODO)
    job, _ = make("read", changes=(), existing=ALL)
    with pytest.raises(PipelineError, match="agents differ from the files: create-blueprint"):
        pipeline.verify(job)
    assert output(tmp_path) == {}


@pytest.mark.parametrize(
    ("result", "changes", "passes"),
    [("success", "true", True), ("skipped", "false", True), ("skipped", "true", False)],
)
def test_verify_needs_the_agent_job_to_have_done_its_part(result, changes, passes):
    env = {"PLAN_RESULT": "success", "DEPLOY_RESULT": "skipped", "DEPLOY_CHANGES": "false"}
    env |= {"CONSENT_RESULT": "skipped", "CONSENT_CHANGES": "false"}
    env |= {"POLICY_RESULT": "skipped", "POLICY_CHANGES": "false"}
    env |= {"AGENT_RESULT": result, "AGENT_CHANGES": changes}
    assert (pipeline.jobs_problem(env) is None) is passes


# The test tool's role, which idac-consent gives the agent identity, from Phase 10

TOOL_TARGET = grants.Target("s-tool", "c-tool", "a-tool")
TOOL_STATE = grants.State(None, {"agent-tool": TOOL_TARGET}, {}, [])
GIVE = [{"action": "grant", "key": "ai-agent", "role": "Tools.Use"}]
TO_GIVE = agents.Grants({"ai-agent": "i1"}, "s-tool", "role", GIVE)
GIVEN = replace(TO_GIVE, changes=[])
# As the plan sees it when the agent job makes the agent identity in the same release.
PLANNED_GIVE = replace(TO_GIVE, identities={"ai-agent": None})


def granting(monkeypatch, *states):
    """Job.agent_grants gives each state in turn, and the last one repeats. Returns what
    agents.apply_grants was asked to change."""
    answers, given = list(states), []
    monkeypatch.setattr(
        Job, "agent_grants", lambda self, state: answers.pop(0) if len(answers) > 1 else answers[0]
    )
    monkeypatch.setattr(Job, "graph", lambda self: "ask")

    def apply_grants(ask, granted, record, now):
        given.append(granted.changes)
        record({**granted.changes[0], "status": "done"})

    monkeypatch.setattr(pipeline.agents, "apply_grants", apply_grants)
    return given


def consent_env(planned=PLANNED_GIVE):
    return {
        "CONSENT_DIGEST": pipeline.consent_digest(TOOL_STATE, planned),
        "CONSENT_TARGETS": json.dumps({**TOOL_STATE.bound(), **planned.bound()}),
    }


def test_plan_puts_the_agents_role_in_the_consent_approval(make, monkeypatch, tmp_path, capsys):
    granting(monkeypatch, PLANNED_GIVE)
    job, saved = make("read", changes=(), state=TOOL_STATE)
    pipeline.plan(job)
    result, record = output(tmp_path), saved.saved["plans/1-1/consent.json"]
    assert result["consent_changes"] == "true"
    assert json.loads(result["consent_targets"]) == {"agent:ai-agent": "/s-tool"}
    assert result["consent_digest"] == record["digest"] != TOOL_STATE.digest
    assert record["agentChanges"] == GIVE
    assert "grant ai-agent: Tools.Use" in capsys.readouterr().out


def test_without_the_agents_role_the_consent_digest_is_the_grants_alone():
    assert pipeline.consent_digest(TOOL_STATE, GIVEN) == TOOL_STATE.digest
    assert pipeline.consent_digest(TOOL_STATE, None) == TOOL_STATE.digest


def test_consent_gives_the_agent_identity_the_job_before_it_made(make, monkeypatch, capsys):
    given = granting(monkeypatch, TO_GIVE, GIVEN)
    job, saved, _ = consent_job(make, monkeypatch, [TOOL_STATE], env=consent_env())
    pipeline.consent(job)
    assert given == [GIVE]
    assert saved.saved[f"consents/{NEW}/1-1/journal.json"] == [{**GIVE[0], "status": "done"}]
    assert f"consents/{NEW}/1-1/finished.json" in saved.saved
    assert "grant ai-agent: Tools.Use" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("found", "env", "reason"),
    [
        # Another tool than the one the plan saw.
        (replace(TO_GIVE, resource="s-other"), consent_env(), "changed after the plan"),
        # The same, had the plan seen it too: the role goes only on the pipeline's own tool.
        (
            replace(TO_GIVE, resource="s-other"),
            consent_env(replace(PLANNED_GIVE, resource="s-other")),
            "agent-tool: idac-deploy must be the only owner",
        ),
    ],
)
def test_consent_refuses_the_agents_role_anywhere_else(make, monkeypatch, found, env, reason):
    given = granting(monkeypatch, found)
    job, saved, _ = consent_job(make, monkeypatch, [TOOL_STATE], env=env)
    with pytest.raises(PipelineError, match=reason):
        pipeline.consent(job)
    assert given == []
    assert not [n for n in saved.saved if n.startswith(f"consents/{NEW}")]


def test_verify_fails_while_the_agent_lacks_its_role(make, monkeypatch):
    graph(monkeypatch)
    agent_answers(monkeypatch, AGENT_DONE)
    granting(monkeypatch, TO_GIVE)
    job, _ = make("read", changes=(), existing=ALL)
    with pytest.raises(PipelineError, match="agents differ from the files: grant ai-agent"):
        pipeline.verify(job)
