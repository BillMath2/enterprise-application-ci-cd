"""saml-demo's sign-in check: the sample app's SAML page starts a sign-in for saml-demo, and trusts
the certificate Entra signs saml-demo's answers with. Nobody signs in, so the pipeline can run it
in a job that cannot.

1. saml-demo's sign-on address, the page's /saml/login, sends a browser to this tenant's SAML
   sign-in. Its request names saml-demo's identifier and reply address, as saml-demo's file lists
   them, and asks for the answer to be posted back.
2. The page trusts the certificate that Entra's published metadata for saml-demo names: the one
   Entra signs with. So after a certificate switch, a page that does not trust the new certificate
   yet stops the release in this tenant, before the next one.

Unlike service-desk's check, this one cannot watch Entra refuse a wrong reply address. Entra
checks that address only after a password, and it answers a request that must not show a sign-in
page with "nobody is signed in" before it looks at anything else. Verify already compares the
addresses Entra holds with saml-demo's file, and signing in stays a test by hand.
"""

import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
NS = {
    "samlp": PROTOCOL,
    "saml": "urn:oasis:names:tc:SAML:2.0:assertion",
    "md": "urn:oasis:names:tc:SAML:2.0:metadata",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
}
POST = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
TRIES, EVERY = 8, 15  # About two minutes: the app wakes from zero, and Entra catches up.

root = Path(__file__).parents[2]
manifest = json.loads((root / "applications" / "saml-demo.json").read_text())
environment = os.environ["IDAC_ENVIRONMENT"]
tenant, client = os.environ["IDAC_TENANT_ID"], os.environ["IDAC_CLIENT_ID"]
settings = manifest["environments"].get(environment, {})
identifier, sign_on = settings.get("entityId"), settings.get("signOnUrl")
replies = settings.get("redirectUris", [])
if not (identifier and sign_on and len(replies) == 1):
    print(f"saml-demo's file gives {environment} no identifier, sign-on address, or reply address")
    sys.exit(1)
reply = replies[0]
signs_in_at = f"https://login.microsoftonline.com/{tenant}/saml2"


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Show the redirect, rather than follow it.


def fetch(url, follow=True):
    """The status, the headers with lower-case names, and the body."""
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirects)
    try:
        with opener.open(url, timeout=60) as response:
            status, headers, body = response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        status, headers, body = error.code, error.headers, error.read()
    return status, {k.lower(): v for k, v in headers.items()}, body


def fail(reason):
    print(reason)
    sys.exit(1)


def signing_certificates():
    """The thumbprints of the certificates Entra's metadata for saml-demo names for signing."""
    url = (
        f"https://login.microsoftonline.com/{tenant}/federationmetadata/2007-06/"
        f"federationmetadata.xml?appid={client}"
    )
    try:
        status, _, body = fetch(url)
        metadata = ET.fromstring(body) if status == 200 else None  # noqa: S314 - Entra's own, over HTTPS
    except (OSError, ET.ParseError):
        return set()
    if metadata is None:
        return set()
    path = "md:IDPSSODescriptor/md:KeyDescriptor[@use='signing']//ds:X509Certificate"
    return {
        hashlib.sha1(base64.b64decode("".join(c.text.split())), usedforsecurity=False)
        .hexdigest()
        .upper()
        for c in metadata.findall(path, NS)
        if c.text
    }


def trusted_by_page():
    """The thumbprints the page says it trusts, at its /saml page."""
    address = urllib.parse.urlsplit(sign_on)._replace(path="/saml", query="").geturl()
    try:
        status, _, body = fetch(address)
        return set(json.loads(body).get("trusts", [])) if status == 200 else set()
    except (OSError, ValueError, AttributeError):
        return set()


# 1. The sign-on address starts a sign-in for saml-demo, as its file describes.
for _ in range(TRIES):
    try:
        status, headers, _ = fetch(sign_on, follow=False)
    except OSError:
        status, headers = 0, {}
    if status == 302:
        break
    time.sleep(EVERY)
if status != 302:
    fail(f"the sign-on address answered HTTP {status}, not a redirect to sign in")
start = urllib.parse.urlsplit(headers.get("location", ""))
if f"{start.scheme}://{start.netloc}{start.path}" != signs_in_at:
    fail("the sign-on address does not send people to this tenant's SAML sign-in")
sent = dict(urllib.parse.parse_qsl(start.query)).get("SAMLRequest", "")
try:
    request = ET.fromstring(zlib.decompress(base64.b64decode(sent), -15))  # noqa: S314 - the page's own
except (ValueError, zlib.error, ET.ParseError):
    fail("the sign-on address sends no SAML request that can be read")
if request.tag != f"{{{PROTOCOL}}}AuthnRequest":
    fail("the sign-on address sends something other than a SAML sign-in request")
wanted = {
    "identifier": (request.findtext("saml:Issuer", namespaces=NS), identifier),
    "reply address": (request.get("AssertionConsumerServiceURL"), reply),
    "destination": (request.get("Destination"), signs_in_at),
    "binding": (request.get("ProtocolBinding"), POST),
}
if wrong := sorted(name for name, (found, expected) in wanted.items() if found != expected):
    fail(f"the SAML request has the wrong {', '.join(wrong)}")

# 2. The page trusts the certificate Entra signs with. A switch may have happened just now.
for _ in range(TRIES):
    signing, trusted = signing_certificates(), trusted_by_page()
    if signing and signing <= trusted:
        break
    time.sleep(EVERY)
else:
    if not signing:
        fail("Entra's metadata for saml-demo names no signing certificate")
    fail(
        "the SAML page does not trust the certificate Entra signs with: run "
        f"entra-iac bootstrap {environment} sample-app"
    )

print(
    "the SAML page starts sign-in with saml-demo's identifier and reply address, and trusts the "
    f"certificate Entra signs with ({len(trusted)} trusted)"
)
