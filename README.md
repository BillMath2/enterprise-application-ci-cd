# Microsoft Entra Identity as Code

Manage Microsoft Entra ID from files in this repository: applications, permissions, single sign-on, provisioning, Conditional Access, access packages, and AI agent identities. Every change moves through three separate tenants: Dev, then Test, then Prod.

This is a lab. All three tenants hold synthetic data only.

![Architecture: a pull request runs offline checks, then one pipeline deploys to the Dev, Test, and Prod tenants in turn](media/Architecture.png)

The diagram shows the finished design. The status below shows what exists today.

## Status

**Phase 0 of 10 is in progress.**

| Built | Planned |
| --- | --- |
| Manifests for the three tenants and the first application | Pipeline identities and private storage in each tenant |
| Schemas and safety checks, with tests | Dev → Test → Prod pipeline with approval before Prod |
| Pull request checks that never sign in to a tenant | Everything in phases 1 to 10 |
| A setup tool for each tenant, and a GitHub sign-in test | |

Nothing runs against a tenant automatically yet. Only an administrator can run the setup tool.

## What the checks refuse

- A domain that does not belong to the tenant ID recorded for it
- Two environments that share a tenant
- A permission that is blocked, or that nobody has classified
- A redirect address without HTTPS, with a wildcard, or shared between environments
- A password or client secret, because no manifest has a field for one
- Removing an application directly, or touching a protected object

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
| `bootstrap/` | [One-time setup](bootstrap/README.md) for each tenant, run by an administrator |
| `src/entra_iac/` | The checks and the setup tool |
| `tests/guardrail/` | Tests that break each rule on purpose |
| `docs/` | [Threat model](docs/threat-model.md) and [decisions](docs/decisions/) |

The full design is in the [implementation plan](entra-identity-as-code-implementation-plan.md).
