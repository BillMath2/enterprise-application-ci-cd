# Phase 1: what was built, and how to build it by hand

**Signed off on December 12, 2026.** Everything in Phase 1 is built and tested in all three tenants. Codex reviewed it in two rounds, and all five of its findings were fixed: see section 7.

Phase 1 makes applications from reviewed files, and makes Entra itself refuse what the files never allow. Use this guide to review what was done, or to rebuild it without the scripts. It builds on [Phase 0](phase-0-guide.md), whose [values](phase-0-guide.md#values-used-below) (tenant IDs, storage accounts) are used here too. For every identity and permission, see [Architecture](../architecture.md).

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| - | [Phase diagrams](#phase-diagrams) | Visual reference |
| 1 | [What the pipeline manages in an application](#1-what-the-pipeline-manages-in-an-application) | ✅ Built |
| 2 | [Checks on every pull request](#2-checks-on-every-pull-request) | ✅ Built |
| 3 | [Taking over an existing application](#3-taking-over-an-existing-application) | ✅ Built |
| 4 | [Entra refuses new client secrets](#4-entra-refuses-new-client-secrets) | ✅ |
| 5 | [Drills: what idac-deploy cannot do](#5-drills-what-idac-deploy-cannot-do) | ✅ Dev |
| 6 | [The first approved edit, and a queue behind it](#6-the-first-approved-edit-and-a-queue-behind-it) | ✅ |
| 7 | [Problems found, and how they were fixed](#7-problems-found-and-how-they-were-fixed) | Ongoing |
| 8 | [How to undo it](#8-how-to-undo-it) | Reference |

## Phase diagrams

Phase 1 makes each application's registration match a reviewed file while keeping ownership and credential rules under control.

**From application file to registration.** Show one application definition feeding three separate registrations through the release process.

![](media/phase-1-1.png)

These addresses are configuration at this phase; the sample app and working sign-in arrive later. Checks reject unsafe, shared or wrong-environment addresses before deployment.

**Adoption and the safety boundary.** Show the human handoff into pipeline ownership, with a separate tenant rule enforced by Entra itself.

![](media/phase-1-2.png)

The deploy identity can change only applications it owns. Adoption therefore starts with an administrator's decision, and the normal Prod approval still applies when the release has changes to make.

## 1. What the pipeline manages in an application

**What exists:** each file in `applications/` describes one application in all three tenants. Terraform makes each tenant's app registration match it.

| In the file | In Entra | Notes |
| --- | --- | --- |
| `key` | **Display name**, and **Internal notes** set to `idac:<key>` | The note is how the pipeline finds the application again. Names are not unique in Entra |
| `purpose` | **Description** | |
| Nothing | **Supported account types**: this organization only | Always. The file has no setting for it |
| Nothing | **Owners**: `idac-deploy` only | From `deployObjectId` in the environment file |
| `environments.<tenant>.redirectUris` | **Authentication** > **Web** > **Redirect URIs**, in that tenant only | Checked as described in section 2 |
| `environments.<tenant>.adoptObjectId` | Take over that existing application instead of making one | See section 3 |
| `lifecycle` and `createdFrom` | Only `active` files with `registration` become app registrations | Enterprise applications come in Phase 2, retirement in Phase 9 |
| `businessOwner` and `technicalOwner` | Nothing | Teams, recorded in the file. Never Entra owners, because an owner can add a secret and sign in as the application |
| `graphPermissions`, `roles`, and `signOn` | Nothing yet | Refused until Phase 3 or 4 applies them, so a file never promises what the tenant will not have |

There is no field for a secret or certificate, so a file cannot ask for one.

**Why:** the file is the one record of what should exist. Anything the pipeline manages that differs from the file is changed back at the next release. Prod waits for approval first.

**By hand,** for one tenant. Section 11 of the Phase 0 guide shows how to register the application, set its note, and make `idac-deploy` its only owner. Then:

1. Set its description to the file's `purpose`:

   ```powershell
   '{"description":"<purpose>"}' | Set-Content -Encoding ascii description.json
   az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/applications/<object ID>" --headers "Content-Type=application/json" --body '@description.json'
   ```

2. Add each redirect address for this tenant: **Authentication** > **Add a platform** > **Web**, enter the address, and leave both token boxes cleared. Or:

   ```powershell
   az ad app update --id <object ID> --web-redirect-uris <address> <another address>
   ```

**Check:** in each tenant, the application's name, note, description, owners, and redirect addresses match its file, and it has no secrets or certificates. Every release's verify step checks the owners, secrets, certificates, outside trusts, and account types, and that nothing is left to change.

## 2. Checks on every pull request

**What exists:** the `ci` check refuses a file that breaks any of these rules. Each rule has a test that breaks it on purpose.

| Rule | Why |
| --- | --- |
| A redirect address uses `https`. `http` is allowed only for `localhost` or `127.0.0.1`, and only in Dev | A sign-in sent over plain `http` can be read on the way |
| It has no `*` wildcard, no user name or password, no `#` fragment, and any port is a number from 0 to 65535 | Entra discourages wildcards, and the others have no place in a sign-in address |
| It is at most 256 characters, uses plain characters with no spaces, and has none of `! $ ' ( ) , ;` | Entra refuses these. [Redirect address limits](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url) |
| It is not in another tenant's domain. An address under `dev.barndogcorp.com` belongs to Dev, under `test.barndogcorp.com` to Test, and anywhere else under `barndogcorp.com` to Prod | A Prod application must never send sign-ins to a Dev address, or the other way round |
| No address is used twice, by any application in any tenant. Two spellings of one address count as the same: capitals in the scheme or host, a default port such as `:443`, a missing `/` path, and, for `localhost` and `127.0.0.1`, any port | Whoever receives a sign-in at a shared address could use it for the other application. Entra ignores the port of a localhost address |
| A key matches its file name, and does not start with `idac-` or `drill-` | Those names belong to the pipeline's own identities and to the drills |
| No two environment files share a tenant ID, domain, client ID, or `deployObjectId` | Each identity exists in one tenant only, so a copied ID means a file is wrong |
| Each domain belongs to its tenant ID | Checked by asking Microsoft, as in Phase 0 |
| An application never asks for `graphPermissions`, `roles`, or `signOn` yet | Nothing applies them until Phase 3 or 4 |

**By hand:** run the same checks on your computer, from the repository folder:

```powershell
$env:PYTHONPATH = 'src'
python -m entra_iac validate
```

Or read each changed file against the table above.

**Check:** a pull request that breaks a rule shows a failed `ci` check, with a line such as `FAIL  applications/service-desk.json: prod redirect https://service-desk.dev.barndogcorp.com/signin-oidc is in the dev domain`.

## 3. Taking over an existing application

**What exists:** a manifest can take over an application that already exists, instead of making a new one. An administrator prepares the application first; the [runbook](../runbooks/import-an-application.md) gives every step, in the admin center and from the command line.

**Why:** `idac-deploy` can change only applications it owns, and an owner can act as the application. So a person decides what the pipeline takes over, and nothing else is taken by mistake.

The plan, signed in as `idac-read`, refuses to take over an application unless:

- it was made after December 10, 2026, so the tenant's rule against secrets (section 4) covers it;
- its note is `idac:` followed by the key, and `idac-deploy` is its only owner;
- it has no secret, certificate, or outside trust;
- if it has an enterprise application, `idac-deploy` is that one's only owner too, and it has no secret or certificate;
- it is not on the protected list.

The administrator also confirms that neither the application nor its enterprise application has an app management policy of its own, which would override the tenant's rule. The runbook shows how.

**By hand:** follow the [runbook](../runbooks/import-an-application.md).

**Check:** the plan for that tenant says `adopt`, not `create`. After the release, the application has the same object ID as before.

## 4. Entra refuses new client secrets

✅ **Set in all three tenants on December 12, 2026.**

**What exists:** each tenant's own rule for applications, its default app management policy, with three restrictions. Each is set the same way for applications and for enterprise applications, as the admin center expects:

| Restriction | Admin center name | Value |
| --- | --- | --- |
| `passwordAddition` and `symmetricKeyAddition` | **Block password addition** | On |
| `asymmetricKeyLifetime` | **Restrict max certificate lifetime** | 365 days |

They apply to applications and enterprise applications made after December 10, 2026. Everything the pipeline owns, including `idac-read`, `idac-deploy`, and `service-desk`, was made on December 11. Prod's earlier applications, made on December 1, are left as they are: none has a secret, and the sync application renews its own certificate.

**Why:** the pipeline's checks stop a secret in a file, but not someone with access to the tenant. This rule is enforced by Entra, so it holds even for an administrator, or if CI were bypassed. It does not cover federated credentials, which is why ownership still matters. Microsoft lists app management policies as available without extra licences. [App management policies](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/configure-app-management-policies), [Workload ID features](https://learn.microsoft.com/en-us/entra/workload-id/workload-identities-faqs)

Microsoft had already set one rule in each tenant, which refuses identifier URIs without a unique tenant identifier. This change keeps its settings. Entra does now record it as set by the administrator rather than by Microsoft: see section 7.

**With the script,** as an administrator signed in to the tenant with `az login`. The first command only shows what would change:

```powershell
entra-iac bootstrap dev app-policy
entra-iac bootstrap dev app-policy --apply
```

It reads the rule back afterwards, and stops if Microsoft's rule for identifier URIs has different settings.

**By hand, from the command line.** This replaces the tenant's lists of password and certificate restrictions, which were empty in all three tenants. If a tenant has others, add them to the lists first.

```powershell
$rules = @'
{
  "passwordCredentials": [
    { "restrictionType": "passwordAddition", "state": "enabled", "maxLifetime": null,
      "restrictForAppsCreatedAfterDateTime": "2026-12-10T00:00:00Z" },
    { "restrictionType": "symmetricKeyAddition", "state": "enabled", "maxLifetime": null,
      "restrictForAppsCreatedAfterDateTime": "2026-12-10T00:00:00Z" }
  ],
  "keyCredentials": [
    { "restrictionType": "asymmetricKeyLifetime", "state": "enabled", "maxLifetime": "P365D",
      "restrictForAppsCreatedAfterDateTime": "2026-12-10T00:00:00Z" }
  ]
}
'@
"{`"isEnabled`": true, `"applicationRestrictions`": $rules, `"servicePrincipalRestrictions`": $rules}" | Set-Content -Encoding ascii policy.json
az rest --method PATCH --uri https://graph.microsoft.com/v1.0/policies/defaultAppManagementPolicy --headers "Content-Type=application/json" --body '@policy.json'
```

**In the admin center,** the same rules are under **Entra ID** > **Enterprise apps** > **Application policies**: **Block password addition** and **Restrict max certificate lifetime**. The admin center has no start date, so rules set there cover every application, including Prod's earlier ones. Use it to view the rules; the command line sets them exactly as here.

**Check:**

- `entra-iac bootstrap <environment> app-policy` shows `ready` for all three restrictions.
- Try to add a client secret to `service-desk`: **App registrations** > `service-desk` > **Certificates & secrets** > **New client secret**. Entra refuses. From the command line, the refusal is `HTTP 400` with the code `CredentialTypeNotAllowedAsPerAppPolicy`.

| Tenant | Set | Result |
| --- | --- | --- |
| Dev | December 12, 2026 | All three restrictions read back as set. Microsoft's identifier URI rule kept its settings. The drill in section 5 was refused with `CredentialTypeNotAllowedAsPerAppPolicy` |
| Test | December 12, 2026 | All three restrictions read back as set. Microsoft's identifier URI rule kept its settings. An administrator's attempt to add a client secret to `service-desk` was refused with `CredentialTypeNotAllowedAsPerAppPolicy` |
| Prod | December 12, 2026 | The same. Prod's earlier applications, made on December 1, are outside the rule |

## 5. Drills: what idac-deploy cannot do

✅ **Run in Dev on December 12, 2026, and all passed,** in run 48979801123. After the review's fixes were merged, run 48995489955 passed all 14 again. The **Drills** workflow gained a `credentials` job, and the interrupted-run drill gained one case. Start it as in Phase 0: **Actions** > **Drills** > **Run workflow**.

| Drill | Signs in as | Passes if |
| --- | --- | --- |
| Change `idac-read`'s application | `idac-deploy` | Entra refuses. It sends the note the application already has, so even success would change nothing |
| Add a secret to `idac-read` | `idac-deploy` | Entra refuses |
| Add a secret to `idac-deploy` itself | `idac-deploy` | Entra refuses |
| Make `idac-read` trust an outside identity | `idac-deploy` | Entra refuses. The trust names an issuer that cannot exist |
| Add a secret to the drill's own application, which `idac-deploy` owns | `idac-deploy` | Entra refuses because of the rule in section 4, and the application has no secret afterwards |
| Take over `idac-read`'s application | `idac-read` | The plan refuses, because `idac-deploy` does not own it |

If Entra ever allowed one of these, the drill would fail and try to undo it at once. It then says either that nothing was left behind, or what an administrator must delete. It never prints a secret, and a secret it made would stop working within the hour anyway.

**Result:** 14 of 14 drills passed, including Phase 0's. The four attempts on objects `idac-deploy` does not own were refused with `HTTP 403`. The secret on its own application was refused with `HTTP 400: CredentialTypeNotAllowedAsPerAppPolicy`. The takeover of `idac-read`'s application was refused by the plan. Afterwards Dev held only `idac-read`, `idac-deploy`, and `service-desk`, with no secrets or certificates, each pipeline identity trusting only its own GitHub environment. The drill's own application was deleted.

**By hand:** these drills sign in as `idac-deploy`, which only a GitHub job can do, so they cannot be repeated by hand. An administrator can change any application, so for an administrator only the tenant rule refuses: try adding a client secret to `service-desk`, as in section 4.

## 6. The first approved edit, and a queue behind it

✅ **Done on December 12, 2026,** through pull request #23.

**What exists:** `service-desk` has one redirect address in each tenant, under that tenant's own domain:

| Tenant | Redirect address |
| --- | --- |
| Dev | `https://service-desk.dev.barndogcorp.com/signin-oidc` |
| Test | `https://service-desk.test.barndogcorp.com/signin-oidc` |
| Prod | `https://service-desk.barndogcorp.com/signin-oidc` |

Nothing answers at these addresses yet. The sample web app that will use them comes in Phase 3. No DNS record points to them, so nobody else can receive a sign-in there.

**Why:** this was Phase 1's first change that needed approval in Prod. While it waited, two more releases were started, to show that releases queue for a tenant instead of cancelling each other. Phase 0 tested the queue only with nothing waiting for approval.

Before merging, a plan made in each tenant by the administrator showed one change: `update module.application["service-desk"].azuread_application.this (web)`, in which only the redirect addresses differed.

| Release | Started by | Dev | Test | Prod |
| --- | --- | --- | --- | --- |
| 48990107176 | Merging #23 | Changed `web`, verified | Changed `web`, verified | Planned, waited for approval, then changed `web`, verified |
| 48990506074 | Started by hand while Prod waited | No changes | No changes | Waited its turn, then no changes |
| 48990517334 | Started by hand while Prod waited | No changes | No changes | Waited its turn, then no changes |

Times in Prod, in UTC:

| Release | Plan started | Deploy | Verify ended |
| --- | --- | --- | --- |
| 48990107176 | 15:15:57 | 15:27:55 to 15:28:22, after the repository owner approved | 15:28:53 |
| 48990506074 | 15:28:57 | Skipped: nothing to change | 15:29:40 |
| 48990517334 | 15:29:43 | Skipped: nothing to change | 15:30:25 |

Each release in Prod started only after the one before it had finished, and none was cancelled. A search of the 5,409 lines in their logs found no token or secret.

**Only the managed field changed.** A snapshot of `service-desk` taken in each tenant before and after compared 66 properties. Only `web.redirectUris`, and `web.redirectUriSettings`, which Entra keeps in step with it, changed. The object ID, owners, and everything else stayed the same.

**To make a plan from your computer** before merging, as was done here, sign in to the tenant with `az login` as its administrator. Then, from the repository folder, with that tenant's values from Phase 0's [values table](phase-0-guide.md#values-used-below):

```powershell
az account set --subscription <the tenant's subscription ID>
Push-Location terraform\stacks\deploy
$env:ARM_USE_CLI = 'true'
terraform init -reconfigure "-backend-config=storage_account_name=<storage account>" "-backend-config=tenant_id=<tenant ID>"
terraform plan -lock=false -var environment=<dev, test or prod> -var tenant_id=<tenant ID> -var deploy_object_id=<deployObjectId> -var "manifests=<repository folder>\applications"
Pop-Location
```

`-lock=false` stops the plan holding the state lock, so it cannot get in a release's way. Never run `terraform apply` from your computer: changes go through the pipeline.

**By hand:** add the address as in section 1, step 2. To start a release without merging anything, open **Actions** > **Release** > **Run workflow** on `main`. To approve Prod, open the run and select **Review deployments**, tick **prod**, and select **Approve and deploy**.

**Check:**

- In each tenant, **App registrations** > `service-desk` > **Authentication** lists only that tenant's address.
- To compare an application before and after a change:

  ```powershell
  az rest --method GET --uri "https://graph.microsoft.com/v1.0/applications/<object ID>" > before.json
  # after the release
  az rest --method GET --uri "https://graph.microsoft.com/v1.0/applications/<object ID>" > after.json
  Compare-Object (Get-Content before.json) (Get-Content after.json)
  ```

## 7. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| The admin center can refuse to edit a rule that was set from the command line | It expects each rule to be set the same way for applications and for enterprise applications, and shows "modified outside of this interface" otherwise | The step sets both. Found in Microsoft's documentation, before anything was set |
| Setting the rule in Dev stopped at its own last check | Any change to the policy makes Entra record Microsoft's identifier URI rule as set by the administrator: its read-only `isStateSetByMicrosoft` turned false. The rule's settings did not change, and it is still on. Microsoft no longer decides that rule's on or off state in Dev | The check now compares the rule's settings, and reports the marker instead of stopping. The new restrictions had been set and read back before it stopped |
| Codex: taking over an older application would escape the tenant's rule | The rule covers only applications made after December 10, 2026, and a policy assigned to one application overrides it | The plan refuses an application made on or before that date. The runbook has the administrator confirm that neither the application nor its enterprise application has a policy of its own |
| Codex: two spellings of one redirect address were not seen as the same, and a port like `:garbage` was accepted | Addresses were compared as text, and the port was never read | Addresses are compared as Entra would compare them, and a port must be a number in range |
| Codex: a drill that could not undo a mistaken change would still say it had | The drill did not check the answer to its undo | It now checks, and otherwise names what an administrator must delete |
| Codex: the runbook added `idac-deploy` as an owner in the admin center, and read the tenant plan before merging | The owner list there offers people, not applications, and plans run only after a merge | The runbook uses the commands for owners, and reads the plan in the release |

## 8. How to undo it

- **The redirect addresses:** revert the pull request that added them. The revert goes through the pipeline like any change.
- **The tenant rule:** in the admin center, open **Entra ID** > **Enterprise apps** > **Application policies**, and turn **Block password addition** and **Restrict max certificate lifetime** off. If the admin center will not edit them, send the command in section 4 with `"state": "disabled"` in place of `"state": "enabled"`. Until then, nobody can add a client secret to an application made after December 10, 2026, which is the point.
