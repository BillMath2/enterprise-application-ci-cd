"""Provisioning: what the pipeline plans, refuses, and changes, against an imitation of Graph.

The imitation answers as Entra did in Dev: a new job starts paused with the template's schema,
which carries OData annotations that a save must not send back.
"""

import copy
import json

import pytest

from entra_iac import repository, synchronization
from entra_iac.synchronization import Found, GraphError, ProvisioningError

KEY = "service-desk-scim"
SP = "e1"
BASE = f"servicePrincipals/{SP}/synchronization"
SWITCH = 'Switch([IsSoftDeleted], , "False", "True", "True", "False")'


def attribute(target, expression, matching=0):
    return {
        "defaultValue": None,
        "exportMissingReferences": False,
        "flowBehavior": "FlowWhenChanged",
        "flowType": "Always",
        "matchingPriority": matching,
        "targetAttributeName": target,
        "source": {"expression": expression, "name": "x", "type": "Attribute", "parameters": []},
    }


# A shortened copy of the template's schema, as Dev returned it.
TEMPLATE = {
    "@odata.context": "https://graph.microsoft.com/v1.0/$metadata#schema",
    "id": "scim",
    "directories@odata.context": "https://graph.microsoft.com/v1.0/$metadata#directories",
    "directories": [{"name": "Microsoft Entra ID"}, {"name": "customappsso"}],
    "synchronizationRules": [
        {
            "id": "03f7d90d-bf71-41b1-bda6-aaf0ddbee5d8",
            "objectMappings": [
                {
                    "enabled": True,
                    "flowTypes": "Add,Update,Delete",
                    "scope": None,
                    "sourceObjectName": "Group",
                    "attributeMappings": [attribute("displayName", "[displayName]", 1)],
                },
                {
                    "enabled": True,
                    "flowTypes": "Add,Update,Delete",
                    "scope": None,
                    "sourceObjectName": "User",
                    "attributeMappings": [
                        attribute("active", SWITCH),
                        attribute("displayName", "[displayName]"),
                        attribute("title", "[jobTitle]"),
                        attribute("userName", "[userPrincipalName]", 1),
                        attribute("externalId", "[mailNickname]"),
                    ],
                },
            ],
        }
    ],
}
USERS = {
    "userName": "[userPrincipalName]",
    "active": SWITCH,
    "displayName": "[displayName]",
    "externalId": "[mailNickname]",
}
ENDPOINT = "https://app.example.com/scim"
ON = {"on": True, "endpoint": ENDPOINT, "users": USERS}
OFF = {"on": False, "endpoint": None, "users": USERS}
CONNECTED = {
    **synchronization.connection(KEY, ENDPOINT),
    "Oauth2ClientSecret": "*",
    "SyncAll": "false",
    "SyncNotificationSettings": json.dumps(synchronization.DELETIONS),
}


class Graph:
    """Answers as Entra does. "failures" are the statuses its connection test gives first."""

    def __init__(self, settings=None, failures=(), jobs=()):
        self.settings = dict(CONNECTED if settings is None else settings)
        self.failures = list(failures)
        self.jobs = {j["id"]: copy.deepcopy(j) for j in jobs}
        self.schemas = {j["id"]: copy.deepcopy(TEMPLATE) for j in jobs}
        self.calls = []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path.removeprefix(f"{BASE}/")))
        assert path.startswith(BASE)
        rest = path.removeprefix(f"{BASE}/")
        if (method, rest) == ("GET", "jobs"):
            return {"value": [copy.deepcopy(j) for j in self.jobs.values()]}
        if (method, rest) == ("GET", "secrets"):
            return {"value": [{"key": k, "value": v} for k, v in self.settings.items()]}
        if (method, rest) == ("GET", "templates/scim/schema"):
            return copy.deepcopy(TEMPLATE)
        if (method, rest) == ("POST", "jobs"):
            assert body == {"templateId": "scim"}
            job = new_job(f"j{len(self.jobs) + 1}")
            self.jobs[job["id"]], self.schemas[job["id"]] = job, copy.deepcopy(TEMPLATE)
            return copy.deepcopy(job)
        if (method, rest) == ("POST", "jobs/validateCredentials"):
            assert body == {"templateId": "scim", "useSavedCredentials": True}
            if self.failures:
                failure = self.failures.pop(0)
                if failure == "timeout":  # Entra waited on the app longer than we waited.
                    raise TimeoutError("The read operation timed out")
                raise GraphError(failure, b'{"error": {"code": "Failed"}}')
            return {}
        job, _, action = rest.removeprefix("jobs/").partition("/")
        if (method, action) == ("GET", "schema"):
            return copy.deepcopy(self.schemas[job])
        if (method, action) == ("PUT", "schema"):
            assert not any("@odata" in k for k in body), "annotations are not sent back"
            self.schemas[job] = copy.deepcopy(body)
            return {}
        if (method, action) in (("POST", "start"), ("POST", "pause")):
            state = {"start": "Active", "pause": "Paused"}[action]
            self.jobs[job]["schedule"]["state"] = state
            return {}
        raise AssertionError(f"unexpected {method} {rest}")

    def did(self, method, rest):
        return (method, rest) in self.calls


def new_job(name, state="Disabled", code="Paused"):
    return {
        "id": name,
        "templateId": "scim",
        "schedule": {"state": state, "interval": "PT40M"},
        "status": {"code": code},
    }


def plan(graph, settings=ON, enterprise=SP):
    found = synchronization.read(graph, enterprise, settings["on"])
    return found, synchronization.changes(KEY, settings, found, "dev")


def actions(todo):
    return [c["provision"] for c in todo]


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    seen = []
    monkeypatch.setattr(synchronization, "sleep", seen.append)
    return seen


# Which applications, and where


def test_every_active_non_gallery_application_is_watched(root):
    repo, _ = repository.load(root)
    users = repo.applications[KEY]["provisioning"]["users"]
    endpoint = repo.applications[KEY]["environments"]["dev"]["provisioning"]
    assert synchronization.wanted(repo, "dev") == {
        KEY: {"on": True, "endpoint": endpoint, "users": users, "restored": False}
    }
    assert synchronization.wanted(repo, "prod") == {
        KEY: {"on": False, "endpoint": None, "users": users, "restored": False}
    }
    # A file with no provisioning is off everywhere, so a job made by hand is still found.
    repo.applications[KEY].pop("provisioning")
    repo.applications[KEY]["environments"]["dev"].pop("provisioning")
    assert synchronization.wanted(repo, "dev") == {
        KEY: {"on": False, "endpoint": None, "users": {}, "restored": False}
    }
    repo.applications[KEY]["lifecycle"] = "retiring"
    assert synchronization.wanted(repo, "dev") == {}


def test_the_real_file_keeps_only_what_the_app_keeps(root):
    repo, _ = repository.load(root)
    users = repo.applications[KEY]["provisioning"]["users"]
    assert users["userName"] == "[userPrincipalName]"
    assert sorted(users) == sorted(
        [
            "userName",
            "active",
            "displayName",
            'emails[type eq "work"].value',
            "name.givenName",
            "name.familyName",
            "name.formatted",
            "externalId",
        ]
    )


# Planning


def test_a_connected_tenant_with_no_job_gets_one_mapped_and_started():
    _, (todo, problems) = plan(Graph())
    assert problems == []
    assert actions(todo) == ["make", "map", "start"]
    assert sorted(todo[1]["sends"]["User"]["attributes"]) == sorted(USERS)


def test_off_reads_only_the_jobs():
    graph = Graph()
    _, (todo, problems) = plan(graph, OFF)
    assert (todo, problems) == ([], [])
    assert graph.calls == [("GET", "jobs")]


def test_off_pauses_the_jobs_that_run():
    jobs = [new_job("j1", state="Active", code="Active"), new_job("j2")]
    graph = Graph(jobs=jobs)
    found, (todo, _) = plan(graph, OFF)
    assert todo == [{"key": KEY, "enterprise": SP, "provision": "pause", "jobs": ["j1"]}]
    # A job that starts running after the plan is not in it, so the approval does not cover it.
    graph.jobs["j2"]["schedule"]["state"] = "Active"
    found, (now, _) = plan(graph, OFF)
    assert now != todo
    # And even when what deploy read differs, only what the plan names is changed.
    synchronization.apply(graph, found, todo, USERS)
    assert graph.did("POST", "jobs/j1/pause")
    assert not graph.did("POST", "jobs/j2/pause")


def test_off_leaves_a_paused_job_alone():
    assert plan(Graph(jobs=[new_job("j1")]), OFF)[1] == ([], [])


def test_off_with_no_application_needs_nothing():
    assert plan(Graph(), OFF, enterprise=None)[1] == ([], [])


@pytest.mark.parametrize(
    ("settings", "reason"),
    [
        ({}, "entra-iac bootstrap dev provisioning --apply"),
        ({**CONNECTED, "Oauth2ClientSecret": ""}, "Entra has no secret"),
        ({**CONNECTED, "SyncAll": "true"}, "every user, not only those given access"),
        ({k: v for k, v in CONNECTED.items() if k != "SyncAll"}, "every user"),
        ({**CONNECTED, "SyncNotificationSettings": "{}"}, "limit on deletions is not 2"),
        ({**CONNECTED, "SyncNotificationSettings": "not json"}, "limit on deletions"),
        ({**CONNECTED, "SyncNotificationSettings": "[]"}, "limit on deletions"),
        ({**CONNECTED, "SkipOutOfScopeDeletions": "True"}, "enabled after their users lose"),
        ({**CONNECTED, "SkipOutOfScopeDeletions": True}, "enabled after their users lose"),
        ({**CONNECTED, "BaseAddress": "https://elsewhere.example/scim"}, "saved BaseAddress"),
        ({**CONNECTED, "Oauth2TokenExchangeUri": "https://x/token"}, "Oauth2TokenExchangeUri"),
        ({**CONNECTED, "Oauth2ClientId": "other"}, "saved Oauth2ClientId differ"),
        ({k: v for k, v in CONNECTED.items() if k != "AuthenticationType"}, "AuthenticationType"),
        (
            {
                **CONNECTED,
                "SyncNotificationSettings": json.dumps(
                    {**synchronization.DELETIONS, "DeleteThresholdValue": 500}
                ),
            },
            "provisioning --apply",
        ),
        (
            {
                **CONNECTED,
                "SyncNotificationSettings": json.dumps(
                    {**synchronization.DELETIONS, "DeleteThresholdEnabled": False}
                ),
            },
            "limit on deletions",
        ),
    ],
)
def test_settings_the_pipeline_cannot_save_are_refused(settings, reason):
    _, (todo, problems) = plan(Graph(settings=settings))
    assert todo == []
    assert any(reason in p for p in problems), problems


@pytest.mark.parametrize("skip", ["False", "false", False, None])
def test_out_of_scope_users_are_disabled_unless_told_otherwise(skip):
    assert plan(Graph(settings={**CONNECTED, "SkipOutOfScopeDeletions": skip}))[1][1] == []


def test_the_notification_email_setting_is_not_checked():
    quiet = {**synchronization.DELETIONS, "Enabled": True}
    settings = {**CONNECTED, "SyncNotificationSettings": json.dumps(quiet)}
    assert plan(Graph(settings=settings))[1][1] == []


def test_no_saved_value_is_shown_in_a_problem():
    graph = Graph(
        settings={
            **CONNECTED,
            "Oauth2ClientSecret": "s3cret",
            "SyncAll": "true",
            "BaseAddress": "https://hidden.example/scim",
        }
    )
    problems = plan(graph)[1][1]
    assert len(problems) == 2
    assert not any("s3cret" in p or "hidden.example" in p for p in problems)


def test_no_application_yet_is_refused_where_provisioning_is_on():
    _, (todo, problems) = plan(Graph(), enterprise=None)
    assert todo == []
    assert problems == ["has no enterprise application to provision with yet in dev"]


@pytest.mark.parametrize(
    ("users", "reason"),
    [
        ({**USERS, "nickName": "[mailNickname]"}, "no mapping to nickName"),
        ({**USERS, "displayName": "[givenName]"}, "uses a different source for displayName"),
        (
            {k: v for k, v in USERS.items() if k != "userName"},
            "must keep userName: accounts are matched on it",
        ),
        (
            {k: v for k, v in USERS.items() if k != "active"},
            "must keep active: Entra disables accounts with it",
        ),
    ],
)
def test_a_file_cannot_write_its_own_mappings(users, reason):
    _, (todo, problems) = plan(Graph(), {**ON, "users": users})
    assert todo == []
    assert any(reason in p for p in problems), problems


def test_a_template_source_is_never_shown(monkeypatch):
    # A constant in a source could name a person.
    template = copy.deepcopy(TEMPLATE)
    users = template["synchronizationRules"][0]["objectMappings"][1]["attributeMappings"]
    users[1]["source"]["expression"] = '"someone@example.com"'
    monkeypatch.setattr(
        synchronization, "user_mapping", lambda schema: {"attributeMappings": users}
    )
    problems = synchronization.mapping_problems(template, USERS)
    assert problems == ["the provisioning template uses a different source for displayName"]


def test_two_jobs_are_refused():
    _, (_, problems) = plan(Graph(jobs=[new_job("j1"), new_job("j2")]))
    assert "has 2 provisioning jobs, and must have one" in problems


def test_a_job_from_another_template_is_refused():
    job = {**new_job("j1"), "templateId": "customappsso"}
    _, (_, problems) = plan(Graph(jobs=[job]))
    assert "has a provisioning job not made from the scim template" in problems


# Changing


def test_the_plan_names_what_each_change_acts_on():
    _, (todo, _) = plan(Graph())
    assert [c["enterprise"] for c in todo] == [SP] * 3
    assert [c.get("job") for c in todo] == [None, None, None]  # The job is made by this release.
    sends = todo[1]["sends"]
    assert sends["Group"] == {"enabled": False}
    assert sends["User"]["attributes"]["userName"] == [
        "[userPrincipalName]",
        1,
        "Always",
        "FlowWhenChanged",
        "",
    ]
    _, (todo, _) = plan(Graph(jobs=[new_job("j1")]))
    assert [(c["provision"], c["job"]) for c in todo] == [("map", "j1"), ("start", "j1")]


def test_a_template_change_with_the_same_source_changes_the_plan(monkeypatch):
    before = plan(Graph())[1][0]
    template = copy.deepcopy(TEMPLATE)
    user = template["synchronizationRules"][0]["objectMappings"][1]
    user["attributeMappings"][1]["flowBehavior"] = "FlowAlways"
    monkeypatch.setitem(globals(), "TEMPLATE", template)
    assert plan(Graph())[1][0] != before


def test_a_job_that_would_differ_from_the_plan_is_not_changed():
    graph = Graph(jobs=[new_job("j1")])
    found, (todo, _) = plan(graph)
    todo[0]["sends"]["User"]["attributes"].pop("active")
    with pytest.raises(ProvisioningError, match="other than the plan said"):
        synchronization.apply(graph, found, todo, USERS)
    assert not graph.did("PUT", "jobs/j1/schema")


def test_a_new_job_is_tested_before_it_starts_and_then_matches_the_file():
    graph = Graph()
    found, (todo, _) = plan(graph)
    synchronization.apply(graph, found, todo, USERS)
    writes = [c for c in graph.calls if c[0] != "GET"]
    assert writes == [
        ("POST", "jobs"),
        ("PUT", "jobs/j1/schema"),
        ("POST", "jobs/validateCredentials"),
        ("POST", "jobs/j1/start"),
    ]
    saved = graph.schemas["j1"]["synchronizationRules"][0]["objectMappings"]
    assert [m["enabled"] for m in saved] == [False, True]  # No groups.
    sent = [a["targetAttributeName"] for a in saved[1]["attributeMappings"]]
    assert sent == ["active", "displayName", "userName", "externalId"]  # The template's order.
    # The template's own mapping is kept whole, including how it parses its source.
    assert (
        saved[1]["attributeMappings"][0]
        == TEMPLATE["synchronizationRules"][0]["objectMappings"][1]["attributeMappings"][0]
    )
    assert plan(graph)[1] == ([], [])


def test_changed_mappings_are_put_back_without_stopping_the_job():
    graph = Graph(jobs=[new_job("j1", state="Active", code="Active")])
    found, (todo, _) = plan(graph)
    synchronization.apply(graph, found, todo, USERS)
    assert plan(graph)[1] == ([], [])
    rule = graph.schemas["j1"]["synchronizationRules"][0]["objectMappings"]
    rule[1]["attributeMappings"][0]["source"]["expression"] = "[accountEnabled]"
    found, (todo, _) = plan(graph)
    assert actions(todo) == ["map"]
    synchronization.apply(graph, found, todo, USERS)
    assert plan(graph)[1] == ([], [])
    assert not graph.did("POST", "jobs/j1/pause")


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m[0].update(enabled=True),  # Groups turned on.
        lambda m: m[1].update(enabled=False),  # Users turned off.
        lambda m: m[1].update(scope={"groups": []}),  # A scoping filter added.
        lambda m: m[1]["attributeMappings"].pop(),  # An attribute removed.
        lambda m: m[1]["attributeMappings"][2].update(matchingPriority=0),  # No longer matched.
        lambda m: m[1]["attributeMappings"][1].update(flowType="ObjectAddOnly"),
    ],
)
def test_any_change_to_what_is_sent_is_noticed(change):
    graph = Graph(jobs=[new_job("j1", state="Active", code="Active")])
    found, (todo, _) = plan(graph)
    synchronization.apply(graph, found, todo, USERS)
    change(graph.schemas["j1"]["synchronizationRules"][0]["objectMappings"])
    assert actions(plan(graph)[1][0]) == ["map"]


def test_a_paused_job_is_tested_and_started_again():
    graph = Graph(jobs=[new_job("j1", state="Active", code="Active")])
    found, (todo, _) = plan(graph)
    synchronization.apply(graph, found, todo, USERS)
    graph.jobs["j1"]["schedule"]["state"] = "Paused"
    found, (todo, _) = plan(graph)
    assert actions(todo) == ["start"]
    synchronization.apply(graph, found, todo, USERS)
    assert graph.jobs["j1"]["schedule"]["state"] == "Active"


def test_a_slow_start_is_tested_again(waits):
    graph = Graph(failures=[400, 400])
    found, (todo, _) = plan(graph)
    synchronization.apply(graph, found, todo, USERS)
    assert graph.jobs["j1"]["schedule"]["state"] == "Active"
    assert waits == [synchronization.PAUSE] * 2


def test_a_test_that_times_out_while_the_app_starts_is_tried_again(waits):
    graph = Graph(failures=["timeout", 400])
    found, (todo, _) = plan(graph)
    synchronization.apply(graph, found, todo, USERS)
    assert graph.jobs["j1"]["schedule"]["state"] == "Active"
    assert waits == [synchronization.PAUSE] * 2


def test_a_test_that_never_finishes_never_starts_the_job(waits):
    graph = Graph(failures=["timeout"] * synchronization.TRIES)
    found, (todo, _) = plan(graph)
    with pytest.raises(ProvisioningError, match="did not finish, so the job was not started"):
        synchronization.apply(graph, found, todo, USERS)
    assert not graph.did("POST", "jobs/j1/start")


def test_a_broken_connection_never_starts_the_job(waits):
    graph = Graph(failures=[400] * synchronization.TRIES)
    found, (todo, _) = plan(graph)
    with pytest.raises(ProvisioningError, match="connection test failed, so the job was not"):
        synchronization.apply(graph, found, todo, USERS)
    assert not graph.did("POST", "jobs/j1/start")
    assert len(waits) == synchronization.TRIES - 1
    # The job was made and mapped, so the next plan only starts it.
    assert actions(plan(graph)[1][0]) == ["start"]


def test_any_other_refusal_stops_at_once(waits):
    graph = Graph(failures=[403])
    found, (todo, _) = plan(graph)
    with pytest.raises(ProvisioningError, match="HTTP 403 Failed"):
        synchronization.apply(graph, found, todo, USERS)
    assert not graph.did("POST", "jobs/j1/start")
    assert waits == []


# Reporting


def test_a_graph_error_keeps_only_the_status_and_code():
    answer = b'{"error": {"code": "BadRequest", "message": "secret s3cret was wrong"}}'
    assert str(GraphError(400, answer)) == "Microsoft Graph answered HTTP 400 BadRequest"
    assert str(GraphError(500, b"<html>s3cret</html>")) == "Microsoft Graph answered HTTP 500"


def test_summaries_name_the_key_and_what_happens():
    _, (todo, _) = plan(Graph())
    assert [synchronization.summary(c) for c in todo] == [
        f"provision {KEY}: make its job, not started",
        f"provision {KEY}: send only the 4 user attributes its file lists, and no groups",
        f"provision {KEY}: test the connection, then start the job",
    ]
    pause = synchronization.summary({"key": KEY, "provision": "pause", "jobs": ["j1"]})
    assert pause == f"provision {KEY}: pause its job, because provisioning is off here"


def test_verify_describes_a_running_job():
    graph = Graph()
    found, (todo, _) = plan(graph)
    synchronization.apply(graph, found, todo, USERS)
    found, _ = plan(graph)
    assert synchronization.describe(KEY, ON, found) == (
        f"{KEY}: provisions only users given access, sending 4 attributes and no groups, "
        "matched on userName; its job runs (PT40M) and stops above 2 deletions"
    )
    assert synchronization.health(KEY, found) == []


def test_verify_describes_provisioning_that_is_off():
    assert synchronization.describe(KEY, OFF, Found(SP)) == (
        f"{KEY}: provisioning is off here; it has no job"
    )
    paused = Found(SP, [new_job("j1")])
    assert synchronization.describe(KEY, OFF, paused).endswith("its job is paused")


def test_a_job_in_quarantine_is_a_problem_for_verify():
    found = Found(SP, [new_job("j1", state="Active", code="Quarantine")])
    assert synchronization.health(KEY, found) == [
        f"{KEY}: its provisioning job is in quarantine; Entra's reason is in the job's status"
    ]


@pytest.mark.parametrize("rules", [[], [TEMPLATE["synchronizationRules"][0]] * 2])
def test_an_unexpected_schema_stops(rules):
    with pytest.raises(ProvisioningError, match="rules, not one"):
        synchronization.shape({"synchronizationRules": rules})
