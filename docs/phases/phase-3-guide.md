# Phase 3: what was built, and how to build it by hand

**Signed off on December 13, 2026.** Everything in Phase 3 is built and tested in all three tenants, and every item on its done-when list was met: see section 7. Codex reviewed it in three rounds, and all eight of its findings were fixed: see section 8.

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
| - | [Phase diagrams](#phase-diagrams) | Visual reference |
| 1 | [The consent identity, and what idac-read can now read](#1-the-consent-identity-and-what-idac-read-can-now-read) | ✅ All three tenants |
| 2 | [Asking for Graph permissions](#2-asking-for-graph-permissions) | ✅ All three tenants |
| 3 | [Granting and revoking](#3-granting-and-revoking) | ✅ All three tenants |
| 4 | [The sample app](#4-the-sample-app) | ✅ All three tenants |
| 5 | [Each application's own checks](#5-each-applications-own-checks) | ✅ All three tenants |
| 6 | [Drills](#6-drills) | ✅ Dev |
| 7 | [What Phase 3 proved](#7-what-phase-3-proved) | ✅ |
| 8 | [Problems found, and how they were fixed](#8-problems-found-and-how-they-were-fixed) | Ongoing |
| 9 | [How to undo it](#9-how-to-undo-it) | Reference |

## Phase diagrams

**Outcome:** Requested permissions become verified grants through a separate consent job, and real application checks decide whether a release can move forward.

### A permission request is not a grant

```text
[Application file: permissions, reasons and review dates]
                              |
                              v
[CI: reject blocked or unlisted permissions]
                              |
                              v
[Checks pass; human merges the pull request to main]
                              |
                              v
[idac-read: compare the file with actual requests and grants; plan changes]
                              |
                              v
[Human approval for Prod application changes, when any are needed]
                              |
                              v
[idac-deploy / Terraform: update the app's requested permissions]
                              |
                This step alone grants no access.
                              |
                              v
[Consent changes: human approval in Test and Prod; none required in Dev]
                              |
                              v
[idac-consent: recheck plan + allowlist, then grant or revoke]
                              |
                              v
+------------------------------------------------------------------------+
| Actual grants in Entra                                                 |
| Application permissions: app role assignments                          |
| Delegated permissions: a shared consent record for users               |
+------------------------------------------------------------------------+
                              |
                              v
[idac-read: read back the grants and verify the intended result]

Write jobs run only when their plans contain changes.
Removing a requested Graph permission proposes revocation; read-back proves removal.
```

*Illustration caption: Separate the request document from the actual access records. Show the read, deploy, and consent identities as different actors, with human approval gates before the relevant writes.*

### Real API behavior controls promotion

```text
[Application check job: no tenant sign-in credentials]
                              |
                              | HTTPS request to /graph-access
                              v
[Sample app: signs in as service-desk and uses fresh tokens]
                              |
              +---------------+------------------+
              |                                  |
              v                                  v
[Graph: read users]                    [Graph: read groups]
              |                                  |
              v                                  v
[ALLOWED: User.Read.All granted]       [REFUSED: no group permission granted]
              |                                  |
              +---------------+------------------+
                              |
                              v
[App reports results; check compares them with the file's expectations]
                              |
                              v
[Read-back verification AND every application check pass?]
              |                                  |
             yes                                 no
              |                                  |
              v                                  v
[Next tenant may start]                [Release fails; no next tenant]
[At Prod: release succeeds]            [At Prod: report the failure]

Dev passes --> Test passes --> Prod passes
```

*Illustration caption: Draw the check job outside Entra, with no tenant credentials, calling the sample app, which makes the Graph calls. Combine configuration verification and behavior checks at the promotion gate. The revocation drill restored the refused group call using a fresh token; older tokens can remain valid until they expire.*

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
2. Under **API permissions**, remove the delegated `User.Read` permission that the admin center adds to every new registration. Then add three **application** permissions for Microsoft Graph: `AppRoleAssignment.ReadWrite.All`, `DelegatedPermissionGrant.ReadWrite.All`, and `Application.Read.All`, and select **Grant admin consent**. Granting consent with `User.Read` still listed would grant that too.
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
  az rest --method GET --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=clientId eq '$sp'" --query "length(value)"
}
```

`idac-consent` must show `06b708a9-e830-4db3-a914-8e69da51d44f`, `8e8e4742-1d95-4f68-9d56-6ee75648c72a`, and `9a5d68dd-52b0-4cc2-bd40-abcf44ac3a30`. `idac-read` must show `9a5d68dd-52b0-4cc2-bd40-abcf44ac3a30` and `7ab1d382-f21e-4acd-a863-ba3e13f7da61`, and nothing else. Both must show `0` delegated grants.

## 2. Asking for Graph permissions

✅ **Released to all three tenants on December 13, 2026,** in run 49129727301. In each tenant the plan showed the same two changes to `service-desk`: what it asks Graph for, and its trust in the sample app's identity (section 4).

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
az ad app show --id <client ID> --query "requiredResourceAccess[].resourceAccess[].{permission:id, kind:type}" -o table
```

`service-desk` must show `df021288-bdef-4463-88db-98f22de89214` as a `Role` and `e1fe6dd8-ba31-4d61-89e7-88639da4683d` as a `Scope`.

## 3. Granting and revoking

✅ **Granted in all three tenants on December 13, 2026,** in run 49129727301, and **a revocation shown in all three** in run 49132834376.

| Tenant | Granted to `service-desk` | Approved by |
| --- | --- | --- |
| Dev | `User.Read.All` (application), `User.Read` (delegated) | Nobody needed: Dev is disposable |
| Test | The same | The repository owner, on `test-consent` |
| Prod | The same | The repository owner, on `prod`, then on `prod-consent` |

`saml-demo` and `service-desk-scim` ask for nothing and were granted nothing. Verify lists each application's grants in every release.

**The revocation:** at 16:15 UTC an administrator granted `service-desk` `Group.Read.All` by hand in each tenant, as someone might outside the pipeline. Within seconds the sample app was allowed to read groups. A release started by hand then planned `revoke service-desk: Group.Read.All (application)` in each tenant, because no file asks for it. Dev revoked it at once, and Test and Prod each waited for an approval. Each consent job read the grants back, verify read them again, and `service-desk`'s check showed the app's next call refused. Read back as an administrator, each tenant's `service-desk` held only `User.Read.All` among application permissions.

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

What each app answered as Phase 3 went along:

| When | Answer | What it shows |
| --- | --- | --- |
| Before the release | `{"signIn": "refused", "reason": "Entra refused the sign-in (HTTP 401 AADSTS70025)"}` | The managed identity works, but `service-desk` trusts nothing yet |
| In Test and Prod, after deploy and before their grants were approved | `{"signIn": "ok", "users": "refused", "groups": "refused"}` | The trust works. With no grant, Graph refuses the call |
| After the grants, in all three tenants | `{"signIn": "ok", "users": "allowed", "groups": "refused"}` | Graph allows what was granted, and nothing more |
| After the hand grant of `Group.Read.All` | `{"signIn": "ok", "users": "allowed", "groups": "allowed"}` | A grant made outside the pipeline takes effect at once |
| After the release revoked it | `{"signIn": "ok", "users": "allowed", "groups": "refused"}` | A call made with a new token is refused |

Dev needs no approval, so its grants were made straight after its deploy, and its "before" answer was not captured. The hand grant and its revocation show the same refusal in Dev.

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

✅ **Released to all three tenants on December 13, 2026,** in run 49129727301, and **a release stopped by a failing check** in run 49132604942.

In every release since, `service-desk`'s check has passed in each tenant, after verify. In run 49132604942, started by hand with **fail_dev_checks** ticked, Dev's checks job ran `service-desk`'s check, which passed, and the check that fails on purpose. The job failed, so Dev was not verified: Test and Prod were skipped, and the run shows as failed. The job's own log lists what its token could do: read the repository's contents and metadata, and nothing else, so it could not ask GitHub for a token to sign in with.

**What exists:** an application's file can list check scripts, kept in `checks/<key>/`. In each tenant they run after verify, in a job that has no permission to sign in to any tenant, so a script reaches its application only from outside. A script passes by exiting with 0 within five minutes. It is told the tenant and the application's IDs, and its environment holds nothing else from the job.

Checks are trusted repository scripts, not sandboxed programs. The job supplies no tenant credentials and cannot obtain an OIDC token. Python starts without site packages; scripts can still access runner files and the network. Output is shortened to one line and stripped of control characters, not redacted, so checks must print only safe status messages.

The tenant counts as verified only when every check passes, so a failing check stops the release before the next tenant. A release moves every application together, so one failing check holds up every other change until the application or its check is fixed.

`service-desk`'s check, `checks/service-desk/graph-access.py`, asks the sample app what Graph allowed. It works out what to expect from `applications/service-desk.json`: users allowed, because `User.Read.All` is granted, and groups refused, because nothing grants them. It asks again for up to four minutes, while the app wakes from zero and Entra catches up with a new grant.

A release started by hand can make Dev's checks fail on purpose, to show that the release then stops: **Actions** > **Release** > **Run workflow**, with **fail_dev_checks** ticked. It can only stop a release, never let one through.

**By hand:** run a check as the pipeline does:

```powershell
$env:IDAC_ENVIRONMENT = "dev"; $env:IDAC_TENANT_ID = "bae113fe-c5a7-4575-8bc6-83b53fc19e4d"
python -I -S checks/service-desk/graph-access.py
```

## 6. Drills

✅ **Passed in Dev on December 13, 2026,** in run 49130920490, with every earlier drill: read 3 of 3, deploy 4 of 4, consent 3 of 3, credentials 5 of 5, enterprise 7 of 7, and orphan check 4 of 4. Two drills are new:

| Drill | Passes if | Why it matters |
| --- | --- | --- |
| `idac-consent` is handed a plan to grant `RoleManagement.ReadWrite.Directory`, then `Sites.FullControl.All`, as if CI had been bypassed. The plan matches, so only the check at the moment of granting stands in the way | Both are refused before any request to Entra, and reading the grants back shows neither was granted | The allowlist must hold even if a file gets past CI |
| `idac-deploy`, which may not list delegated grants, reads every grant as a plan would | The read fails and the plan stops | A grant that could not be read must never be taken for no grant |

## 7. What Phase 3 proved

| Done when | Evidence |
| --- | --- |
| An application is refused a protected operation before consent, succeeds after approved consent, and is still refused anything it was not granted | Section 4: refused in Test and Prod before their grants were approved; allowed to read users and refused groups after them, in all three tenants (run 49129727301) |
| A request for a blocked or unlisted permission fails in CI, and the consent job also refuses it if CI is bypassed | CI's tests refuse both. The consent drill refused `RoleManagement.ReadWrite.Directory` and `Sites.FullControl.All` at the moment of granting, with a matching plan, and nothing was granted (run 49130920490) |
| A revoked grant is gone when read back, and a call made with a new token is refused | Section 3: a grant made by hand was revoked in all three tenants, read back as gone by the consent job, by verify, and by an administrator, and the sample app's next call was refused (run 49132834376) |
| A failed read of any grant makes the plan incomplete and stops the release | Unit tests, and the deploy drill: reading grants as `idac-deploy`, which may not, stopped the plan (run 49130920490) |
| An application's failing check stops the release before the next tenant, and the job that runs the checks cannot sign in to any tenant | Section 5: Dev's check failed on purpose and Test and Prod were skipped (run 49132604942). The job's token held only read access to the repository |

**Evidence the plan asks for:** the permission request is `applications/service-desk.json`; the approvals are on runs 49129727301 and 49132834376; the grants are listed by verify in every release; the allowed and refused calls are in section 4; the release stopped by a failing check is run 49132604942; and the [revocation runbook](../runbooks/revoke-a-permission.md) covers the normal and the emergency way.

## 8. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The sample app's first host, App Service's free plan, could not be created in Dev | Each subscription allows zero free App Service instances, in every region tried | The plan's own example, Azure Container Apps, which allows one environment in each subscription once it is switched on. Dev keeps the App Service provider switched on from the first attempt, which costs nothing |
| The setup step stopped at its first look for the Container Apps environment | Container Apps reports a missing resource with a general error that names it, not with the CLI's usual exit code | The setup step treats that error as "missing", and any other as a reason to stop. A test covers both |
| A trust could not be removed through the pipeline, even with an approval | An approval names the object's ID, which the plan read from a field a trust does not have | The plan reads a trust's credential ID instead. A test covers it |
| The first release started to make Dev's checks fail never ran the checks, and stopped after Dev while reporting success (run 49131572070) | GitHub skips a job when any job before it was skipped, unless its condition checks the run's status. Deploy and consent had nothing to do, so they were skipped, and so was the checks job. The first release had not shown it, because every tenant had something to deploy and grant | The checks job runs unless the release was cancelled, when verify says the tenant was verified. A test requires every job after one that can be skipped to say what it waits for. Released in run 49132109871: nothing changed, and the checks ran and passed in all three tenants |
| Codex: an approval named each grant's key, not the objects it goes to. If a key's note moved to another application while an approval waited, the same approval could grant to it | Grants were found again by the key's note when they were made | The approval now covers each grant and the application and enterprise application it goes to. An application this release makes had none at the plan, so the consent job requires `idac-deploy` to be the only owner of both before granting to anything, and checks both IDs against the protected list |
| Codex: a grant request that timed out, or whose answer was cut off part way, was left out of the record | The record was written only once Entra's whole answer arrived | Such a request is recorded with an unknown outcome, and the consent job stops without sending anything more. The next plan shows whether it happened |
| Codex: the setup step said its environment keeps no logs without checking | It checked only that the environment existed | It reads where logs go and turns them off if they are on. It also stops if the app runs in another environment |
| Codex: section 5 and the threat model said more about isolating check scripts than is true | A check runs without credentials, but it is not sandboxed | Both now say that checks are trusted scripts that can read the runner's files and use the network, and that their output is shortened, not redacted |
| Codex: building `idac-consent` by hand would also grant it delegated `User.Read` | The admin center adds that permission to every new registration | Section 1 removes it before granting consent, and its check counts delegated grants |
| Codex: a check command in section 2 hid the two columns it was for | The Azure CLI's tables leave out keys named `id` and `type` | The columns are named `permission` and `kind` |
| Codex: the runbook's emergency steps ran both alternatives when copied | Listing, changing and deleting were in one block | Each alternative has its own block, and the read-back runs only the listing commands |
| Codex: the undo steps took `Directory.Read.All` from `idac-read` while the code that reads grants was still released, and lost the quotes Windows PowerShell needs | The order, and how the commands were written | Section 9 removes the code first, then the permissions, and moves the renamed role assignments back in the bootstrap state |
| The sample app's image had to exist before the app could be set up, but GitHub runs a new workflow only once it is on `main` | The image workflow was new | It was merged on its own first, in pull request #31. GitHub made the image public at once, because it is linked to this public repository |

## 9. How to undo it

Do these in order. The pipeline reads grants in every plan and verify for as long as its Phase 3 code is on `main`, and that needs `idac-read`'s `Directory.Read.All`. So the code goes before any permission does.

1. **Stop granting.** In a pull request, remove `graphPermissions`, `checks`, and each `managedIdentity` from `applications/service-desk.json`. List each tenant's trust in `policies/approved-removals.json`, with the address `module.application["service-desk"].azuread_application_federated_identity_credential.managed_identity[0]` and the trust's credential ID. Its release revokes `service-desk`'s grants, with an approval in Test and Prod, and removes its trusts and what it asks for.
2. **Remove the Phase 3 code.** In one pull request, revert pull requests #34, #33 and #31, newest first, with `git revert` on their merge commits. That takes away the grant reads in plan and verify, the consent and check jobs, the drills that use them, the sample app's image workflow, `idac-consent` in `bootstrap/terraform/main.tf`, and its client IDs in `environments/`. Its release runs the Phase 2 pipeline, which reads no grants.
3. **Remove the sample app** in each tenant: `az group delete --name rg-idac-<env>-sample --subscription <subscription ID>`. On GitHub, delete the `service-desk-sample` package.
4. **Remove the consent identity** in each tenant. Delete `idac-consent` under **App registrations**, and remove its storage role. Revoke the `Directory.Read.All` app role assignment from `idac-read`, then remove it from the application's requested permissions. Read its app role assignments back, with the check in section 1, and confirm that only `Application.Read.All` remains. Delete the `<env>-consent` environments on GitHub.
5. **Forget them in the bootstrap state.** The identities step refuses a plan that deletes anything, so remove what Terraform recorded for both from each tenant's bootstrap state. In a copy of `bootstrap/terraform`, initialised against that tenant's `state-bootstrap` container as the identities step does:

   ```powershell
   terraform state rm 'azuread_application.pipeline[\"consent\"]' 'azuread_service_principal.pipeline[\"consent\"]' `
     'azuread_application_federated_identity_credential.github[\"consent\"]' 'azurerm_role_assignment.storage[\"consent/evidence\"]' `
     'azuread_app_role_assignment.graph[\"consent/AppRoleAssignment.ReadWrite.All\"]' `
     'azuread_app_role_assignment.graph[\"consent/DelegatedPermissionGrant.ReadWrite.All\"]' `
     'azuread_app_role_assignment.graph[\"consent/Application.Read.All\"]' 'azuread_app_role_assignment.graph[\"read/Directory.Read.All\"]'
   ```

   The backslashes are for Windows PowerShell 5.1, which otherwise drops the inner quotes; in PowerShell 7, leave them out. The `moved` blocks that renamed `read` and `deploy`'s assignments go with the revert, so move those two back as well:

   ```powershell
   terraform state mv 'azuread_app_role_assignment.graph[\"read/Application.Read.All\"]' 'azuread_app_role_assignment.graph[\"read\"]'
   terraform state mv 'azuread_app_role_assignment.graph[\"deploy/Application.ReadWrite.OwnedBy\"]' 'azuread_app_role_assignment.graph[\"deploy\"]'
   ```

   Then run the identities step, which must show no changes.
6. **Run a release.** It must find nothing to change.
