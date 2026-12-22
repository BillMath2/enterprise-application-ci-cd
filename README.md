# Microsoft Entra Identity as Code

Manage Microsoft Entra ID from files in this repository: applications, permissions, single sign-on, provisioning, Conditional Access, access packages, and AI agent identities. Every change moves through three separate tenants: Dev, then Test, then Prod.

This is a lab. All three tenants hold synthetic data only.

![Architecture: a pull request runs offline checks, then one pipeline deploys to the Dev, Test, and Prod tenants in turn](media/Architecture.png)

The diagram shows the finished design. The status below shows what exists today.

## Status

**Phases 0 to 5 are complete, and were signed off on December 11, 12, 13, 15 and 19, 2026.** See the [Phase 0](docs/phases/phase-0-guide.md), [Phase 1](docs/phases/phase-1-guide.md), [Phase 2](docs/phases/phase-2-guide.md), [Phase 3](docs/phases/phase-3-guide.md), [Phase 4](docs/phases/phase-4-guide.md), and [Phase 5](docs/phases/phase-5-guide.md) guides. Phase 6, Conditional Access, is under way: the [Phase 6 guide](docs/phases/phase-6-guide.md) records each step as it is done. Phase 7's code, for access packages, is being written ahead of its turn and changes no tenant yet: see the [Phase 7 guide](docs/phases/phase-7-guide.md). So is Phase 8's, which finds where a tenant differs from the files: see the [Phase 8 guide](docs/phases/phase-8-guide.md). And Phase 9's, which retires an application: see the [Phase 9 guide](docs/phases/phase-9-guide.md). And Phase 10's, which gives an AI agent its own identity: see the [Phase 10 guide](docs/phases/phase-10-guide.md).

| Built | Planned |
| --- | --- |
| Manifests for the three tenants and three applications | Everything in phases 6 to 10 |
| Schemas and safety checks, with tests | |
| Pull request checks that never sign in to a tenant | |
| Private storage and three identities with no passwords, in each tenant | |
| A release pipeline: plan, deploy, verify, through Dev, Test and Prod | |
| Drills that try to break each control | |
| Applications updated from reviewed files, with each tenant's own redirect addresses | |
| A rule in each tenant that refuses new client secrets, even from an administrator | |
| Taking over an existing application, once an administrator has prepared it | |
| An enterprise application for each application in each tenant, closed until someone is given access | |
| Applications made from Microsoft's gallery and non-gallery templates, keeping what the template sets | |
| Microsoft Graph permissions asked for in files, and granted and revoked by an identity of their own, with your approval in Test and Prod | |
| Each application's own checks, which must pass before a release moves to the next tenant | |
| A sample app in each tenant that signs in with no secret and shows what its grants allow | |
| Sign-in with OIDC and SAML in each tenant, tested by hand: a person given access gets in, and one without is refused | |
| SAML signing certificates replaced in three steps, without a failed sign-in | |
| Accounts provisioned into the sample app over SCIM, in Dev and Test, by a job the pipeline makes, tests and starts, with a secret only Entra holds | |

Every merge to `main` starts promotion through Dev, Test and Prod. Each tenant must verify, and pass each application's own checks, before the next starts. A Prod deployment that changes resources requires the owner's approval, and so does a change to permissions in Test or Prod; a release with nothing to change skips both.

## What the checks refuse

- A domain that does not belong to the tenant ID recorded for it
- Two environments that share a tenant
- A permission that is blocked, or that nobody has classified, or whose Microsoft Graph ID is not recorded
- A redirect address without HTTPS, with a wildcard, in another tenant's domain, or used twice
- Two environments that share an identity, and keys reserved for the pipeline and the drills
- A password or client secret, because no manifest has a field for one
- Removing an application directly, or touching a protected object
- An application made from a template whose settings are not recorded
- Two applications that trust the same managed identity
- A check script that is missing, or not in its application's own folder

## How a release works

1. **Plan** signs in as `idac-read`, which cannot change anything. It works out the changes and checks them against the rules.
2. **Deploy** signs in as `idac-deploy`. It plans again and continues only if nothing has changed since step 1.
3. **Grant** signs in as `idac-consent`, only when permissions change. It checks the allowed permissions again, grants and revokes, and reads the grants back.
4. **Verify** signs in as `idac-read` again. Nothing may be left to change, and the real application must have no secrets, no unexpected owner, and exactly the grants its file asks for.
5. **Check** runs each application's own checks, in a job that cannot sign in to any tenant.

GitHub proves who it is each time, so there is no stored password. Logs are public and show field names but never values. Full plans go to private, write-once storage.

## Run the checks

You need Python 3.11 or later.

```text
python -m venv .venv
.venv\Scripts\activate            (Linux or macOS: source .venv/bin/activate)
pip install --require-hashes -r requirements-dev.txt
pip install --no-deps -e .

entra-iac validate                checks every file, offline
entra-iac check-tenants           looks up each domain's tenant ID; needs no sign-in
pytest
```

## Where things are

| Folder | Contents |
| --- | --- |
| `environments/` | One file per tenant |
| `applications/` | One file per managed application |
| `policies/` | Allowed permissions, approved removals, and protected objects |
| `schemas/` | The shape each file must have |
| `terraform/` | What gets deployed |
| `bootstrap/` | [One-time setup](bootstrap/README.md) for each tenant, run by an administrator |
| `src/entra_iac/` | The checks and the setup tool |
| `tests/guardrail/` | Tests that break each rule on purpose |
| `docs/` | [Architecture and permissions](docs/architecture.md), [threat model](docs/threat-model.md), [decisions](docs/decisions/), [runbooks](docs/runbooks/), a [guide to each phase](docs/phases/) with manual steps, and [tests to consider for later releases](docs/future-tests.md) |

The full design is in the [implementation plan](entra-identity-as-code-implementation-plan.md).
