# Phase 3: what was built, and how to build it by hand

**In progress.** The identities and the sample app are set up in all three tenants. The rest is released by the Phase 3 pull request, and this guide records the results as they come in.

Phase 3 lets an application's file ask for Microsoft Graph permissions, and grants them through a new identity whose job does nothing else. It also lets each application bring its own checks, which must pass before a release moves to the next tenant. A small sample app shows both: it calls Graph as `service-desk`, and its check passes only when Graph allows exactly what was granted. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md), [Phase 1](phase-1-guide.md), and [Phase 2](phase-2-guide.md) guides, whose values are used here too.

Three things are kept apart:

| What | Where Entra keeps it | Who writes it |
| --- | --- | --- |
| The permissions an application **asks for** | On the application, as `requiredResourceAccess`. The admin center shows them under **API permissions** | Terraform, from the file |
| The **application permissions** it has been granted | On its enterprise application, as app role assignments | The consent job |
| The **delegated permissions** it has been granted | One grant for everyone, consented by an administrator, which lists them all | The consent job |

Asking for a permission grants nothing. Only reading the grants back proves what an application can do.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [The consent identity, and what idac-read can now read](#1-the-consent-identity-and-what-idac-read-can-now-read) | ✅ All three tenants |
| 2 | [Asking for Graph permissions](#2-asking-for-graph-permissions) | ⏳ Released by the Phase 3 pull request |
| 3 | [Granting and revoking](#3-granting-and-revoking) | ⏳ Released by the Phase 3 pull request |
| 4 | [The sample app](#4-the-sample-app) | ✅ Running in all three tenants |
| 5 | [Each application's own checks](#5-each-applications-own-checks) | ⏳ Released by the Phase 3 pull request |
| 6 | [Drills](#6-drills) | ⏳ After the release |
| 7 | [Problems found, and how they were fixed](#7-problems-found-and-how-they-were-fixed) | Ongoing |
| 8 | [How to undo it](#8-how-to-undo-it) | Reference |

## 1. The consent identity, and what idac-read can now read

✅ **Set up in all three tenants on December 13, 2026,** by the bootstrap's identities and GitHub steps. A preview in each tenant listed the same nine changes and nothing deleted or replaced.

**What exists:** a third pipeline identity in each tenant, `idac-consent`. Its only job is to grant and revoke the Graph permissions of the applications the pipeline manages.

| Identity | Graph permissions | Storage | GitHub environment | Approval |
| --- | --- | --- | --- | --- |
| `idac-consent` | `AppRoleAssignment.ReadWrite.All`, `DelegatedPermissionGrant.ReadWrite.All`, `Application.Read.All` | Adds evidence | `dev-consent`, `test-consent`, `prod-consent` | Test and Prod, with no administrator bypass |
| `idac-read` | Adds `Directory.Read.All` | Unchanged | Unchanged | Unchanged |

`AppRoleAssignment.ReadWrite.All` lets an identity grant any permission to any application, including itself, so Microsoft warns that it is equivalent to a Global Administrator. That is why it has an identity and an environment of its own, and its job runs only when a release has grants to make. `Directory.Read.All` is the narrowest permission that can list delegated grants. It also lets `idac-read` read users and groups, but not change anything.

| Tenant | `idac-consent` client ID |
| --- | --- |
| Dev | `801052a5-ee47-4061-baf1-72c99ce11369` |
| Test | `2dd12be1-c1c9-4862-bd4a-7221f41a834a` |
| Prod | `0ed9f8d9-ea24-4c67-a0d9-574d61f86b47` |

**By hand,** as the tenant's administrator:

1. In the admin center, go to **App registrations** > **New registration**. Name it `idac-consent`, for this organizational directory only, with no redirect address. In **Branding & properties**, set its notes to `Created by bootstrap/terraform. Do not edit by hand.` Add no owners: an owner could add a credential and act as it.
2. Under **API permissions**, add three **application** permissions for Microsoft Graph: `AppRoleAssignment.ReadWrite.All`, `DelegatedPermissionGrant.ReadWrite.All`, and `Application.Read.All`. Then select **Grant admin consent**.
3. Under **Certificates & secrets** > **Federated credentials**, add one credential. Choose **GitHub Actions deploying Azure resources**, with organization `BillMath2`, repository `enterprise-application-ci-cd`, entity type **Environment**, and environment `<dev, test or prod>-consent`. Then change the subject to the permanent form, as for the other identities in Phase 0:

   ```text
   repo:BillMath2@214894313/enterprise-application-ci-cd@1491718364:environment:<dev, test or prod>-consent
   ```

4. In the Azure portal, give its enterprise application the **Storage Blob Data Contributor** role on the `evidence` container of the tenant's storage account, and on nothing else.
5. For `idac-read`, add the **application** permission `Directory.Read.All` for Microsoft Graph, and grant admin consent.
6. On GitHub, under **Settings** > **Environments**, create `<dev, test or prod>-consent`. Allow only the `main` branch. In Test and Prod, add yourself as a required reviewer and turn off **Allow administrators to bypass**. Add three variables: `AZURE_TENANT_ID`, `AZURE_CLIENT_ID` (the new client ID), and `STATE_STORAGE_ACCOUNT`.
7. Record the client ID under `clientIds.consent` in `environments/<dev, test or prod>.json`.

**Check:**

```powershell
$graph = az ad sp show --id 00000003-0000-0000-c000-000000000000 --query id -o tsv
foreach ($name in "idac-consent", "idac-read") {
  $sp = az ad sp list --display-name $name --query "[0].id" -o tsv
  Write-Output $name
  az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appRoleAssignments" --query "value[?resourceId=='$graph'].appRoleId" -o tsv
}
```

`idac-consent` must show `06b708a9-e830-4db3-a914-8e69da51d44f`, `8e8e4742-1d95-4f68-9d56-6ee75648c72a`, and `9a5d68dd-52b0-4cc2-bd40-abcf44ac3a30`. `idac-read` must show `9a5d68dd-52b0-4cc2-bd40-abcf44ac3a30` and `7ab1d382-f21e-4acd-a863-ba3e13f7da61`, and nothing else.

## 2. Asking for Graph permissions

⏳ **Released by the Phase 3 pull request.**

**What exists:** an application's file lists the permissions it needs, each with a reason and a date to review it by. `service-desk` asks for two:

| Permission | Type | Tier | Why |
| --- | --- | --- | --- |
| `User.Read.All` | Application | Sensitive | Look up the person who raised a request. The sample app's check uses it |
| `User.Read` | Delegated | Standard | Read the profile of the person who signs in, from Phase 4 |

The allowlist in `policies/permission-allowlist.json` sorts permissions into tiers. A blocked permission, such as `AppRoleAssignment.ReadWrite.All`, is never granted, and one that is not listed is refused until someone classifies it. CI refuses both. It also refuses a permission whose ID is not recorded, and one asked for twice.

Terraform needs Microsoft Graph's own ID for each permission. They are the same in every tenant, and are recorded in `terraform/modules/application/graph-permissions.json`. Every plan checks them against Graph, and stops if one differs.

**By hand:** in the admin center, go to **App registrations** > the application > **API permissions** > **Add a permission** > **Microsoft Graph**. Choose **Application permissions** and select `User.Read.All`. Add it again under **Delegated permissions** with `User.Read`. Do not select **Grant admin consent**: granting is section 3.

**Check:**

```powershell
az ad app show --id <client ID> --query "requiredResourceAccess[].resourceAccess[].{id:id, type:type}" -o table
```

`service-desk` must show `df021288-bdef-4463-88db-98f22de89214` as a `Role` and `e1fe6dd8-ba31-4d61-89e7-88639da4683d` as a `Scope`.

## 3. Granting and revoking

⏳ **Released by the Phase 3 pull request.**

**What happens in a release:**

1. **Plan,** as `idac-read`, reads every grant of every managed application, and works out what to grant and what to revoke. Any failed read stops the plan, because a grant that could not be read is not the same as no grant. The summary lists each change with its tier, so an approver knows how closely to look.
2. **Consent,** as `idac-consent`, runs only when there is something to change. In Test and Prod it waits for an approval first. It then:
   - refuses a plan more than 24 hours old, and a release older than one that has already started changing the tenant;
   - reads the grants again, and stops unless the changes are exactly the ones planned;
   - checks the allowlist again, so a blocked or unlisted permission is refused even if CI were bypassed;
   - refuses to grant to the pipeline's own identities or to a protected object;
   - grants and revokes, recording each request and Entra's answer in evidence, even if Entra refuses one part way;
   - reads the grants back, and fails unless nothing is left to change.
3. **Verify,** as `idac-read`, reads them once more, and lists what each application has been granted.

The pipeline owns its applications' grants to Microsoft Graph. A Graph grant that no file asks for, such as one added by hand, is revoked by the next release. A grant to another API, or consent one person gave for themselves, stops the plan instead, so an administrator decides.

Every request is recorded with the API, the permission, its type and tier, and the reason and review date from the file, under `consents/<commit>/<run>/` in the evidence container.

**By hand,** as the tenant's administrator:

```powershell
$graph = az ad sp show --id 00000003-0000-0000-c000-000000000000 --query id -o tsv
$sp = az ad sp list --filter "appId eq '<client ID>'" --query "[0].id" -o tsv
# An application permission is an app role assignment: here, User.Read.All.
"{""principalId"": ""$sp"", ""resourceId"": ""$graph"", ""appRoleId"": ""df021288-bdef-4463-88db-98f22de89214""}" | Out-File role.json -Encoding ascii
az rest --method POST --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appRoleAssignments" --headers "Content-Type=application/json" --body "@role.json"
# Delegated permissions share one grant, consented for everyone.
"{""clientId"": ""$sp"", ""consentType"": ""AllPrincipals"", ""resourceId"": ""$graph"", ""scope"": ""User.Read""}" | Out-File grant.json -Encoding ascii
az rest --method POST --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants" --headers "Content-Type=application/json" --body "@grant.json"
```

To revoke, follow the [revocation runbook](../runbooks/revoke-a-permission.md).

**Check:**

```powershell
az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appRoleAssignments" --query "value[].{permission:appRoleId, api:resourceDisplayName}" -o table
az rest --method GET --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=clientId eq '$sp'" --query "value[].{consent:consentType, permissions:scope}" -o table
```

## 4. The sample app

✅ **Running in all three tenants since December 13, 2026,** set up by the bootstrap's sample app step.

**What exists:** a small web app, in `samples/service-desk/`, that uses Python's standard library only. It signs in as `service-desk` with a user-assigned managed identity that `service-desk` trusts, so it needs no secret. It then tries two Graph calls and reports only whether each was allowed, never what it read:

```text
GET <address>/graph-access  ->  {"signIn": "ok", "users": "allowed", "groups": "refused"}
```

It gets a new token for every call, so a grant or a revocation shows as soon as Entra issues tokens that reflect it.

- **The image:** `.github/workflows/sample-image.yml` builds it on `main` and stores it on GitHub's container registry as `ghcr.io/billmath2/service-desk-sample`, under the commit it was built from. That workflow can store images but cannot sign in to any tenant. The image is public, and holds no secret and no tenant's settings.
- **Where it runs:** on Azure Container Apps, in each tenant's own subscription. It scales to zero between calls at the smallest size, and its environment keeps no logs, so it stays within the free monthly allowance.
- **The trust:** `applications/service-desk.json` names each tenant's managed identity, and Terraform makes `service-desk` trust it. Verify refuses any other identity `service-desk` trusts.

| Tenant | Address | Managed identity |
| --- | --- | --- |
| Dev | `https://service-desk.greendune-3693a1aa.eastus.azurecontainerapps.io` | `b905625c-9c46-4fa3-bf76-737d8f695c3c` |
| Test | `https://service-desk.wittypebble-aebdc2f8.eastus.azurecontainerapps.io` | `4a186342-693f-4a61-afa8-3cf7adbd14d3` |
| Prod | `https://service-desk.bravemoss-92865785.eastus.azurecontainerapps.io` | `9c182b3a-0310-49a4-9e2d-094711134454` |

Before the release, each answered `{"signIn": "refused", "reason": "Entra refused the sign-in (HTTP 401 AADSTS70025)"}`: its managed identity worked, but `service-desk` did not trust it yet.

**By hand,** as the tenant's administrator, in the tenant's subscription:

```powershell
$sub = "<subscription ID>"; $env = "<dev, test or prod>"; $group = "rg-idac-$env-sample"
az provider register --namespace Microsoft.App --subscription $sub --wait
az group create --name $group --location eastus --subscription $sub
$identity = az identity create --name id-service-desk --resource-group $group --location eastus --subscription $sub --query "{id:id, client:clientId, principal:principalId}" -o json | ConvertFrom-Json
az containerapp env create --name "cae-idac-$env-sample" --resource-group $group --location eastus --logs-destination none --subscription $sub
az containerapp create --name service-desk --resource-group $group --subscription $sub --environment "cae-idac-$env-sample" `
  --image "ghcr.io/billmath2/service-desk-sample:<commit>" --user-assigned $identity.id `
  --ingress external --target-port 8000 --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi `
  --env-vars "IDAC_TENANT_ID=<tenant ID>" "IDAC_CLIENT_ID=<service-desk's client ID>" "IDAC_IDENTITY_CLIENT_ID=$($identity.client)"
```

Then record the app's address in `checks/service-desk/addresses.json`, and `$identity.principal` as `managedIdentity` for that tenant in `applications/service-desk.json`. In the admin center, the trust Terraform makes is under **App registrations** > `service-desk` > **Certificates & secrets** > **Federated credentials** > **Add credential**, with the scenario **Managed identity**.

**Check:**

```powershell
Invoke-RestMethod "<address>/graph-access"
```

## 5. Each application's own checks

⏳ **Released by the Phase 3 pull request.**

**What exists:** an application's file can list check scripts, kept in `checks/<key>/`. In each tenant they run after verify, in a job that has no permission to sign in to any tenant, so a script reaches its application only from outside. A script passes by exiting with 0 within five minutes. It is told the tenant and the application's IDs, runs with Python's standard library only, and gets nothing else from the job. Only its result and one short line of what it printed reach the public log.

The tenant counts as verified only when every check passes, so a failing check stops the release before the next tenant. A release moves every application together, so one failing check holds up every other change until the application or its check is fixed.

`service-desk`'s check, `checks/service-desk/graph-access.py`, asks the sample app what Graph allowed. It works out what to expect from `applications/service-desk.json`: users allowed, because `User.Read.All` is granted, and groups refused, because nothing grants them. It asks again for up to four minutes, while the app wakes from zero and Entra catches up with a new grant.

A release started by hand can make Dev's checks fail on purpose, to show that the release then stops: **Actions** > **Release** > **Run workflow**, with **fail_dev_checks** ticked. It can only stop a release, never let one through.

**By hand:** run a check as the pipeline does:

```powershell
$env:IDAC_ENVIRONMENT = "dev"; $env:IDAC_TENANT_ID = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
python -I -S checks/service-desk/graph-access.py
```

## 6. Drills

⏳ **After the release.** Two drills join the **Drills** workflow, in Dev:

| Drill | Passes if | Why it matters |
| --- | --- | --- |
| `idac-consent` is handed a plan to grant `RoleManagement.ReadWrite.Directory`, then `Sites.FullControl.All`, as if CI had been bypassed. The plan matches, so only the check at the moment of granting stands in the way | Both are refused before any request to Entra, and reading the grants back shows neither was granted | The allowlist must hold even if a file gets past CI |
| `idac-deploy`, which may not list delegated grants, reads every grant as a plan would | The read fails and the plan stops | A grant that could not be read must never be taken for no grant |

## 7. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The sample app's first host, App Service's free plan, could not be created in Dev | Each subscription allows zero free App Service instances, in every region tried | The plan's own example, Azure Container Apps, which allows one environment in each subscription once it is switched on. Dev keeps the App Service provider switched on from the first attempt, which costs nothing |
| The setup step stopped at its first look for the Container Apps environment | Container Apps reports a missing resource with a general error that names it, not with the CLI's usual exit code | The setup step treats that error as "missing", and any other as a reason to stop. A test covers both |
| A trust could not be removed through the pipeline, even with an approval | An approval names the object's ID, which the plan read from a field a trust does not have | The plan reads a trust's credential ID instead. A test covers it |

## 8. How to undo it

1. **Stop using it.** In a pull request, remove `graphPermissions`, `checks`, and each `managedIdentity` from `applications/service-desk.json`. List each tenant's trust in `policies/approved-removals.json`, with the address `module.application["service-desk"].azuread_application_federated_identity_credential.managed_identity[0]` and the trust's credential ID. Its release removes the trusts and what `service-desk` asks for, and revokes its grants, with an approval in Test and Prod.
2. **Remove the sample app** in each tenant: `az group delete --name rg-idac-<env>-sample --subscription <subscription ID>`. On GitHub, delete the `service-desk-sample` package.
3. **Remove the consent identity** in each tenant. Delete `idac-consent` under **App registrations**, and remove its storage role. Remove `Directory.Read.All` from `idac-read`. Delete the `<env>-consent` environments on GitHub.
4. **Remove the code** in a pull request, including `idac-consent` from `bootstrap/terraform/main.tf`. Then, in each tenant, remove what Terraform recorded for it from the bootstrap state, with `terraform state rm`, and run the identities step, which must show no changes.
5. Run a release. It must find nothing to change.
