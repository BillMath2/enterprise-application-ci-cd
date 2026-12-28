# Phase 6: what was built, and how to build it by hand

**In progress.** The code is done, and the identity it needs exists in all three tenants. No tenant has a Conditional Access policy yet. This guide records each step as it is done, and the steps still to come are listed in section 8. Codex reviews the phase, and it is signed off, only once every item on its done-when list is met.

Phase 6 manages Conditional Access policies from files, the way earlier phases manage applications. A mistake here can lock everyone out of a tenant, so every policy starts in report-only, leaves the emergency accounts out, and is checked with Entra's What If API before it is enforced. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md) to [Phase 5](phase-5-guide.md) guides, whose values are used here too.

Commands are for PowerShell. Replace anything in `<angle brackets>`. `$sub`, `$rg`, `$acct`, `$me`, and `$base` are set as in [Phase 0, section 7](phase-0-guide.md#7-private-storage), for the tenant you are working in.

## Contents

| # | Section | Status |
| --- | --- | --- |
| - | [Phase diagrams](#phase-diagrams) | Visual reference |
| 1 | [Decisions made with the engineer](#1-decisions-made-with-the-engineer) | Ongoing |
| 2 | [What Phase 6 found out first](#2-what-phase-6-found-out-first) | ✅ Read in all three tenants on December 20, 2026 |
| 3 | [The policy files](#3-the-policy-files) | ✅ Merged on December 20, 2026. No tenant has them yet |
| 4 | [The policy identity and its state](#4-the-policy-identity-and-its-state) | ✅ Set up in all three tenants on December 20, 2026 |
| 5 | [What the pipeline does](#5-what-the-pipeline-does) | ✅ Released on December 20, 2026. Nothing to change yet |
| 6 | [The What If sign-ins](#6-the-what-if-sign-ins) | ✅ Released on December 20, 2026, with each tenant's accounts recorded. Nothing to ask yet |
| 7 | [Prod's licenses](#7-prods-licenses) | ✅ Assigned on December 21, 2026 |
| 8 | [Still to do](#8-still-to-do) | ⏳ |
| 9 | [Problems found, and how they were fixed](#9-problems-found-and-how-they-were-fixed) | None yet |
| 10 | [Done when, and where it stands](#10-done-when-and-where-it-stands) | ⏳ |

## Phase diagrams

**Outcome:** manage the conditions for signing in through reviewed policy files, with a staged rollout and a way to recover access. **Status as recorded in this guide:** the code, policy identities, and empty policy state are ready; no tenant has a policy yet. The diagrams show the prepared workflow and the rollout still to do.

### Policy changes have their own identity and state

This is the policy branch of the shared release pipeline. Use separate lanes for the reader, the approver, and the policy writer when turning it into an illustration. The policy job runs after application deployment, alongside the consent job when both have changes.

```text
 [Policy files] + [Environment's group IDs] + [Expected What If scenarios]
                                  |
                                  v
                   [Pull request: offline checks]
                                  |
                             merge to main
                                  |
                                  v
              [PLAN: idac-read, cannot change the tenant]
                     |                         ^
                     |                         |
                     |             [Existing application IDs]
                     |             [Read from application state]
                     v
              [Policy changes to apply?] -- no --> [VERIFY below]
                     |
                    yes
                     v
              [Human approval in Test and Prod]
              [Also in Dev for the first cutover]
                     |
                     v
              [POLICIES: idac-policy]
              [Fresh plan must match the reviewed changes]
              [Apply to Entra; record separate policy state]
                     |
                     v
              [VERIFY: idac-read]
              [Read back settings; no changes left]
              [Compare What If with expected policies]
                     |
                     v
              [Application checks also pass]
                     |
                     v
              [Next environment may start]

 Same commit:  [Dev] -- verified --> [Test] -- verified --> [Prod]
 Any failed gate stops promotion. Each tenant has its own identities and state.
```

Applications targeted by a policy must already exist from an earlier release. What If checks which policies would apply; actual sign-in tests are separate evidence. When no policies are present, as now, verify has no policy scenarios to evaluate. The pipeline details are in [section 5](#5-what-the-pipeline-does), and the scenarios are in [section 6](#6-the-what-if-sign-ins).

### Rollout separates observation from enforcement

Everything below is pending in the guide's recorded status. Show the emergency-account exclusion as a boundary around every policy, and show the administrator's cutover action separately from the automated release.

```text
                 PENDING ROLLOUT: DEV, THEN TEST, THEN PROD

 [Prepare licenses, emergency and pilot groups, and sign-in methods]
                                  |
                                  v
 [Create all five policies in REPORT-ONLY; exclude emergency accounts]
                                  |
                                  v
 [Compare What If with deliberate sign-ins and available observations]
                                  |
                    evidence reviewed before enforcement
                                  |
                                  v
 [BASELINE CUTOVER: a release that changes nothing else]
 [Administrator turns off security defaults at the approval gate]
 [Approve and enforce the four baseline policies; verify immediately]
        |                                                  |
        | succeeds                                         | fails
        v                                                  v
 [Baseline in force]                          [Emergency access + recovery]
 [Require MFA]                                [Correct policies and verify]
 [Stronger sign-in for administrators]
 [Block legacy authentication]
 [Block device-code sign-in]
        |
        v
 [Separate release: service-desk pilot requires phishing-resistant sign-in]
        |
        v
 [Test real sign-ins; review results]
        |
        v
 [Separate release: expand service-desk's policy to everyone]

 All stages: emergency accounts stay excluded; recovery is rehearsed in Dev.
```

The observation decision and lab exception are in [section 1](#1-decisions-made-with-the-engineer); the sign-in methods, Microsoft-managed policies, and the recovery drill remain on [section 8's list](#8-still-to-do). A passing simulation or elapsed observation period alone does not prove that real sign-in works.

## 1. Decisions made with the engineer

- **At most two days of report-only in Prod** (December 15, 2026), with all five policies observed together, where Microsoft recommends at least a week for each. It is recorded as a lab exception: only the owner signs in, so a longer wait adds no sign-ins to review. The gate is a set of deliberate sign-ins compared with What If, not elapsed time. The plan has said so since pull request 59.
- **The emergency accounts are left out of every policy** (December 15, 2026). CI refuses a policy that does not exclude the emergency group, and so does each plan.
- **`service-desk` asks for a passkey** (December 20, 2026). Its policy asks for a phishing-resistant method. It is created with the other four, in report-only, and enforced last: first for a pilot group, then for everyone. test1 registers a passkey in each tenant before its pilot starts.
- **No licenses until the code is written and tested** (December 15, 2026). Then, after the usage reset, Entra ID P2 trials start in Dev and Test, and only with the engineer's approval. Prod already has four P2 licenses. The emergency and pilot groups wait for the trials, because a role-assignable group needs P1.
- **The accounts What If names** (December 20, 2026). In Prod, which has two emergency accounts, the check uses the one named like Dev's and Test's. One of Prod's four synced accounts was picked for the synced sign-in.
- **Four licenses in Prod, and no more** (December 21, 2026). They go to the accounts the sign-ins use: `admin`, test1, test2, and the synced account (section 7). The policies also cover the owner's personal account and three other synced accounts, which have none. That is a lab exception to Microsoft's terms, which expect a license for each account a policy covers. Conditional Access does not check, so the policies apply to them all the same.
- **Less testing** (December 21, 2026). The engineer asked to keep the testing to a minimum: a lab shows that the policies work, and need not try every case. So there are fewer sign-ins by hand, no separate check that every covered account can complete MFA, a shorter lockout drill, and no test of restoring security defaults. Whether report-only collects results under security defaults is read from Dev's own sign-ins. The dropped tests are in [Tests to consider for later releases](../future-tests.md).

## 2. What Phase 6 found out first

✅ **Read on December 20, 2026,** as each tenant's administrator, with only `GET` requests to Microsoft Graph. Nothing changed.

| Question | Answer |
| --- | --- |
| How does Prod's directory sync sign in? | **As an application, not a user.** No account holds the **Directory Synchronization Accounts** or **On Premises Directory Sync Account** role. Prod has one Entra Connect sign-in application, whose name starts with `ConnectSyncProvisioning`, and its last sync was that day. Conditional Access policies for users do not apply to applications, so the policy asking everyone for MFA cannot stop sync |
| How many Prod accounts would the policies cover? | **8 of 10.** Prod has 10 accounts, all enabled, all members, 4 of them synced. The two emergency accounts are left out |
| How many licenses does Prod have? | **4 Entra ID P2, with 1 assigned,** to the everyday administrator. Conditional Access works with any P1 or P2 in the tenant, but Microsoft's terms expect a license for each account a policy covers. The other 3 were assigned on December 21, 2026: section 7 |
| How many accounts do Dev and Test have? | **5 each,** all enabled members, none synced. Neither has a license yet |
| Do test1, test2, and the everyday administrator exist once in each tenant? | **Yes.** Each matched exactly one account on that tenant's own domain. Their object IDs are in section 6 |
| Who else is a Global Administrator? | Besides the everyday administrator and the emergency accounts: the account that signed up each of Dev and Test, and the owner's personal account in Prod. The policy for administrators covers them too, so each needs a phishing-resistant method before that policy is enforced |

**By hand,** signed in to each tenant as its administrator:

```powershell
# One account, by sign-in name. Prints only its object ID.
az rest --url "https://graph.microsoft.com/v1.0/users?`$filter=userPrincipalName eq 'test1@<the tenant's domain>'&`$select=id" --query "value[].id" -o tsv

# Licenses.
az rest --url "https://graph.microsoft.com/v1.0/subscribedSkus" --query "value[].{sku:skuPartNumber, enabled:prepaidUnits.enabled, assigned:consumedUnits}" -o table

# In Prod: whether sync is on, and who holds the sync roles.
az rest --url "https://graph.microsoft.com/v1.0/organization?`$select=onPremisesSyncEnabled,onPremisesLastSyncDateTime"
foreach ($role in "Directory Synchronization Accounts", "On Premises Directory Sync Account") {
  $id = az rest --url "https://graph.microsoft.com/v1.0/roleManagement/directory/roleDefinitions?`$filter=displayName eq '$role'" --query "value[0].id" -o tsv
  az rest --url "https://graph.microsoft.com/v1.0/roleManagement/directory/roleAssignments?`$filter=roleDefinitionId eq '$id'" --query "length(value)"
}
az rest --url "https://graph.microsoft.com/v1.0/servicePrincipals?`$filter=startswith(displayName,'ConnectSyncProvisioning')&`$select=id" --query "length(value)"
```

In Prod, both roles show `0`, and the last command shows `1`.

## 3. The policy files

✅ **Merged on December 20, 2026** (pull requests 60 and 61). Each policy is a file in `policies/conditional-access/`, named `idac:<key>` in each tenant. A file lists the tenants that have the policy, with its state in each: `off`, `report-only`, or `on`. No file lists a tenant yet, so no tenant has any of them.

| Policy | Who | Which applications | When | Asks for |
| --- | --- | --- | --- | --- |
| `require-mfa` | Everyone | All | Always | MFA |
| `admin-phishing-resistant-mfa` | Holders of 14 administrator roles, listed in the file | All | Always | A phishing-resistant method, such as a passkey |
| `block-legacy-auth` | Everyone | All | Exchange ActiveSync and other older clients | Blocked |
| `block-device-code` | Everyone | All | A sign-in with a code typed on another device | Blocked |
| `service-desk-passkey` | The `pilot` group | `service-desk` | Always | A phishing-resistant method |

Every policy excludes the `emergency` group. MFA and phishing-resistant MFA are Microsoft's built-in authentication strengths, which have the same IDs in every tenant: `00000000-0000-0000-0000-000000000002` and `00000000-0000-0000-0000-000000000004`.

**What CI refuses:** a policy that does not exclude the emergency group, or that covers it; one that covers more than one kind of user (everyone, roles, or groups); a role whose template ID is not in `terraform/modules/conditional-access/directory-roles.json`; an application the pipeline does not make; a tenant that lists a policy without recording, in its environment file, every group the policy names; and a key that is not its file's name. Terraform refuses a policy without the emergency exclusion as well, before it changes anything.

**By hand,** once the groups exist (section 8), as the tenant's administrator, for each file:

1. In the Entra admin center, open **Conditional Access** > **Policies** > **New policy**. Name it `idac:<key>`.
2. **Users** > **Include**: **All users**, or **Select users and groups** > **Directory roles** and the file's roles, or the `pilot` group. **Exclude**: the `emergency` group.
3. **Target resources** > **Include**: **All resources**, or **Select resources** and `service-desk`.
4. **Conditions**, only where the file sets them: **Client apps** > **Exchange ActiveSync clients** and **Other clients**, or **Authentication flows** > **Device code flow**.
5. **Grant**: **Block access**, or **Grant access** > **Require authentication strength** and **Multifactor authentication** or **Phishing-resistant MFA**.
6. **Enable policy**: **Report-only**. Never create a policy already **On**. Select **Create**.

**Check:** the policy list shows the name with the state the file gives this tenant.

## 4. The policy identity and its state

✅ **Set up in all three tenants on December 20, 2026** (pull request 62), with `entra-iac bootstrap <env> storage --apply`, then `identities --apply`, then `github --apply`, in Dev, then Test, then Prod. A second preview showed nothing left to change in each tenant.

| Identity | Graph permissions | Storage | GitHub environment | Approval |
| --- | --- | --- | --- | --- |
| `idac-policy` (new) | `Policy.Read.All`, `Policy.ReadWrite.ConditionalAccess` | Contributor on `state-policy` and `evidence`; Reader on `state-deploy` | `dev-policy`, `test-policy`, `prod-policy` | Test and Prod, with no administrator bypass |
| `idac-read` | Adds `Policy.Read.All` | Adds Reader on `state-policy` | Unchanged | Unchanged |

`Policy.ReadWrite.ConditionalAccess` can change every Conditional Access policy in the tenant, and also security defaults, so a mistake could lock everyone out. That is why it has an identity and an environment of its own, and why Test and Prod wait for an approval. `idac-policy` reads `state-deploy` to learn the client IDs of the applications a policy names. `Policy.Read.All` lets `idac-read` read the policies and ask What If, and change nothing.

`state-policy` is a new container in each tenant's storage account. It holds the policies' Terraform state, apart from the applications', so `idac-deploy` cannot touch it.

| Tenant | `idac-policy` client ID |
| --- | --- |
| Dev | `e5e58e93-9832-40df-bdb6-75fa5af17f0e` |
| Test | `43976028-21b1-49ad-84f5-e95f6647f1cf` |
| Prod | `84e2cda2-2522-4160-85de-1509ff1cf5d4` |

**By hand,** as the tenant's administrator:

1. Create the container, give yourself write access to it, and create the first, empty policy state. `idac-read` is not allowed to create it.

   ```powershell
   az storage container-rm create --name state-policy --storage-account $acct --resource-group $rg --public-access off
   az role assignment create --assignee-object-id $me --assignee-principal-type User --role "Storage Blob Data Contributor" --scope "$base/state-policy"
   Push-Location <repository folder>\terraform\stacks\policy
   $env:ARM_USE_CLI = 'true'
   terraform init -reconfigure "-backend-config=storage_account_name=$acct" "-backend-config=tenant_id=<tenant ID>"
   Pop-Location
   ```

2. In the admin center, go to **App registrations** > **New registration**. Name it `idac-policy`, for this organizational directory only, with no redirect address. In **Branding & properties**, set its notes to `Created by bootstrap/terraform. Do not edit by hand.` Add no owners.
3. Under **API permissions**, remove the delegated `User.Read` permission. Then add two **application** permissions for Microsoft Graph, `Policy.Read.All` and `Policy.ReadWrite.ConditionalAccess`, and select **Grant admin consent**.
4. Under **Certificates & secrets** > **Federated credentials**, add one credential for **GitHub Actions deploying Azure resources**, as for `idac-consent` in [Phase 3](phase-3-guide.md), with environment `<dev, test or prod>-policy` and this subject:

   ```text
   repo:BillMath2@214894313/enterprise-application-ci-cd@1491718364:environment:<dev, test or prod>-policy
   ```

5. Give its enterprise application **Storage Blob Data Contributor** on the `state-policy` and `evidence` containers, and **Storage Blob Data Reader** on `state-deploy`, and nothing else.
6. For `idac-read`, add the **application** permission `Policy.Read.All` and grant admin consent. Give it **Storage Blob Data Reader** on `state-policy`.
7. On GitHub, under **Settings** > **Environments**, create `<dev, test or prod>-policy`. Under **Deployment branches and tags**, choose **Selected branches and tags**, and add only `main`. In Test and Prod, add yourself as a required reviewer and turn off **Allow administrators to bypass**. Add three variables: `AZURE_TENANT_ID`, `AZURE_CLIENT_ID` (the new client ID), and `STATE_STORAGE_ACCOUNT`.
8. Record the client ID under `clientIds.policy` in `environments/<dev, test or prod>.json` (pull requests 63 and 64).

**Check:**

```powershell
$graph = az ad sp show --id 00000003-0000-0000-c000-000000000000 | ConvertFrom-Json
$names = @{}; $graph.appRoles | ForEach-Object { $names[$_.id] = $_.value }
foreach ($name in "idac-policy", "idac-read") {
  $sp = az ad sp list --display-name $name --query "[0].id" -o tsv
  $held = (az rest --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appRoleAssignments" | ConvertFrom-Json).value
  "$name : " + (($held | Where-Object resourceId -eq $graph.id | ForEach-Object { $names[$_.appRoleId] } | Sort-Object) -join ', ')
}
gh api repos/BillMath2/enterprise-application-ci-cd/environments/<dev, test or prod>-policy --jq '{bypass: .can_admins_bypass, rules: [.protection_rules[].type]}'
gh api repos/BillMath2/enterprise-application-ci-cd/environments/<dev, test or prod>-policy/deployment-branch-policies --jq '[.branch_policies[].name]'
```

`idac-policy` must hold exactly `Policy.Read.All, Policy.ReadWrite.ConditionalAccess`. `idac-read` must hold `Application.Read.All, Directory.Read.All, Policy.Read.All, Synchronization.Read.All`. Every environment must show `bypass: false` and the branch list `["main"]`. In Test and Prod it must also show a `required_reviewers` rule.

## 5. What the pipeline does

✅ **Released on December 20, 2026** (pull request 65, run `50674794090`). In each tenant, plan and verify planned the empty policy state and found nothing to change, and the policy job was skipped.

| Step | Identity | What it does with policies |
| --- | --- | --- |
| Plan | `idac-read` | After the application plan, plans `terraform/stacks/policy`, without a lock, because a lock is a write. A policy gets the client IDs of the applications it names from the deployment state, so it can name only an application an earlier release made. Refuses: anything that is not a Conditional Access policy; a policy that would be created already on; one that does not exclude the emergency group; and a removal not approved in advance in `policies/approved-removals.json`. Shows each change of state, such as `enabledForReportingButNotEnforced to enabled`, so the approval covers exactly that. Saves the plan to evidence |
| Policies | `idac-policy` | Runs only when a policy changes, after deploy and beside the grant step, in the `<env>-policy` environment. Test and Prod wait for an approval. Plans again, and stops if anything differs from the approved plan, if the plan is over 24 hours old, or if a newer release has started. Checks the same rules again, records its start, applies, and records its finish |
| Verify | `idac-read` | Nothing may be left to change in either state. Lists each policy this tenant has, with its state. Asks What If about each sign-in in section 6 |

`dev-policy` has no approval. For the release that replaces security defaults in Dev, a reviewer is added to it by hand first, and taken off after: see section 8.

**By hand,** there is nothing extra to do: section 3 makes each policy, and its state is chosen there. The pipeline's own record is in the evidence container, under `plans/<run>/policy.json` and `policies/<commit>/<run>/`.

## 6. The What If sign-ins

✅ **Released on December 20, 2026** (pull requests 66 and 67, runs `50680117543` and `50683189471`). No tenant has a policy yet, so verify asks nothing.

`policies/what-if.json` lists seven sign-ins and the policies each should meet. Once a tenant has a policy in report-only or on, verify asks Entra's What If API about each one, as `idac-read`, and fails unless exactly the expected policies apply. Report-only policies count, so this works before anything is enforced. A policy the tenant does not have, or has off, is left out of what is expected. Policies made outside this repository, such as the ones Microsoft adds, are printed but not judged.

| Sign-in | Policies that apply |
| --- | --- |
| test1 opens `service-desk` in a browser | `require-mfa`, `service-desk-passkey` |
| test2 signs in to the Azure portal | `require-mfa` |
| An administrator signs in to the Azure portal | `require-mfa`, `admin-phishing-resistant-mfa` |
| test1 signs in to the Azure CLI with a code typed on another device | `require-mfa`, `block-device-code` |
| test1 reaches Exchange Online with an older mail client | `require-mfa`, `block-legacy-auth` |
| An emergency account signs in to the Azure portal | None |
| A synced account signs in to the Azure portal (Prod only) | `require-mfa` |

Microsoft's applications are named by their client IDs: the Azure portal `c44b4083-3bb0-49c1-b47d-974e53cbdf3c`, the Azure CLI `04b07795-8ddb-461a-bbee-02f9e1bf7b46`, and Exchange Online `00000002-0000-0ff1-ce00-000000000000`. `service-desk`'s client ID comes from what verify found.

Each environment file records the accounts by a short name and object ID, never by sign-in name. CI refuses a tenant with a policy in report-only or on that does not record every account its sign-ins name.

| Tenant | `admin` | `emergency` | `test1` | `test2` | `synced` |
| --- | --- | --- | --- | --- | --- |
| Dev | `6e117189-f9ca-429b-a092-e2ecb76e3116` | `6c692efb-6762-4552-96ad-18a1b7da34c5` | `cfe80ff8-04dc-4ba2-b91d-92995b9f389e` | `b76cdea9-a6c0-4a05-8328-38d5bc7f6237` | None |
| Test | `e81fc73b-b30c-472e-b3be-2962dd396f0d` | `c47e144c-0958-476c-acb2-edc1d347f172` | `9c07a6ef-de40-48ef-a68c-d9fd37aff416` | `0cea2131-ff38-4d17-9667-a1171e8ec153` | None |
| Prod | `cd62760e-4e1b-4222-9ac5-ebeceacbd0da` | `8921e2dc-1c77-4c39-8fd4-729a003fe6da` | `1b769dfe-aca8-49a5-b6fe-e504d9c1949c` | `5696fd2e-c094-4fff-91df-3d3931b3ec95` | `b837d425-abd0-439c-a341-9864d730d48d` |

**By hand,** the admin center's What If tool asks the same question: **Conditional Access** > **Policies** > **What If**. Choose the user, the application, and the client app (and, for the device-code sign-in, **Authentication flows** > **Device code flow**), then **What If**. The **Policies that will apply** tab must list the policies in the table. Or ask Graph, signed in as the tenant's administrator:

```powershell
@{
  signInIdentity      = @{ '@odata.type' = '#microsoft.graph.userSignIn'; userId = '<object ID from the table>' }
  signInContext       = @{ '@odata.type' = '#microsoft.graph.applicationContext'; includeApplications = @('<client ID>') }
  signInConditions    = @{ clientAppType = 'browser' }
  appliedPoliciesOnly = $true
} | ConvertTo-Json -Depth 5 | Out-File -Encoding ascii what-if.json
az rest --method POST --url "https://graph.microsoft.com/v1.0/identity/conditionalAccess/evaluate" --body "@what-if.json" --headers "Content-Type=application/json" --query "value[].displayName"
Remove-Item what-if.json
```

For the device-code sign-in, add `authenticationFlow = @{ transferMethod = 'deviceCodeFlow' }` to `signInConditions`, with `clientAppType = 'mobileAppsAndDesktopClients'`.

## 7. Prod's licenses

✅ **Assigned on December 21, 2026,** as Prod's administrator, with Microsoft Graph. Prod keeps its four Entra ID P2 licenses and gets no more: see section 1.

| Account | License |
| --- | --- |
| `admin` | Already had one |
| `test1` | Assigned |
| `test2` | Assigned |
| `synced` | Assigned |

That uses all four. The policies also cover the owner's personal account and Prod's three other synced accounts, which have no license, as section 1 records. The emergency accounts need none, because no policy applies to them.

None of the three had a usage location, which Entra needs before it assigns a license. Each was given `US`, the tenant's country and the administrator's usage location. The synced account's was set in the cloud, and Prod's next directory sync, at 14:41 UTC, left it in place.

**By hand,** in the Microsoft 365 admin center, for each of the three: **Users** > **Active users** > the account > **Licenses and apps**. Choose **United States** under **Select location**, tick **Microsoft Entra ID P2**, and select **Save changes**. Or with Graph, signed in as Prod's administrator, with the object IDs from section 6:

```powershell
$sku = az rest --url "https://graph.microsoft.com/v1.0/subscribedSkus" --query "value[?skuPartNumber=='AAD_PREMIUM_P2'].skuId | [0]" -o tsv
@{ usageLocation = 'US' } | ConvertTo-Json | Out-File -Encoding ascii location.json
@{ addLicenses = @(@{ skuId = $sku; disabledPlans = @() }); removeLicenses = @() } | ConvertTo-Json -Depth 4 | Out-File -Encoding ascii license.json
foreach ($id in "<test1's object ID>", "<test2's>", "<the synced account's>") {
  az rest --method PATCH --url "https://graph.microsoft.com/v1.0/users/$id" --body "@location.json" --headers "Content-Type=application/json" --output none
  az rest --method POST --url "https://graph.microsoft.com/v1.0/users/$id/assignLicense" --body "@license.json" --headers "Content-Type=application/json" --output none
}
Remove-Item location.json, license.json
```

**Check,** after a minute, because a new license takes a moment to show:

```powershell
az rest --url "https://graph.microsoft.com/v1.0/subscribedSkus" --query "value[?skuPartNumber=='AAD_PREMIUM_P2'].{enabled:prepaidUnits.enabled, assigned:consumedUnits}" -o table
az rest --url "https://graph.microsoft.com/v1.0/users/<object ID>?`$select=usageLocation,assignedLicenses" --query "{location:usageLocation, licenses:length(assignedLicenses)}"
```

The first must show `4` enabled and `4` assigned. The second must show `US` and `1` for each of the three.

## 8. Still to do

Each needs the engineer's approval before it touches a tenant, and is recorded here as it is done. The [trial checklist](../trial-checklist.md) puts these steps, and those of Phases 7 to 9, in order for the trials, with what each should show.

| Step | Where | Status |
| --- | --- | --- |
| Start the Entra ID P2 trials, after the usage reset | Dev, Test | ⏳ |
| Create the role-assignable `emergency` group, holding exactly that tenant's emergency accounts, and the `pilot` group with test1. Record both under `groups` in the environment file | All three | ⏳ |
| Turn on the sign-in methods the policies need. Every administrator, including the other Global Administrators in section 2, registers and tests a phishing-resistant method. test1, and in Prod the synced account, register an MFA method | All three | ⏳ |
| Create the five policies in report-only, and run the What If sign-ins. Then sign in by hand: `admin` to the Azure portal, test1 to `service-desk`, test1 to the Azure CLI with a code typed on another device (`az login --use-device-code --allow-no-subscriptions --tenant <the tenant's domain>`), an emergency account to the Azure portal, and in Prod the synced account to the Azure portal. In Dev, the sign-in log also shows whether report-only policies collect results while security defaults are on | Dev, then Test, then Prod | ⏳ |
| Replace security defaults with the four baseline policies, in a release that changes nothing else, and time the gap | Dev, then Test, then Prod | ⏳ |
| Register a passkey for test1, then enforce `service-desk-passkey` for the pilot group, then for everyone | Dev, then Test, then Prod | ⏳ |
| List the Microsoft-managed policies after each cutover, exclude the emergency accounts, and set each on or off on purpose | All three | ⏳ |
| An emergency account signs in and turns one policy off using [the runbook](../runbooks/emergency-access.md#the-drill-in-dev), and the next release puts it back | Dev | ⏳ |

What If alone covers test2's sign-in, and the older mail client, which cannot be tried by hand because no tenant has mailboxes. Three tests were dropped on December 21, 2026, to keep the testing small: a check that every covered account can complete MFA, a timed lockout drill with a second administrator, and finding out whether security defaults can be restored. They are in [Tests to consider for later releases](../future-tests.md).

## 9. Problems found, and how they were fixed

None so far. The plan expected that Prod's directory sync might sign in as a user, which the policy asking everyone for MFA would cover. It signs in as an application, so nothing needed fixing: see section 2.

## 10. Done when, and where it stands

| Done when | Where it stands |
| --- | --- |
| In all three tenants, the four baseline policies are enforced, and `service-desk`'s policy has been enforced for its pilot group and then for everyone. No account the baseline covers lost MFA for longer than the rehearsed window, and the observation results and any exception are recorded | ⏳ No tenant has a policy yet |
| Allowed, challenged, blocked, and excluded sign-ins behave as expected, and match the What If results | ⏳ The sign-ins and verify's check are ready: section 6 |
| A policy without the emergency exclusion fails in CI | ✅ CI refuses it, and so do Terraform and each plan: sections 3 and 5 |
| In Dev, an emergency account signs in and turns one policy off using [the runbook](../runbooks/emergency-access.md#the-drill-in-dev), and the next release puts it back | ⏳ |
| Every Microsoft-managed policy has a recorded decision | ⏳ |

**Evidence the plan asks for:** the policy files are in `policies/conditional-access/`. The sign-in results, the staged approvals, and the recovery drill are still to come.
