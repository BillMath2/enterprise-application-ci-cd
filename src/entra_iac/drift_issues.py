"""Phase 8: one GitHub issue for each drift finding. GitHub runs this after each scan, in a job
that can write issues but cannot sign in to a tenant.

An issue opens when a scan first finds a difference, and closes when a scan that read that part
in full no longer finds it, or when policies/drift.json accepts it for a while. An incomplete or
stopped scan gets an issue of its own, which closes after the next complete scan, and the job
fails, so that GitHub reports the run as failed. Issues are public, so they hold only what the
scan published: keys, fields, permissions, IDs, and account names such as test1.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping

from entra_iac import signin

API = "https://api.github.com"
LABEL = {"name": "drift", "color": "b60205", "description": "Found by the drift scan"}
# Each issue's last line says what it is about: a finding's ID and its part, or "incomplete".
MARK = re.compile(r"<!-- drift:(dev|test|prod):([0-9a-z-]+):([a-z-]*) -->")
PAGE = 100

Ask = Callable[..., tuple[int, object]]


class IssueError(RuntimeError):
    """GitHub refused something. The text is printed, so it must be safe to publish."""


def github(env: Mapping[str, str]) -> Ask:
    """Requests to this repository on GitHub, with the job's own token."""
    token, repository = env["GITHUB_TOKEN"], env["GITHUB_REPOSITORY"]

    def ask(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode()
        headers = {"Accept": "application/vnd.github+json", "X_GitHub_Api_Version": "2022-11-28"}
        if data is not None:
            headers["Content_Type"] = "application/json"
        url = f"{API}/repos/{repository}/{path}"
        status, answer = signin.call(method, url, token, data, **headers)
        return status, json.loads(answer) if answer else None

    return ask


def need(answer: tuple[int, object], wanted: int, what: str) -> object:
    status, body = answer
    if status != wanted:
        raise IssueError(f"GitHub refused to {what} (HTTP {status})")
    return body


def open_issues(ask: Ask, environment: str) -> dict[str, dict]:
    """This tenant's open drift issues, by what each is about. An issue without the label, which
    anyone could open, is never one of them."""
    found, page = {}, 1
    while True:
        path = f"issues?labels={LABEL['name']}&state=open&per_page={PAGE}&page={page}"
        items = need(ask("GET", path), 200, "list the drift issues")
        for item in items:
            match = MARK.search(item.get("body") or "")
            if "pull_request" not in item and match and match.group(1) == environment:
                found[match.group(2)] = {"number": item["number"], "part": match.group(3)}
        if len(items) < PAGE:
            return found
        page += 1


def create(ask: Ask, title: str, body: str, mark: str) -> None:
    issue = {"title": title[:200], "body": f"{body}\n\n{mark}", "labels": [LABEL["name"]]}
    need(ask("POST", "issues", issue), 201, "open an issue")


def close(ask: Ask, issue: dict, why: str) -> None:
    number = issue["number"]
    need(ask("POST", f"issues/{number}/comments", {"body": why}), 201, "comment on an issue")
    state = {"state": "closed", "state_reason": "completed"}
    need(ask("PATCH", f"issues/{number}", state), 200, "close an issue")


def finding_body(finding: dict, outcome: dict) -> str:
    def plain(text: str) -> str:
        return text.replace("`", "'")

    return "\n".join(
        [
            f"**Severity:** {finding['severity']}",
            f"**Owner:** {finding['owner']}",
            f"**Tenant:** {finding['environment']}",
            f"**What differs:** `{plain(finding['summary'])}`",
            f"**Who made the change:** {plain(finding.get('changedBy') or 'not known')}",
            f"**Found by:** [this scan]({outcome['run']}), in the `{finding['part']}` part",
            f"**Evidence:** `{outcome['evidence']}`, in the tenant's private evidence container",
            f"**Finding:** `{finding['id']}`",
            "",
            "Put it right by releasing the files again, or by removing what was added by hand. "
            "Test and Prod are never put right automatically. Or keep it by changing the files "
            "through a pull request: an object outside the pipeline is recorded as known in "
            "`policies/drift.json`. To accept it for a while, add an exception for this finding "
            "there, with an expiry date.",
            "",
            "This issue closes when a scan no longer finds the difference.",
        ]
    )


def outcome_of(env: Mapping[str, str]) -> dict:
    """What the scan job passed on. A scan that stopped before its report passed on nothing."""

    def unpacked(name: str, empty: object) -> object:
        return json.loads(env.get(name) or "null") or empty

    return {
        "result": env.get("RESULT") or "stopped",
        "scanned": unpacked("SCANNED", []),
        "incomplete": unpacked("INCOMPLETE", {}),
        "findings": unpacked("FINDINGS", []),
        "excepted": unpacked("EXCEPTED", []),
        "evidence": env.get("EVIDENCE") or "",
        "missed": env.get("MISSED") or "",
        "run": env["RUN_URL"],
    }


def sync(ask: Ask, environment: str, outcome: dict) -> list[str]:
    """Open and close this tenant's issues to match the scan. Return what was done."""
    status, _ = ask("GET", f"labels/{LABEL['name']}")
    if status == 404:
        need(ask("POST", "labels", LABEL), 201, "make the drift label")
    elif status != 200:
        raise IssueError(f"GitHub refused to read the drift label (HTTP {status})")
    issues, done = open_issues(ask, environment), []
    findings = {f["id"]: f for f in outcome["findings"]}
    excepted = {f["id"]: f for f in outcome["excepted"]}
    for ref, finding in findings.items():
        if ref not in issues:
            title = f"Drift in {environment}: {finding['severity']}: {finding['summary']}"
            mark = f"<!-- drift:{environment}:{ref}:{finding['part']} -->"
            create(ask, title, finding_body(finding, outcome), mark)
            done.append(f"opened {ref}")
    for ref, issue in sorted(issues.items()):
        if ref in ("incomplete", "missing") or ref in findings:
            continue
        if ref in excepted:
            close(ask, issue, f"Excepted until {excepted[ref]['until']} in `policies/drift.json`.")
            done.append(f"closed {ref}: excepted")
        elif issue["part"] in outcome["scanned"]:
            close(ask, issue, f"[This scan]({outcome['run']}) no longer finds it.")
            done.append(f"closed {ref}: gone")
    complete = outcome["result"] in ("clean", "drift")
    if complete and "incomplete" in issues:
        close(ask, issues["incomplete"], f"[This scan]({outcome['run']}) read everything.")
        done.append("closed incomplete")
    if not complete and "incomplete" not in issues:
        parts = outcome["incomplete"]
        body = (
            "\n".join(f"- `{name}`: {why}" for name, why in parts.items())
            if parts
            else "The scan stopped before it saved a report."
        )
        body += (
            f"\n\nSee [the run]({outcome['run']}). Until a scan reads everything, "
            f"{environment} is not known to be as the files say. This issue closes then."
        )
        mark = f"<!-- drift:{environment}:incomplete: -->"
        create(ask, f"Drift scan in {environment} is incomplete", body, mark)
        done.append("opened incomplete")
    if outcome["missed"] and "missing" not in issues:
        body = (
            f"The scheduled scan before [this one]({outcome['run']}) ran at {outcome['missed']}, "
            "more than a day earlier, so changes in between could have gone unreported. Check "
            "that the Drift scan workflow is still turned on, then close this issue."
        )
        mark = f"<!-- drift:{environment}:missing: -->"
        create(ask, f"Drift scans in {environment} were missing", body, mark)
        done.append("opened missing")
    return done


def run(environment: str, env: Mapping[str, str] = os.environ) -> int:
    outcome = outcome_of(env)
    try:
        done = sync(github(env), environment, outcome)
    except (IssueError, OSError, ValueError) as error:
        print(f"STOPPED  {error}")
        return 1
    for line in done or ["no issue to open or close"]:
        print(f"  {line}")
    if outcome["result"] not in ("clean", "drift"):
        print(f"STOPPED  the scan of {environment} is {outcome['result']}")
        return 1
    return 0
