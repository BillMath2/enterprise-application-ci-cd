"""saml-demo's own small SAML page, in the sample app: a test fixture, not part of the pipeline.

Microsoft's SAML Toolkit website, which the plan named as saml-demo's service, was stopped on
December 14, 2026, so the sample app plays that part. It is a SAML service that does only what
the tests need:

- A sign-in starts here. The browser goes to this tenant's SAML sign-in with a request that names
  saml-demo's identifier and this page's reply address.
- Entra's answer comes back to the reply address, posted by the browser. The page accepts it only
  if a certificate it trusts signed the assertion, and the assertion is for this tenant, this
  page, this sign-in, and now. Who signed in is read only from what Entra signed.

The page trusts the certificates its settings name, by thumbprint, as a service trusts the
certificates uploaded to it. "entra-iac bootstrap <environment> sample-app" sets them to
saml-demo's own, so in a rollover the page trusts the new certificate before Entra signs with it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import secrets
import urllib.parse
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from xml.sax.saxutils import escape, quoteattr

from cryptography import x509
from lxml import etree
from signxml import SignatureConfiguration, XMLVerifier
from signxml.algorithms import DigestAlgorithm, SignatureMethod
from signxml.exceptions import InvalidCertificate, InvalidDigest, SignXMLException

PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
ASSERTION = "urn:oasis:names:tc:SAML:2.0:assertion"
NS = {"samlp": PROTOCOL, "saml": ASSERTION, "ds": "http://www.w3.org/2000/09/xmldsig#"}
SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
POST = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
# How far the page's clock and Entra's may differ. Entra adds no allowance of its own.
SKEW = timedelta(minutes=3)
# What Entra signs, and how, unless someone changes saml-demo's settings: the assertion, with
# RSA-SHA256. Anything else is refused, SHA-1 included.
SIGNED = SignatureConfiguration(
    location=f"./{{{ASSERTION}}}Assertion/",
    signature_methods=frozenset({SignatureMethod.RSA_SHA256}),
    digest_algorithms=frozenset({DigestAlgorithm.SHA256}),
)
THUMBPRINT = re.compile(r"^[0-9A-F]{40}$")


class Refused(Exception):
    """Why the page refused Entra's answer, in words that are safe to show."""


def thumbprint(der: bytes) -> str:
    """A certificate's thumbprint, as Entra shows it: the SHA-1 of the certificate, in hex."""
    return hashlib.sha1(der, usedforsecurity=False).hexdigest().upper()


def thumbprints(setting: str) -> frozenset[str]:
    """The thumbprints in the page's setting, which lists them separated by commas."""
    found = {part.strip().upper() for part in setting.split(",")}
    return frozenset(t for t in found if THUMBPRINT.match(t))


def parse(data: bytes) -> etree._Element:
    """Entra's answer as XML. Nothing in it is fetched or expanded, and a DTD is refused."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(data, parser=parser)
    except etree.XMLSyntaxError:
        raise Refused("the answer is not XML") from None
    info = etree.ElementTree(root).docinfo
    if info.internalDTD is not None or info.externalDTD is not None:
        raise Refused("the answer declares a DTD")
    return root


def text(element: etree._Element, path: str) -> str | None:
    found = element.find(path, NS)
    return found.text.strip() if found is not None and found.text else None


def instant(value: str | None) -> datetime:
    """A SAML time, which Entra writes in UTC, such as 2026-12-14T20:01:02.123Z."""
    found = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", value or "")
    if found is None:
        raise Refused("the assertion has a time the page cannot read")
    return datetime.strptime(found.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)


@dataclass(frozen=True)
class Page:
    tenant: str
    identifier: str  # saml-demo's identifier: this page's address, /saml
    reply: str  # Where Entra posts its answer: /saml/acs
    trusted: frozenset[str]  # The thumbprints of the certificates the page trusts

    @property
    def signs_in_at(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant}/saml2"

    @property
    def issuer(self) -> str:
        return f"https://sts.windows.net/{self.tenant}/"

    def start(self) -> tuple[str, str]:
        """A new sign-in request: its ID, which Entra's answer must name, and where to send the
        browser. The request travels in the address, compressed, as SAML's redirect binding says.
        """
        request_id = f"id{secrets.token_hex(16)}"  # Entra refuses an ID that starts with a digit.
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        request = (
            f'<samlp:AuthnRequest xmlns:samlp="{PROTOCOL}" xmlns:saml="{ASSERTION}" '
            f'ID="{request_id}" Version="2.0" IssueInstant="{now}" '
            f"Destination={quoteattr(self.signs_in_at)} "
            f'AssertionConsumerServiceURL={quoteattr(self.reply)} ProtocolBinding="{POST}">'
            f"<saml:Issuer>{escape(self.identifier)}</saml:Issuer></samlp:AuthnRequest>"
        )
        deflate = zlib.compressobj(wbits=-15)  # Raw DEFLATE, with no header, as SAML expects.
        data = deflate.compress(request.encode()) + deflate.flush()
        query = urllib.parse.urlencode({"SAMLRequest": base64.b64encode(data).decode()})
        return request_id, f"{self.signs_in_at}?{query}"

    def accept(self, answer: str, request_id: str, now: datetime | None = None) -> dict:
        """Who signed in, if Entra's answer is one the page accepts. Raises Refused if not."""
        now = now or datetime.now(UTC)
        try:
            data = base64.b64decode(answer, validate=True)
        except (binascii.Error, ValueError):
            raise Refused("the answer is not a SAML response") from None
        response = parse(data)
        if response.tag != f"{{{PROTOCOL}}}Response":
            raise Refused("the answer is not a SAML response")
        status = response.find("samlp:Status/samlp:StatusCode", NS)
        if status is None or status.get("Value") != SUCCESS:
            # Entra's message holds trace IDs too, so show only its code, such as AADSTS50105.
            code = re.search(r"AADSTS\d+", text(response, "samlp:Status/samlp:StatusMessage") or "")
            raise Refused("Entra refused the sign-in" + (f" ({code.group()})" if code else ""))
        if response.get("InResponseTo") != request_id:
            raise Refused("the answer is not for the sign-in started here")
        if response.get("Destination") not in (None, self.reply):
            raise Refused("the answer was meant for another address")
        assertions = response.findall("saml:Assertion", NS)
        if len(assertions) != 1 or response.find("saml:EncryptedAssertion", NS) is not None:
            raise Refused("the answer must hold exactly one assertion, not encrypted")
        assertion, signed_with = self.signed(data, assertions[0])
        return self.confirmed(assertion, request_id, now) | {"signedWith": signed_with}

    def signed(self, data: bytes, assertion: etree._Element) -> tuple[etree._Element, str]:
        """The assertion as Entra signed it, and the thumbprint of the certificate that signed it.

        The answer carries its certificate. The page uses it only if its thumbprint is one the
        page trusts, and then checks the signature with it.
        """
        path = "ds:Signature/ds:KeyInfo/ds:X509Data/ds:X509Certificate"
        for element in assertion.findall(path, NS):
            try:
                der = base64.b64decode("".join((element.text or "").split()), validate=True)
            except (binascii.Error, ValueError):
                continue
            if (found := thumbprint(der)) not in self.trusted:
                continue
            try:
                certificate = x509.load_der_x509_certificate(der)
                result = XMLVerifier().verify(data, x509_cert=certificate, expect_config=SIGNED)
            except InvalidCertificate:
                raise Refused(f"certificate {found} has expired, or is not valid yet") from None
            except InvalidDigest:
                raise Refused("the assertion was changed after it was signed") from None
            except (SignXMLException, etree.LxmlError, ValueError):
                raise Refused(
                    "the signature does not hold, or is not one the page accepts"
                ) from None
            signed = result.signed_xml
            # The signature must cover this assertion, not one hidden elsewhere in the answer.
            if (
                signed is None
                or signed.tag != f"{{{ASSERTION}}}Assertion"
                or signed.get("ID") != assertion.get("ID")
            ):
                raise Refused("the signature does not cover the answer's assertion")
            return signed, found
        raise Refused("the assertion is not signed with a certificate the page trusts")

    def confirmed(self, assertion: etree._Element, request_id: str, now: datetime) -> dict:
        """The signed assertion's checks, and then who signed in. Only what was signed is read."""
        if text(assertion, "saml:Issuer") != self.issuer:
            raise Refused("the assertion was issued by another tenant")
        conditions = assertion.find("saml:Conditions", NS)
        if conditions is None:
            raise Refused("the assertion has no conditions")
        if now + SKEW < instant(conditions.get("NotBefore")):
            raise Refused("the assertion is not valid yet")
        if now - SKEW >= instant(conditions.get("NotOnOrAfter")):
            raise Refused("the assertion has expired")
        # Every audience restriction must name this page. Entra sends one.
        restrictions = conditions.findall("saml:AudienceRestriction", NS)
        if not restrictions or any(
            self.identifier not in [a.text for a in r.findall("saml:Audience", NS)]
            for r in restrictions
        ):
            raise Refused("the assertion is for another application")
        path = f"saml:Subject/saml:SubjectConfirmation[@Method='{BEARER}']/"
        confirmations = assertion.findall(path + "saml:SubjectConfirmationData", NS)
        if len(confirmations) != 1:
            raise Refused("the assertion must have exactly one bearer confirmation")
        confirmation = confirmations[0]
        if confirmation.get("InResponseTo") != request_id:
            raise Refused("the assertion is not for the sign-in started here")
        if confirmation.get("Recipient") != self.reply:
            raise Refused("the assertion was meant for another address")
        if now - SKEW >= instant(confirmation.get("NotOnOrAfter")):
            raise Refused("the assertion has expired")
        attributes = {
            attribute.get("Name", ""): [
                v.text or "" for v in attribute.findall("saml:AttributeValue", NS)
            ]
            for attribute in assertion.findall("saml:AttributeStatement/saml:Attribute", NS)
        }
        return {
            "nameId": text(assertion, "saml:Subject/saml:NameID"),
            "attributes": attributes,
            "issuer": self.issuer,
            "audience": self.identifier,
        }
