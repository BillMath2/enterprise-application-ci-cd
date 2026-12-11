"""Try to break the pipeline in Dev, and pass only if every attempt is refused.

Each drill uses the real identities and the real tenant, but none of them deploys anything.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from datetime import timedelta
from pathlib import Path

from entra_iac import pipeline, plan_rules, repository, signin
from entra_iac.pipeline import Job, PipelineError

ORPHAN = "drill-orphan"
GRAPH = "https://graph.microsoft.com/v1.0"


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
    ]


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


def orphan_drills(root: Path, env: Mapping[str, str], item: str) -> list[bool]:
    manifest = root / "applications" / f"{ORPHAN}.json"

    def write(dev: dict) -> None:
        body = {
            "key": ORPHAN,
            "purpose": "Drill for an interrupted run",
            "businessOwner": "identity-team",
            "technicalOwner": "identity-team",
            "lifecycle": "active",
            "createdFrom": "registration",
            "environments": {"dev": dev, "test": {}, "prod": {}},
        }
        manifest.write_text(json.dumps(body), encoding="utf-8")

    def plan() -> list[dict]:
        worker = job(root, "read", env)
        found = worker.make_plan()
        worker.refuse_unsafe(found)
        return found

    def adopted() -> None:
        found = plan()
        if [plan_rules.action(c) for c in found] != ["adopt"]:
            raise PipelineError(
                f"expected one adoption, got {[plan_rules.summary(c) for c in found]}"
            )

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
        return [refused, recovered]
    finally:
        manifest.unlink(missing_ok=True)


def remove_orphan(root: Path, env: Mapping[str, str], item: str) -> None:
    worker = job(root, "deploy", env)
    status, _ = signin.call("DELETE", f"{GRAPH}/applications/{item}", worker.token(signin.GRAPH))
    if status not in (204, 404):
        raise PipelineError(f"could not remove the stand-in application (HTTP {status})")
    print("Removed the stand-in application")


def run(root: Path, name: str, env: Mapping[str, str] = os.environ) -> int:
    try:
        if name == "read":
            results = read_drills(root, env)
        elif name == "deploy":
            results = deploy_drills(root, env)
        elif name == "orphan-create":
            pipeline.write_output(env, {"orphan": create_orphan(root, env)})
            return 0
        elif name == "orphan-check":
            results = orphan_drills(root, env, env["ORPHAN_ID"])
        else:
            remove_orphan(root, env, env["ORPHAN_ID"])
            return 0
    except (PipelineError, RuntimeError, OSError) as error:
        print(f"STOPPED  {error}")
        return 1
    print(f"\n{sum(results)} of {len(results)} drills passed")
    return 0 if all(results) else 1


NAMES = ("read", "deploy", "orphan-create", "orphan-check", "orphan-remove")
