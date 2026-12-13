import copy
from datetime import date

import pytest

from entra_iac import plan_rules

DEPLOY = "00000000-0000-0000-0000-0000000000dd"
ITEM = "00000000-0000-0000-0000-000000000001"
TODAY = date(2026, 12, 11)
ADDRESS = 'module.application["service-desk"].azuread_application.this'


def resource(actions, before=None, after=None, **extra):
    return {
        "address": ADDRESS,
        "mode": "managed",
        "type": "azuread_application",
        "change": {"actions": actions, "before": before, "after": after, "after_unknown": {}},
        **extra,
    }


APP = {"display_name": "service-desk", "notes": "idac:service-desk", "password": []}
LIVE = {**APP, "object_id": ITEM, "owners": [DEPLOY]}


@pytest.fixture
def policies():
    return {
        "protected-objects": {"environments": {"dev": []}},
        "approved-removals": {"removals": []},
    }


def check(policies, *resources, existing=()):
    found = plan_rules.changes({"resource_changes": list(resources)})
    return plan_rules.check(found, "dev", "deploy", policies, list(existing), DEPLOY, TODAY)


def test_creating_a_new_application_is_allowed(policies):
    assert check(policies, resource(["create"], after=APP)) == []


@pytest.mark.parametrize(
    "app",
    [
        {"displayName": "renamed", "notes": "idac:service-desk"},
        {"displayName": "service-desk", "notes": None},
    ],
)
def test_an_interrupted_run_is_never_repeated_as_a_duplicate(policies, app):
    (problem,) = check(policies, resource(["create"], after=APP), existing=[app])
    assert "already exists" in problem


@pytest.mark.parametrize("actions", [["delete"], ["delete", "create"], ["create", "delete"]])
def test_an_application_is_never_deleted_even_if_approved(policies, actions):
    policies["approved-removals"]["removals"].append(approval())
    (problem,) = check(policies, resource(actions, before=LIVE, after=APP))
    assert "Retire it" in problem


def approval(**changed):
    return {
        "environment": "dev",
        "stack": "deploy",
        "address": ADDRESS,
        "objectId": ITEM,
        "action": "delete",
        "reason": "Old certificate",
        "expires": "2026-12-31",
        **changed,
    }


@pytest.fixture
def certificate(monkeypatch):
    monkeypatch.setattr(plan_rules, "MANAGED_TYPES", {"certificate"})
    return resource(["delete"], before={"object_id": ITEM}, type="certificate")


def test_an_approved_removal_is_allowed(policies, certificate):
    policies["approved-removals"]["removals"] = [approval()]
    assert check(policies, certificate) == []


@pytest.mark.parametrize(
    "changed",
    [
        {"environment": "prod"},
        {"stack": "policy"},
        {"address": "other"},
        {"objectId": DEPLOY},
        {"action": "replace"},
        {"expires": "2026-12-10"},
    ],
)
def test_approval_must_match_exactly(policies, certificate, changed):
    policies["approved-removals"]["removals"] = [approval(**changed)]
    (problem,) = check(policies, certificate)
    assert "not approved" in problem


def test_protected_objects_are_refused(policies):
    policies["protected-objects"]["environments"]["dev"] = [{"type": "application", "id": ITEM}]
    (problem,) = check(policies, resource(["update"], before=LIVE, after=APP))
    assert "protected" in problem


@pytest.mark.parametrize("kind", ["azuread_application_password", "azuread_user", "azuread_group"])
def test_unexpected_resource_types_are_refused(policies, kind):
    (problem,) = check(policies, resource(["create"], after=APP, type=kind))
    assert "does not manage" in problem


def test_passwords_are_refused(policies):
    (problem,) = check(policies, resource(["create"], after={**APP, "password": [{}]}))
    assert "password" in problem


def adopt(before):
    item = resource(["no-op"], before=before, after=LIVE)
    item["change"]["importing"] = {"id": f"/applications/{ITEM}"}
    return item


def test_our_own_orphan_can_be_adopted(policies):
    assert check(policies, adopt(LIVE)) == []


@pytest.mark.parametrize("wrong", [{"notes": "idac:other"}, {"notes": None}, {"owners": ["x"]}])
def test_somebody_elses_application_cannot_be_adopted(policies, wrong):
    (problem,) = check(policies, adopt({**LIVE, **wrong}))
    assert "to adopt has a different" in problem


def test_digest_changes_with_any_value_but_not_with_order():
    one, two = resource(["create"], after=APP), resource(["create"], after=APP, address="b")
    digest = plan_rules.digest(plan_rules.changes({"resource_changes": [one, two]}))
    assert digest == plan_rules.digest(plan_rules.changes({"resource_changes": [two, one]}))
    other = copy.deepcopy(two)
    other["change"]["after"]["notes"] = "changed"
    assert digest != plan_rules.digest(plan_rules.changes({"resource_changes": [one, other]}))


def test_summary_names_fields_but_never_values():
    (change,) = plan_rules.changes(
        {"resource_changes": [resource(["update"], LIVE, {**LIVE, "notes": "private value"})]}
    )
    assert plan_rules.summary(change) == f"update {ADDRESS} (notes)"


# Enterprise applications, and applications made from templates

SP_ADDRESS = 'module.application["service-desk"].azuread_service_principal.this'
SP = {"client_id": "c1", "app_role_assignment_required": True, "owners": [DEPLOY]}
HALF_MADE = {"displayName": "TERRAFORM_INSTANTIATE_0b4e", "notes": None}


def enterprise(actions, before=None, after=None):
    return resource(
        actions, before=before, after=after, address=SP_ADDRESS, type="azuread_service_principal"
    )


def test_an_enterprise_application_can_be_made_and_is_never_a_duplicate(policies):
    # Entra allows one enterprise application per application, so there is nothing to compare.
    existing = [{"displayName": "service-desk", "notes": "idac:service-desk"}, HALF_MADE]
    assert check(policies, enterprise(["create"], after=SP), existing=existing) == []


def test_an_enterprise_application_is_never_deleted(policies):
    (problem,) = check(policies, enterprise(["delete"], before={**SP, "object_id": ITEM}))
    assert "Retire it" in problem


def test_a_half_made_application_from_a_template_stops_every_new_application(policies):
    (problem,) = check(policies, resource(["create"], after=APP), existing=[HALF_MADE])
    assert "half-made application from a template, TERRAFORM_INSTANTIATE_0b4e" in problem


def test_a_real_duplicate_is_named_before_a_half_made_application(policies):
    existing = [HALF_MADE, {"displayName": "renamed", "notes": "idac:service-desk"}]
    (problem,) = check(policies, resource(["create"], after=APP), existing=existing)
    assert "already exists" in problem


TRUST_TYPE = "azuread_application_federated_identity_credential"
TRUST = f'module.application["service-desk"].{TRUST_TYPE}.managed_identity[0]'


def trust(actions):
    before = {"credential_id": ITEM, "subject": DEPLOY}
    return {**resource(actions, before=before), "address": TRUST, "type": TRUST_TYPE}


def test_a_trust_can_be_made(policies):
    made = {**resource(["create"], after={"subject": DEPLOY}), "address": TRUST, "type": TRUST_TYPE}
    assert check(policies, made) == []


def test_removing_a_trust_must_be_approved_by_its_credential_id(policies):
    (problem,) = check(policies, trust(["delete"]))
    assert "delete was not approved in advance" in problem
    policies["approved-removals"]["removals"] = [approval(address=TRUST)]
    assert check(policies, trust(["delete"])) == []


CERT_TYPE = "azuread_service_principal_token_signing_certificate"
CERT = f'module.application["saml-demo"].{CERT_TYPE}.this["2026-12"]'


def test_removing_a_signing_certificate_must_be_approved_by_its_key_id(policies):
    removed = {
        **resource(["delete"], before={"key_id": ITEM, "thumbprint": "AB"}),
        "address": CERT,
        "type": CERT_TYPE,
    }
    (problem,) = check(policies, removed)
    assert "delete was not approved in advance" in problem
    policies["approved-removals"]["removals"] = [approval(address=CERT)]
    assert check(policies, removed) == []
