"""Rules that a schema cannot express. Each one returns the problems it finds."""

from __future__ import annotations

import re
from datetime import date, timedelta
from urllib.parse import urlsplit

from entra_iac.repository import (
    ACCESS_PACKAGES,
    AGENTS,
    CONDITIONAL_ACCESS,
    DIRECTORY_ROLES,
    ENVIRONMENTS,
    GRAPH_PERMISSIONS,
    NON_GALLERY,
    TEMPLATES,
    Problem,
    Repository,
)
from entra_iac.what_if import CLIENT_ID, present
from entra_iac.what_if import FILE as WHAT_IF

# The ["key"] or [0] part of a Terraform address.
INDEX = re.compile(r'\["(?:[^"\\]|\\.)*"\]|\[\d+\]')

# Removing one of these deletes a whole application or its service principal.
APPLICATION_RESOURCES = (
    "azuread_application",
    "azuread_service_principal",
)
# These share the prefix but are only one part of an application, such as an old certificate.
CHILD_RESOURCES = (
    "azuread_application_app_role",
    "azuread_application_certificate",
    "azuread_application_federated_identity_credential",
    "azuread_application_flexible_federated_identity_credential",
    "azuread_application_identifier_uri",
    "azuread_application_optional_claims",
    "azuread_application_owner",
    "azuread_application_permission_scope",
    "azuread_application_pre_authorized",
    "azuread_application_redirect_uris",
    "azuread_service_principal_certificate",
    "azuread_service_principal_claims_mapping_policy_assignment",
    "azuread_service_principal_token_signing_certificate",
)


def check_environments(repo: Repository) -> list[Problem]:
    problems = []
    for name in ENVIRONMENTS:
        if name not in repo.environments:
            problems.append(Problem(f"environments/{name}.json", "is missing or invalid"))
    for name, env in repo.environments.items():
        path = f"environments/{name}.json"
        if env["environment"] != name:
            problems.append(Problem(path, f'says it is "{env["environment"]}"'))
        if name == "prod" and "initialDomain" in env:
            problems.append(Problem(path, "must not publish Prod's .onmicrosoft.com name"))
    for field in ("tenantId", "customDomain"):
        seen: dict[str, str] = {}
        for name, env in repo.environments.items():
            if env[field] in seen:
                problems.append(
                    Problem(
                        f"environments/{name}.json", f"has the same {field} as {seen[env[field]]}"
                    )
                )
            seen.setdefault(env[field], name)
    # Each identity exists in one tenant only, so its IDs can appear only once.
    ids: dict[str, str] = {}
    for name, env in repo.environments.items():
        fields = {f"clientIds.{k}": v for k, v in env.get("clientIds", {}).items()}
        if "deployObjectId" in env:
            fields["deployObjectId"] = env["deployObjectId"]
        fields.update({f"groups.{k}": v for k, v in env.get("groups", {}).items()})
        if "catalogId" in env:
            fields["catalogId"] = env["catalogId"]
        for field, value in fields.items():
            if value in ids:
                problems.append(
                    Problem(f"environments/{name}.json", f"{field} is already used by {ids[value]}")
                )
            ids.setdefault(value, f"{name} {field}")
    return problems


# Entra limits for redirect addresses: https://learn.microsoft.com/entra/identity-platform/reply-url
LONGEST_REDIRECT = 256
UNSUPPORTED = set("!$'(),;")
LOOPBACK = ("localhost", "127.0.0.1")


def owner(host: str, domains: dict[str, str]) -> str | None:
    """The environment whose domain holds this host. Dev and Test are inside Prod's domain."""
    found = [(len(d), e) for e, d in domains.items() if host == d or host.endswith(f".{d}")]
    return max(found)[1] if found else None


def redirect_uri_problem(uri: str, environment: str, domains: dict[str, str]) -> str | None:
    if "*" in uri:
        return "must not contain a wildcard"
    if not uri.isascii() or any(c.isspace() for c in uri):
        return "must use plain characters, with no spaces"
    if UNSUPPORTED & set(uri):
        return "contains a character Entra does not accept: ! $ ' ( ) , ;"
    if len(uri) > LONGEST_REDIRECT:
        return f"is longer than {LONGEST_REDIRECT} characters"
    try:
        parts = urlsplit(uri)
        host = parts.hostname
        _ = parts.port  # Reading it checks that any port is a number in range.
    except ValueError:
        return "is not a valid address"
    if not host or "<" in uri:
        return "is not a complete address"
    if parts.username or parts.password:
        return "must not contain a username or password"
    if parts.fragment:
        return "must not contain a # fragment"
    if (other := owner(host, domains)) not in (None, environment):
        return f"is in the {other} domain"
    if parts.scheme == "https":
        return None
    if parts.scheme == "http" and host in LOOPBACK and environment == "dev":
        return None
    return "must use https (http is allowed only for localhost or 127.0.0.1 in dev)"


def same_address(uri: str) -> str:
    """One spelling for every way of writing the address Entra would send a sign-in to.

    Scheme and host ignore case, a default port is the same as none, and Entra ignores the
    port of a localhost address. The path and query keep their case, as Entra matches them.
    """
    parts = urlsplit(uri)
    scheme, host, port = parts.scheme.lower(), parts.hostname or "", parts.port
    default = {"https": 443, "http": 80}.get(scheme)
    shown = "" if host in LOOPBACK or port in (None, default) else f":{port}"
    query = f"?{parts.query}" if parts.query else ""
    return f"{scheme}://{host}{shown}{parts.path or '/'}{query}"


# "idac-" names the pipeline's own identities, and the drills use "drill-".
RESERVED_KEYS = ("idac-", "drill-")
# The schema already describes these, but nothing applies them yet. Refuse them until a phase
# does, so that a file never promises what the tenant will not have.
NOT_APPLIED_YET: dict[str, str] = {}
# Phase 9: a lifecycle other than active does something only once Phase 9's tenant work starts,
# which sets this to True. Until then CI refuses one, and the release never looks for a
# retirement.
RETIREMENT_STARTED = False
# Entra refuses a SAML signing certificate that lasts longer than the tenant's rule allows.
LONGEST_CERTIFICATE = timedelta(days=365)


def sign_on_problems(app: dict, today: date) -> list[str]:
    """How an application signs people in: OIDC for a registration, SAML for a template."""
    problems = []
    mode = (app.get("signOn") or {}).get("mode")
    registered = app["createdFrom"] == "registration"
    if mode == "oidc" and not registered:
        problems.append("OIDC sign-in is for a registered application")
    if mode == "saml" and registered:
        problems.append("SAML sign-in is for an application made from a template")
    if "roles" in app and not registered:
        problems.append("an application from a template keeps its template's roles")
    saml_fields = {"entityId", "signOnUrl"}
    if mode != "saml":
        if "signingCertificates" in app:
            problems.append("signingCertificates are only for SAML sign-in")
        for environment, settings in app["environments"].items():
            for field in sorted(saml_fields & set(settings)):
                problems.append(f"{environment} {field} is only for SAML sign-in")
        return problems
    certificates = app.get("signingCertificates", [])
    if not certificates:
        problems.append("SAML sign-in needs a signing certificate")
    if len([c for c in certificates if c["active"]]) != 1 and certificates:
        problems.append("exactly one signing certificate must be active")
    names = [c["name"] for c in certificates]
    for twice in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"signing certificate {twice} is listed twice")
    for certificate in certificates:
        expires = date.fromisoformat(certificate["expires"])
        if expires - today > LONGEST_CERTIFICATE:
            problems.append(
                f"signing certificate {certificate['name']} would last more than a year, "
                "which the tenant's rule refuses"
            )
    return problems


def check_applications(repo: Repository, today: date | None = None) -> list[Problem]:
    today = today or date.today()
    problems = []
    domains = {name: env["customDomain"] for name, env in repo.environments.items()}
    seen: dict[str, str] = {}
    for name, app in repo.applications.items():
        path = f"applications/{name}.json"
        if app["key"] != name:
            problems.append(Problem(path, f'key "{app["key"]}" must match the file name'))
        if app["key"].startswith(RESERVED_KEYS):
            problems.append(Problem(path, f'key "{app["key"]}" starts with a reserved name'))
        for field in sorted(set(NOT_APPLIED_YET) & set(app)):
            problems.append(Problem(path, f"{field} is not applied until {NOT_APPLIED_YET[field]}"))
        # Only a gallery application names its template. A non-gallery one always uses
        # Microsoft's Custom template, and a registration uses none.
        if app["createdFrom"] == "gallery" and "templateId" not in app:
            problems.append(Problem(path, "a gallery application needs its templateId"))
        if app["createdFrom"] != "gallery" and "templateId" in app:
            problems.append(Problem(path, "templateId is only for gallery applications"))
        # Terraform sends the template's own settings, or it would clear them, so it must know them.
        template = {"gallery": app.get("templateId"), "nonGallery": NON_GALLERY}.get(
            app["createdFrom"]
        )
        if template and template not in repo.templates:
            problems.append(
                Problem(path, f"what template {template} sets is not recorded in {TEMPLATES}")
            )
        problems += [Problem(path, reason) for reason in sign_on_problems(app, today)]
        # Phase 10: roles for applications and agents, on an API the pipeline registers.
        if "applicationRoles" in app and app["createdFrom"] != "registration":
            problems.append(Problem(path, "applicationRoles is only for a registered application"))
        if both := sorted(set(app.get("applicationRoles", [])) & set(app.get("roles", []))):
            problems.append(
                Problem(path, f"{', '.join(both)} cannot be in both roles and applicationRoles")
            )
        # An application from a template keeps the template's own sign-in addresses, unless it
        # signs in with SAML: then its file names the service's reply address.
        saml = (app.get("signOn") or {}).get("mode") == "saml"
        if (
            app["createdFrom"] != "registration"
            and not saml
            and any("redirectUris" in settings for settings in app["environments"].values())
        ):
            problems.append(
                Problem(
                    path,
                    "redirectUris on an application from a template is only for SAML sign-in",
                )
            )
        for environment, settings in app["environments"].items():
            for uri in settings.get("redirectUris", []):
                if reason := redirect_uri_problem(uri, environment, domains):
                    problems.append(Problem(path, f"{environment} redirect {uri} {reason}"))
                    continue
                # A sign-in sent to an address another application or tenant also uses
                # could be read there.
                key = same_address(uri)
                if key in seen:
                    problems.append(
                        Problem(
                            path, f"{environment} redirect {uri} is already used by {seen[key]}"
                        )
                    )
                seen.setdefault(key, f"{name} in {environment}")
    return problems


def allowlist_tiers(allowlist: dict) -> tuple[dict[tuple[str, str], str], list[str]]:
    """Each permission's tier, keyed by (lower-case name, type), and any name listed twice.

    Graph treats permission names as case-insensitive, so they are compared that way. The
    consent job uses this too, so a grant is checked again at the moment it is made.
    """
    tiers: dict[tuple[str, str], str] = {}
    twice = []
    for entry in allowlist["permissions"]:
        kinds = ("application", "delegated") if entry["type"] == "any" else (entry["type"],)
        for kind in kinds:
            key = (entry["value"].lower(), kind)
            if key in tiers:
                twice.append(f"{entry['value']} ({kind})")
            tiers[key] = entry["tier"]
    return tiers, twice


def permission_problem(tiers: dict[tuple[str, str], str], value: str, kind: str) -> str | None:
    """Why a permission may not be granted, or None if it may."""
    tier = tiers.get((value.lower(), kind))
    if tier is None:
        return f"permission {value} ({kind}) is not on the allowlist"
    if tier == "blocked":
        return f"permission {value} ({kind}) is blocked"
    return None


def check_permissions(repo: Repository) -> list[Problem]:
    """Anything blocked, or not on the list at all, is refused."""
    allowlist = repo.policies.get("permission-allowlist")
    if allowlist is None:
        return []  # The unreadable file is already reported.
    tiers, twice = allowlist_tiers(allowlist)
    problems = [
        Problem("policies/permission-allowlist.json", f"{t} is listed twice") for t in twice
    ]
    for name, app in repo.applications.items():
        path, seen = f"applications/{name}.json", set()
        for request in app.get("graphPermissions", []):
            value, kind = request["value"], request["type"]
            if reason := permission_problem(tiers, value, kind):
                problems.append(Problem(path, reason))
                continue
            if (value.lower(), kind) in seen:
                problems.append(Problem(path, f"permission {value} ({kind}) is asked for twice"))
            seen.add((value.lower(), kind))
            # Terraform needs Graph's own ID, and the name exactly as Graph writes it.
            if kind not in repo.graph_permissions.get(value, {}):
                problems.append(
                    Problem(
                        path,
                        f"permission {value} ({kind}) has no ID recorded in {GRAPH_PERMISSIONS}, "
                        "or is not written as Microsoft writes it",
                    )
                )
    return problems


def check_trusts(repo: Repository) -> list[Problem]:
    """A managed identity may sign in as one application only, so it can reach no more."""
    problems = []
    seen: dict[tuple[str, str], str] = {}
    for name, app in repo.applications.items():
        for environment, settings in app["environments"].items():
            if not (identity := settings.get("managedIdentity")):
                continue
            if (environment, identity) in seen:
                problems.append(
                    Problem(
                        f"applications/{name}.json",
                        f"{environment} trusts the same managed identity as "
                        f"{seen[(environment, identity)]}",
                    )
                )
            seen.setdefault((environment, identity), name)
    return problems


def check_app_checks(repo: Repository) -> list[Problem]:
    """An application's checks are its own scripts, kept in its own folder."""
    problems = []
    for name, app in repo.applications.items():
        path = f"applications/{name}.json"
        for script in app.get("checks", []):
            if not script.startswith(f"checks/{name}/"):
                problems.append(Problem(path, f"{script} is not in checks/{name}/"))
            elif repo.root is not None and not (repo.root / script).is_file():
                problems.append(Problem(path, f"{script} does not exist"))
    return problems


def check_provisioning(repo: Repository) -> list[Problem]:
    """Entra provisions only an application made from the non-gallery template, and only with
    the mappings its file gives. Who is provisioned, and the limit on deletions, cannot be set in
    a file at all: the setup script saves them, and the pipeline refuses any other values."""
    problems = []
    seen: dict[str, str] = {}
    for name, app in repo.applications.items():
        path = f"applications/{name}.json"
        if "provisioning" in app and app["createdFrom"] != "nonGallery":
            problems.append(
                Problem(path, "provisioning needs an application from the non-gallery template")
            )
        for environment, settings in app["environments"].items():
            if not (endpoint := settings.get("provisioning")):
                continue
            if "provisioning" not in app:
                problems.append(
                    Problem(path, f"{environment} turns provisioning on, but the file maps nothing")
                )
            # Each tenant has its own endpoint, so that a Dev run cannot change Prod's accounts.
            where = endpoint.lower()
            if where in seen:
                problems.append(
                    Problem(path, f"{environment} provisions to the same endpoint as {seen[where]}")
                )
            seen.setdefault(where, f"{name} in {environment}")
    return problems


def check_removals(repo: Repository) -> list[Problem]:
    """Expiry is not checked here. It is checked when the removal is applied."""
    removals = repo.policies.get("approved-removals")
    protected = repo.policies.get("protected-objects")
    if removals is None or protected is None:
        return []
    path = "policies/approved-removals.json"
    problems = []
    for entry in removals["removals"]:
        types = INDEX.sub("", entry["address"]).split(".")
        if any(t.startswith(APPLICATION_RESOURCES) and t not in CHILD_RESOURCES for t in types):
            problems.append(
                Problem(path, f"{entry['address']}: retire applications through their lifecycle")
            )
        ids = {item["id"] for item in protected["environments"][entry["environment"]]}
        if entry["objectId"] in ids:
            problems.append(Problem(path, f"{entry['address']}: the object is protected"))
    return problems


def check_adopted(repo: Repository) -> list[Problem]:
    """An application can be adopted once, and never one that is protected."""
    protected = repo.policies.get("protected-objects")
    problems = []
    seen: dict[str, str] = {}
    for name, app in repo.applications.items():
        for environment, settings in app["environments"].items():
            if not (item := settings.get("adoptObjectId")):
                continue
            path = f"applications/{name}.json"
            ids = {i["id"] for i in protected["environments"][environment]} if protected else set()
            if item in ids:
                problems.append(Problem(path, f"{environment} would adopt a protected object"))
            if item in seen:
                problems.append(
                    Problem(path, f"{environment} adopts the same object as {seen[item]}")
                )
            seen.setdefault(item, f"{name} in {environment}")
    return problems


def check_protected(repo: Repository) -> list[Problem]:
    protected = repo.policies.get("protected-objects")
    if protected is None:
        return []
    problems = []
    for environment, items in protected["environments"].items():
        ids = [item["id"] for item in items]
        for duplicate in sorted({i for i in ids if ids.count(i) > 1}):
            problems.append(
                Problem("policies/protected-objects.json", f"{environment} lists {duplicate} twice")
            )
    return problems


def retirement_groups(repo: Repository, lifecycle: str) -> list[list[str]]:
    """The applications with this lifecycle, grouped with those they retire with."""
    keys = sorted(k for k, app in repo.applications.items() if app["lifecycle"] == lifecycle)
    group = {key: {key} for key in keys}
    for key in keys:
        other = repo.applications[key].get("retireWith")
        if other in group and group[other] is not group[key]:
            merged = group[key] | group[other]
            for member in merged:
                group[member] = merged
    return sorted({tuple(sorted(g)) for g in group.values()})


def check_lifecycle(repo: Repository) -> list[Problem]:
    """Linked applications share a lifecycle, and only one retirement is under way at a time."""
    problems = []
    for name, app in sorted(repo.applications.items()):
        path = f"applications/{name}.json"
        if app["lifecycle"] != "active" and not RETIREMENT_STARTED:
            problems.append(
                Problem(
                    path, f"{app['lifecycle']} is not applied until Phase 9's tenant work starts"
                )
            )
        for environment, settings in sorted(app["environments"].items()):
            if "restore" not in settings:
                continue
            if app["lifecycle"] != "active":
                problems.append(Problem(path, f"{environment} restores it, so it must be active"))
            if "adoptObjectId" in settings:
                problems.append(Problem(path, f"{environment} cannot both adopt and restore it"))
        other = app.get("retireWith")
        if other is None:
            continue
        if other == name or other not in repo.applications:
            problems.append(Problem(path, "retireWith must name another application"))
        elif repo.applications[other]["lifecycle"] != app["lifecycle"]:
            problems.append(Problem(path, f"retires with {other}, so its lifecycle must match"))
    if len(groups := retirement_groups(repo, "retiring")) > 1:
        named = "; ".join(", ".join(g) for g in groups)
        problems.append(Problem("applications", f"only one retirement at a time, not {named}"))
    return problems


def check_history(base: dict[str, dict], repo: Repository) -> list[Problem]:
    """Compared with the files on main (`base`), as CI does: an application is retired only after
    retiring, and comes back from retired only by restoring its original objects in every tenant.
    Its file stays as the record."""
    problems = []
    for name, before in sorted(base.items()):
        path, now = f"applications/{name}.json", repo.applications.get(name)
        was = before.get("lifecycle")
        if now is None:
            if was == "retired":
                problems.append(Problem(path, "a retired application's file stays as its record"))
            continue
        if was == "active" and now["lifecycle"] == "retired":
            problems.append(Problem(path, "an application is retired only after retiring"))
        if was == "retired" and now["lifecycle"] != "retired":
            missing = [e for e, s in sorted(now["environments"].items()) if "restore" not in s]
            if now["lifecycle"] != "active" or missing:
                problems.append(
                    Problem(
                        path,
                        "comes back from retired only by restoring its original objects: set it "
                        "to active and list them under restore for "
                        + (", ".join(missing) or "every tenant"),
                    )
                )
    return problems


def check_drift(repo: Repository) -> list[Problem]:
    """Each object is known once in a tenant, and each finding is excepted once. An expired
    exception is not refused here: the scan reports its finding again."""
    drift = repo.policies.get("drift")
    if drift is None:
        return []
    path, problems = "policies/drift.json", []
    for environment, items in drift["known"].items():
        ids = [item["id"] for item in items]
        for duplicate in sorted({i for i in ids if ids.count(i) > 1}):
            problems.append(Problem(path, f"{environment} knows {duplicate} twice"))
    excepted = [(e["environment"], e["finding"]) for e in drift["exceptions"]]
    for environment, finding in sorted({e for e in excepted if excepted.count(e) > 1}):
        problems.append(Problem(path, f"{environment} excepts finding {finding} twice"))
    return problems


# Every policy leaves this group out, so that the emergency accounts in it can always sign in.
EMERGENCY = "emergency"


def check_conditional_access(repo: Repository) -> list[Problem]:
    """Every policy excludes the emergency group, and names only roles, groups, and applications
    that exist in each tenant that has it."""
    problems = []
    for name, policy in repo.conditional_access.items():
        path, users = f"{CONDITIONAL_ACCESS}/{name}.json", policy["users"]
        if policy["key"] != name:
            problems.append(Problem(path, f'key "{policy["key"]}" must match the file name'))
        if EMERGENCY not in users["excludeGroups"]:
            problems.append(Problem(path, "must exclude the emergency group"))
        if EMERGENCY in users.get("groups", []):
            problems.append(Problem(path, "must not cover the emergency group"))
        for role in users.get("roles", []):
            if role not in repo.directory_roles:
                problems.append(
                    Problem(path, f"role {role} has no ID recorded in {DIRECTORY_ROLES}")
                )
        applications = policy["applications"]
        if "all" in applications and len(applications) > 1:
            problems.append(Problem(path, '"all" must be the only application named'))
        for key in applications:
            app = repo.applications.get(key)
            if key != "all" and (app is None or app["lifecycle"] != "active"):
                problems.append(Problem(path, f"{key} is not an application the pipeline makes"))
        groups = users.get("groups", []) + users["excludeGroups"]
        for environment in policy["environments"]:
            recorded = repo.environments.get(environment, {}).get("groups", {})
            for group in groups:
                if group not in recorded:
                    problems.append(
                        Problem(path, f"{environment} has no {group} group in its environment file")
                    )
    return problems


def check_what_if(repo: Repository) -> list[Problem]:
    """Each sign-in names policy files, an application the pipeline makes or one of Microsoft's
    by client ID, and an account that each tenant evaluating a policy records."""
    what_if = repo.policies.get("what-if")
    if what_if is None:
        return []
    problems, seen = [], set()
    for scenario in what_if["scenarios"]:
        name, user, app = scenario["name"], scenario["user"], scenario["application"]
        if name in seen:
            problems.append(Problem(WHAT_IF, f"{name} appears twice"))
        seen.add(name)
        for key in scenario["expect"]:
            if key not in repo.conditional_access:
                problems.append(Problem(WHAT_IF, f"{name}: {key} is not a policy file"))
        made = repo.applications.get(app)
        if not CLIENT_ID.match(app) and (made is None or made["lifecycle"] != "active"):
            problems.append(
                Problem(WHAT_IF, f"{name}: {app} is not an application the pipeline makes")
            )
        for environment in scenario.get("environments", ENVIRONMENTS):
            users = repo.environments.get(environment, {}).get("users", {})
            if present(repo, environment) and user not in users:
                problems.append(
                    Problem(
                        WHAT_IF,
                        f"{name}: {environment} has no {user} account in its environment file",
                    )
                )
    return problems


def check_access_packages(repo: Repository) -> list[Problem]:
    """A package grants only roles that applications the pipeline makes declare, names accounts
    each of its tenants records, and is incompatible with another only if that one says so too."""
    problems = []
    for name, package in repo.access_packages.items():
        path = f"{ACCESS_PACKAGES}/{name}.json"
        if package["key"] != name:
            problems.append(Problem(path, f'key "{package["key"]}" must match the file name'))
        for granted in package["roles"]:
            key, role = granted["application"], granted["role"]
            app = repo.applications.get(key)
            if app is None:
                problems.append(Problem(path, f"{key} is not an application the pipeline makes"))
            elif app["lifecycle"] == "retired":
                # Phase 9: the package closed while it was retiring, and is deleted with it.
                problems.append(Problem(path, f"{key} is retired, so this file goes too"))
            elif role not in app.get("roles", []):
                problems.append(Problem(path, f"{key} has no {role} role in its file"))
        for other in package.get("incompatibleWith", []):
            if other == name:
                problems.append(Problem(path, "cannot be incompatible with itself"))
            elif other not in repo.access_packages:
                problems.append(Problem(path, f"{other} is not an access package file"))
            elif name not in repo.access_packages[other].get("incompatibleWith", []):
                problems.append(Problem(path, f"{other} must name {name} as incompatible too"))
        accounts = sorted(
            set(package["requestors"] + package["approvers"] + package["review"]["reviewers"])
        )
        for environment in package["environments"]:
            if "catalogId" not in repo.environments.get(environment, {"catalogId": None}):
                problems.append(
                    Problem(path, f"{environment} has no catalogId in its environment file")
                )
            recorded = repo.environments.get(environment, {}).get("users", {})
            for account in accounts:
                if account not in recorded:
                    problems.append(
                        Problem(
                            path, f"{environment} has no {account} account in its environment file"
                        )
                    )
    return problems


# From the least sensitive data to the most.
CLASSIFICATIONS = ("public", "internal", "confidential")


def check_agents(repo: Repository) -> list[Problem]:
    """An agent has a sponsor each of its tenants records, a review no later than its expiry, and
    only tools the test tool offers, for data no more sensitive than its own classification. A
    tenant has an agent only once its environment file records idac-agent, from Phase 10."""
    problems = []
    catalogue = repo.policies.get("agent-tools", {})
    tools = catalogue.get("tools", {})
    # The tool's own application comes with Phase 10's tenant work, before any agent lists a
    # tenant.
    if any(agent["environments"] for agent in repo.agents.values()) and catalogue:
        app = repo.applications.get(catalogue["application"])
        if app is None or catalogue["role"] not in app.get("applicationRoles", []):
            problems.append(
                Problem(
                    "policies/agent-tools.json",
                    f"an agent lists a tenant, so {catalogue['application']} must be an "
                    f"application file with {catalogue['role']} in its applicationRoles",
                )
            )
    for name, agent in sorted(repo.agents.items()):
        path = f"{AGENTS}/{name}.json"
        if agent["key"] != name:
            problems.append(Problem(path, f'key "{agent["key"]}" must match the file name'))
        # The blueprint is an application in Entra, so its name must not look like one of ours.
        if name in repo.applications or name.startswith(RESERVED_KEYS):
            problems.append(Problem(path, f"{name} is an application's key, or reserved"))
        if agent["reviewBy"] > agent["expires"]:
            problems.append(Problem(path, "reviewBy must be on or before expires"))
        level = CLASSIFICATIONS.index(agent["dataClassification"])
        for tool in agent["tools"]:
            if tool not in tools:
                problems.append(Problem(path, f"{tool} is not a tool in policies/agent-tools.json"))
            elif CLASSIFICATIONS.index(tools[tool]["data"]) > level:
                problems.append(
                    Problem(
                        path,
                        f"{tool} handles {tools[tool]['data']} data, "
                        f"more than {agent['dataClassification']}",
                    )
                )
        if agent["lifecycle"] != "active" and not RETIREMENT_STARTED:
            problems.append(
                Problem(
                    path, f"{agent['lifecycle']} is not applied until Phase 9's tenant work starts"
                )
            )
        for environment in agent["environments"]:
            manifest = repo.environments.get(environment, {})
            if "agent" not in manifest.get("clientIds", {}):
                problems.append(
                    Problem(path, f"{environment} records no idac-agent in its environment file")
                )
            if agent["sponsor"] not in manifest.get("users", {}):
                problems.append(
                    Problem(
                        path,
                        f"{environment} has no {agent['sponsor']} account in its environment file",
                    )
                )
    return problems


ALL = (
    check_environments,
    check_applications,
    check_permissions,
    check_trusts,
    check_app_checks,
    check_provisioning,
    check_removals,
    check_adopted,
    check_protected,
    check_lifecycle,
    check_drift,
    check_conditional_access,
    check_what_if,
    check_access_packages,
    check_agents,
)


def check(repo: Repository) -> list[Problem]:
    return [problem for rule in ALL for problem in rule(repo)]
