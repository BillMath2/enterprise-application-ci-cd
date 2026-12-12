# Microsoft Entra Identity as Code

Manage Microsoft Entra ID from files in this repository: applications, permissions, single sign-on, provisioning, Conditional Access, access packages, and AI agent identities. Every change moves through three separate tenants: Dev, then Test, then Prod.

This is a lab. All three tenants hold synthetic data only.

![Architecture: a pull request runs offline checks, then one pipeline deploys to the Dev, Test, and Prod tenants in turn](media/Architecture.png)

The diagram shows the finished design. The status below shows what exists today.

## Status

**Phases 0 and 1 are complete, and were signed off on December 11 and 12, 2026. Phase 2 is built and released to all three tenants, and is in review.** See the [Phase 0](docs/phases/phase-0-guide.md), [Phase 1](docs/phases/phase-1-guide.md), and [Phase 2](docs/phases/phase-2-guide.md) guides.

| Built | Planned |
| --- | --- |
| Manifests for the three tenants and three applications | Everything in phases 3 to 10 |
| Schemas and safety checks, with tests | |
| Pull request checks that never sign in to a tenant | |
| Private storage and two identities with no passwords, in each tenant | |
| A release pipeline: plan, deploy, verify, through Dev, Test and Prod | |
| Drills that try to break each control | |
| Applications updated from reviewed files, with each tenant's own redirect addresses | |
| A rule in each tenant that refuses new client secrets, even from an administrator | |
| Taking over an existing application, once an administrator has prepared it | |
| An enterprise application for each application in each tenant, closed until someone is given access | |
| Applications made from Microsoft's gallery and non-gallery templates, keeping what the template sets | |

Every merge to `main` starts promotion through Dev, Test and Prod. Each tenant must verify before the next starts. A Prod deployment that changes resources requires the owner's approval; a no-change release skips deployment.

## What the checks refuse

- A domain that does not belong to the tenant ID recorded for it
- Two environments that share a tenant
- A permission that is blocked, or that nobody has classified
- A redirect address without HTTPS, with a wildcard, in another tenant's domain, or used twice
- Two environments that share an identity, and keys reserved for the pipeline and the drills
- A password or client secret, because no manifest has a field for one
- Removing an application directly, or touching a protected object
- An application made from a template whose settings are not recorded

## How a release works

1. **Plan** signs in as `idac-read`, which cannot change anything. It works out the changes and checks them against the rules.
2. **Deploy** signs in as `idac-deploy`. It plans again and continues only if nothing has changed since step 1.
3. **Verify** signs in as `idac-read` again. Nothing may be left to change, and the real application must have no secrets and no unexpected owner.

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
| `docs/` | [Architecture and permissions](docs/architecture.md), [threat model](docs/threat-model.md), [decisions](docs/decisions/), [runbooks](docs/runbooks/), and a [guide to each phase](docs/phases/) with manual steps |

The full design is in the [implementation plan](entra-identity-as-code-implementation-plan.md).
