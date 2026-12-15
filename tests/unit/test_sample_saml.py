"""saml-demo's SAML page in the sample app, against a stand-in for Entra that signs its answers as
Entra does, with certificates made here."""

import base64
import copy
import http.client
import importlib.util
import json
import sys
import threading
import types
import urllib.parse
import zlib
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import XMLSigner
from signxml.algorithms import CanonicalizationMethod, DigestAlgorithm, SignatureMethod

SAMPLE = Path(__file__).parents[2] / "samples" / "service-desk"
TENANT = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
OTHER_TENANT = "221d9498-364a-45f5-9eca-8bb5c5f517c1"
PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
ASSERTION = "urn:oasis:names:tc:SAML:2.0:assertion"
DSIG = "http://www.w3.org/2000/09/xmldsig#"
NS = {"samlp": PROTOCOL, "saml": ASSERTION, "ds": DSIG}
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
AUDIENCE = "saml:Assertion/saml:Conditions/saml:AudienceRestriction/saml:Audience"
CONFIRMATION = "saml:Assertion/saml:Subject/saml:SubjectConfirmation/saml:SubjectConfirmationData"
NAME = "saml:Assertion/saml:Subject/saml:NameID"


def load(file, name):
    spec = importlib.util.spec_from_file_location(name, SAMPLE / file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # A dataclass looks its module up while it is made.
    spec.loader.exec_module(module)
    return module


saml_page = load("saml_page.py", "saml_page")  # The name the app imports it by.


class Certificate:
    """A certificate Entra could sign with, and its key."""

    def __init__(self, name, valid_from=None, days=365):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        start = valid_from or datetime.now(UTC) - timedelta(days=1)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        self.certificate = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(start)
            .not_valid_after(start + timedelta(days=days))
            .sign(self.key, hashes.SHA256())
        )
        der = self.certificate.public_bytes(serialization.Encoding.DER)
        self.thumbprint = saml_page.thumbprint(der)


OLD = Certificate("saml-demo-2026-12")
NEW = Certificate("saml-demo-2027-11")
STRANGER = Certificate("someone-else")
EXPIRED = Certificate("saml-demo-2025-12", datetime.now(UTC) - timedelta(days=60), days=30)
BASE = "https://service-desk.example.test"
PAGE = saml_page.Page(
    TENANT,
    f"{BASE}/saml",
    f"{BASE}/saml/acs",
    frozenset({OLD.thumbprint, NEW.thumbprint, EXPIRED.thumbprint}),
)


class SHA1Signer(XMLSigner):
    def check_deprecated_methods(self):
        """signxml will not sign with SHA-1 unless told to, but someone could set Entra to."""


def stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def entra_answer(request_id, page=PAGE, minutes=0):
    """What Entra posts back for a person who signed in, before it signs it."""
    now = datetime.now(UTC) + timedelta(minutes=minutes)

    def at(later):
        return stamp(now + timedelta(minutes=later))

    issuer = f"https://sts.windows.net/{TENANT}/"
    return f"""<samlp:Response xmlns:samlp="{PROTOCOL}" ID="_r1" Version="2.0"
  IssueInstant="{at(0)}" Destination="{page.reply}" InResponseTo="{request_id}">
  <Issuer xmlns="{ASSERTION}">{issuer}</Issuer>
  <samlp:Status><samlp:StatusCode Value="{SUCCESS}"/></samlp:Status>
  <Assertion xmlns="{ASSERTION}" ID="_a1" IssueInstant="{at(0)}" Version="2.0">
    <Issuer>{issuer}</Issuer>
    <ds:Signature xmlns:ds="{DSIG}" Id="placeholder"/>
    <Subject>
      <NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"
        >test1@example.test</NameID>
      <SubjectConfirmation Method="{BEARER}">
        <SubjectConfirmationData InResponseTo="{request_id}" NotOnOrAfter="{at(5)}"
          Recipient="{page.reply}"/>
      </SubjectConfirmation>
    </Subject>
    <Conditions NotBefore="{at(0)}" NotOnOrAfter="{at(70)}">
      <AudienceRestriction><Audience>{page.identifier}</Audience></AudienceRestriction>
    </Conditions>
    <AttributeStatement>
      <Attribute Name="http://schemas.microsoft.com/identity/claims/displayname">
        <AttributeValue>Test One</AttributeValue>
      </Attribute>
    </AttributeStatement>
  </Assertion>
</samlp:Response>"""


def answer(
    request_id,
    signer=OLD,
    *,
    page=PAGE,
    minutes=0,
    before=None,
    after=None,
    sign=True,
    method=SignatureMethod.RSA_SHA256,
    digest=DigestAlgorithm.SHA256,
):
    """Entra's answer, posted as the browser posts it. "before" changes it before it is signed,
    as Entra might have; "after" changes it after, as someone in between might."""
    response = etree.fromstring(entra_answer(request_id, page, minutes).encode())
    if before:
        before(response)
    assertion = response.find("saml:Assertion", NS)
    if sign:
        kind = SHA1Signer if "SHA1" in method.name else XMLSigner
        signer_ = kind(
            signature_algorithm=method,
            digest_algorithm=digest,
            c14n_algorithm=CanonicalizationMethod.EXCLUSIVE_XML_CANONICALIZATION_1_0,
        )
        signed = signer_.sign(
            assertion, key=signer.key, cert=[signer.certificate], reference_uri="_a1"
        )
        response.replace(assertion, signed)
    else:
        assertion.remove(assertion.find("ds:Signature", NS))
    if after:
        after(response)
    return base64.b64encode(etree.tostring(response)).decode()


def setting(path, value, attribute=None):
    """A change to one element of the answer: its text, or one of its attributes."""

    def change(response):
        element = response if path == "." else response.find(path, NS)
        if attribute:
            element.set(attribute, value)
        else:
            element.text = value

    return change


def test_an_answer_entra_signed_for_this_sign_in_signs_the_person_in():
    person = PAGE.accept(answer("id1"), "id1")
    assert person == {
        "nameId": "test1@example.test",
        "attributes": {"http://schemas.microsoft.com/identity/claims/displayname": ["Test One"]},
        "issuer": f"https://sts.windows.net/{TENANT}/",
        "audience": f"{BASE}/saml",
        "signedWith": OLD.thumbprint,
    }


def test_during_a_rollover_either_trusted_certificate_is_accepted_and_named():
    assert PAGE.accept(answer("id1", NEW), "id1")["signedWith"] == NEW.thumbprint
    assert PAGE.accept(answer("id1", OLD), "id1")["signedWith"] == OLD.thumbprint


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"signer": STRANGER}, "not signed with a certificate the page trusts"),
        ({"sign": False}, "not signed with a certificate the page trusts"),
        ({"signer": EXPIRED}, "has expired, or is not valid yet"),
        ({"after": setting(NAME, "admin@example.test")}, "changed after it was signed"),
        (
            {"method": SignatureMethod.RSA_SHA1, "digest": DigestAlgorithm.SHA1},
            "not one the page accepts",
        ),
        (
            {"before": setting(AUDIENCE, "https://elsewhere.example.test/saml")},
            "for another application",
        ),
        (
            {
                "before": setting(
                    "saml:Assertion/saml:Issuer", f"https://sts.windows.net/{OTHER_TENANT}/"
                )
            },
            "issued by another tenant",
        ),
        (
            {"before": setting(CONFIRMATION, "https://elsewhere.example.test/acs", "Recipient")},
            "meant for another address",
        ),
        (
            {"before": setting(CONFIRMATION, "id2", "InResponseTo")},
            "not for the sign-in started here",
        ),
        ({"after": setting(".", "id2", "InResponseTo")}, "not for the sign-in started here"),
        (
            {"after": setting(".", "https://elsewhere.example.test/acs", "Destination")},
            "meant for another address",
        ),
        ({"minutes": -120}, "has expired"),
        ({"minutes": 30}, "not valid yet"),
    ],
)
def test_an_answer_that_is_not_for_this_page_now_is_refused(kwargs, reason):
    with pytest.raises(saml_page.Refused, match=reason):
        PAGE.accept(answer("id1", **kwargs), "id1")


def test_a_signed_assertion_cannot_vouch_for_a_forged_one():
    """The forged assertion carries the real signature, and the real assertion hides elsewhere in
    the answer: the signature checks out, but it does not cover the assertion the answer gives."""
    response = etree.fromstring(base64.b64decode(answer("id1")))
    real = response.find("saml:Assertion", NS)
    forged = copy.deepcopy(real)
    forged.set("ID", "_forged")
    forged.find("saml:Subject/saml:NameID", NS).text = "admin@example.test"
    forged.remove(forged.find("ds:Signature", NS))
    # Move the signature as the enveloped-signature transform removes it: the text after it stays,
    # so the real assertion still matches its digest.
    signature = real.find("ds:Signature", NS)
    signature.getprevious().tail += signature.tail
    real.remove(signature)
    signature.tail = None
    forged.insert(1, signature)
    response.remove(real)
    etree.SubElement(response, f"{{{PROTOCOL}}}Extensions").append(real)
    response.append(forged)
    with pytest.raises(saml_page.Refused, match="does not cover the answer's assertion"):
        PAGE.accept(base64.b64encode(etree.tostring(response)).decode(), "id1")


def test_an_answer_must_hold_one_plain_assertion():
    def twice(response):
        response.append(copy.deepcopy(response.find("saml:Assertion", NS)))

    with pytest.raises(saml_page.Refused, match="exactly one assertion"):
        PAGE.accept(answer("id1", after=twice), "id1")


def test_entras_refusal_shows_only_its_code():
    refusal = f"""<samlp:Response xmlns:samlp="{PROTOCOL}" ID="_r1" Version="2.0"
      IssueInstant="2026-12-14T20:00:00.000Z" InResponseTo="id1">
      <Issuer xmlns="{ASSERTION}">https://sts.windows.net/{TENANT}/</Issuer>
      <samlp:Status>
        <samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Requester"/>
        <samlp:StatusMessage>AADSTS50105: Your administrator has configured the application
          to block users. Trace ID: 1234 Timestamp: x</samlp:StatusMessage>
      </samlp:Status>
    </samlp:Response>"""
    with pytest.raises(saml_page.Refused, match=r"^Entra refused the sign-in \(AADSTS50105\)$"):
        PAGE.accept(base64.b64encode(refusal.encode()).decode(), "id1")


@pytest.mark.parametrize(
    ("posted", "reason"),
    [
        ("not base64!", "not a SAML response"),
        (base64.b64encode(b"<html/>").decode(), "not a SAML response"),
        (base64.b64encode(b"<unclosed").decode(), "not XML"),
        (
            base64.b64encode(
                b'<!DOCTYPE r [<!ENTITY e "x">]><samlp:Response xmlns:samlp="'
                + PROTOCOL.encode()
                + b'">&e;</samlp:Response>'
            ).decode(),
            "declares a DTD",
        ),
    ],
)
def test_what_is_not_a_saml_answer_is_refused(posted, reason):
    with pytest.raises(saml_page.Refused, match=reason):
        PAGE.accept(posted, "id1")


def test_the_setting_names_thumbprints_and_nothing_else():
    setting_ = f" {OLD.thumbprint.lower()} ,{NEW.thumbprint},(none yet),"
    assert saml_page.thumbprints(setting_) == {OLD.thumbprint, NEW.thumbprint}
    assert saml_page.thumbprints("(none yet)") == frozenset()


# The page in the running app.


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setitem(sys.modules, "msal", types.SimpleNamespace())  # OIDC is not used here.
    monkeypatch.setitem(sys.modules, "saml_page", saml_page)
    monkeypatch.syspath_prepend(str(SAMPLE))  # The app's other files.
    monkeypatch.setenv("IDAC_TENANT_ID", TENANT)
    monkeypatch.setenv("IDAC_SAML_THUMBPRINTS", f"{OLD.thumbprint},{NEW.thumbprint}")
    app = load("app.py", "sample_service_desk_saml")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    base = f"https://127.0.0.1:{port}"
    page = saml_page.Page(TENANT, f"{base}/saml", f"{base}/saml/acs", app.SAML_TRUSTED)
    yield port, page
    httpd.shutdown()


def get(port, path, cookie="", form=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Cookie": cookie} if cookie else {}
    if form is None:
        connection.request("GET", path, headers=headers)
    else:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection.request("POST", path, body=form, headers=headers)
    response = connection.getresponse()
    body = response.read()
    return response.status, dict(response.getheaders()), json.loads(body) if body else {}


def start(port):
    """Start a sign-in, as a browser would: the session cookie, and the request Entra gets."""
    status, headers, _ = get(port, "/saml/login")
    assert status == 302
    location = urllib.parse.urlsplit(headers["Location"])
    sent = dict(urllib.parse.parse_qsl(location.query))["SAMLRequest"]
    request = etree.fromstring(zlib.decompress(base64.b64decode(sent), -15))
    return headers["Set-Cookie"].split(";")[0], location, request


def post(port, cookie, posted):
    return get(port, "/saml/acs", cookie, form=urllib.parse.urlencode({"SAMLResponse": posted}))


def test_sign_in_starts_at_this_tenant_for_saml_demo(server):
    port, page = server
    cookie, location, request = start(port)
    assert (location.netloc, location.path) == ("login.microsoftonline.com", f"/{TENANT}/saml2")
    assert request.tag == f"{{{PROTOCOL}}}AuthnRequest"
    assert request.get("ID")[0].isalpha()  # Entra refuses an ID that starts with a digit.
    assert request.get("Destination") == f"https://login.microsoftonline.com/{TENANT}/saml2"
    assert request.get("AssertionConsumerServiceURL") == page.reply
    assert request.get("ProtocolBinding") == "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
    assert request.findtext("saml:Issuer", namespaces=NS) == page.identifier
    assert cookie.startswith("sid=")  # The session that will hold the request's ID.


def test_a_person_entra_signed_in_sees_who_they_are_and_which_certificate_signed(server):
    port, page = server
    cookie, _, request = start(port)
    status, headers, _ = post(port, cookie, answer(request.get("ID"), NEW, page=page))
    assert (status, headers["Location"]) == (302, "/saml/me")
    status, _, me = get(port, "/saml/me", cookie)
    assert status == 200
    assert me["signedIn"] is True and me["with"] == "SAML"
    assert me["nameId"] == "test1@example.test"
    assert me["signedWith"] == NEW.thumbprint
    # saml-demo is not service-desk: a SAML sign-in opens none of service-desk's pages.
    assert get(port, "/me", cookie)[0] == 302


def test_an_answer_is_accepted_once(server):
    port, page = server
    cookie, _, request = start(port)
    posted = answer(request.get("ID"), page=page)
    assert post(port, cookie, posted)[0] == 302
    status, _, refused = post(port, cookie, posted)
    assert (status, refused) == (400, {"refused": "no SAML sign-in was started here"})


class Clock:
    """The app's clock, which a test moves on."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(server, monkeypatch):
    moving = Clock()
    monkeypatch.setattr(sys.modules["sample_service_desk_saml"], "clock", moving)
    return moving


def test_a_saml_sign_in_must_be_finished_within_ten_minutes(server, clock):
    port, page = server
    app = sys.modules["sample_service_desk_saml"]
    cookie, _, request = start(port)
    clock.now += app.SIGN_IN_TIME + 1
    status, _, refused = post(port, cookie, answer(request.get("ID"), page=page))
    assert (status, refused) == (400, {"refused": "the sign-in took too long: start it again"})
    assert get(port, "/saml/me", cookie)[0] == 302


def test_a_saml_session_lasts_an_hour_from_when_it_starts(server, clock):
    port, page = server
    app = sys.modules["sample_service_desk_saml"]
    cookie, _, request = start(port)
    assert post(port, cookie, answer(request.get("ID"), page=page))[0] == 302
    clock.now += app.SESSION_TIME - 1
    assert get(port, "/saml/me", cookie)[0] == 200
    clock.now += 2
    status, headers, _ = get(port, "/saml/me", cookie)
    assert (status, headers["Location"]) == (302, "/saml/login")


def test_an_answer_nobody_started_is_refused(server):
    port, page = server
    status, _, refused = post(port, "", answer("id1", page=page))
    assert (status, refused) == (400, {"refused": "no SAML sign-in was started here"})


def test_a_refused_answer_signs_nobody_in(server):
    port, page = server
    cookie, _, request = start(port)
    status, _, refused = post(port, cookie, answer(request.get("ID"), STRANGER, page=page))
    assert status == 401
    assert refused == {"refused": "the assertion is not signed with a certificate the page trusts"}
    assert get(port, "/saml/me", cookie)[0] == 302


def test_the_page_says_what_saml_demo_must_list_and_what_it_trusts(server):
    port, page = server
    status, _, settings = get(port, "/saml")
    assert status == 200
    assert settings == {
        "app": "saml-demo's SAML page",
        "identifier": page.identifier,
        "replyAddress": page.reply,
        "signOnAddress": f"https://127.0.0.1:{port}/saml/login",
        "trusts": sorted([OLD.thumbprint, NEW.thumbprint]),
    }
