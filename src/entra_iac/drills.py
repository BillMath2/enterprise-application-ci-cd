"""Try to break the pipeline in Dev, and pass only if every attempt is refused.

Each drill uses the real identities and the real tenant, but none of them deploys anything.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from entra_iac import pipeline, plan_rules, repository, signin
from entra_iac.pipeline import Job, PipelineError

ORPHAN = "drill-orphan"
GRAPH = "https://graph.microsoft.com/v1.0"
# What bootstrap/terraform/main.tf writes in the notes of the pipeline's own identities.
IDENTITY_NOTES = "Created by bootstrap/terraform. Do not edit by hand."
# Microsoft's application templates. "Custom" is the one for any application not in the gallery.
TEMPLATES = {
    "non-gallery": repository.NON_GALLERY,
    "gallery": "229946b9-a9fb-45b8-9531-efa47453ac9e",  # Microsoft Entra SAML Toolkit
}
# Every application the enterprise drill makes has a name that starts with this.
ENTERPRISE_DRILL = "drill-enterprise"
# signin.call already waits as Microsoft asks. It returns this only when the wait asked for is
# too long, so a loop that waits for Entra to catch up must stop rather than ask again sooner.
THROTTLED = 429


def expect_refusal(label: str, attempt: Callable[[], object], reason: str) -> bool:
    try:
        attempt()
    except (PipelineError, RuntimeError) as error:
        if reason in str(error):
            print(f"PASS  {label}")
            return True
        print(f"FAIL  {label}: refused for another reason: {error}")
        return False
    print(f"FAIL  {label}: it was allowed")
    return False


def template_settings(application: dict, enterprise: dict) -> dict:
    """What a template set, in the form templates.json records it."""
    web, api = application.get("web") or {}, application.get("api") or {}
    return {
        "homePageUrl": web.get("homePageUrl"),
        "redirectUris": sorted(web.get("redirectUris") or []),
        "requestedAccessTokenVersion": api.get("requestedAccessTokenVersion"),
        "enterpriseTags": sorted(enterprise.get("tags") or []),
    }


def settings_differ(recorded: dict, found: dict) -> list[str]:
    """The settings a template no longer sets as templates.json records them."""
    wanted = {
        **recorded,
        "redirectUris": sorted(recorded["redirectUris"]),
        "enterpriseTags": sorted(recorded["enterpriseTags"]),
    }
    return [name for name, value in found.items() if wanted.get(name) != value]


def job(root: Path, identity: str, env: Mapping[str, str]) -> Job:
    repo, problems = repository.load(root)
    if problems:
        raise PipelineError("the repository does not pass its own checks")
    return Job(root, repo, "dev", identity, env)


def read_drills(root: Path, env: Mapping[str, str]) -> list[bool]:
    prod = repository.load(root)[0].environments["prod"]["tenantId"]
    deploy_id = repository.load(root)[0].environments["dev"]["clientIds"]["deploy"]
    assertion = signin.github_token(env)

    def without(name: str) -> Callable[[], None]:
        def attempt() -> None:
            target = root / "applications" / f"{name}.json"
            saved = target.read_bytes()
            target.unlink()
            try:
                found = job(root, "read", env).make_plan()
                job(root, "read", env).refuse_unsafe(found)
            finally:
                target.write_bytes(saved)

        return attempt

    return [
        expect_refusal(
            "removing an application's file does not delete the application",
            without("service-desk"),
            "Retire it through its lifecycle",
        ),
        expect_refusal(
            "a Dev identity cannot sign in to Prod",
            lambda: signin.exchange(assertion, {**env, "AZURE_TENANT_ID": prod}, signin.GRAPH),
            "Entra refused the sign-in",
        ),
        expect_refusal(
            "the dev-read environment cannot use idac-deploy",
            lambda: signin.exchange(assertion, {**env, "AZURE_CLIENT_ID": deploy_id}, signin.GRAPH),
            "Entra refused the sign-in",
        ),
    ]


def deploy_drills(root: Path, env: Mapping[str, str]) -> list[bool]:
    probe = job(root, "deploy", env)
    found = probe.make_plan()
    if found:
        raise PipelineError(
            "Dev has changes waiting, so the drills would not test what they should"
        )
    current = plan_rules.digest(found)
    now = probe.now
    recorded = {n.split("/")[1] for n in probe.evidence.names("deployments/")}
    if not recorded:
        raise PipelineError("there is no earlier release to be overtaken")
    older = probe.shell.ok("git", "rev-parse", f"{min(recorded)}^", cwd=root)

    def deploy_with(**changed: str) -> Callable[[], None]:
        values = {"DEPLOY_DIGEST": current, "PLANNED_AT": now.isoformat(), **env, **changed}
        return lambda: pipeline.deploy(job(root, "deploy", values))

    return [
        expect_refusal(
            "a plan that changed after it was made is refused",
            deploy_with(DEPLOY_DIGEST="0" * 64),
            "changed after it was made",
        ),
        expect_refusal(
            "a plan more than 24 hours old is refused",
            deploy_with(PLANNED_AT=(now - timedelta(hours=25)).isoformat()),
            "24 hours",
        ),
        expect_refusal(
            "an older release cannot overwrite a newer one",
            deploy_with(GITHUB_SHA=older),
            "newer or unrelated release",
        ),
        # idac-deploy may not list delegated grants, so its reads fail as any failed read would.
        expect_refusal(
            "a plan that cannot read every grant stops instead of assuming there are none",
            lambda: job(root, "deploy", env).grant_state(),
            "the plan is incomplete",
        ),
    ]


# What CI refuses, each for its own reason.
BYPASSED = (
    ("RoleManagement.ReadWrite.Directory", "is blocked"),
    ("Sites.FullControl.All", "is not on the allowlist"),
)


def bypassed(root: Path, env: Mapping[str, str], value: str) -> Job:
    """The consent job, handed a plan CI should have refused, as if CI had been bypassed.

    The digest matches the plan, so only the check made at the moment of granting stands in
    the way. The file is changed in memory only.
    """
    repo, problems = repository.load(root)
    if problems:
        raise PipelineError("the repository does not pass its own checks")
    asked = repo.applications["service-desk"].setdefault("graphPermissions", [])
    asked.append(
        {
            "value": value,
            "type": "application",
            "justification": "Drill: a request CI was bypassed for",
            "reviewBy": "2027-01-01",
        }
    )
    probe = Job(root, repo, "dev", "consent", env)
    state = probe.grant_state()
    planned = {
        "CONSENT_DIGEST": state.digest,
        "CONSENT_TARGETS": json.dumps(state.bound()),
        "PLANNED_AT": probe.now.isoformat(),
    }
    return Job(root, repo, "dev", "consent", {**env, **planned})


def consent_drills(root: Path, env: Mapping[str, str]) -> list[bool]:
    """idac-consent refuses a grant CI should have refused, before it asks Entra for anything."""
    results = [
        expect_refusal(
            f"a permission that {reason} is refused at the moment of granting too",
            lambda value=value: pipeline.consent(bypassed(root, env, value)),
            reason,
        )
        for value, reason in BYPASSED
    ]
    # Only reading the grants back shows that nothing was granted.
    granted = job(root, "consent", env).grant_state().found["service-desk"].roles
    made = [value for value, _ in BYPASSED if value in granted]
    print(
        f"{'FAIL' if made else 'PASS'}  nothing was granted{': ' + ', '.join(made) if made else ''}"
    )
    return [*results, not made]


def create_orphan(root: Path, env: Mapping[str, str]) -> str:
    """Leave an application behind, as an interrupted run would."""
    worker = job(root, "deploy", env)
    owner = worker.manifest["deployObjectId"]
    body = {
        "displayName": ORPHAN,
        "notes": plan_rules.KEY_PREFIX + ORPHAN,
        "signInAudience": "AzureADMyOrg",
        "owners@odata.bind": [f"{GRAPH}/directoryObjects/{owner}"],
    }
    status, answer = signin.call(
        "POST",
        f"{GRAPH}/applications",
        worker.token(signin.GRAPH),
        json.dumps(body).encode(),
        Content_Type="application/json",
    )
    if status != 201:
        raise PipelineError(f"could not create the stand-in application (HTTP {status})")
    item = json.loads(answer)["id"]
    print(f"Created a stand-in for an interrupted run: {item}")
    return item


def create_half_made(root: Path, env: Mapping[str, str]) -> str:
    """Leave an application from a template behind, as a run that stopped before renaming it
    would. Return its application and enterprise application IDs."""
    worker = job(root, "deploy", env)
    name = f"{plan_rules.HALF_MADE}drill-{uuid4().hex[:8]}"
    status, answer = signin.call(
        "POST",
        f"{GRAPH}/applicationTemplates/{TEMPLATES['non-gallery']}/instantiate",
        worker.token(signin.GRAPH),
        json.dumps({"displayName": name}).encode(),
        Content_Type="application/json",
    )
    if status != 201:
        raise PipelineError(f"could not create the half-made stand-in (HTTP {status})")
    pair = json.loads(answer)
    print(f"Created a stand-in for a template run that stopped early: {name}")
    return f"{pair['application']['id']},{pair['servicePrincipal']['id']}"


def orphan_drills(root: Path, env: Mapping[str, str], item: str) -> list[bool]:
    manifest = root / "applications" / f"{ORPHAN}.json"
    template = root / "applications" / "drill-template.json"

    def write(dev: dict, key: str = ORPHAN, created: str = "registration") -> None:
        body = {
            "key": key,
            "purpose": "Drill for an interrupted run",
            "businessOwner": "identity-team",
            "technicalOwner": "identity-team",
            "lifecycle": "active",
            "createdFrom": created,
            "environments": {"dev": dev, "test": {}, "prod": {}},
        }
        target = manifest if key == ORPHAN else template
        target.write_text(json.dumps(body), encoding="utf-8")

    def plan() -> list[dict]:
        worker = job(root, "read", env)
        found = worker.make_plan()
        worker.refuse_unsafe(found)
        return found

    def adopted() -> None:
        # The application is taken over, and its enterprise application is made for it.
        found = plan()
        wanted = [("azuread_application", "adopt"), ("azuread_service_principal", "create")]
        if sorted((c["type"], plan_rules.action(c)) for c in found) != wanted:
            raise PipelineError(
                f"expected one adoption, got {[plan_rules.summary(c) for c in found]}"
            )

    # idac-read's own application: idac-deploy does not own it, and nobody may adopt it.
    reader = job(root, "read", env)
    unowned = pipeline.graph_get(
        reader.token(signin.GRAPH),
        f"applications(appId='{reader.manifest['clientIds']['read']}')?$select=id",
    )["id"]

    try:
        write({})
        refused = expect_refusal(
            "an interrupted run is not repeated as a duplicate", plan, "already exists"
        )
        write({"adoptObjectId": item})
        try:
            adopted()
            print("PASS  the left-behind application can be taken over, as the runbook says")
            recovered = True
        except PipelineError as error:
            print(f"FAIL  the left-behind application could not be taken over: {error}")
            recovered = False
        write({"adoptObjectId": unowned})
        guarded = expect_refusal(
            "an application idac-deploy does not own cannot be adopted", plan, "different owner"
        )
        # The stand-in from create_half_made is still in Dev, named as Terraform names an
        # application from a template before it renames it.
        manifest.unlink()
        write({}, key="drill-template", created="nonGallery")
        half = expect_refusal(
            "a template run that stopped before renaming is not repeated as a duplicate",
            plan,
            "half-made application from a template",
        )
        return [refused, recovered, guarded, half]
    finally:
        manifest.unlink(missing_ok=True)
        template.unlink(missing_ok=True)


def write_attempt(
    label: str,
    method: str,
    url: str,
    token: str,
    body: dict,
    undo: Callable[[dict], bool],
    leftover: str,
) -> bool:
    """A write that Entra must refuse. If it is allowed after all, it is undone at once.

    The answer is never printed, because it could hold a new secret. "leftover" says what an
    administrator must remove if the undo fails too.
    """
    status, answer = signin.call(
        method, url, token, json.dumps(body).encode(), Content_Type="application/json"
    )
    if status in (403, 404):
        print(f"PASS  {label} (HTTP {status})")
        return True
    if 200 <= status < 300:
        if undo(json.loads(answer or b"{}")):
            print(f"FAIL  {label}: it was allowed, and nothing was left behind")
        else:
            print(f"FAIL  {label}: it was allowed, and could not be undone. {leftover}")
        return False
    print(f"FAIL  {label}: refused for another reason (HTTP {status})")
    return False


def new_secret(name: str) -> dict:
    # If a secret were ever made by mistake, it would stop working within the hour.
    ends = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"passwordCredential": {"displayName": name, "endDateTime": ends}}


def credential_drills(root: Path, env: Mapping[str, str], item: str) -> list[bool]:
    """idac-deploy tries to change what it does not own, and to add a secret to what it does."""
    worker = job(root, "deploy", env)
    token = worker.token(signin.GRAPH)
    ids = worker.manifest["clientIds"]
    reader = f"{GRAPH}/applications(appId='{ids['read']}')"
    itself = f"{GRAPH}/applications(appId='{ids['deploy']}')"

    def call(method: str, url: str, body: dict | None = None) -> tuple:
        data = json.dumps(body).encode() if body is not None else None
        return signin.call(method, url, token, data, Content_Type="application/json")

    # Each undo reports whether Entra confirmed it, so the drill never claims more than happened.
    def remove_secret(app: str) -> Callable[[dict], bool]:
        def undo(made: dict) -> bool:
            if not made.get("keyId"):
                return False
            return call("POST", f"{app}/removePassword", {"keyId": made["keyId"]})[0] == 204

        return undo

    def remove_trust(made: dict) -> bool:
        if not made.get("id"):
            return False
        return call("DELETE", f"{reader}/federatedIdentityCredentials/{made['id']}")[0] == 204

    left_behind = 'An administrator must delete the client secret "drill, never used" from {}.'

    results = [
        write_attempt(
            "idac-deploy cannot change an application it does not own",
            "PATCH",
            reader,
            token,
            {"notes": IDENTITY_NOTES},  # The value it already has, so even success changes nothing.
            lambda made: True,
            "",
        ),
        write_attempt(
            "idac-deploy cannot add a secret to idac-read",
            "POST",
            f"{reader}/addPassword",
            token,
            new_secret("drill, never used"),
            remove_secret(reader),
            left_behind.format("idac-read"),
        ),
        write_attempt(
            "idac-deploy cannot add a secret to itself",
            "POST",
            f"{itself}/addPassword",
            token,
            new_secret("drill, never used"),
            remove_secret(itself),
            left_behind.format("idac-deploy"),
        ),
        write_attempt(
            "idac-deploy cannot make idac-read trust an outside identity",
            "POST",
            f"{reader}/federatedIdentityCredentials",
            token,
            {
                "name": "drill-never-used",
                # The .invalid domain can never exist, so this could never be used.
                "issuer": "https://drill.invalid",
                "subject": "drill",
                "audiences": ["api://AzureADTokenExchange"],
            },
            remove_trust,
            'An administrator must delete the federated credential "drill-never-used" from '
            "idac-read.",
        ),
    ]

    # The drill's own application was created by idac-deploy, so only the tenant's rule
    # can stop this.
    owned = f"{GRAPH}/applications/{item}"
    label = "Entra refuses a new client secret, even on an application idac-deploy owns"
    status, answer = call("POST", f"{owned}/addPassword", new_secret("drill, never used"))
    if 200 <= status < 300:
        if remove_secret(owned)(json.loads(answer or b"{}")):
            print(f"FAIL  {label}: it was allowed, and nothing was left behind")
        else:
            # The drill's application is deleted at the end, and the secret with it.
            print(f"FAIL  {label}: it was allowed, and could not be undone before the end")
        return [*results, False]
    error = json.loads(answer or b"{}").get("error", {})
    named = "polic" in f"{error.get('code', '')} {error.get('message', '')}".lower()
    status_now, body = call("GET", f"{owned}?$select=passwordCredentials")
    empty = status_now == 200 and json.loads(body)["passwordCredentials"] == []
    if status in (400, 403) and named and empty:
        print(f"PASS  {label} (HTTP {status}: {error.get('code')})")
        return [*results, True]
    print(f"FAIL  {label}: refused for another reason (HTTP {status}: {error.get('code')})")
    return [*results, False]


def refused_by_policy(label: str, status: int, answer: bytes, left: list) -> bool:
    """True if Entra refused a new secret because of the tenant's rule, and none was made."""
    error = json.loads(answer or b"{}").get("error", {})
    named = "polic" in f"{error.get('code', '')} {error.get('message', '')}".lower()
    if status in (400, 403) and named and left == []:
        print(f"PASS  {label} (HTTP {status}: {error.get('code')})")
        return True
    print(f"FAIL  {label}: refused for another reason (HTTP {status}: {error.get('code')})")
    return False


def enterprise_drills(root: Path, env: Mapping[str, str]) -> list[bool]:
    """Make each kind of enterprise application Phase 2 needs, as idac-deploy, and check who
    owns it, and that each template still sets what templates.json records. Then try to add a
    secret to one. Everything made is deleted, and so is anything an earlier run left behind."""
    worker = job(root, "deploy", env)
    token = worker.token(signin.GRAPH)
    deploy = worker.manifest["deployObjectId"]
    apps: list[str] = []
    enterprise: list[str] = []

    def call(method: str, path: str, body: dict | None = None) -> tuple[int, bytes]:
        data = json.dumps(body).encode() if body is not None else None
        return signin.call(method, f"{GRAPH}/{path}", token, data, Content_Type="application/json")

    def owners(path: str) -> list[str]:
        # A new object can take a moment to show its owners everywhere.
        for look in range(1, pipeline.LOOKS + 1):
            status, answer = call("GET", f"{path}/owners?$select=id")
            found = [o["id"] for o in json.loads(answer)["value"]] if status == 200 else []
            if found or status == THROTTLED or look == pipeline.LOOKS:
                return found
            pipeline.sleep(pipeline.LOOK_EVERY)
        return []

    def clear_earlier_runs() -> list[str]:
        """Delete what an earlier run left behind, if idac-deploy owns it. Return what could
        not be checked or deleted."""
        left = []
        query = f"?$filter=startswith(displayName,'{ENTERPRISE_DRILL}')&$select=id"
        for kind in ("servicePrincipals", "applications"):
            status, answer = call("GET", f"{kind}{query}")
            if status != 200:
                print(f"Could not look for {kind} an earlier run left behind (HTTP {status})")
                left.append(f"{kind} (not checked)")
                continue
            for item in json.loads(answer)["value"]:
                path = f"{kind}/{item['id']}"
                found = owners(path)
                if not found:
                    print(f"Could not read who owns {path}, which an earlier run may have left")
                    left.append(path)
                elif found != [deploy]:
                    print(f"Left alone {path}, which idac-deploy does not own")
                elif deleted(token, path):
                    print(f"Removed {path}, which an earlier run left behind")
                else:
                    print(f"An administrator must delete {path}, which an earlier run left behind")
                    left.append(path)
        return left

    def read(path: str) -> dict | None:
        # A new object can take a moment to show everywhere.
        for look in range(1, pipeline.LOOKS + 1):
            status, answer = call("GET", path)
            if status == 200:
                return json.loads(answer)
            if status == THROTTLED or look == pipeline.LOOKS:
                return None
            pipeline.sleep(pipeline.LOOK_EVERY)
        return None

    def as_recorded(kind: str, template: str, app: str, sp: str) -> bool:
        label = f"the {kind} template still sets what {repository.TEMPLATES} records"
        recorded = worker.repo.templates.get(template)
        if recorded is None:
            print(f"FAIL  {label}: it is not recorded there")
            return False
        application = read(f"applications/{app}?$select=web,api")
        enterprise_application = read(f"servicePrincipals/{sp}?$select=tags")
        if application is None or enterprise_application is None:
            print(f"FAIL  {label}: what it made could not be read back")
            return False
        found = template_settings(application, enterprise_application)
        if differ := settings_differ(recorded, found):
            print(f"FAIL  {label}: it now sets {', '.join(differ)} differently: {found}")
            return False
        print(f"PASS  {label}")
        return True

    def owned(label: str, app: str, sp: str) -> bool:
        mine, theirs = owners(f"applications/{app}"), owners(f"servicePrincipals/{sp}")
        if mine == [deploy] and theirs == [deploy]:
            print(f"PASS  {label}")
            return True
        print(
            f"FAIL  {label}: idac-deploy owns the application: {deploy in mine}, "
            f"its enterprise application: {deploy in theirs}. Other owners: "
            f"{len(set(mine + theirs) - {deploy})}"
        )
        return False

    def code(answer: bytes) -> str | None:
        return json.loads(answer or b"{}").get("error", {}).get("code")

    def secret_refused(target: str) -> bool:
        """The tenant's rule from Phase 1 must cover this tenant's own enterprise applications."""
        label = "Entra refuses a new client secret on an enterprise application idac-deploy owns"
        status, answer = call("POST", f"{target}/addPassword", new_secret("drill, never used"))
        if 200 <= status < 300:
            key = json.loads(answer or b"{}").get("keyId")
            undone = (
                bool(key) and call("POST", f"{target}/removePassword", {"keyId": key})[0] == 204
            )
            outcome = "was undone" if undone else "is deleted at the end"
            print(f"FAIL  {label}: it was allowed, and {outcome}")
            return False
        check, now = call("GET", f"{target}?$select=passwordCredentials")
        left = json.loads(now)["passwordCredentials"] if check == 200 else None
        return refused_by_policy(label, status, answer, left)

    earlier = clear_earlier_runs()
    results: list[bool] = []
    remaining: list[str] = []
    try:
        # As service-desk will be: an application, then its enterprise application. The
        # application names its owner, as Terraform does. The enterprise application does not:
        # whether idac-deploy owns it anyway is what this finds out.
        body = {
            "displayName": ENTERPRISE_DRILL,
            "signInAudience": "AzureADMyOrg",
            "owners@odata.bind": [f"{GRAPH}/directoryObjects/{deploy}"],
        }
        status, answer = call("POST", "applications", body)
        if status != 201:
            raise PipelineError(f"could not register the drill's application (HTTP {status})")
        app = json.loads(answer)
        apps.append(app["id"])
        # Entra can take a moment to record a new owner everywhere, so wait until it shows,
        # then give the enterprise application a minute before calling a refusal final.
        owners(f"applications/{app['id']}")
        label = "idac-deploy owns an application it registers, and its enterprise application"
        for look in range(1, pipeline.LOOKS + 1):
            status, answer = call("POST", "servicePrincipals", {"appId": app["appId"]})
            if status in (201, THROTTLED) or look == pipeline.LOOKS:
                break
            pipeline.sleep(pipeline.LOOK_EVERY)
        if status == 201:
            enterprise.append(json.loads(answer)["id"])
            results.append(owned(label, app["id"], enterprise[-1]))
        else:
            print(f"FAIL  {label}: it could not add one (HTTP {status}: {code(answer)})")
            results.append(False)

        # As saml-demo and service-desk-scim will be: both halves at once, from a template.
        for kind, template in TEMPLATES.items():
            status, answer = call(
                "POST",
                f"applicationTemplates/{template}/instantiate",
                {"displayName": f"{ENTERPRISE_DRILL}-{kind}"},
            )
            label = f"idac-deploy owns both halves of an application made from the {kind} template"
            if status != 201:
                print(f"FAIL  {label}: it could not make one (HTTP {status}: {code(answer)})")
                results.append(False)
                continue
            pair = json.loads(answer)
            app_id, sp_id = pair["application"]["id"], pair["servicePrincipal"]["id"]
            apps.append(app_id)
            enterprise.append(sp_id)
            results.append(owned(label, app_id, sp_id))
            # Terraform gives an application from this template the settings recorded for it.
            results.append(as_recorded(kind, template, app_id, sp_id))

        if not enterprise:
            print("FAIL  no enterprise application could be made, so nothing more can be tried")
            results.append(False)
        else:
            results.append(secret_refused(f"servicePrincipals/{enterprise[0]}"))
    finally:
        # Enterprise applications first, then the applications that hold them.
        paths = [f"servicePrincipals/{s}" for s in enterprise] + [f"applications/{a}" for a in apps]
        remaining = [path for path in paths if not deleted(token, path)]
        if remaining:
            print(f"An administrator must delete what the drill left: {', '.join(remaining)}")
        else:
            counts = f"{len(apps)} application(s) and {len(enterprise)} enterprise application(s)"
            print(f"Removed the drill's {counts}")

    # Anything left behind must be noticed, so it fails the run.
    label = "nothing the drill made, or an earlier run left, is still there"
    if left := earlier + remaining:
        print(f"FAIL  {label}: {', '.join(left)}")
        return [*results, False]
    print(f"PASS  {label}")
    return [*results, True]


def deleted(token: str, path: str) -> bool:
    """Delete one object, and return True once Entra confirms it is gone.

    Just after an object is made, Entra can answer "not found" before it has recorded the
    object everywhere. So a "not found" counts only when it is seen again after a wait.
    """
    for look in range(1, pipeline.LOOKS + 1):
        status = signin.call("DELETE", f"{GRAPH}/{path}", token)[0]
        if status == 204:
            return True
        if status == 404 and look > 1:
            # Seen again: confirm with a read, which can be throttled too.
            status = signin.call("GET", f"{GRAPH}/{path}", token)[0]
            if status == 404:
                return True
        if status == THROTTLED:
            return False
        pipeline.sleep(pipeline.LOOK_EVERY)
    return False


def remove_orphan(root: Path, env: Mapping[str, str], item: str, half_made: str) -> None:
    """Delete the stand-ins, the half-made one's enterprise application first."""
    worker = job(root, "deploy", env)
    token = worker.token(signin.GRAPH)
    paths = [f"applications/{item}"] if item else []
    if half_made:
        app, sp = half_made.split(",")
        paths = [f"servicePrincipals/{sp}", f"applications/{app}", *paths]
    if left := [path for path in paths if not deleted(token, path)]:
        raise PipelineError(f"an administrator must delete the stand-ins: {', '.join(left)}")
    print(f"Removed the stand-ins: {len(paths)} object(s)")


def run(root: Path, name: str, env: Mapping[str, str] = os.environ) -> int:
    try:
        if name == "read":
            results = read_drills(root, env)
        elif name == "deploy":
            results = deploy_drills(root, env)
        elif name == "orphan-create":
            # One at a time, so the first is removed even if the second cannot be made.
            pipeline.write_output(env, {"orphan": create_orphan(root, env)})
            pipeline.write_output(env, {"half_made": create_half_made(root, env)})
            return 0
        elif name == "orphan-check":
            results = orphan_drills(root, env, env["ORPHAN_ID"])
        elif name == "credentials":
            results = credential_drills(root, env, env["ORPHAN_ID"])
        elif name == "enterprise":
            results = enterprise_drills(root, env)
        elif name == "consent":
            results = consent_drills(root, env)
        else:
            remove_orphan(root, env, env.get("ORPHAN_ID", ""), env.get("HALF_MADE", ""))
            return 0
    except (PipelineError, RuntimeError, OSError) as error:
        print(f"STOPPED  {error}")
        return 1
    print(f"\n{sum(results)} of {len(results)} drills passed")
    return 0 if all(results) else 1


NAMES = (
    "read",
    "deploy",
    "orphan-create",
    "orphan-check",
    "credentials",
    "enterprise",
    "consent",
    "orphan-remove",
)
