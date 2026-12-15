"""SAML sign-in: which signing certificate is active, and what a SAML application may hold."""

import base64
import types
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


def test_each_active_saml_application_and_its_active_certificate():
    certificates = [
        {"name": "first", "expires": "2027-06-30", "active": True},
        {"name": "second", "expires": "2027-11-30", "active": False},
    ]
    saml_app = {"lifecycle": "active", "signOn": {"mode": "saml"}}
    repo = types.SimpleNamespace(
        applications={
            "saml-demo": {**saml_app, "signingCertificates": certificates},
            "old-saml": {**saml_app, "lifecycle": "retired", "signingCertificates": certificates},
            "service-desk": {"lifecycle": "active", "signOn": {"mode": "oidc"}},
        }
    )
    assert saml.wanted(repo) == WANTED


def test_the_files_each_name_an_active_certificate_they_list(root):
    """Whatever certificates the files list today, so that a rollover or an undo still passes."""
    for key, settings in saml.wanted(repository.load(root)[0]).items():
        assert settings["active"] in settings["expires"], key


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


def three(thumbprint, key="k1"):
    """A certificate's credentials as Entra makes them: the password has the signing key's ID."""
    return {
        "keyCredentials": [
            credential(thumbprint, usage="Sign", keyId=key),
            credential(thumbprint, usage="Verify", keyId=f"{key}-verify"),
        ],
        "passwordCredentials": [credential(thumbprint, keyId=key)],
    }


def test_the_three_credentials_of_each_listed_certificate_are_accepted():
    sp = three(THUMB_A)
    other = three(THUMB_B, key="k2")
    sp["keyCredentials"] += other["keyCredentials"]
    sp["passwordCredentials"] += other["passwordCredentials"]
    assert saml.credential_problems(sp, {"first": THUMB_A, "second": THUMB_B}) == []


@pytest.mark.parametrize(
    "extra",
    [
        {"keyCredentials": [credential(THUMB_B, usage="Verify")]},
        {"passwordCredentials": [{"customKeyIdentifier": None, "displayName": "a secret"}]},
        {"passwordCredentials": [{"customKeyIdentifier": "not base64!"}]},
    ],
)
def test_any_other_credential_is_refused(extra):
    sp = three(THUMB_A)
    for kind, credentials in extra.items():
        sp[kind] += credentials
    assert saml.credential_problems(sp, {"first": THUMB_A}) == [
        "its enterprise application has 1 credential(s) its file does not list"
    ]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda sp: sp["keyCredentials"].pop(0), id="no signing key"),
        pytest.param(lambda sp: sp["keyCredentials"].pop(1), id="no verifying key"),
        pytest.param(lambda sp: sp["passwordCredentials"].clear(), id="no password"),
        pytest.param(
            lambda sp: sp["keyCredentials"].append(credential(THUMB_A, usage="Sign", keyId="k2")),
            id="a second signing key",
        ),
        pytest.param(
            lambda sp: sp["passwordCredentials"][0].update(keyId="k2"),
            id="the password of another key",
        ),
    ],
)
def test_a_certificate_without_exactly_its_three_credentials_is_refused(change):
    sp = three(THUMB_A)
    change(sp)
    assert saml.credential_problems(sp, {"first": THUMB_A}) == [
        "signing certificate first does not have exactly its signing key, verifying key, "
        "and the signing key's password"
    ]


@pytest.mark.parametrize(
    ("today", "warnings", "problems"),
    [
        (date(2027, 4, 1), [], []),
        (date(2027, 5, 1), ["signing certificate first expires in 60 days, within 60"], []),
        (date(2027, 6, 1), ["signing certificate first expires in 29 days, within 30"], []),
        (date(2027, 6, 29), ["signing certificate first expires in 1 days, within 7"], []),
        # It ends at midnight UTC as June 30 begins, so on June 30 it has already expired.
        (date(2027, 6, 30), [], ["its active signing certificate first expired on 2027-06-30"]),
        (date(2027, 7, 1), [], ["its active signing certificate first expired on 2027-06-30"]),
    ],
)
def test_warnings_before_a_certificate_expires(today, warnings, problems):
    found_warnings, found_problems = saml.expiry(WANTED["saml-demo"], today)
    assert [w.split(":")[0] for w in found_warnings] == warnings
    assert found_problems == problems


@pytest.mark.parametrize("today", [date(2027, 6, 30), date(2027, 7, 1)])
def test_an_expired_certificate_that_is_not_active_is_only_a_warning(today):
    settings = {"active": "second", "expires": WANTED["saml-demo"]["expires"]}
    warnings, problems = saml.expiry(settings, today)
    assert problems == []
    assert warnings[0] == "signing certificate first expired on 2027-06-30; remove it"
