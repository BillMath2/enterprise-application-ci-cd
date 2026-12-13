"""service-desk's own check: the sample app may call Microsoft Graph exactly as its grants allow.

The pipeline runs this in a job that cannot sign in to any tenant. It asks the sample app in
this tenant what Graph allowed it to do, and passes only when the answer matches what
applications/service-desk.json asks for. A new grant or revocation can take Entra a few
minutes to reflect in new tokens, and the app wakes from zero on the first call, so it asks
again for a while before it gives up.
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

WAIT = 240  # Seconds, within the pipeline's limit for one check.
EVERY = 15

root = Path(__file__).parents[2]
manifest = json.loads((root / "applications" / "service-desk.json").read_text())
asked = {(p["value"], p["type"]) for p in manifest.get("graphPermissions", [])}
expected = {
    "signIn": "ok",
    "users": "allowed" if ("User.Read.All", "application") in asked else "refused",
    # Nothing asks for a group permission, so this call must always be refused.
    "groups": "allowed" if ("Group.Read.All", "application") in asked else "refused",
}
# Recorded by "entra-iac bootstrap <environment> sample-app" when it sets the app up.
addresses = json.loads((Path(__file__).parent / "addresses.json").read_text())
environment = os.environ["IDAC_ENVIRONMENT"]
if environment not in addresses:
    print(f"the sample app has no recorded address in {environment}")
    sys.exit(1)
url = f"{addresses[environment]}/graph-access"

deadline = time.monotonic() + WAIT
while True:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            answer = json.loads(response.read())
    except (OSError, ValueError) as error:
        answer = {"error": type(error).__name__}
    found = {name: answer.get(name) for name in expected}
    if found == expected:
        print(f"Graph allowed the sample app exactly what it was granted: {found}")
        sys.exit(0)
    if time.monotonic() > deadline:
        print(f"expected {expected}, found {found}")
        sys.exit(1)
    time.sleep(EVERY)
