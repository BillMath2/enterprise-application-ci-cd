"""Check the Entra identity-as-code manifests."""

from __future__ import annotations

import argparse
from pathlib import Path

from entra_iac import (
    app_checks,
    bootstrap,
    drift,
    drift_issues,
    drills,
    guardrails,
    pipeline,
    provisioning,
    repository,
    sample_app,
    signin,
    tenants,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="entra-iac", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository folder")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "validate", help="check every manifest, without a network connection"
    )
    check.add_argument(
        "--base", help="also compare the application files with those at this git commit"
    )
    commands.add_parser("check-tenants", help="check that each domain matches its tenant ID")
    setup = commands.add_parser("bootstrap", help="set up one tenant (administrator only)")
    setup.add_argument("environment", choices=repository.ENVIRONMENTS)
    steps = ("storage", "identities", "github", "app-policy", "sample-app", "provisioning")
    setup.add_argument("step", choices=steps)
    setup.add_argument("--apply", action="store_true", help="make the changes")
    setup.add_argument(
        "--new-secret", action="store_true", help="provisioning only: replace the secret"
    )
    test = commands.add_parser("signin-test", help="used by GitHub to test its own sign-in")
    test.add_argument("environment", choices=repository.ENVIRONMENTS)
    flow = commands.add_parser("pipeline", help="used by GitHub to plan, deploy, and verify")
    flow.add_argument("step", choices=tuple(pipeline.STEPS))
    flow.add_argument("environment", choices=repository.ENVIRONMENTS)
    drill = commands.add_parser("drill", help="used by GitHub to try to break the pipeline in Dev")
    drill.add_argument("name", choices=drills.NAMES)
    checks = commands.add_parser("app-checks", help="used by GitHub to run each app's own checks")
    checks.add_argument("environment", choices=repository.ENVIRONMENTS)
    scan = commands.add_parser("drift", help="used by GitHub to find where a tenant differs")
    scan.add_argument("action", choices=("scan", "issues"))
    scan.add_argument("environment", choices=repository.ENVIRONMENTS)
    args = parser.parse_args(argv)

    repo, problems = repository.load(args.root)
    if args.command in ("validate", "pipeline", "app-checks", "drift"):
        problems += guardrails.check(repo)
    if args.command == "validate" and args.base:
        problems += guardrails.check_history(repository.load_base(args.root, args.base), repo)
    else:
        # Never set up a tenant before confirming it is the right one.
        problems += guardrails.check_environments(repo)
        problems += tenants.check_tenants(repo)

    for problem in problems:
        print(f"FAIL  {problem}")
    if problems:
        print(f"\n{len(problems)} problem(s) found.")
        return 1
    if args.command == "drill":
        return drills.run(args.root, args.name)
    if args.command == "pipeline":
        return pipeline.run(args.root, repo, args.step, args.environment)
    if args.command == "app-checks":
        return app_checks.run(args.root, repo, args.environment)
    if args.command == "drift" and args.action == "issues":
        return drift_issues.run(args.environment)
    if args.command == "drift":
        return drift.run(args.root, repo, args.environment)
    if args.command == "signin-test":
        return signin.run(repo.environments[args.environment])
    if args.command == "bootstrap":
        manifest = repo.environments[args.environment]
        if args.step == "sample-app":
            return sample_app.run(args.root, manifest, args.environment, args.apply)
        if args.step == "provisioning":
            return provisioning.run(manifest, args.environment, args.apply, args.new_secret)
        return bootstrap.run(args.root, manifest, args.environment, args.step, args.apply)
    print(
        f"OK    {len(repo.environments)} environments, {len(repo.applications)} application(s), "
        f"{len(repo.conditional_access)} Conditional Access policies, "
        f"{len(repo.access_packages)} access package(s), "
        f"{len(repo.agents)} agent(s)"
    )
    return 0
