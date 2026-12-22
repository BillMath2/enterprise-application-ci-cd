# Set up a tenant

An administrator runs this once for each tenant, starting with Dev. The pipeline never runs it.

It creates what the pipeline needs: private storage, four identities, the GitHub environments that are allowed to use them, and the sample app that Phase 3's checks call. From Phase 10, a tenant with an AI agent gets a fifth identity, `idac-agent`. The steps are the same for every tenant.

## Before you start

Install the Azure CLI, the GitHub CLI, Terraform, and the Python package described in the [main README](../README.md). Then sign in as the tenant's everyday administrator:

```text
az login --tenant <tenant ID>
gh auth login
```

## Steps

Run them in this order. Each one is a preview until you add `--apply`.

| Command | Creates |
| --- | --- |
| `entra-iac bootstrap dev storage` | A private storage account for Terraform state and evidence. It has no access keys, keeps old versions, and keeps evidence unchangeable for 90 days. That policy is unlocked, so an administrator can remove it at teardown. |
| `entra-iac bootstrap dev identities` | `idac-read`, `idac-deploy`, `idac-consent`, and `idac-policy`, with no passwords. Each trusts one GitHub environment in this repository. It also creates the first, empty deployment and policy states, because `idac-read` is not allowed to. |
| `entra-iac bootstrap dev github` | The `dev-read`, `dev`, `dev-consent`, and `dev-policy` environments on GitHub, limited to the `main` branch. Prod's deploy environment needs an approval, and so do Test's and Prod's consent and policy environments. |
| `entra-iac bootstrap dev sample-app` | The sample service desk app, on Azure Container Apps in the tenant's subscription: a managed identity, an environment that keeps no logs, and the app itself, scaled to zero between calls. It runs the image `.github/workflows/sample-image.yml` built from the last commit that changed the app. It records the app's address in `checks/service-desk/addresses.json`, and prints the identity to record in `applications/service-desk.json`. |

The identities step writes the new IDs into `environments/dev.json`. Commit that file, and the files the sample app step changes, through a pull request.

Finally, run the **Sign-in test** workflow on GitHub. It signs in as `idac-read` and proves that this identity can read but not change anything.

## Safety

- It checks that the domain, tenant ID, and subscription all belong together before doing anything.
- It stops if a plan would delete or replace something.
- It asks you to type the environment name before creating identities.
- Running it again is safe. It creates only what is missing.

## What each identity can do

| Identity | Microsoft Graph | Storage |
| --- | --- | --- |
| `idac-read` | `Application.Read.All`, `Directory.Read.All`, `Synchronization.Read.All`, and `Policy.Read.All`. Also `EntitlementManagement.Read.All`, once the tenant records its catalog | Reads deployment and policy state; adds evidence |
| `idac-deploy` | `Application.ReadWrite.OwnedBy`. From Phase 7, also the *Access package manager* role on the pipeline's catalog, given by hand | Changes deployment state; adds evidence |
| `idac-consent` | `AppRoleAssignment.ReadWrite.All`, `DelegatedPermissionGrant.ReadWrite.All`, and `Application.Read.All`. Also `AgentIdentityBlueprint.Read.All` and `AgentIdentity.Read.All` in a tenant with an agent, from Phase 10 | Adds evidence |
| `idac-policy` | `Policy.Read.All` and `Policy.ReadWrite.ConditionalAccess` | Changes policy state; reads deployment state; adds evidence |
| `idac-agent`, from Phase 10 | `AgentIdentityBlueprint.Create`, `AgentIdentityBlueprintPrincipal.Create`, `AgentIdentity.ReadWrite.All`, `AgentIdentityBlueprint.Read.All`, and `AgentIdentityBlueprintPrincipal.Read.All`. Only in a tenant with an agent, where `idac-read` also gets `AgentIdentityBlueprint.Read.All`, `AgentIdentityBlueprintPrincipal.Read.All`, and `AgentIdentity.Read.All` | Adds evidence |

None of them can open the bootstrap state. `idac-consent` can grant any permission, even to itself, so it is equivalent to a Global Administrator: its environment needs an approval in Test and Prod. `idac-policy` can change every Conditional Access policy and security defaults, so its environment needs an approval in Test and Prod too. Later phases add permissions here only when they need them. Each identity's Graph permissions are listed in `terraform/permissions.json`, which Phase 8's drift scan reads too, to report any other permission an identity holds.

## The AI agent (Phase 10)

A tenant gets `idac-agent` once `agents/ai-agent.json` lists it, or its environment file already records that identity. On a branch, add the tenant to the agent's file, then run `entra-iac bootstrap <env> identities` and `entra-iac bootstrap <env> github`, each as a preview and then with `--apply`. The first makes `idac-agent`, gives `idac-read` the three read permissions, and records `clientIds.agent`. The second makes the `<env>-agent` environment, which needs an approval in Prod. Commit both files in one pull request: CI accepts an agent in a tenant only once its environment file records `idac-agent`. After the release that makes the agent, run `entra-iac bootstrap <env> github` again, which makes the agent's own `<env>-run-ai-agent` environment, and `entra-iac bootstrap <env> sample-app`, which gives the test tool its settings. The [Phase 10 guide](../docs/phases/phase-10-guide.md#5-the-agent) has the rest.

## The catalog for access packages (Phase 7)

Entitlement management refuses the Azure CLI's sign-in, so the administrator makes the catalog by hand, once the tenant has its licenses. The [Phase 7 guide](../docs/phases/phase-7-guide.md#5-the-catalog) has the steps: make the catalog, add `service-desk` and `service-desk-scim` to it, and make `idac-deploy` its access package manager. Then record the catalog's ID as `catalogId` in `environments/<env>.json`, and run `entra-iac bootstrap <env> identities` again. Now it also gives `idac-read` `EntitlementManagement.Read.All`, and nothing else.
