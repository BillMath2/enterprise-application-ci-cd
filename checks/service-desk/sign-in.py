"""service-desk's sign-in check: the sample app starts sign-in correctly, and Entra answers only
the app's own reply address. Nobody signs in, so the pipeline can run it in a job that cannot.

1. The app's /login sends a browser to this tenant's own authority, for service-desk, with the
   app's reply address, a code with PKCE, and the answer posted back in a form.
2. Asked not to show a sign-in page, Entra answers that address: it posts "login required" there.
3. Asked the same for a reply address nobody registered, Entra answers nothing there. It shows
   its own error page instead. (Without prompt=none, Entra shows its sign-in page first, and
   refuses a wrong address only after the password.)
"""

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

addresses = json.loads((Path(__file__).parent / "addresses.json").read_text())
environment = os.environ["IDAC_ENVIRONMENT"]
tenant, client = os.environ["IDAC_TENANT_ID"], os.environ["IDAC_CLIENT_ID"]
if environment not in addresses:
    print(f"the sample app has no recorded address in {environment}")
    sys.exit(1)
base = addresses[environment]


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Show the redirect, rather than follow it.


def fetch(url, follow=True):
    """The status, the headers with lower-case names, and the page."""
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirects)
    try:
        with opener.open(url, timeout=60) as response:
            status, headers, body = response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        status, headers, body = error.code, error.headers, error.read()
    return status, {k.lower(): v for k, v in headers.items()}, body.decode("utf-8", "replace")


def answered_at(url):
    """Where Entra posts its answer to a request that may not show a sign-in page, if anywhere."""
    parts = urllib.parse.urlsplit(url)
    silent = urllib.parse.urlencode({**dict(urllib.parse.parse_qsl(parts.query)), "prompt": "none"})
    _, _, page = fetch(parts._replace(query=silent).geturl())
    form = re.search(r'<form[^>]*action="([^"]+)"', page)
    return html.unescape(form.group(1)) if form else None


def fail(reason):
    print(reason)
    sys.exit(1)


TRIES, EVERY = 8, 15  # About two minutes: the app wakes from zero, and Entra catches up.

# 1. The app starts sign-in as it should.
for _ in range(TRIES):
    try:
        status, headers, _ = fetch(f"{base}/login", follow=False)
    except OSError:
        status, headers = 0, {}
    if status == 302:
        break
    time.sleep(EVERY)
if status != 302:
    fail(f"/login answered HTTP {status}, not a redirect to sign in")
start = urllib.parse.urlsplit(headers.get("location", ""))
query = dict(urllib.parse.parse_qsl(start.query))
wanted = {
    "client_id": client,
    "redirect_uri": f"{base}/signin-oidc",
    "response_type": "code",
    "response_mode": "form_post",
    "code_challenge_method": "S256",
}
if (start.netloc, start.path) != ("login.microsoftonline.com", f"/{tenant}/oauth2/v2.0/authorize"):
    fail("/login does not send people to this tenant's own sign-in")
if wrong := sorted(k for k, v in wanted.items() if query.get(k) != v):
    fail(f"/login asks for the wrong {', '.join(wrong)}")
if not (query.get("state") and query.get("nonce") and query.get("code_challenge")):
    fail("/login leaves out its state, nonce, or PKCE challenge")

# 2. Entra answers the app's own reply address. A release may have registered it just now.
for _ in range(TRIES):
    if answered_at(start.geturl()) == f"{base}/signin-oidc":
        break
    time.sleep(EVERY)
else:
    fail("Entra does not answer the app's reply address: is it registered?")

# 3. Entra answers nothing at one nobody registered.
wrong = "https://wrong.invalid/signin-oidc"
forged = urllib.parse.urlencode({**query, "redirect_uri": wrong})
if answered_at(start._replace(query=forged).geturl()) is not None:
    fail("Entra answered a reply address nobody registered")

print("sign-in starts at this tenant with PKCE; Entra answers the app's address and no other")
