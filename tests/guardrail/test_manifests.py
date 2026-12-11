"""Each test breaks one rule and expects it to be caught."""

import pytest

APP = "applications/service-desk.json"
ALLOWLIST = "policies/permission-allowlist.json"
REMOVALS = "policies/approved-removals.json"
PROTECTED = "policies/protected-objects.json"


def expect(sandbox, text):
    problems = sandbox.problems()
    assert any(text in p for p in problems), problems


def test_the_real_files_pass(sandbox):
    assert sandbox.problems() == []


# Environments


def test_two_environments_cannot_share_a_tenant(sandbox):
    sandbox.edit("environments/test.json", lambda e: e.update(tenantId=DEV_TENANT))
    expect(sandbox, "has the same tenantId as dev")


def test_file_name_must_match_environment(sandbox):
    sandbox.edit("environments/dev.json", lambda e: e.update(environment="prod"))
    expect(sandbox, 'environments/dev.json: says it is "prod"')


def test_missing_environment(sandbox):
    (sandbox.root / "environments/test.json").unlink()
    expect(sandbox, "environments/test.json: is missing or invalid")


def test_prod_initial_domain_stays_private(sandbox):
    sandbox.edit(
        "environments/prod.json", lambda e: e.update(initialDomain="example.onmicrosoft.com")
    )
    expect(sandbox, "must not publish")


@pytest.mark.parametrize("value", ["<tenant ID>", "BAE113FE-C5A7-4575-8BC6-83B53FC19E4D", ""])
def test_tenant_id_must_be_a_real_lowercase_id(sandbox, value):
    sandbox.edit("environments/dev.json", lambda e: e.update(tenantId=value))
    expect(sandbox, "environments/dev.json: tenantId")


# Applications


def test_key_must_match_file_name(sandbox):
    sandbox.edit(APP, lambda a: a.update(key="other"))
    expect(sandbox, "must match the file name")


@pytest.mark.parametrize("field", ["password", "clientSecret", "secret"])
def test_secrets_have_nowhere_to_go(sandbox, field):
    sandbox.edit(APP, lambda a: a.update({field: "x"}))
    expect(sandbox, "Additional properties are not allowed")


def test_owner_must_be_a_team_not_an_email_address(sandbox):
    sandbox.edit(APP, lambda a: a.update(businessOwner="someone@example.com"))
    expect(sandbox, "businessOwner")


@pytest.mark.parametrize(
    ("environment", "uri"),
    [
        ("prod", "http://app.example.com/signin"),
        ("prod", "http://localhost:5000/signin"),
        ("test", "http://localhost/signin"),
        ("dev", "http://localhost.example.com/signin"),
        ("dev", "https://*.example.com/signin"),
        ("dev", "https://<dev address>/signin"),
        ("dev", "https://user:pass@example.com/signin"),
        ("dev", "https://app.example.com/signin#x"),
        ("dev", "ftp://app.example.com"),
        ("dev", "signin"),
    ],
)
def test_bad_redirects(sandbox, environment, uri):
    sandbox.edit(APP, lambda a: a["environments"][environment].update(redirectUris=[uri]))
    expect(sandbox, f"{environment} redirect {uri}")


def test_good_redirects(sandbox):
    def change(app):
        app["environments"]["dev"]["redirectUris"] = [
            "http://localhost:5000/signin",
            "https://dev.example.com/signin",
        ]
        app["environments"]["prod"]["redirectUris"] = ["https://app.example.com/signin"]

    sandbox.edit(APP, change)
    assert sandbox.problems() == []


def test_environments_cannot_share_a_redirect(sandbox):
    def change(app):
        for environment in ("dev", "prod"):
            app["environments"][environment]["redirectUris"] = ["https://app.example.com/signin"]

    sandbox.edit(APP, change)
    expect(sandbox, "prod reuses a redirect from dev")


# Permissions


def request(value, kind="application", **extra):
    return {
        "value": value,
        "type": kind,
        "justification": "Needed for the demonstration",
        "reviewBy": "2027-06-30",
        **extra,
    }


@pytest.mark.parametrize(
    ("value", "kind", "reason"),
    [
        ("AppRoleAssignment.ReadWrite.All", "application", "is blocked"),
        ("approleassignment.readwrite.all", "application", "is blocked"),
        ("Application.ReadWrite.All", "delegated", "is blocked"),
        ("Sites.FullControl.All", "application", "is not on the allowlist"),
        ("User.Read", "application", "is not on the allowlist"),
    ],
)
def test_refused_permissions(sandbox, value, kind, reason):
    sandbox.edit(APP, lambda a: a.update(graphPermissions=[request(value, kind)]))
    expect(sandbox, f"permission {value} ({kind}) {reason}")


def test_allowed_permissions(sandbox):
    wanted = [request("User.Read.All"), request("User.Read", "delegated")]
    sandbox.edit(APP, lambda a: a.update(graphPermissions=wanted))
    assert sandbox.problems() == []


@pytest.mark.parametrize("field", ["justification", "reviewBy"])
def test_permission_needs_a_reason_and_review_date(sandbox, field):
    wanted = request("User.Read.All")
    del wanted[field]
    sandbox.edit(APP, lambda a: a.update(graphPermissions=[wanted]))
    expect(sandbox, f"'{field}' is a required property")


def test_review_date_must_be_a_real_date(sandbox):
    wanted = [request("User.Read.All", reviewBy="2027-02-30")]
    sandbox.edit(APP, lambda a: a.update(graphPermissions=wanted))
    expect(sandbox, "'2027-02-30' is not a 'date'")


def test_permission_cannot_be_both_blocked_and_allowed(sandbox):
    extra = {"value": "Application.ReadWrite.All", "type": "application", "tier": "standard"}
    sandbox.edit(ALLOWLIST, lambda a: a["permissions"].append(extra))
    expect(sandbox, "Application.ReadWrite.All (application) is listed twice")


# Removals and protected objects


def removal(address, **extra):
    return {
        "environment": "prod",
        "stack": "deploy",
        "address": address,
        "objectId": "00000000-0000-0000-0000-000000000001",
        "action": "delete",
        "reason": "Old certificate after rollover",
        "expires": "2027-01-31",
        **extra,
    }


@pytest.mark.parametrize(
    "address",
    [
        "azuread_application.this",
        'module.app["service-desk"].azuread_application.this',
        "module.app.azuread_service_principal.this[0]",
        'module.app["a.b]c"].azuread_application.this',
        "azuread_application_registration.this",
        "azuread_application_from_template.this",
    ],
)
def test_applications_cannot_be_removed_directly(sandbox, address):
    sandbox.edit(REMOVALS, lambda r: r["removals"].append(removal(address)))
    expect(sandbox, "retire applications through their lifecycle")


def test_an_old_certificate_can_be_removed(sandbox):
    address = 'module.app["saml-demo"].azuread_service_principal_token_signing_certificate.old'
    sandbox.edit(REMOVALS, lambda r: r["removals"].append(removal(address)))
    assert sandbox.problems() == []


def test_protected_objects_cannot_be_removed(sandbox):
    target = removal("azuread_group.this", objectId="1ee31b26-2abb-404b-840d-e3f2e3d3138b")
    sandbox.edit(REMOVALS, lambda r: r["removals"].append(target))
    expect(sandbox, "the object is protected")


def test_protected_object_listed_twice(sandbox):
    sandbox.edit(
        PROTECTED, lambda p: p["environments"]["prod"].append(p["environments"]["prod"][0])
    )
    expect(sandbox, "twice")


# Broken files


def test_duplicate_json_key_is_refused(sandbox):
    (sandbox.root / APP).write_text('{"key": "a", "key": "b"}', encoding="utf-8")
    expect(sandbox, '"key" appears twice')


def test_unreadable_json_is_refused(sandbox):
    (sandbox.root / APP).write_text("{", encoding="utf-8")
    expect(sandbox, "cannot be read")


def test_missing_policy_file_is_refused(sandbox):
    (sandbox.root / ALLOWLIST).unlink()
    expect(sandbox, "policies/permission-allowlist.json: cannot be read")


def test_stray_file_is_refused(sandbox):
    (sandbox.root / "applications/notes.txt").write_text("x", encoding="utf-8")
    expect(sandbox, "only .json files belong here")


DEV_TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
