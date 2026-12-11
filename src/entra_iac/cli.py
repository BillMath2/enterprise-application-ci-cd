"""Check the Entra identity-as-code manifests."""

from __future__ import annotations

import argparse
from pathlib import Path

from entra_iac import guardrails, repository, tenants


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="entra-iac", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository folder")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="check every manifest, without a network connection")
    commands.add_parser("check-tenants", help="check that each domain matches its tenant ID")
    args = parser.parse_args(argv)

    repo, problems = repository.load(args.root)
    if args.command == "validate":
        problems += guardrails.check(repo)
    else:
        problems += guardrails.check_environments(repo)
        problems += tenants.check_tenants(repo)

    for problem in problems:
        print(f"FAIL  {problem}")
    if problems:
        print(f"\n{len(problems)} problem(s) found.")
        return 1
    print(f"OK    {len(repo.environments)} environments, {len(repo.applications)} application(s)")
    return 0
