"""Run each application's own checks. GitHub runs this in a job that cannot sign in to any tenant.

A check is a Python script in checks/<key>/ that its application's file lists. It passes by
exiting with 0 within LIMIT seconds. It is given the tenant and the application's IDs, and it
runs with Python's standard library only, so it reaches the application from outside, as a
browser would. Logs are public, so only its result and one short line of what it printed are
shown.

Checks are trusted repository scripts, not sandboxed programs: they can read the runner's files
and use the network. What keeps them from a tenant is that this job has no credentials and
cannot ask GitHub for a token.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from entra_iac.repository import Repository

LIMIT = 300  # Seconds for one script: a cold start plus Entra catching up on a new grant.
LONGEST_LINE = 200
# Only what Python itself needs to start. Nothing else from this job reaches a script.
PASSED_ON = ("PATH", "SYSTEMROOT")


def last_line(text: str) -> str:
    """The last line a script printed, cut to a fixed length and without control characters."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    line = "".join(c for c in (lines[-1] if lines else "") if c.isprintable())
    return line if len(line) <= LONGEST_LINE else line[: LONGEST_LINE - 3] + "..."


def run_check(
    root: Path, script: str, variables: dict[str, str], limit: int = LIMIT
) -> tuple[bool, str]:
    env = {k: v for k in PASSED_ON if (v := os.environ.get(k)) is not None}
    try:
        # -I ignores the environment and the script's folder, -S every installed package.
        done = subprocess.run(  # noqa: S603 - the repository's own scripts, never a shell
            [sys.executable, "-I", "-S", str(root / script)],
            cwd=root,
            env={**env, **variables},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=limit,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"did not finish within {limit} seconds"
    line = last_line(done.stdout) or last_line(done.stderr)
    return done.returncode == 0, line or f"ended with exit code {done.returncode}"


def run(root: Path, repo: Repository, environment: str, env: Mapping[str, str] = os.environ) -> int:
    ids = json.loads(env.get("APPLICATIONS") or "{}")
    tenant = repo.environments[environment]["tenantId"]
    results: list[tuple[str, bool, str]] = []
    for key, app in sorted(repo.applications.items()):
        if app["lifecycle"] != "active":
            continue
        for script in app.get("checks", []):
            label = f"{key}: {script}"
            if key not in ids:
                results.append((label, False, "verify did not pass on its IDs"))
                continue
            variables = {
                "IDAC_ENVIRONMENT": environment,
                "IDAC_TENANT_ID": tenant,
                "IDAC_APPLICATION_ID": ids[key]["application"],
                "IDAC_CLIENT_ID": ids[key]["client"],
                "IDAC_ENTERPRISE_ID": ids[key]["enterprise"],
            }
            results.append((label, *run_check(root, script, variables)))
    if env.get("FAIL_CHECKS") == "true":
        # Started by hand, to show that a failing check stops the release before the next tenant.
        results.append(("drill", False, "this check fails on purpose"))
    lines = [f"{'PASS' if ok else 'FAIL'}  {label}: {line}" for label, ok, line in results]
    for line in lines or ["no application has checks of its own"]:
        print(line)
    if path := env.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as file:
            body = "".join(f"- `{line}`\n" for line in lines) or "- no checks\n"
            file.write(f"### Application checks in {environment}\n\n{body}\n")
    if not all(ok for _, ok, _ in results):
        return 1
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
        file.write("verified=true\n")
    return 0
