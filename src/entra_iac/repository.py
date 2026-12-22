"""Load the manifests and check each one against its schema."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ENVIRONMENTS = ("dev", "test", "prod")
# drift is from Phase 8: the objects its scan knows about, and the findings it accepts.
# agent-tools is from Phase 10: what the test tool offers an agent.
POLICIES = (
    "agent-tools",
    "approved-removals",
    "drift",
    "permission-allowlist",
    "protected-objects",
    "what-if",
)
# What each of Microsoft's templates sets. Terraform reads it too.
TEMPLATES = "terraform/modules/application/templates.json"
# Microsoft's template for any application that is not in the gallery, named "Custom".
NON_GALLERY = "8adf8e6e-67b2-4cf2-a259-e3dc5476c621"
# Microsoft Graph's IDs for each permission an application may ask for. Terraform reads it too.
GRAPH_PERMISSIONS = "terraform/modules/application/graph-permissions.json"
# One file for each Conditional Access policy.
CONDITIONAL_ACCESS = "policies/conditional-access"
# The template ID of each directory role a policy may name. Terraform reads it too.
DIRECTORY_ROLES = "terraform/modules/conditional-access/directory-roles.json"
# Each pipeline identity's Graph permissions. The bootstrap's Terraform, the drift scan, and the
# dependency report for a retiring application read it.
IDENTITY_PERMISSIONS = "bootstrap/terraform/permissions.json"
# One file for each access package, from Phase 7. The jobs that deploy today's changes do not
# read them yet.
ACCESS_PACKAGES = "governance/access-packages"
# One file for each AI agent, from Phase 10. The jobs that deploy today's changes do not read them
# yet.
AGENTS = "agents"


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


@dataclass
class Repository:
    """Manifests that passed their schema, keyed by file name without .json."""

    environments: dict[str, dict] = field(default_factory=dict)
    applications: dict[str, dict] = field(default_factory=dict)
    policies: dict[str, dict] = field(default_factory=dict)
    # Keyed by template ID.
    templates: dict[str, dict] = field(default_factory=dict)
    # Keyed by permission name, then "application" or "delegated".
    graph_permissions: dict[str, dict] = field(default_factory=dict)
    conditional_access: dict[str, dict] = field(default_factory=dict)
    # Keyed by role name.
    directory_roles: dict[str, str] = field(default_factory=dict)
    access_packages: dict[str, dict] = field(default_factory=dict)
    agents: dict[str, dict] = field(default_factory=dict)
    # The folder it was read from, so that scripts the manifests name can be found.
    root: Path | None = None


def load_base(root: Path, ref: str) -> dict[str, dict]:
    """The application files as they are at a git commit, such as main's, keyed by file name."""
    from entra_iac.bootstrap import Shell  # Only CI compares, so only it needs git.

    shell, found = Shell(), {}
    listing = shell.ok("git", "ls-tree", "--name-only", ref, "applications/", cwd=root)
    for path in listing.splitlines():
        if path.endswith(".json"):
            text = shell.ok("git", "show", f"{ref}:{path}", cwd=root)
            found[Path(path).stem] = json.loads(text)
    return found


def identity_permissions(root: Path) -> dict:
    return json.loads((root / IDENTITY_PERMISSIONS).read_text(encoding="utf-8"))


def reads_audit_log(root: Path) -> bool:
    """Only once the permissions file gives idac-read AuditLog.Read.All, from Phase 8."""
    return "AuditLog.Read.All" in identity_permissions(root)["identities"].get("read", [])


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'"{key}" appears twice')
        result[key] = value
    return result


def _read(path: Path, schema: Path, label: str) -> tuple[dict | None, list[Problem]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys)
    except (OSError, ValueError) as error:
        return None, [Problem(label, f"cannot be read: {error}")]
    validator = Draft202012Validator(
        json.loads(schema.read_text(encoding="utf-8")), format_checker=FormatChecker()
    )
    problems = [
        Problem(label, f"{'/'.join(map(str, e.absolute_path)) or 'file'}: {e.message}")
        for e in sorted(validator.iter_errors(data), key=lambda e: list(map(str, e.absolute_path)))
    ]
    return (None if problems else data), problems


def load(root: Path) -> tuple[Repository, list[Problem]]:
    repository, problems = Repository(root=root), []
    schemas = root / "schemas"

    for folder, schema, target in (
        ("environments", "environment", repository.environments),
        ("applications", "application", repository.applications),
        (CONDITIONAL_ACCESS, "conditional-access", repository.conditional_access),
        (ACCESS_PACKAGES, "access-package", repository.access_packages),
        (AGENTS, "agent", repository.agents),
    ):
        for path in sorted((root / folder).glob("*")):
            label = f"{folder}/{path.name}"
            if path.suffix != ".json":
                problems.append(Problem(label, "only .json files belong here"))
                continue
            data, found = _read(path, schemas / f"{schema}.schema.json", label)
            problems += found
            if data is not None:
                target[path.stem] = data

    for name in POLICIES:
        path = root / "policies" / f"{name}.json"
        data, found = _read(path, schemas / f"{name}.schema.json", f"policies/{name}.json")
        problems += found
        if data is not None:
            repository.policies[name] = data

    data, found = _read(root / TEMPLATES, schemas / "templates.schema.json", TEMPLATES)
    problems += found
    if data is not None:
        repository.templates = data["templates"]

    schema = schemas / "graph-permissions.schema.json"
    data, found = _read(root / GRAPH_PERMISSIONS, schema, GRAPH_PERMISSIONS)
    problems += found
    if data is not None:
        repository.graph_permissions = data["permissions"]

    schema = schemas / "directory-roles.schema.json"
    data, found = _read(root / DIRECTORY_ROLES, schema, DIRECTORY_ROLES)
    problems += found
    if data is not None:
        repository.directory_roles = data["roles"]

    return repository, problems
