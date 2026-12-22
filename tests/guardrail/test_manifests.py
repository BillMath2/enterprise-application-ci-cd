"""Each test breaks one rule and expects it to be caught."""

import pytest

from entra_iac import guardrails, repository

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


@pytest.mark.parametrize(
    ("environment", "uri", "reason"),
    [
        ("dev", "https://app.example.com/" + "a" * 233, "longer than 256 characters"),
        ("dev", "https://app.example.com/sign(in)", "does not accept"),
        ("dev", "https://app.example.com/sign;in", "does not accept"),
        ("dev", "https://bücher.example.com/signin", "plain characters"),
        ("dev", "https://app.example.com/sign in", "plain characters"),
        ("prod", "https://service-desk.dev.barndogcorp.com/signin", "is in the dev domain"),
        ("test", "https://service-desk.dev.barndogcorp.com/signin", "is in the dev domain"),
        ("dev", "https://service-desk.test.barndogcorp.com/signin", "is in the test domain"),
        ("dev", "https://service-desk.barndogcorp.com/signin", "is in the prod domain"),
        ("test", "https://barndogcorp.com/signin", "is in the prod domain"),
    ],
)
def test_redirects_entra_refuses_or_that_belong_to_another_tenant(
    sandbox, environment, uri, reason
):
    sandbox.edit(APP, lambda a: a["environments"][environment].update(redirectUris=[uri]))
    problems = sandbox.problems()
    assert any(f"{environment} redirect {uri} " in p and reason in p for p in problems), problems


def test_good_redirects(sandbox):
    def change(app):
        app["environments"]["dev"]["redirectUris"] = [
            "http://localhost:5000/signin",
            "http://127.0.0.1:5000/signin",
            "https://dev.example.com/signin",
            "https://service-desk.dev.barndogcorp.com/signin-oidc",
            "https://app.example.com/" + "a" * 232,
        ]
        app["environments"]["test"]["redirectUris"] = [
            "https://service-desk.test.barndogcorp.com/signin-oidc?tenant=test"
        ]
        app["environments"]["prod"]["redirectUris"] = [
            "https://app.example.com/signin",
            "https://service-desk.barndogcorp.com/signin-oidc",
        ]

    sandbox.edit(APP, change)
    assert sandbox.problems() == []


def test_environments_cannot_share_a_redirect(sandbox):
    def change(app):
        for environment in ("dev", "prod"):
            app["environments"][environment]["redirectUris"] = ["https://app.example.com/signin"]

    sandbox.edit(APP, change)
    expect(
        sandbox,
        "prod redirect https://app.example.com/signin is already used by service-desk in dev",
    )


def other_app(key, **dev):
    return {
        "key": key,
        "purpose": "Another application",
        "businessOwner": "identity-team",
        "technicalOwner": "identity-team",
        "lifecycle": "active",
        "createdFrom": "registration",
        "environments": {"dev": dev, "test": {}, "prod": {}},
    }


@pytest.mark.parametrize(
    ("dev", "prod"),
    [
        ("https://APP.example.net/callback", "https://app.example.net/callback"),
        ("HTTPS://app.example.net/callback", "https://app.example.net/callback"),
        ("https://app.example.net:443/callback", "https://app.example.net/callback"),
        ("https://app.example.net", "https://app.example.net/"),
    ],
)
def test_two_spellings_of_one_address_count_as_one(sandbox, dev, prod):
    def change(app):
        app["environments"]["dev"]["redirectUris"] = [dev]
        app["environments"]["prod"]["redirectUris"] = [prod]

    sandbox.edit(APP, change)
    expect(sandbox, f"prod redirect {prod} is already used by service-desk in dev")


def test_entra_ignores_the_port_of_a_localhost_address(sandbox):
    two = ["http://localhost:5000/signin", "http://localhost:6000/signin"]
    sandbox.edit(APP, lambda a: a["environments"]["dev"].update(redirectUris=two))
    expect(
        sandbox, "dev redirect http://localhost:6000/signin is already used by service-desk in dev"
    )


def test_a_different_path_or_port_is_a_different_address(sandbox):
    def change(app):
        app["environments"]["dev"]["redirectUris"] = ["https://app.example.net:8443/callback"]
        app["environments"]["prod"]["redirectUris"] = [
            "https://app.example.net/callback",
            "https://app.example.net/Callback",
        ]

    sandbox.edit(APP, change)
    assert sandbox.problems() == []


@pytest.mark.parametrize(
    "uri", ["https://app.example.net:garbage/callback", "https://app.example.net:70000/callback"]
)
def test_a_port_must_be_a_number_in_range(sandbox, uri):
    sandbox.edit(APP, lambda a: a["environments"]["dev"].update(redirectUris=[uri]))
    expect(sandbox, f"dev redirect {uri} is not a valid address")


def test_two_applications_cannot_share_a_redirect(sandbox):
    uri = "https://app.example.com/signin"
    sandbox.edit(APP, lambda a: a["environments"]["dev"].update(redirectUris=[uri]))
    sandbox.add("applications/other-app.json", other_app("other-app", redirectUris=[uri]))
    expect(sandbox, f"dev redirect {uri} is already used by")


@pytest.mark.parametrize("key", ["idac-deploy", "idac-read", "drill-orphan"])
def test_reserved_keys_are_refused(sandbox, key):
    sandbox.add(f"applications/{key}.json", other_app(key))
    expect(sandbox, f'key "{key}" starts with a reserved name')


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("deployObjectId", "71aeccec-4784-4b19-b609-76f825274398"),
        ("clientIds", {"deploy": "647b95a7-c123-42e9-9d2c-626858144e55"}),
        ("clientIds", {"read": "647b95a7-c123-42e9-9d2c-626858144e55"}),
    ],
)
def test_an_identity_belongs_to_one_tenant_only(sandbox, field, value):
    def change(env):
        env[field] = {**env[field], **value} if isinstance(value, dict) else value

    sandbox.edit("environments/test.json", change)
    expect(sandbox, "is already used by dev")


@pytest.mark.parametrize(
    ("created", "template", "reason"),
    [
        ("gallery", None, "a gallery application needs its templateId"),
        (
            "nonGallery",
            "229946b9-a9fb-45b8-9531-efa47453ac9e",
            "templateId is only for gallery applications",
        ),
        (
            "registration",
            "229946b9-a9fb-45b8-9531-efa47453ac9e",
            "templateId is only for gallery applications",
        ),
    ],
)
def test_only_a_gallery_application_names_its_template(sandbox, created, template, reason):
    app = other_app("from-a-template")
    app["createdFrom"] = created
    if template:
        app["templateId"] = template
    sandbox.add("applications/from-a-template.json", app)
    expect(sandbox, f"applications/from-a-template.json: {reason}")


@pytest.mark.parametrize("created", ["gallery", "nonGallery"])
def test_a_template_application_sets_redirects_only_for_saml(sandbox, created):
    app = other_app("from-a-template", redirectUris=["https://app.example.com/signin"])
    app["createdFrom"] = created
    if created == "gallery":
        app["templateId"] = "229946b9-a9fb-45b8-9531-efa47453ac9e"
    sandbox.add("applications/from-a-template.json", app)
    expect(sandbox, "redirectUris on an application from a template is only for SAML sign-in")


def test_applications_from_templates_are_accepted(sandbox):
    gallery = {**other_app("from-the-gallery"), "createdFrom": "gallery"}
    gallery["templateId"] = "229946b9-a9fb-45b8-9531-efa47453ac9e"
    sandbox.add("applications/from-the-gallery.json", gallery)
    sandbox.add(
        "applications/not-in-the-gallery.json",
        {**other_app("not-in-the-gallery"), "createdFrom": "nonGallery"},
    )
    assert sandbox.problems() == []


# What each template sets, which Terraform sends back rather than clear it

TEMPLATES = "terraform/modules/application/templates.json"
CUSTOM = "8adf8e6e-67b2-4cf2-a259-e3dc5476c621"


def test_a_gallery_template_must_be_recorded_before_it_is_used(sandbox):
    gallery = {**other_app("from-the-gallery"), "createdFrom": "gallery"}
    gallery["templateId"] = "00000000-0000-0000-0000-00000000aaaa"
    sandbox.add("applications/from-the-gallery.json", gallery)
    expect(
        sandbox,
        "applications/from-the-gallery.json: what template "
        f"00000000-0000-0000-0000-00000000aaaa sets is not recorded in {TEMPLATES}",
    )


def test_the_non_gallery_template_must_be_recorded(sandbox):
    sandbox.edit(TEMPLATES, lambda t: t["templates"].pop(CUSTOM))
    expect(sandbox, f"applications/service-desk-scim.json: what template {CUSTOM} sets")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda t: t["templates"][CUSTOM].pop("enterpriseTags"), "'enterpriseTags' is a required"),
        (
            lambda t: t["templates"][CUSTOM].update(enterpriseTags=["HideApp"]),
            "enterpriseTags: ['HideApp'] does not contain",
        ),
        (
            lambda t: t["templates"][CUSTOM].update(homePageUrl="http://example.com/"),
            "homePageUrl: 'http://example.com/' does not match",
        ),
        (
            lambda t: t["templates"][CUSTOM].update(requestedAccessTokenVersion=3),
            "requestedAccessTokenVersion: 3 is not one of",
        ),
        (lambda t: t["templates"].update(abc={}), "templates: 'abc' does not match"),
    ],
)
def test_the_recorded_template_settings_are_checked(sandbox, change, reason):
    sandbox.edit(TEMPLATES, change)
    expect(sandbox, f"{TEMPLATES}: ")
    expect(sandbox, reason)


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
    wanted = [
        request("User.Read.All"),
        request("User.Read", "delegated"),
        request("openid", "delegated"),
    ]
    sandbox.edit(APP, lambda a: a.update(graphPermissions=wanted))
    assert sandbox.problems() == []


def test_a_permission_asked_for_twice_is_refused(sandbox):
    wanted = [request("User.Read.All"), request("user.read.all")]
    sandbox.edit(APP, lambda a: a.update(graphPermissions=wanted))
    expect(sandbox, "permission user.read.all (application) is asked for twice")


def test_a_permission_must_be_written_as_microsoft_writes_it(sandbox):
    # The allowlist ignores case, as Graph does, but Terraform needs Graph's exact name.
    sandbox.edit(APP, lambda a: a.update(graphPermissions=[request("user.read.all")]))
    expect(sandbox, "permission user.read.all (application) has no ID recorded")


def test_a_permission_needs_graphs_id_recorded(sandbox):
    extra = {"value": "Calendars.Read", "type": "delegated", "tier": "standard"}
    sandbox.edit(ALLOWLIST, lambda a: a["permissions"].append(extra))
    sandbox.edit(APP, lambda a: a.update(graphPermissions=[request("Calendars.Read", "delegated")]))
    expect(sandbox, "permission Calendars.Read (delegated) has no ID recorded")


@pytest.mark.parametrize("value", ["not-an-id", "DF021288-BDEF-4463-88DB-98F22DE89214"])
def test_a_recorded_graph_id_must_be_a_real_id(sandbox, value):
    path = "terraform/modules/application/graph-permissions.json"
    sandbox.edit(path, lambda g: g["permissions"]["User.Read.All"].update(application=value))
    expect(sandbox, f"{path}: permissions/User.Read.All/application")


# Managed identities and per-application checks

IDENTITY = "11111111-2222-3333-4444-555555555555"


def test_two_applications_cannot_trust_one_managed_identity(sandbox):
    for path in (APP, "applications/saml-demo.json"):
        sandbox.edit(path, lambda a: a["environments"]["test"].update(managedIdentity=IDENTITY))
    expect(sandbox, "test trusts the same managed identity as")


def test_a_managed_identity_is_named_by_its_id(sandbox):
    sandbox.edit(APP, lambda a: a["environments"]["dev"].update(managedIdentity="id-service-desk"))
    expect(sandbox, f"{APP}: environments/dev/managedIdentity")


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ("checks/saml-demo/graph-access.py", "is not in checks/service-desk/"),
        ("checks/service-desk/missing.py", "does not exist"),
    ],
)
def test_checks_must_be_the_applications_own_scripts(sandbox, script, reason):
    sandbox.edit(APP, lambda a: a.update(checks=[script]))
    expect(sandbox, f"{script} {reason}")


@pytest.mark.parametrize("script", ["checks/service-desk/../x.py", "/etc/x.py", "checks/x.sh"])
def test_a_check_must_be_a_python_file_in_the_checks_folder(sandbox, script):
    sandbox.edit(APP, lambda a: a.update(checks=[script]))
    expect(sandbox, f"{APP}: checks/0")


# How applications sign people in

SAML = "applications/saml-demo.json"
CERT = {"name": "first", "expires": "2027-06-30", "active": True}


def saml_app(app, **changed):
    app.update({"signOn": {"mode": "saml"}, "signingCertificates": [CERT], **changed})


def saml_app_without_certificates(app):
    """Built here, not taken from the file, which may have none after an undo."""
    saml_app(app)
    del app["signingCertificates"]


def test_a_saml_application_with_its_certificate_and_addresses_is_accepted(sandbox):
    def change(app):
        saml_app(app)
        app["environments"]["dev"] = {
            "entityId": "https://saml.example.com/dev",
            "signOnUrl": "https://saml.example.com/sign-in",
            "redirectUris": ["https://saml.example.com/consume"],
        }

    sandbox.edit(SAML, change)
    assert [p for p in sandbox.problems() if p.startswith(SAML)] == []


@pytest.mark.parametrize(
    ("path", "change", "reason"),
    [
        (
            APP,
            lambda a: a.update(signOn={"mode": "saml"}),
            "SAML sign-in is for an application made from a template",
        ),
        (
            SAML,
            lambda a: a.update(signOn={"mode": "oidc"}),
            "OIDC sign-in is for a registered application",
        ),
        (SAML, lambda a: a.update(roles=["Agent"]), "keeps its template's roles"),
        (SAML, saml_app_without_certificates, "SAML sign-in needs a signing certificate"),
        (
            SAML,
            lambda a: saml_app(a, signingCertificates=[{**CERT, "active": False}]),
            "exactly one signing certificate must be active",
        ),
        (
            SAML,
            lambda a: saml_app(a, signingCertificates=[CERT, {**CERT, "name": "second"}]),
            "exactly one signing certificate must be active",
        ),
        (
            SAML,
            lambda a: saml_app(a, signingCertificates=[CERT, {**CERT, "active": False}]),
            "signing certificate first is listed twice",
        ),
        (
            SAML,
            lambda a: saml_app(a, signingCertificates=[{**CERT, "expires": "2099-01-01"}]),
            "would last more than a year",
        ),
        (
            APP,
            lambda a: a.update(signingCertificates=[CERT]),
            "signingCertificates are only for SAML sign-in",
        ),
        (
            APP,
            lambda a: a["environments"]["dev"].update(entityId="https://x.example.com"),
            "dev entityId is only for SAML sign-in",
        ),
    ],
)
def test_sign_on_rules(sandbox, path, change, reason):
    sandbox.edit(path, change)
    expect(sandbox, reason)


@pytest.mark.parametrize("role", ["Has space", "", "1starts-with-a-digit"])
def test_a_role_is_a_plain_value(sandbox, role):
    sandbox.edit(APP, lambda a: a.update(roles=[role]))
    expect(sandbox, f"{APP}: roles/0")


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


# Provisioning

SCIM = "applications/service-desk-scim.json"


def test_provisioning_needs_an_application_from_the_non_gallery_template(sandbox):
    sandbox.edit(APP, lambda a: a.update(provisioning={"users": {"userName": "[x]"}}))
    expect(sandbox, "provisioning needs an application from the non-gallery template")


def test_provisioning_cannot_be_on_without_mappings(sandbox):
    sandbox.edit(SCIM, lambda a: a.pop("provisioning"))
    expect(sandbox, "dev turns provisioning on, but the file maps nothing")


@pytest.mark.parametrize(
    "field", ["SyncAll", "scope", "deleteThreshold", "groups", "secret", "Oauth2ClientSecret"]
)
def test_a_file_has_nowhere_to_widen_provisioning(sandbox, field):
    # Who is provisioned, the limit on deletions, and the secret are not the file's to set.
    sandbox.edit(SCIM, lambda a: a["provisioning"].update({field: True}))
    expect(sandbox, f"{SCIM}: provisioning: Additional properties are not allowed")


@pytest.mark.parametrize(
    ("users", "reason"),
    [
        ({}, "should be non-empty"),
        ({"userName": ""}, "userName: '' should be"),
        ({"x": 1}, "is not of type"),
    ],
)
def test_mappings_must_be_attributes_and_their_sources(sandbox, users, reason):
    sandbox.edit(SCIM, lambda a: a["provisioning"].update(users=users))
    expect(sandbox, reason)


@pytest.mark.parametrize(
    "endpoint", [True, "http://app.example.com/scim", "https://app.example.com/scim/", "https://"]
)
def test_provisioning_is_turned_on_by_naming_an_https_endpoint(sandbox, endpoint):
    sandbox.edit(SCIM, lambda a: a["environments"]["test"].update(provisioning=endpoint))
    expect(sandbox, f"{SCIM}: environments/test/provisioning:")


def test_two_tenants_cannot_provision_to_one_endpoint(sandbox):
    def change(app):
        dev = app["environments"]["dev"]["provisioning"]
        app["environments"]["prod"]["provisioning"] = dev.upper().replace("HTTPS", "https")

    sandbox.edit(SCIM, change)
    expect(sandbox, "prod provisions to the same endpoint as service-desk-scim in dev")


# Conditional Access

POLICY = "policies/conditional-access/require-mfa.json"
GROUPS = {
    "emergency": "00000000-0000-0000-0000-0000000000e1",
    "pilot": "00000000-0000-0000-0000-0000000000f1",
}
# The accounts policies/what-if.json names. Dev has no synced account, and needs none.
USERS = {
    name: f"00000000-0000-0000-0000-0000000000a{n}"
    for n, name in enumerate(["admin", "emergency", "test1", "test2"])
}


def in_dev(sandbox, state="report-only"):
    """Give Dev its groups and accounts, and the policy a state in Dev."""
    sandbox.edit("environments/dev.json", lambda e: e.update(groups=GROUPS, users=USERS))
    sandbox.edit(POLICY, lambda p: p["environments"].update(dev=state))


def test_a_policy_with_a_tenant_and_its_groups_passes(sandbox):
    in_dev(sandbox)
    assert sandbox.problems() == []


@pytest.mark.parametrize(
    ("excluded", "reason"),
    [
        (["pilot"], f"{POLICY}: must exclude the emergency group"),
        ([], "users/excludeGroups: [] should be non-empty"),
        (None, "'excludeGroups' is a required property"),
    ],
)
def test_a_policy_without_the_emergency_exclusion_fails(sandbox, excluded, reason):
    def change(policy):
        if excluded is None:
            del policy["users"]["excludeGroups"]
        else:
            policy["users"]["excludeGroups"] = excluded

    sandbox.edit(POLICY, change)
    expect(sandbox, reason)


def test_a_policy_cannot_cover_the_emergency_group(sandbox):
    sandbox.edit(
        POLICY, lambda p: p.update(users={"groups": ["emergency"], "excludeGroups": ["emergency"]})
    )
    expect(sandbox, "must not cover the emergency group")


@pytest.mark.parametrize(
    ("users", "reason"),
    [
        ({"all": True, "groups": ["pilot"]}, "is valid under each of"),
        ({}, "is not valid under any of the given schemas"),
        ({"all": False}, "True was expected"),
        ({"all": True, "excludeUsers": ["someone"]}, "Additional properties are not allowed"),
    ],
)
def test_a_policy_covers_one_kind_of_user(sandbox, users, reason):
    sandbox.edit(POLICY, lambda p: p.update(users={**users, "excludeGroups": ["emergency"]}))
    expect(sandbox, reason)


def test_a_role_needs_its_recorded_id(sandbox):
    users = {"roles": ["Global Administrator", "Tenant Owner"], "excludeGroups": ["emergency"]}
    sandbox.edit(POLICY, lambda p: p.update(users=users))
    expect(sandbox, "role Tenant Owner has no ID recorded")


@pytest.mark.parametrize(
    ("applications", "reason"),
    [
        (["all", "service-desk"], '"all" must be the only application named'),
        (["not-made"], "not-made is not an application the pipeline makes"),
        ([], "should be non-empty"),
    ],
)
def test_a_policy_names_applications_the_pipeline_makes(sandbox, applications, reason):
    sandbox.edit(POLICY, lambda p: p.update(applications=applications))
    expect(sandbox, reason)


def test_a_policy_can_name_an_application_the_pipeline_makes(sandbox):
    in_dev(sandbox)
    sandbox.edit(POLICY, lambda p: p.update(applications=["service-desk"]))
    assert sandbox.problems() == []


def test_a_tenant_needs_the_groups_its_policies_name(sandbox):
    sandbox.edit(POLICY, lambda p: p["environments"].update(test="report-only"))
    expect(sandbox, "test has no emergency group in its environment file")


@pytest.mark.parametrize("state", ["enabled", "enabledForReportingButNotEnforced", "", True])
def test_a_state_is_off_report_only_or_on(sandbox, state):
    in_dev(sandbox, state)
    expect(sandbox, f"{POLICY}: environments/dev:")


@pytest.mark.parametrize("grant", ["passwordless", "mfa,block", ""])
def test_a_policy_blocks_or_asks_for_a_known_strength(sandbox, grant):
    sandbox.edit(POLICY, lambda p: p.update(grant=grant))
    expect(sandbox, f"{POLICY}: grant:")


def test_a_policy_key_must_match_its_file_name(sandbox):
    sandbox.edit(POLICY, lambda p: p.update(key="other"))
    expect(sandbox, 'key "other" must match the file name')


def test_two_tenants_cannot_share_a_group(sandbox):
    in_dev(sandbox)
    sandbox.edit(
        "environments/test.json", lambda e: e.update(groups={"emergency": GROUPS["pilot"]})
    )
    expect(sandbox, "groups.emergency is already used by dev groups.pilot")


def test_a_group_is_named_by_its_object_id(sandbox):
    sandbox.edit("environments/dev.json", lambda e: e.update(groups={"emergency": "the group"}))
    expect(sandbox, "environments/dev.json: groups/emergency")


# What If

WHAT_IF = "policies/what-if.json"


def scenario(sandbox, **changed):
    sandbox.edit(WHAT_IF, lambda w: w["scenarios"][0].update(changed))


def test_a_tenant_with_a_policy_records_each_account_its_sign_ins_name(sandbox):
    in_dev(sandbox)
    sandbox.edit("environments/dev.json", lambda e: e["users"].pop("test2"))
    expect(sandbox, "test2 signs in to the Azure portal: dev has no test2 account")


def test_a_tenant_whose_policies_are_off_needs_no_accounts(sandbox):
    sandbox.edit(POLICY, lambda p: p["environments"].update(dev="off"))
    sandbox.edit("environments/dev.json", lambda e: e.update(groups=GROUPS))
    assert sandbox.problems() == []


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"expect": ["not-a-policy"]}, "not-a-policy is not a policy file"),
        ({"application": "not-made"}, "not-made is not an application the pipeline makes"),
        ({"application": "Azure Portal"}, "scenarios/0/application"),
        ({"client": "all"}, "scenarios/0/client"),
        ({"name": "test2 signs in to the Azure portal"}, "appears twice"),
        ({"user": "test1@example.com"}, "scenarios/0/user"),
    ],
)
def test_a_sign_in_names_what_exists(sandbox, changed, reason):
    scenario(sandbox, **changed)
    expect(sandbox, reason)


def test_an_account_is_named_by_its_object_id(sandbox):
    sandbox.edit("environments/dev.json", lambda e: e.update(users={"test1": "test1@example.com"}))
    expect(sandbox, "environments/dev.json: users/test1")


# Access packages

PACKAGES = "governance/access-packages"
CATALOG = "00000000-0000-0000-0000-0000000000c1"


def package(key, **changed):
    """A package Dev has, granting service-desk's Agent role to test1, approved by admin."""
    return {
        "key": key,
        "displayName": "Service desk agent",
        "purpose": "Agents of the sample service desk",
        "roles": [{"application": "service-desk", "role": "Agent"}],
        "requestors": ["test1"],
        "approvers": ["admin"],
        "expiresAfter": "P1D",
        "review": {"every": "week", "reviewers": ["admin"]},
        "environments": ["dev"],
        **changed,
    }


def add_package(sandbox, key="agent", **changed):
    sandbox.edit("environments/dev.json", lambda e: e.update(catalogId=CATALOG))
    sandbox.add(f"{PACKAGES}/{key}.json", package(key, **changed))


def test_a_package_dev_records_everything_for_passes(sandbox):
    add_package(sandbox)
    assert sandbox.problems() == []


def test_two_packages_that_name_each_other_as_incompatible_pass(sandbox):
    add_package(sandbox, incompatibleWith=["administrator"])
    roles = [{"application": "service-desk", "role": "Administrator"}]
    add_package(sandbox, "administrator", roles=roles, incompatibleWith=["agent"])
    assert sandbox.problems() == []


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        (
            {"roles": [{"application": "service-desk", "role": "Owner"}]},
            "service-desk has no Owner role in its file",
        ),
        # service-desk-scim is given its roles when Phase 7's tenant work starts.
        (
            {"roles": [{"application": "service-desk-scim", "role": "Agent"}]},
            "service-desk-scim has no Agent role in its file",
        ),
        (
            {"roles": [{"application": "not-made", "role": "Agent"}]},
            "not-made is not an application the pipeline makes",
        ),
        ({"incompatibleWith": ["agent"]}, "cannot be incompatible with itself"),
        ({"incompatibleWith": ["unknown"]}, "unknown is not an access package file"),
        ({"approvers": ["synced"]}, "dev has no synced account in its environment file"),
        ({"environments": ["dev", "prod"], "requestors": ["test9"]}, "prod has no test9 account"),
    ],
)
def test_package_rules(sandbox, changed, reason):
    add_package(sandbox, **changed)
    expect(sandbox, reason)


def test_a_package_key_must_match_its_file_name(sandbox):
    sandbox.add(f"{PACKAGES}/agent.json", package("other"))
    expect(sandbox, 'key "other" must match the file name')


def test_a_tenant_with_a_package_records_its_catalog(sandbox):
    add_package(sandbox, environments=["dev", "test"])
    expect(sandbox, "test has no catalogId in its environment file")


def test_two_tenants_cannot_share_a_catalog(sandbox):
    add_package(sandbox)
    sandbox.edit("environments/test.json", lambda e: e.update(catalogId=CATALOG))
    expect(sandbox, "catalogId is already used by dev catalogId")


def test_incompatibility_must_be_declared_both_ways(sandbox):
    add_package(sandbox, incompatibleWith=["administrator"])
    add_package(sandbox, "administrator")
    expect(sandbox, "administrator must name agent as incompatible too")


def test_a_package_may_name_a_retiring_application_but_not_a_retired_one(sandbox, monkeypatch):
    monkeypatch.setattr(guardrails, "RETIREMENT_STARTED", True)
    add_package(sandbox)
    sandbox.edit(APP, lambda a: a.update(lifecycle="retiring"))
    # The package closes while its application is retiring.
    assert not [p for p in sandbox.problems() if p.startswith(f"{PACKAGES}/")]
    sandbox.edit(APP, lambda a: a.update(lifecycle="retired"))
    expect(sandbox, f"{PACKAGES}/agent.json: service-desk is retired, so this file goes too")


@pytest.mark.parametrize("field", ["requestors", "approvers", "expiresAfter", "review", "roles"])
def test_a_package_needs_who_requests_who_approves_an_expiry_and_a_review(sandbox, field):
    sandbox.add(f"{PACKAGES}/agent.json", {k: v for k, v in package("agent").items() if k != field})
    expect(sandbox, f"'{field}' is a required property")


@pytest.mark.parametrize("value", ["P0D", "P1W", "P1DT2H", "1 day", "P1000D", ""])
def test_an_expiry_is_days_or_hours(sandbox, value):
    add_package(sandbox, expiresAfter=value)
    expect(sandbox, f"{PACKAGES}/agent.json: expiresAfter:")


@pytest.mark.parametrize("value", ["PT8H", "P365D"])
def test_an_expiry_in_hours_or_days_is_accepted(sandbox, value):
    add_package(sandbox, expiresAfter=value)
    assert sandbox.problems() == []


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"review": {"every": "day", "reviewers": ["admin"]}}, "review/every:"),
        (
            {"review": {"every": "week", "reviewers": []}},
            "review/reviewers: [] should be non-empty",
        ),
        ({"requestors": []}, "requestors: [] should be non-empty"),
        ({"requestors": ["test1@example.com"]}, "requestors/0:"),
        # A package can hold only application roles: no groups, sites, or directory roles.
        ({"roles": [{"group": "pilot", "role": "Member"}]}, "roles/0:"),
        ({"roles": []}, "roles: [] should be non-empty"),
        ({"environments": ["staging"]}, "environments/0:"),
    ],
)
def test_package_schema(sandbox, changed, reason):
    add_package(sandbox, **changed)
    expect(sandbox, f"{PACKAGES}/agent.json: {reason}")


# What the drift scan knows about, and the findings it accepts for a while

DRIFT = "policies/drift.json"
KNOWN = {"type": "application", "id": "00000000-0000-0000-0000-00000000a001", "why": "made by hand"}
EXCEPTION = {
    "environment": "prod",
    "finding": "0123456789ab",
    "reason": "accepted for a while",
    "expires": "2027-01-31",
}


def test_an_object_is_known_once_and_a_finding_excepted_once(sandbox):
    def twice(drift):
        drift["known"]["prod"] += [KNOWN, KNOWN]
        drift["exceptions"] += [EXCEPTION, EXCEPTION]

    sandbox.edit(DRIFT, twice)
    problems = sandbox.problems()
    assert f"{DRIFT}: prod knows {KNOWN['id']} twice" in problems
    assert f"{DRIFT}: prod excepts finding 0123456789ab twice" in problems


@pytest.mark.parametrize(
    ("known", "exception"),
    [
        # A known policy records its state, so that the scan can see it change.
        ({**KNOWN, "type": "conditionalAccessPolicy"}, None),
        # Only a policy has one.
        ({**KNOWN, "state": "enabled"}, None),
        # An exception always ends.
        (None, {k: v for k, v in EXCEPTION.items() if k != "expires"}),
    ],
)
def test_drift_schema(sandbox, known, exception):
    def change(drift):
        drift["known"]["prod"] += [known] if known else []
        drift["exceptions"] += [exception] if exception else []

    sandbox.edit(DRIFT, change)
    expect(sandbox, f"{DRIFT}: {'known/prod/0' if known else 'exceptions/0'}:")


# Phase 9: retiring an application

SCIM = "applications/service-desk-scim.json"


def test_a_lifecycle_other_than_active_waits_for_phase_9(sandbox):
    sandbox.edit(APP, lambda a: a.update(lifecycle="retiring"))
    expect(sandbox, f"{APP}: retiring is not applied until Phase 9's tenant work starts")


@pytest.fixture
def started(monkeypatch):
    monkeypatch.setattr(guardrails, "RETIREMENT_STARTED", True)


def test_linked_applications_share_a_lifecycle(sandbox, started):
    sandbox.edit(SCIM, lambda a: a.update(retireWith="service-desk", lifecycle="retiring"))
    expect(sandbox, f"{SCIM}: retires with service-desk, so its lifecycle must match")
    sandbox.edit(SCIM, lambda a: a.update(retireWith="service-desk-scim"))
    expect(sandbox, f"{SCIM}: retireWith must name another application")


def test_only_one_retirement_is_under_way_at_a_time(sandbox, started):
    for path in (APP, SCIM, "applications/saml-demo.json"):
        sandbox.edit(path, lambda a: a.update(lifecycle="retiring"))
    expect(sandbox, "applications: only one retirement at a time")
    # Linked applications count as one.
    sandbox.edit("applications/saml-demo.json", lambda a: a.update(lifecycle="active"))
    sandbox.edit(SCIM, lambda a: a.update(retireWith="service-desk"))
    assert not [p for p in sandbox.problems() if "one retirement" in p]


RESTORE = {
    "application": "00000000-0000-0000-0000-0000000000a1",
    "servicePrincipal": "00000000-0000-0000-0000-0000000000b1",
}


def restoring(app, lifecycle="active", **more):
    app["lifecycle"] = lifecycle
    for settings in app["environments"].values():
        settings.update(restore=RESTORE, **more)


def test_only_an_active_application_restores_and_never_while_adopting(sandbox, started):
    sandbox.edit(APP, lambda a: restoring(a, "retiring"))
    expect(sandbox, f"{APP}: dev restores it, so it must be active")
    sandbox.edit(APP, lambda a: restoring(a, adoptObjectId=RESTORE["application"]))
    expect(sandbox, f"{APP}: dev cannot both adopt and restore it")


def test_leaving_retired_is_only_by_restoring_and_the_file_stays(sandbox, root, started):
    base, _ = repository.load(root)
    retired = {key: {**app, "lifecycle": "retired"} for key, app in base.applications.items()}
    repo, _ = repository.load(sandbox.root)

    def compared(**base_lifecycles):
        found = {
            key: {**app, "lifecycle": base_lifecycles.get(key.replace("-", "_"), "retired")}
            for key, app in retired.items()
        }
        return [str(p) for p in guardrails.check_history(found, repo)]

    # A plain revert, from retired back to active.
    assert f"{APP}: comes back from retired only by restoring" in " ".join(compared())
    # Restored in every tenant, it may come back.
    for settings in repo.applications["service-desk"]["environments"].values():
        settings["restore"] = RESTORE
    assert not [p for p in compared() if p.startswith(APP)]
    # Straight from active to retired.
    repo.applications["saml-demo"]["lifecycle"] = "retired"
    assert "applications/saml-demo.json: an application is retired only after retiring" in (
        compared(saml_demo="active")
    )
    # Deleting a retired application's file.
    del repo.applications["service-desk-scim"]
    assert (
        "applications/service-desk-scim.json: a retired application's file stays as its record"
        in (compared())
    )


# AI agents, from Phase 10

AGENT = "agents/ai-agent.json"
AGENT_CLIENT = "00000000-0000-0000-0000-0000000000a6"


TOOL_APP = {
    "key": "agent-tool",
    "purpose": "The test tool the AI agent calls",
    "businessOwner": "identity-team",
    "technicalOwner": "identity-team",
    "lifecycle": "active",
    "createdFrom": "registration",
    "applicationRoles": ["Tools.Use"],
    "environments": {"dev": {}, "test": {}, "prod": {}},
}


def add_agent(sandbox, tool=TOOL_APP, **changed):
    """The real agent file, in Dev, once Dev records idac-agent and the tool's application
    exists."""
    sandbox.edit("environments/dev.json", lambda e: e["clientIds"].update(agent=AGENT_CLIENT))
    sandbox.edit(AGENT, lambda a: a.update({"environments": ["dev"], **changed}))
    if tool:
        sandbox.add("applications/agent-tool.json", tool)


def test_an_agent_dev_records_everything_for_passes(sandbox):
    add_agent(sandbox)
    assert sandbox.problems() == []


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"tools": ["tickets.read", "tickets.delete"]}, "tickets.delete is not a tool in"),
        # accounts.read handles confidential data, and the agent is classified internal.
        (
            {"tools": ["accounts.read"]},
            "accounts.read handles confidential data, more than internal",
        ),
        ({"reviewBy": "2027-05-01"}, "reviewBy must be on or before expires"),
        ({"sponsor": "synced"}, "dev has no synced account in its environment file"),
        ({"environments": ["dev", "test"]}, "test records no idac-agent in its environment file"),
        ({"key": "other"}, 'key "other" must match the file name'),
        ({"lifecycle": "retiring"}, "retiring is not applied until Phase 9's tenant work starts"),
    ],
)
def test_agent_rules(sandbox, changed, reason):
    add_agent(sandbox, **changed)
    expect(sandbox, f"{AGENT}: {reason}")


@pytest.mark.parametrize(
    "tool", [None, {k: v for k, v in TOOL_APP.items() if k != "applicationRoles"}]
)
def test_an_agent_in_a_tenant_needs_the_tools_application_and_role(sandbox, tool):
    add_agent(sandbox, tool=tool)
    expect(sandbox, "agent-tool must be an application file with Tools.Use in its applicationRoles")


def test_an_agent_cannot_take_an_applications_key(sandbox):
    agent = repository.load(sandbox.root)[0].agents["ai-agent"]
    sandbox.add("agents/service-desk.json", {**agent, "key": "service-desk"})
    expect(sandbox, "agents/service-desk.json: service-desk is an application's key, or reserved")


@pytest.mark.parametrize("field", ["sponsor", "expires", "reviewBy", "tools", "dataClassification"])
def test_an_agent_needs_a_sponsor_an_expiry_a_review_tools_and_a_classification(sandbox, field):
    sandbox.edit(AGENT, lambda a: a.pop(field))
    expect(sandbox, f"'{field}' is a required property")


@pytest.mark.parametrize("value", ["2027-02-30", "30/04/2027", "2027-4-30", ""])
def test_an_expiry_is_a_real_date(sandbox, value):
    sandbox.edit(AGENT, lambda a: a.update(expires=value))
    expect(sandbox, f"{AGENT}: expires:")


# Roles for applications and agents, from Phase 10


def test_a_registered_api_may_offer_roles_to_applications(sandbox):
    sandbox.edit(APP, lambda a: a.update(applicationRoles=["Tools.Use"]))
    assert sandbox.problems() == []


@pytest.mark.parametrize(
    ("path", "change", "reason"),
    [
        (
            "applications/saml-demo.json",
            {"applicationRoles": ["Tools.Use"]},
            "applicationRoles is only for a registered application",
        ),
        (
            APP,
            {"applicationRoles": ["Agent"]},
            "Agent cannot be in both roles and applicationRoles",
        ),
        (APP, {"applicationRoles": []}, "applicationRoles: [] should be non-empty"),
    ],
)
def test_application_role_rules(sandbox, path, change, reason):
    sandbox.edit(path, lambda a: a.update(change))
    expect(sandbox, f"{path}: {reason}")


def test_an_access_package_cannot_grant_a_role_for_applications(sandbox):
    sandbox.edit(APP, lambda a: a.update(applicationRoles=["Tools.Use"]))
    add_package(sandbox, roles=[{"application": "service-desk", "role": "Tools.Use"}])
    expect(sandbox, "service-desk has no Tools.Use role in its file")
