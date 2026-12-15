"""SAML sign-in: which signing certificate is active, and what a SAML application may hold."""

import base64
from datetime import date

import pytest

from entra_iac import repository, saml

THUMB_A, THUMB_B = "E5DC449E44BB" + "0" * 28, "C64B090C0000" + "1" * 28
WANTED = {
    "saml-demo": {
        "active": "first",
        "expires": {"first": date(2027, 6, 30), "second": date(2027, 11, 30)},
    }
}
SP = "00000000-0000-0000-0000-0000000000b1"


def test_the_files_saml_applications_and_their_active_certificates(root):
    repo = repository.load(root)[0]
    assert saml.wanted(repo) == {
        "saml-demo": {
            "active": "2026-12-b",
            "expires": {"2026-12": date(2027, 12, 1), "2026-12-b": date(2027, 12, 14)},
        }
    }


def outputs(**certificates):
    return {"saml-demo": {"service_principal_object_id": SP, "signing_certificates": certificates}}


@pytest.mark.parametrize(
    ("made", "current", "pending"),
    [
        # Made in this release: named, because it has no thumbprint yet.
        ({}, None, [{"key": "saml-demo", "activate": "first"}]),
        # Made, but another is active.
        (
            {"first": THUMB_A, "second": THUMB_B},
            THUMB_B,
            [{"key": "saml-demo", "activate": "first"}],
        ),
        # Made and active, whatever case Entra writes the thumbprint in.
        ({"first": THUMB_A}, THUMB_A.lower(), []),
    ],
)
def test_the_active_certificate_is_set_until_it_is_the_one_the_file_marks(made, current, pending):
    assert saml.pending(WANTED, outputs(**made), {"saml-demo": current}) == pending


def credential(thumbprint, **extra):
    identifier = base64.b64encode(bytes.fromhex(thumbprint)).decode()
    return {"customKeyIdentifier": identifier, **extra}


def test_the_three_credentials_of_a_listed_certificate_are_accepted():
    sp = {
        "keyCredentials": [credential(THUMB_A, usage="Sign"), credential(THUMB_A, usage="Verify")],
        "passwordCredentials": [credential(THUMB_A)],
    }
    assert saml.credential_problems(sp, {THUMB_A}) == []


@pytest.mark.parametrize(
    "extra",
    [
        {"keyCredentials": [credential(THUMB_B, usage="Verify")]},
        {"passwordCredentials": [{"customKeyIdentifier": None, "displayName": "a secret"}]},
        {"passwordCredentials": [{"customKeyIdentifier": "not base64!"}]},
    ],
)
def test_any_other_credential_is_refused(extra):
    sp = {"keyCredentials": [credential(THUMB_A, usage="Sign")], "passwordCredentials": [], **extra}
    sp["keyCredentials"] = [credential(THUMB_A, usage="Sign"), *extra.get("keyCredentials", [])]
    assert saml.credential_problems(sp, {THUMB_A}) == [
        "its enterprise application has 1 credential(s) its file does not list"
    ]


@pytest.mark.parametrize(
    ("today", "warnings", "problems"),
    [
        (date(2027, 4, 1), [], []),
        (date(2027, 5, 1), ["signing certificate first expires in 60 days, within 60"], []),
        (date(2027, 6, 1), ["signing certificate first expires in 29 days, within 30"], []),
        (date(2027, 6, 25), ["signing certificate first expires in 5 days, within 7"], []),
        (date(2027, 7, 1), [], ["its active signing certificate first expired on 2027-06-30"]),
    ],
)
def test_warnings_before_a_certificate_expires(today, warnings, problems):
    found_warnings, found_problems = saml.expiry(WANTED["saml-demo"], today)
    assert [w.split(":")[0] for w in found_warnings] == warnings
    assert found_problems == problems


def test_an_expired_certificate_that_is_not_active_is_only_a_warning():
    settings = {"active": "second", "expires": WANTED["saml-demo"]["expires"]}
    warnings, problems = saml.expiry(settings, date(2027, 7, 1))
    assert problems == []
    assert warnings[0] == "signing certificate first expired on 2027-06-30; remove it"
