# Set up a tenant

An administrator runs this once for each tenant, starting with Dev. The pipeline never runs it.

It creates what the pipeline needs: private storage, two identities, and the GitHub environments that are allowed to use them. The steps are the same for every tenant.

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
| `entra-iac bootstrap dev identities` | `idac-read` and `idac-deploy`, with no passwords. Each trusts one GitHub environment in this repository. It also creates the first, empty deployment state, because `idac-read` is not allowed to. |
| `entra-iac bootstrap dev github` | The `dev-read` and `dev` environments on GitHub, limited to the `main` branch. Prod also needs an approval. |

The identities step writes the new IDs into `environments/dev.json`. Commit that file through a pull request.

Finally, run the **Sign-in test** workflow on GitHub. It signs in as `idac-read` and proves that this identity can read but not change anything.

## Safety

- It checks that the domain, tenant ID, and subscription all belong together before doing anything.
- It stops if a plan would delete or replace something.
- It asks you to type the environment name before creating identities.
- Running it again is safe. It creates only what is missing.

## What each identity can do

| Identity | Microsoft Graph | Storage |
| --- | --- | --- |
| `idac-read` | `Application.Read.All` | Reads deployment state; adds evidence |
| `idac-deploy` | `Application.ReadWrite.OwnedBy` | Changes deployment state; adds evidence |

Neither can open the bootstrap state. Later phases add permissions here only when they need them.
