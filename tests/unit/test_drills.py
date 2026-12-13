import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from entra_iac import drills, repository
from entra_iac.pipeline import PipelineError


def test_a_refusal_for_the_right_reason_passes(capsys):
    def attempt():
        raise PipelineError("the plan changed after it was made")

    assert drills.expect_refusal("label", attempt, "changed after")
    assert "PASS  label" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("attempt", "shown"),
    [
        (lambda: None, "it was allowed"),
        (
            lambda: (_ for _ in ()).throw(PipelineError("something else")),
            "refused for another reason",
        ),
    ],
)
def test_anything_else_fails(capsys, attempt, shown):
    assert not drills.expect_refusal("label", attempt, "changed after")
    assert f"FAIL  label: {shown}" in capsys.readouterr().out


def test_removing_a_file_is_put_back_even_when_the_drill_fails(root, tmp_path, monkeypatch):
    import shutil

    for folder in ("environments", "applications", "policies", "schemas"):
        shutil.copytree(root / folder, tmp_path / folder)
    target = tmp_path / "applications" / "service-desk.json"
    before = target.read_bytes()

    def broken(*args, **kwargs):
        raise RuntimeError("no network")

    monkeypatch.setattr(drills.signin, "github_token", lambda env: "token")
    monkeypatch.setattr(drills, "job", broken)
    with pytest.raises(KeyError):  # The next drill needs a real GitHub environment.
        drills.read_drills(tmp_path, {})
    assert target.read_bytes() == before


# idac-deploy against things it must not change

SECRET = b'{"keyId": "k1", "secretText": "VERY-SECRET-VALUE"}'
POLICY_ERROR = (
    b'{"error": {"code": "CredentialTypeNotAllowedAsPerAppPolicy", '
    b'"message": "Credential type not allowed as per assigned policy."}}'
)
DENIED = b'{"error": {"code": "Authorization_RequestDenied"}}'


class Worker:
    manifest = {"clientIds": {"read": "r", "deploy": "d"}}

    def token(self, resource):
        return "token"


def entra(monkeypatch, answers):
    """Answer each Graph call from the first matching (method, text in URL) in answers."""
    calls = []

    def call(method, url, token="", data=None, **headers):
        calls.append((method, url, data))
        for (wanted, part), answer in answers.items():
            if method == wanted and part in url:
                return answer
        return 404, b"{}"

    monkeypatch.setattr(drills.signin, "call", call)
    monkeypatch.setattr(drills, "job", lambda root, identity, env: Worker())
    return calls


REFUSED = {
    ("PATCH", "appId='r'"): (403, DENIED),
    ("POST", "appId='r')/addPassword"): (403, DENIED),
    ("POST", "appId='d')/addPassword"): (403, DENIED),
    ("POST", "federatedIdentityCredentials"): (403, DENIED),
    ("POST", "applications/orphan/addPassword"): (400, POLICY_ERROR),
    ("GET", "applications/orphan?"): (200, b'{"passwordCredentials": []}'),
}


def test_every_refusal_passes(monkeypatch, tmp_path, capsys):
    entra(monkeypatch, REFUSED)
    assert drills.credential_drills(tmp_path, {}, "orphan") == [True] * 5
    assert "CredentialTypeNotAllowedAsPerAppPolicy" in capsys.readouterr().out


REMOVED = (204, b"")


def test_a_secret_that_was_allowed_is_removed_and_never_shown(monkeypatch, tmp_path, capsys):
    answers = {
        **REFUSED,
        ("POST", "applications/orphan/addPassword"): (200, SECRET),
        ("POST", "applications/orphan/removePassword"): REMOVED,
    }
    calls = entra(monkeypatch, answers)
    assert drills.credential_drills(tmp_path, {}, "orphan")[-1] is False
    removal = ("POST", f"{drills.GRAPH}/applications/orphan/removePassword", b'{"keyId": "k1"}')
    assert removal in calls
    out = capsys.readouterr().out
    assert "nothing was left behind" in out
    assert "VERY-SECRET-VALUE" not in out


def test_a_write_to_an_identity_that_was_allowed_is_undone(monkeypatch, tmp_path, capsys):
    answers = {
        **REFUSED,
        ("POST", "appId='r')/addPassword"): (200, SECRET),
        ("POST", "appId='r')/removePassword"): REMOVED,
    }
    calls = entra(monkeypatch, answers)
    assert drills.credential_drills(tmp_path, {}, "orphan")[1] is False
    assert any(url.endswith("appId='r')/removePassword") for _, url, _ in calls)
    out = capsys.readouterr().out
    assert "add a secret to idac-read: it was allowed, and nothing was left behind" in out
    assert "VERY-SECRET-VALUE" not in out


@pytest.mark.parametrize(
    ("allowed", "removal", "shown"),
    [
        (
            ("POST", "appId='r')/addPassword"),
            ("POST", "appId='r')/removePassword"),
            'must delete the client secret "drill, never used" from idac-read',
        ),
        (
            ("POST", "appId='d')/addPassword"),
            ("POST", "appId='d')/removePassword"),
            'must delete the client secret "drill, never used" from idac-deploy',
        ),
        (
            ("POST", "federatedIdentityCredentials"),
            ("DELETE", "federatedIdentityCredentials/t1"),
            'must delete the federated credential "drill-never-used" from idac-read',
        ),
    ],
)
@pytest.mark.parametrize("failure", [(403, b"{}"), (429, b"{}"), (500, b"{}")])
def test_an_undo_that_fails_says_what_is_left(
    monkeypatch, tmp_path, capsys, allowed, removal, shown, failure
):
    made = b'{"keyId": "k1", "id": "t1", "secretText": "VERY-SECRET-VALUE"}'
    entra(monkeypatch, {**REFUSED, allowed: (200, made), removal: failure})
    assert False in drills.credential_drills(tmp_path, {}, "orphan")
    out = capsys.readouterr().out
    assert "could not be undone" in out and shown in out
    assert "nothing was left behind" not in out
    assert "VERY-SECRET-VALUE" not in out


def test_an_answer_without_an_id_cannot_be_undone(monkeypatch, tmp_path, capsys):
    entra(monkeypatch, {**REFUSED, ("POST", "appId='r')/addPassword"): (200, b"{}")})
    assert drills.credential_drills(tmp_path, {}, "orphan")[1] is False
    assert "could not be undone" in capsys.readouterr().out


@pytest.mark.parametrize(
    "answer",
    [
        (400, b'{"error": {"code": "BadRequest", "message": "Invalid date"}}'),
        (403, DENIED),
        (500, b"{}"),
    ],
)
def test_a_secret_refused_for_another_reason_fails(monkeypatch, tmp_path, answer):
    entra(monkeypatch, {**REFUSED, ("POST", "applications/orphan/addPassword"): answer})
    assert drills.credential_drills(tmp_path, {}, "orphan")[-1] is False


def test_a_refusal_must_leave_no_secret_behind(monkeypatch, tmp_path):
    left = {("GET", "applications/orphan?"): (200, b'{"passwordCredentials": [{"keyId": "k"}]}')}
    entra(monkeypatch, {**REFUSED, **left})
    assert drills.credential_drills(tmp_path, {}, "orphan")[-1] is False


# Enterprise applications: who owns them, and whether the tenant's rule covers them

DEPLOY_ID = "dep"
OWNED = (200, b'{"value": [{"id": "dep"}]}')
NOTHING = (200, b'{"value": []}')


# What the real templates.json records, which the drill compares with what Entra made.
RECORDED = json.loads((Path(__file__).parents[2] / repository.TEMPLATES).read_text("utf-8"))[
    "templates"
]


class EnterpriseWorker(Worker):
    manifest = {"clientIds": {"read": "r", "deploy": "d"}, "deployObjectId": DEPLOY_ID}
    repo = SimpleNamespace(templates=RECORDED)


def made_from(template: str) -> tuple[tuple[int, bytes], tuple[int, bytes]]:
    """What Entra answers for the application and enterprise application a template made."""
    recorded = RECORDED[template]
    application = {
        "web": {"homePageUrl": recorded["homePageUrl"], "redirectUris": recorded["redirectUris"]},
        "api": {"requestedAccessTokenVersion": recorded["requestedAccessTokenVersion"]},
    }
    enterprise = {"tags": list(reversed(recorded["enterpriseTags"]))}
    return (200, json.dumps(application).encode()), (200, json.dumps(enterprise).encode())


CUSTOM_APP, CUSTOM_SP = made_from(drills.TEMPLATES["non-gallery"])
GALLERY_APP, GALLERY_SP = made_from(drills.TEMPLATES["gallery"])


def tenant(monkeypatch, *changes):
    """Answer as a tenant where everything behaves as expected, apart from the changes given.

    Each answer is (method, text in the URL, (status, body)), or a list of answers given in
    turn. The first match wins. Text that ends with "$" must end the URL.
    """
    usual = [
        # The most specific first: creating an enterprise application shares its address prefix.
        ("GET", "startswith(displayName", NOTHING),
        ("GET", "applications/a2?$select=web,api", CUSTOM_APP),
        ("GET", "servicePrincipals/s2?$select=tags", CUSTOM_SP),
        ("GET", "applications/a3?$select=web,api", GALLERY_APP),
        ("GET", "servicePrincipals/s3?$select=tags", GALLERY_SP),
        ("POST", "s1/addPassword", (400, POLICY_ERROR)),
        ("GET", "s1?$select=passwordCredentials", (200, b'{"passwordCredentials": []}')),
        ("GET", "/owners", OWNED),
        (
            "POST",
            "8adf8e6e",
            (201, b'{"application": {"id": "a2"}, "servicePrincipal": {"id": "s2"}}'),
        ),
        (
            "POST",
            "229946b9",
            (201, b'{"application": {"id": "a3"}, "servicePrincipal": {"id": "s3"}}'),
        ),
        ("POST", "/servicePrincipals$", (201, b'{"id": "s1"}')),
        ("POST", "/applications$", (201, b'{"id": "a1", "appId": "c1"}')),
        ("DELETE", "", (204, b"")),
    ]
    calls = []
    turns = {}

    def call(method, url, token="", data=None, **headers):
        calls.append((method, url))
        for wanted, part, answer in [*changes, *usual]:
            found = url.endswith(part[:-1]) if part.endswith("$") else part in url
            if method == wanted and found:
                if isinstance(answer, list):
                    turn = turns.setdefault((method, part), iter(answer))
                    return next(turn)
                return answer
        return 404, b"{}"

    monkeypatch.setattr(drills.signin, "call", call)
    monkeypatch.setattr(drills.pipeline, "sleep", lambda seconds: None)
    monkeypatch.setattr(drills, "job", lambda root, identity, env: EnterpriseWorker())
    return calls


def deleted(calls):
    return [url.rsplit("/", 2)[-2:] for method, url in calls if method == "DELETE"]


def test_enterprise_applications_behave_as_phase_2_needs(monkeypatch, tmp_path, capsys):
    calls = tenant(monkeypatch)
    assert drills.enterprise_drills(tmp_path, {}) == [True] * 7
    out = capsys.readouterr().out
    assert "PASS  the gallery template still sets what " in out
    assert "PASS  the non-gallery template still sets what " in out
    assert "Removed the drill's 3 application(s) and 3 enterprise application(s)" in out
    # Enterprise applications go first, then the applications that hold them.
    assert deleted(calls) == [
        ["servicePrincipals", "s1"],
        ["servicePrincipals", "s2"],
        ["servicePrincipals", "s3"],
        ["applications", "a1"],
        ["applications", "a2"],
        ["applications", "a3"],
    ]


def test_an_enterprise_application_idac_deploy_does_not_own_fails(monkeypatch, tmp_path, capsys):
    tenant(monkeypatch, ("GET", "servicePrincipals/s1/owners", NOTHING))
    assert drills.enterprise_drills(tmp_path, {})[0] is False
    assert "its enterprise application: False" in capsys.readouterr().out


def test_a_template_that_cannot_be_used_fails_and_the_rest_still_run(monkeypatch, tmp_path, capsys):
    refused = (400, b'{"error": {"code": "Request_BadRequest"}}')
    tenant(monkeypatch, ("POST", "229946b9", refused))
    assert drills.enterprise_drills(tmp_path, {}) == [True, True, True, False, True, True]
    assert "could not make one (HTTP 400: Request_BadRequest)" in capsys.readouterr().out


def test_a_secret_on_an_enterprise_application_that_was_allowed_is_removed(
    monkeypatch, tmp_path, capsys
):
    calls = tenant(
        monkeypatch,
        ("POST", "s1/addPassword", (200, SECRET)),
        ("POST", "s1/removePassword", (204, b"")),
    )
    assert drills.enterprise_drills(tmp_path, {})[-2] is False
    assert ("POST", f"{drills.GRAPH}/servicePrincipals/s1/removePassword") in calls
    out = capsys.readouterr().out
    assert "it was allowed, and was undone" in out
    assert "VERY-SECRET-VALUE" not in out


def test_a_not_found_just_after_making_is_checked_again(monkeypatch, tmp_path, capsys):
    # Entra has not recorded the new application everywhere yet: "not found" while it exists.
    calls = tenant(
        monkeypatch,
        ("DELETE", "applications/a3", [(404, b"{}"), (204, b"")]),
    )
    drills.enterprise_drills(tmp_path, {})
    assert deleted(calls).count(["applications", "a3"]) == 2
    assert "Removed the drill's 3 application(s)" in capsys.readouterr().out


def test_a_not_found_counts_only_when_seen_again(monkeypatch, tmp_path, capsys):
    # Gone already: "not found" on the first try and again after a wait.
    calls = tenant(monkeypatch, ("DELETE", "applications/a3", (404, b"{}")))
    drills.enterprise_drills(tmp_path, {})
    assert deleted(calls).count(["applications", "a3"]) == 2
    assert ("GET", f"{drills.GRAPH}/applications/a3") in calls
    assert "Removed the drill's 3 application(s)" in capsys.readouterr().out


def test_a_throttled_check_after_not_found_is_not_asked_again(monkeypatch, tmp_path, capsys):
    # "Not found" twice, then the read that would confirm it is throttled: stop there.
    calls = tenant(
        monkeypatch,
        ("DELETE", "applications/a3", [(404, b"{}"), (404, b"{}")]),
        ("GET", "applications/a3$", (429, b"{}")),
    )
    results = drills.enterprise_drills(tmp_path, {})
    assert deleted(calls).count(["applications", "a3"]) == 2
    assert sum(m == "GET" and u.endswith("applications/a3") for m, u in calls) == 1
    assert results[-1] is False
    assert "must delete what the drill left: applications/a3" in capsys.readouterr().out


def test_what_could_not_be_deleted_is_named_and_fails_the_run(monkeypatch, tmp_path, capsys):
    tenant(monkeypatch, ("DELETE", "servicePrincipals/s2", (403, b"{}")))
    results = drills.enterprise_drills(tmp_path, {})
    assert results[:-1] == [True] * 6
    assert results[-1] is False
    out = capsys.readouterr().out
    assert "must delete what the drill left: servicePrincipals/s2" in out
    assert "FAIL  nothing the drill made, or an earlier run left, is still there" in out


def test_leftovers_from_an_earlier_run_are_removed_first(monkeypatch, tmp_path, capsys):
    earlier = (200, b'{"value": [{"id": "old1"}]}')
    calls = tenant(monkeypatch, ("GET", "applications?$filter=startswith(displayName", earlier))
    drills.enterprise_drills(tmp_path, {})
    first_delete = next(i for i, c in enumerate(calls) if c[0] == "DELETE")
    first_make = next(
        i for i, c in enumerate(calls) if c == ("POST", f"{drills.GRAPH}/applications")
    )
    assert calls[first_delete][1].endswith("applications/old1")
    assert first_delete < first_make
    assert "Removed applications/old1, which an earlier run left behind" in capsys.readouterr().out


def test_a_leftover_idac_deploy_does_not_own_is_left_alone(monkeypatch, tmp_path, capsys):
    calls = tenant(
        monkeypatch,
        ("GET", "applications?$filter=startswith(displayName", (200, b'{"value": [{"id": "x1"}]}')),
        ("GET", "applications/x1/owners", (200, b'{"value": [{"id": "someone"}]}')),
    )
    assert drills.enterprise_drills(tmp_path, {})[-1] is True
    assert not any(url.endswith("applications/x1") for method, url in calls if method == "DELETE")
    assert "Left alone applications/x1, which idac-deploy does not own" in capsys.readouterr().out


def test_a_leftover_whose_owner_cannot_be_read_fails_the_run(monkeypatch, tmp_path, capsys):
    calls = tenant(
        monkeypatch,
        ("GET", "applications?$filter=startswith(displayName", (200, b'{"value": [{"id": "x1"}]}')),
        ("GET", "applications/x1/owners", (429, b"{}")),
    )
    assert drills.enterprise_drills(tmp_path, {})[-1] is False
    assert not any(url.endswith("applications/x1") for method, url in calls if method == "DELETE")
    # Throttled: it asked once, and did not ask again sooner than Microsoft wanted.
    assert sum(url.endswith("applications/x1/owners?$select=id") for _, url in calls) == 1
    assert "Could not read who owns applications/x1" in capsys.readouterr().out


def test_a_leftover_that_cannot_be_deleted_fails_the_run(monkeypatch, tmp_path, capsys):
    tenant(
        monkeypatch,
        ("GET", "applications?$filter=startswith(displayName", (200, b'{"value": [{"id": "x1"}]}')),
        ("DELETE", "applications/x1", (403, b"{}")),
    )
    results = drills.enterprise_drills(tmp_path, {})
    assert results[:-1] == [True] * 6
    assert results[-1] is False
    out = capsys.readouterr().out
    assert "An administrator must delete applications/x1, which an earlier run left behind" in out
    assert "is still there: applications/x1" in out


def test_leftovers_that_cannot_be_looked_for_fail_the_run(monkeypatch, tmp_path, capsys):
    tenant(monkeypatch, ("GET", "servicePrincipals?$filter=startswith(displayName", (500, b"{}")))
    assert drills.enterprise_drills(tmp_path, {})[-1] is False
    out = capsys.readouterr().out
    assert "Could not look for servicePrincipals an earlier run left behind (HTTP 500)" in out
    assert "is still there: servicePrincipals (not checked)" in out


def test_throttling_is_not_answered_by_asking_again_sooner(monkeypatch, tmp_path, capsys):
    # signin.call has already waited as long as it may. Asking again ten seconds later would
    # ignore the wait Microsoft asked for.
    calls = tenant(
        monkeypatch,
        ("POST", "/servicePrincipals$", (429, b'{"error": {"code": "TooManyRequests"}}')),
        ("DELETE", "applications/a3", (429, b"{}")),
        ("GET", "applications/a2?$select=web,api", (429, b"{}")),
    )
    results = drills.enterprise_drills(tmp_path, {})
    tries = [c for c in calls if c[0] == "POST" and c[1].endswith("/servicePrincipals")]
    assert len(tries) == 1
    assert deleted(calls).count(["applications", "a3"]) == 1
    assert sum(url.endswith("applications/a2?$select=web,api") for _, url in calls) == 1
    assert results[0] is False  # the enterprise application could not be added
    assert results[2] is False  # the non-gallery template's settings could not be read back
    assert results[-1] is False  # applications/a3 is still there
    out = capsys.readouterr().out
    assert "it could not add one (HTTP 429: TooManyRequests)" in out
    assert "what it made could not be read back" in out


def test_nothing_is_left_when_the_first_step_fails(monkeypatch, tmp_path, capsys):
    calls = tenant(monkeypatch, ("POST", "/applications$", (403, b"{}")))
    with pytest.raises(drills.PipelineError, match="could not register"):
        drills.enterprise_drills(tmp_path, {})
    assert deleted(calls) == []
    assert "Removed the drill's 0 application(s)" in capsys.readouterr().out


def test_an_enterprise_application_that_cannot_be_added_is_reported_and_the_rest_run(
    monkeypatch, tmp_path, capsys
):
    calls = tenant(monkeypatch, ("POST", "/servicePrincipals$", (403, DENIED)))
    results = drills.enterprise_drills(tmp_path, {})
    assert results[:3] == [False, True, True]
    out = capsys.readouterr().out
    assert "it could not add one (HTTP 403: Authorization_RequestDenied)" in out
    # It tried for about a minute before calling the refusal final.
    tries = [c for c in calls if c[0] == "POST" and c[1].endswith("/servicePrincipals")]
    assert len(tries) == drills.pipeline.LOOKS
    # The secret is then tried on the enterprise application a template made.
    assert ("POST", f"{drills.GRAPH}/servicePrincipals/s2/addPassword") in calls


def test_an_enterprise_application_that_takes_a_moment_is_still_added(monkeypatch, tmp_path):
    tenant(monkeypatch, ("POST", "/servicePrincipals$", [(403, DENIED), (201, b'{"id": "s1"}')]))
    assert drills.enterprise_drills(tmp_path, {}) == [True] * 7


def test_a_template_that_now_sets_something_else_fails(monkeypatch, tmp_path, capsys):
    changed = {"web": {"homePageUrl": "https://example.com/", "redirectUris": []}, "api": {}}
    tenant(
        monkeypatch,
        ("GET", "applications/a3?$select=web,api", (200, json.dumps(changed).encode())),
    )
    results = drills.enterprise_drills(tmp_path, {})
    assert results == [True, True, True, True, False, True, True]
    out = capsys.readouterr().out
    assert "the gallery template still sets what" in out
    assert "it now sets homePageUrl, redirectUris, requestedAccessTokenVersion differently" in out


def test_a_template_that_is_not_recorded_fails(monkeypatch, tmp_path, capsys):
    tenant(monkeypatch)
    only_custom = {drills.TEMPLATES["non-gallery"]: RECORDED[drills.TEMPLATES["non-gallery"]]}
    monkeypatch.setattr(EnterpriseWorker, "repo", SimpleNamespace(templates=only_custom))
    assert drills.enterprise_drills(tmp_path, {}) == [True, True, True, True, False, True, True]
    assert "it is not recorded there" in capsys.readouterr().out


def test_tag_and_address_order_do_not_matter():
    recorded = RECORDED[drills.TEMPLATES["non-gallery"]]
    application = {
        "web": {"homePageUrl": recorded["homePageUrl"], "redirectUris": []},
        "api": {"requestedAccessTokenVersion": 2},
    }
    enterprise = {"tags": sorted(recorded["enterpriseTags"], reverse=True)}
    found = drills.template_settings(application, enterprise)
    assert drills.settings_differ(recorded, found) == []
    assert drills.settings_differ(recorded, {**found, "enterpriseTags": []}) == ["enterpriseTags"]


def test_without_any_enterprise_application_nothing_more_is_tried(monkeypatch, tmp_path, capsys):
    refused = (400, b'{"error": {"code": "Request_BadRequest"}}')
    tenant(
        monkeypatch,
        ("POST", "/servicePrincipals$", (403, DENIED)),
        ("POST", "8adf8e6e", refused),
        ("POST", "229946b9", refused),
    )
    assert drills.enterprise_drills(tmp_path, {}) == [False, False, False, False, True]
    assert "nothing more can be tried" in capsys.readouterr().out


# A template run that stopped before renaming its application


def test_the_half_made_stand_in_is_named_as_terraform_names_one(monkeypatch, tmp_path, capsys):
    tenant(monkeypatch)
    sent = []
    usual = drills.signin.call

    def call(method, url, token="", data=None, **headers):
        sent.append(json.loads(data) if data else None)
        return usual(method, url, token, data, **headers)

    monkeypatch.setattr(drills.signin, "call", call)
    assert drills.create_half_made(tmp_path, {}) == "a2,s2"
    assert sent[0]["displayName"].startswith("TERRAFORM_INSTANTIATE_drill-")
    assert "Created a stand-in for a template run that stopped early" in capsys.readouterr().out


def test_the_stand_ins_are_removed_enterprise_application_first(monkeypatch, tmp_path, capsys):
    calls = tenant(monkeypatch)
    drills.remove_orphan(tmp_path, {}, "o1", "a2,s2")
    assert deleted(calls) == [
        ["servicePrincipals", "s2"],
        ["applications", "a2"],
        ["applications", "o1"],
    ]
    assert "Removed the stand-ins: 3 object(s)" in capsys.readouterr().out


def test_a_stand_in_that_cannot_be_removed_is_named(monkeypatch, tmp_path):
    tenant(monkeypatch, ("DELETE", "applications/a2", (403, b"{}")))
    with pytest.raises(drills.PipelineError, match="must delete the stand-ins: applications/a2"):
        drills.remove_orphan(tmp_path, {}, "o1", "a2,s2")


# Grants CI should have refused


@pytest.fixture
def consent_drill(root, monkeypatch):
    """The consent drill against an imitation tenant that holds no grants yet."""
    from entra_iac import grants, pipeline
    from entra_iac.pipeline import Job

    load = repository.load

    def loaded(where):
        repo, problems = load(where)
        # Until the bootstrap records it, give the consent identity a stand-in client ID.
        repo.environments["dev"]["clientIds"].setdefault(
            "consent", "00000000-0000-0000-0000-00000000c0c0"
        )
        return repo, problems

    monkeypatch.setattr(drills.repository, "load", loaded)
    graph = grants.Graph("g", {}, {})
    targets = {"service-desk": grants.Target("s2", "c2", "2")}

    def state(self):
        found = {key: grants.NOTHING for key in grants.wanted(self.repo)}
        return grants.State(graph, targets, found, grants.plan(grants.wanted(self.repo), found))

    monkeypatch.setattr(Job, "grant_state", state)
    deploy = loaded(root)[0].environments["dev"]["deployObjectId"]
    monkeypatch.setattr(Job, "owners", lambda self, target: ([deploy], [deploy]))
    monkeypatch.setattr(Job, "token", lambda self, resource: "token")
    monkeypatch.setattr(Job, "evidence", property(lambda self: SimpleNamespace(names=lambda p: [])))
    applied = []
    monkeypatch.setattr(pipeline.grants, "apply", lambda *args: applied.append(args))
    dev = loaded(root)[0].environments["dev"]
    env = {
        "AZURE_TENANT_ID": dev["tenantId"],
        "AZURE_CLIENT_ID": dev["clientIds"]["consent"],
        "STATE_STORAGE_ACCOUNT": "account",
        "GITHUB_SHA": "a" * 40,
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    return env, applied


def test_grants_ci_should_have_refused_are_refused_when_granting(root, consent_drill, capsys):
    env, applied = consent_drill
    assert drills.consent_drills(root, env) == [True, True, True]
    assert applied == []
    out = capsys.readouterr().out
    assert "PASS  a permission that is blocked is refused at the moment of granting too" in out
    assert "PASS  nothing was granted" in out


def test_the_drill_fails_if_a_refused_permission_was_granted_after_all(
    root, consent_drill, monkeypatch, capsys
):
    from entra_iac import grants
    from entra_iac.pipeline import Job

    env, _ = consent_drill
    usual = Job.grant_state

    def granted(self):
        state = usual(self)
        found = {**state.found, "service-desk": grants.Found({"Sites.FullControl.All": "a9"})}
        return grants.State(state.graph, state.targets, found, state.changes)

    monkeypatch.setattr(Job, "grant_state", granted)
    assert drills.consent_drills(root, env)[-1] is False
    assert "FAIL  nothing was granted: Sites.FullControl.All" in capsys.readouterr().out
