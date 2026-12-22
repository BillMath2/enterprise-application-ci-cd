import json

import pytest

from entra_iac import bootstrap
from entra_iac.bootstrap import BootstrapError, Result, Shell, Target

TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
SUB = "11111111-1111-1111-1111-111111111111"
DEV = Target("dev", TENANT, SUB)


class FakeShell(Shell):
    """Answers from a function and records every command."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer
        self.calls = []
        self.envs = []

    def run(self, tool, *args, env=None, cwd=None):
        self.calls.append((tool, *args))
        self.envs.append(env or {})
        value = self.answer(tool, args)
        if isinstance(value, Result):
            return value
        return Result(0, json.dumps(value), "")

    def changes(self):
        words = {"create", "update", "register", "set", "PUT", "POST", "apply"}
        return [c for c in self.calls if words & set(c)]


def account(tenant=TENANT, sub=SUB, state="Enabled"):
    return {"tenantId": tenant, "id": sub, "state": state}


def signed_in(accounts, current=TENANT):
    return FakeShell(lambda tool, args: accounts if args[1] == "list" else account(current))


def test_finds_the_subscription_of_the_right_tenant():
    shell = signed_in([account("other", "x"), account(sub=TENANT), account()])
    assert bootstrap.find_target(shell, "dev", {"tenantId": TENANT}) == DEV


@pytest.mark.parametrize(
    "accounts",
    [[], [account("other")], [account(sub=TENANT)], [account(state="Disabled")], [account()] * 2],
)
def test_stops_unless_exactly_one_subscription_matches(accounts):
    with pytest.raises(BootstrapError, match="expected one active subscription"):
        bootstrap.find_target(signed_in(accounts), "dev", {"tenantId": TENANT})


def test_stops_if_the_cli_stays_in_another_tenant():
    with pytest.raises(BootstrapError, match="did not switch"):
        bootstrap.find_target(signed_in([account()], "other"), "dev", {"tenantId": TENANT})


def nothing_exists(tool, args):
    if args[:2] == ("ad", "signed-in-user"):
        return {"id": "admin"}
    if args[:2] == ("provider", "show"):
        return {"registrationState": "NotRegistered"}
    if args[:2] == ("group", "exists"):
        return False
    return Result(3, "", "not found")


def test_preview_changes_nothing():
    shell = FakeShell(nothing_exists)
    assert bootstrap.storage(shell, DEV, apply=False) == 13
    assert shell.changes() == []


def test_an_azure_error_is_not_mistaken_for_missing():
    def denied(tool, args):
        return Result(1, "", "denied") if args[:2] == ("storage", "account") else True

    with pytest.raises(BootstrapError, match="denied"):
        FakeShell(denied).az_or_none("storage", "account", "show")


def test_unsafe_existing_account_stops_the_run():
    settings = {**bootstrap.ACCOUNT_SETTINGS, "allowSharedKeyAccess": True}
    steps = bootstrap.storage_steps(FakeShell(lambda tool, args: settings), DEV, "admin")
    with pytest.raises(BootstrapError, match="allowSharedKeyAccess"):
        steps[2].done()


def test_created_but_unconfirmed_is_an_error():
    def never_ready(tool, args):
        return {} if {"create", "update", "register"} & set(args) else nothing_exists(tool, args)

    with pytest.raises(BootstrapError, match="not confirmed"):
        bootstrap.storage(FakeShell(never_ready), DEV, apply=True)


@pytest.mark.parametrize("actions", [["delete"], ["delete", "create"], ["create", "delete"]])
def test_a_plan_that_removes_anything_is_refused(actions):
    plan = {"resource_changes": [{"address": "a.b", "change": {"actions": actions}}]}
    with pytest.raises(BootstrapError, match=r"a\.b"):
        bootstrap.refuse_deletions(plan)


def identity_shell(changes):
    def answer(tool, args):
        if tool == "gh":
            prefix = "repo:o@1/r@2"
            return {
                "use_default": True,
                "use_immutable_subject": True,
                "sub_claim_prefix": prefix,
            }
        if args[0] == "show":
            return {"resource_changes": changes}
        if args[0] == "output":
            return {"client_ids": {"value": {"read": "r"}}, "deploy_object_id": {"value": "d"}}
        return True

    return FakeShell(answer)


CREATE = [{"address": "a.b", "mode": "managed", "change": {"actions": ["create"]}}]


def test_identities_need_the_environment_typed(root):
    shell = identity_shell(CREATE)
    with pytest.raises(BootstrapError, match="not confirmed"):
        bootstrap.identities(shell, DEV, root, "o/r", apply=True, ask=lambda text: "yes")
    assert shell.changes() == []


def test_identities_apply_the_saved_plan(root):
    shell = identity_shell(CREATE)
    ids = bootstrap.identities(shell, DEV, root, "o/r", apply=True, ask=lambda text: "dev")
    assert ids == {"client_ids": {"read": "r"}, "deploy_object_id": "d"}
    assert [c[-1] for c in shell.calls if c[:2] == ("terraform", "apply")] == ["tfplan"]


@pytest.mark.parametrize("has_catalog", [False, True])
def test_the_read_identity_reads_packages_only_once_there_is_a_catalog(root, has_catalog):
    shell = identity_shell([])
    bootstrap.identities(shell, DEV, root, "o/r", apply=False, has_catalog=has_catalog)
    calls = zip(shell.calls, shell.envs, strict=True)
    plans = [env for call, env in calls if call[:2] == ("terraform", "plan")]
    assert [env["TF_VAR_has_catalog"] for env in plans] == [str(has_catalog).lower()]


@pytest.mark.parametrize("has_agent", [False, True])
def test_idac_agent_is_made_only_for_a_tenant_with_an_agent(root, has_agent):
    shell = identity_shell([])
    bootstrap.identities(shell, DEV, root, "o/r", apply=False, has_agent=has_agent)
    calls = zip(shell.calls, shell.envs, strict=True)
    plans = [env for call, env in calls if call[:2] == ("terraform", "plan")]
    assert [env["TF_VAR_has_agent"] for env in plans] == [str(has_agent).lower()]


@pytest.mark.parametrize(
    ("exists", "apply", "creates"),
    [(False, True, True), (False, False, False), (True, False, False)],
)
def test_first_state_is_created_only_with_apply(root, exists, apply, creates):
    made = []

    def answer(tool, args):
        if tool == "terraform":
            made.append(args)
        return {"exists": exists or bool(made)} if args[:2] == ("storage", "blob") else True

    shell = FakeShell(answer)
    bootstrap.first_state(shell, DEV, root, apply)
    assert len(made) == (2 if creates else 0)  # One for deployments, one for policies.
    checked = {c[c.index("--container-name") + 1] for c in shell.calls if "blob" in c}
    assert checked == {"state-deploy", "state-policy"}


def test_preview_explains_missing_access(root, capsys):
    denied = Result(1, "", "You do not have the required permissions")
    shell = FakeShell(lambda tool, args: denied if args[:2] == ("storage", "blob") else True)
    bootstrap.first_state(shell, DEV, root, apply=False)
    assert "Apply the storage step first" in capsys.readouterr().out


def test_first_state_must_really_exist_afterwards(root):
    shell = FakeShell(lambda tool, args: {"exists": False} if "blob" in args else True)
    with pytest.raises(BootstrapError, match="was not created"):
        bootstrap.first_state(shell, DEV, root, apply=True)


def test_a_changeable_github_name_is_not_trusted():
    shell = FakeShell(lambda tool, args: {"use_default": True, "use_immutable_subject": False})
    with pytest.raises(BootstrapError, match="permanent IDs"):
        bootstrap.subject_prefix(shell, "o/r")


def test_prod_deploys_and_test_and_prod_grants_and_policies_need_approval():
    ids = {"read": "r", "deploy": "d", "consent": "c", "policy": "p"}
    for name, approvals in (("dev", [0, 0, 0, 0]), ("test", [0, 0, 1, 1]), ("prod", [0, 1, 1, 1])):
        found = bootstrap.github_environments(Target(name, TENANT, SUB), ids, 7)
        assert list(found) == [f"{name}-read", name, f"{name}-consent", f"{name}-policy"]
        assert [bool(e["reviewers"]) for e in found.values()] == [bool(a) for a in approvals]
        assert found[name]["variables"]["AZURE_CLIENT_ID"] == "d"
        assert found[f"{name}-consent"]["variables"]["AZURE_CLIENT_ID"] == "c"
        assert found[f"{name}-policy"]["variables"]["AZURE_CLIENT_ID"] == "p"


def test_idac_agents_environment_exists_once_it_is_recorded_and_needs_approval_in_prod():
    ids = {"read": "r", "deploy": "d", "consent": "c", "policy": "p"}
    assert "dev-agent" not in bootstrap.github_environments(DEV, ids, 7)
    for name, approval in (("dev", False), ("test", False), ("prod", True)):
        found = bootstrap.github_environments(Target(name, TENANT, SUB), {**ids, "agent": "a"}, 7)
        assert list(found)[-1] == f"{name}-agent"
        assert bool(found[f"{name}-agent"]["reviewers"]) is approval
        assert found[f"{name}-agent"]["variables"]["AZURE_CLIENT_ID"] == "a"


def test_github_environments_wait_for_every_identity():
    shell = FakeShell(lambda tool, args: {"owner": {"id": 7}})
    manifest = {"clientIds": {"read": "r", "deploy": "d"}}
    with pytest.raises(BootstrapError, match="identities step first: no consent, policy"):
        bootstrap.github(shell, DEV, manifest, "o/r", apply=True)
    bootstrap.github(shell, DEV, manifest, "o/r", apply=False)  # A preview still works.
    assert not shell.changes()


def test_github_environment_open_to_other_branches_is_refused():
    def answer(tool, args):
        if args[-1].endswith("deployment-branch-policies"):
            return {"branch_policies": [{"name": "main"}, {"name": "*"}]}
        return {"owner": {"id": 7}}

    manifest = {"clientIds": {"read": "r", "deploy": "d", "consent": "c", "policy": "p"}}
    with pytest.raises(BootstrapError, match="more than the main branch"):
        bootstrap.github(FakeShell(answer), DEV, manifest, "o/r", apply=True)


def test_github_environment_that_administrators_can_bypass_is_refused():
    def answer(tool, args):
        if args[-1].endswith("deployment-branch-policies"):
            return {"branch_policies": [{"name": "main"}]}
        return {"owner": {"id": 7}, "can_admins_bypass": True}

    manifest = {"clientIds": {"read": "r", "deploy": "d", "consent": "c", "policy": "p"}}
    with pytest.raises(BootstrapError, match="can still bypass"):
        bootstrap.github(FakeShell(answer), DEV, manifest, "o/r", apply=True)


# The tenant's own rule for applications

# What each tenant held on December 12, 2026, before this step.
MICROSOFT_RULE = {
    "nonDefaultUriAddition": None,
    "uriAdditionWithoutUniqueTenantIdentifier": {
        "state": "enabled",
        "isStateSetByMicrosoft": True,
        "restrictForAppsCreatedAfterDateTime": "0001-01-01T00:00:00Z",
        "excludeAppsReceivingV2Tokens": True,
        "excludeSaml": True,
        "excludeActors": None,
    },
}
BEFORE = {
    "isEnabled": True,
    "applicationRestrictions": {
        "passwordCredentials": [],
        "keyCredentials": [],
        "identifierUris": MICROSOFT_RULE,
    },
    "servicePrincipalRestrictions": {"passwordCredentials": [], "keyCredentials": []},
}
TARGETS = ("applicationRestrictions", "servicePrincipalRestrictions")


def tenant_policy(after=None):
    """Answer like Graph: the policy before the change, then the one after it."""
    state = {"policy": BEFORE, "sent": None}

    def answer(tool, args):
        if "PATCH" in args:
            body = args[args.index("--body") + 1].lstrip("@")
            with open(body, encoding="utf-8") as file:
                state["sent"] = json.load(file)
            state["policy"] = after(state["sent"]) if after else BEFORE
            return Result(0, "", "")
        return state["policy"]

    return FakeShell(answer), state


def applied(sent):
    """What a tenant that keeps every restriction it is not sent would hold."""
    policy = {"isEnabled": True}
    for target in TARGETS:
        policy[target] = {**BEFORE[target], **sent[target]}
    return policy


def test_the_preview_changes_nothing(capsys):
    shell, state = tenant_policy()
    bootstrap.app_policy(shell, apply=False)
    assert state["sent"] is None
    assert capsys.readouterr().out.count("missing") == 3


def test_new_secrets_are_blocked_and_certificates_limited(capsys):
    shell, state = tenant_policy(applied)
    bootstrap.app_policy(shell, apply=True)
    sent = state["sent"]
    assert "identifierUris" not in sent["applicationRestrictions"], "Microsoft's rule is left alone"
    for target in TARGETS:
        rules = {r["restrictionType"]: r for kind in sent[target].values() for r in kind}
        assert set(rules) == {"passwordAddition", "symmetricKeyAddition", "asymmetricKeyLifetime"}
        assert rules["asymmetricKeyLifetime"]["maxLifetime"] == "P365D"
        assert {r["restrictForAppsCreatedAfterDateTime"] for r in rules.values()} == {
            "2026-12-10T00:00:00Z"
        }
    assert "set     and read back" in capsys.readouterr().out


def test_nothing_is_sent_when_the_rules_are_already_in_force():
    shell, state = tenant_policy(applied)
    bootstrap.app_policy(shell, apply=True)
    first = state["policy"]
    shell, state = tenant_policy()
    state["policy"] = first
    bootstrap.app_policy(shell, apply=True)
    assert state["sent"] is None


def test_other_restrictions_are_kept():
    lifetime = {"restrictionType": "passwordLifetime", "maxLifetime": "P30D"}
    policy = {**BEFORE, "servicePrincipalRestrictions": {"passwordCredentials": [lifetime]}}
    sent = bootstrap.wanted_restrictions(policy)["servicePrincipalRestrictions"]
    assert lifetime in sent["passwordCredentials"]
    assert len(sent["passwordCredentials"]) == 3


def test_a_change_that_does_not_stick_is_an_error():
    shell, _ = tenant_policy()  # The tenant answers, but keeps the old policy.
    with pytest.raises(BootstrapError, match="not confirmed"):
        bootstrap.app_policy(shell, apply=True)


def test_losing_microsofts_rule_for_identifier_uris_is_an_error():
    def replaced(sent):
        return {"isEnabled": True, **{t: sent[t] for t in TARGETS}}

    shell, _ = tenant_policy(replaced)
    with pytest.raises(BootstrapError, match="identifier URIs changed"):
        bootstrap.app_policy(shell, apply=True)


RULE = {
    "restrictionType": "asymmetricKeyLifetime",
    "maxLifetime": "P365D",
    "restrictForAppsCreatedAfterDateTime": "2026-12-10T00:00:00Z",
}


@pytest.mark.parametrize(
    ("given", "same"),
    [
        ({"maxLifetime": "P365DT0H0M0S"}, True),
        ({"restrictForAppsCreatedAfterDateTime": "2026-12-10T00:00:00.0000000Z"}, True),
        ({"maxLifetime": "P366D"}, False),
        ({"restrictForAppsCreatedAfterDateTime": "2026-12-11T00:00:00Z"}, False),
        ({"state": "disabled"}, False),
    ],
)
def test_a_rule_counts_only_if_it_is_the_same(given, same):
    policy = {"isEnabled": True}
    for target in TARGETS:
        policy[target] = {"keyCredentials": [{**RULE, **given}]}
    assert bootstrap.in_force(policy, "keyCredentials", "asymmetricKeyLifetime", "P365D") is same


def test_a_rule_for_applications_only_does_not_count():
    policy = {"isEnabled": True, "applicationRestrictions": {"keyCredentials": [RULE]}}
    assert not bootstrap.in_force(policy, "keyCredentials", "asymmetricKeyLifetime", "P365D")


def changed_microsoft_rule(**settings):
    """A tenant that applies the change, and also changes Microsoft's identifier URI rule."""

    def after(sent):
        policy = applied(sent)
        uris = policy["applicationRestrictions"]["identifierUris"]
        rule = {**uris["uriAdditionWithoutUniqueTenantIdentifier"], **settings}
        uris = {**uris, "uriAdditionWithoutUniqueTenantIdentifier": rule}
        policy["applicationRestrictions"] = {
            **policy["applicationRestrictions"],
            "identifierUris": uris,
        }
        return policy

    return after


def test_microsofts_marker_turning_false_is_reported_not_refused(capsys):
    # Seen in Dev on December 12, 2026: the rule's settings stayed, but the marker changed.
    shell, _ = tenant_policy(changed_microsoft_rule(isStateSetByMicrosoft=False))
    bootstrap.app_policy(shell, apply=True)
    out = capsys.readouterr().out
    assert "set     and read back" in out
    assert "isStateSetByMicrosoft is now false" in out


@pytest.mark.parametrize("settings", [{"state": "disabled"}, {"excludeSaml": False}])
def test_a_changed_setting_in_microsofts_rule_is_an_error(settings):
    shell, _ = tenant_policy(changed_microsoft_rule(**settings))
    with pytest.raises(BootstrapError, match="identifier URIs changed"):
        bootstrap.app_policy(shell, apply=True)


# What the AI agent signs in with, from Phase 10

AGENT = "00000000-0000-0000-0000-0000000000a6"  # idac-agent's client ID
BLUEPRINT = {"@odata.type": "#microsoft.graph.agentIdentityBlueprint", "id": "b1", "appId": "ba"}
IDENTITY = {"@odata.type": "#microsoft.graph.agentIdentity", "id": "i1", "appId": "ia"}
PRINCIPAL = {"@odata.type": "#microsoft.graph.agentIdentityBlueprintPrincipal", "id": "p1"}


def agent_tenant(
    applications=(BLUEPRINT,), owners=(AGENT,), principals=(PRINCIPAL, IDENTITY), made_from="ba"
):
    """Graph's answers to the setup script, through az rest."""

    def answer(tool, args):
        url = args[args.index("--url") + 1] if "--url" in args else ""
        if url.endswith("/owners"):
            return {"value": [{"appId": o} for o in owners]}
        if "/applications?" in url:
            return {"value": [{"appId": "other"}, *applications]}
        if "/servicePrincipals?" in url:
            return {"value": list(principals)}
        if "microsoft.graph.agentIdentity?" in url:
            return {"agentIdentityBlueprintId": made_from}
        if args[:3] == ("ad", "app", "list"):
            return [{"c": "tool-client", "n": "idac:agent-tool"}]
        return {}

    return FakeShell(answer)


def test_the_agent_is_found_as_the_pipeline_finds_it():
    assert bootstrap.agent_ids(agent_tenant(), "ai-agent", AGENT) == {
        "blueprint": "ba",
        "identity": "ia",
    }
    # Not made yet.
    assert bootstrap.agent_ids(agent_tenant(applications=()), "ai-agent", AGENT) is None
    assert bootstrap.agent_ids(agent_tenant(principals=(PRINCIPAL,)), "ai-agent", AGENT) is None


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"owners": ("someone-else",)}, "one blueprint, owned by idac-agent alone"),
        ({"applications": (BLUEPRINT, {**BLUEPRINT, "id": "b2"})}, "one blueprint"),
        ({"made_from": "another-blueprint"}, "one agent identity, made from its blueprint"),
        ({"principals": (IDENTITY, {**IDENTITY, "id": "i2"})}, "one agent identity"),
    ],
)
def test_a_lookalike_agent_stops_the_setup(changed, reason):
    with pytest.raises(BootstrapError, match=reason):
        bootstrap.agent_ids(agent_tenant(**changed), "ai-agent", AGENT)


def test_the_agents_own_environment_has_what_it_signs_in_with_and_no_approval(root, sandbox):
    sandbox.edit("agents/ai-agent.json", lambda a: a.update(environments=["dev"]))
    runs = bootstrap.agent_runs(agent_tenant(), DEV, {"clientIds": {"agent": AGENT}}, sandbox.root)
    address = json.loads((root / "checks/service-desk/addresses.json").read_text())["dev"]
    assert runs == {
        "dev-run-ai-agent": {
            "AZURE_TENANT_ID": TENANT,
            "BLUEPRINT_CLIENT_ID": "ba",
            "AGENT_CLIENT_ID": "ia",
            "TOOL_CLIENT_ID": "tool-client",
            "TOOL_URL": address,
        }
    }
    ids = {"read": "r", "deploy": "d", "consent": "c", "policy": "p", "agent": "a"}
    found = bootstrap.github_environments(DEV, ids, 7, runs)
    assert found["dev-run-ai-agent"] == {"reviewers": [], "variables": runs["dev-run-ai-agent"]}
    # A tenant with no agent gets none.
    assert bootstrap.agent_runs(agent_tenant(), DEV, {"clientIds": {"agent": AGENT}}, root) == {}
