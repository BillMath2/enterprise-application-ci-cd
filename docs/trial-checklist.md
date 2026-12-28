# The trial checklist: Phases 6 to 9

Dev and Test each get one 30-day Entra ID P2 trial, and there is no second. Everything there that needs a license has to fit inside it: the rest of Phase 6, Phase 7, Phase 8's edited policy, and Phase 9's retirement and restore. This page lists every tenant step and test for those phases in order, so that the trial's days go on doing them, not on working out what to do. Phase 10 needs no license, so it is not here.

- Each step needs the engineer's approval before it touches a tenant. Each is recorded in its phase's guide as it is done.
- Each phase ends with its guide, then a review by Codex and its sign-off, before the next phase's tenant work starts. The one exception: Phase 7 may start in Dev while Prod's Phase 6 policies are in report-only.
- Accounts are named as in the environment files: `admin`, `test1`, `test2`, `emergency`, and in Prod `synced`.
- **If a sign-in is locked out at any point,** follow [Get back in after a Conditional Access lockout](runbooks/emergency-access.md).

## Before Dev's trial

- [ ] Your usage reset has passed.
- [ ] Optional: read the directory audit log once in Dev, while it is still on Free (Phase 8). After that, only Test can answer it, until its own trial starts.

## Starting a trial

Dev's starts first. Test's starts once Dev's cutover (step 6.4) has passed, so that it ends later, as Test runs behind Dev.

1. Sign in to the Microsoft 365 admin center as the tenant's administrator. Check that the tenant shown is the right one.
2. **Billing** > **Add more products** > **Microsoft Entra ID P2** > **Start free trial**. If it asks for a payment method, read the terms first.
3. Straight away: **Billing** > **Your products** > the trial > **Edit recurring billing** > **Off** > **Save**. Otherwise the trial becomes a paid 12-month subscription.
4. Record the start date, the end date, the number of licenses, and that recurring billing is off, in the Phase 6 guide.
5. Assign a license, with the usage location `US`, to `admin`, test1, test2, and the account that signed up the tenant, as the [Phase 6 guide](phases/phase-6-guide.md#7-prods-licenses) did in Prod. The emergency account needs none.

## A rough calendar

By day of Dev's trial. The slack at the end is for problems.

| Days | Dev | Test | Prod |
| --- | --- | --- | --- |
| 1 to 2 | Phase 6 | | Phase 6: groups and sign-in methods. Prod already has its licenses |
| 3 to 6 | Phase 7 starts | Trial starts; Phase 6 | Phase 6: report-only for up to two days, then the cutover |
| 7 | Phase 6 review and sign-off | | |
| 8 to 12 | Phase 7, with a day's wait for expiry and for the first review | Phase 7 | Phase 7 |
| 13 to 16 | Phase 8, with the four changes made by hand | Phase 8 | Phase 8 |
| 17 to 21 | Phase 9: retire, a day's quarantine, delete, restore | Phase 9 | Phase 9 |
| 22 to 30 | Slack. End with the baseline below | Test's trial ends about three days after Dev's | |

## Phase 6: Conditional Access

Each tenant in turn: Dev, then Test, then Prod. The [Phase 6 guide](phases/phase-6-guide.md) gives the by-hand steps.

| # | Do | Expect |
| --- | --- | --- |
| 6.1 | Make two role-assignable security groups: `emergency`, holding exactly the tenant's emergency accounts, and `pilot`, holding test1. Record both under `groups` in the environment file, in a pull request | CI passes. The group holds nothing else |
| 6.2 | Check that passkeys and Microsoft Authenticator are on under **Authentication methods** > **Policies**. Every Global Administrator registers a passkey: `admin`, the account that signed up the tenant, and in Prod the owner's personal account. test1, and in Prod `synced`, register Authenticator | Each signs in with the new method at `https://mysignins.microsoft.com` |
| 6.3 | In a pull request, list the tenant in all five policy files as `report-only`. Then sign in by hand: `admin` to the Azure portal; test1 to `service-desk`; test1 to the Azure CLI with `az login --use-device-code --allow-no-subscriptions --tenant <the tenant's domain>`; the emergency account to the Azure portal; and in Prod, `synced` to the Azure portal | The release makes five policies, all report-only, and `verify`'s What If check passes. Each sign-in gets in. Its **Report-only** tab in the sign-in log lists the policies What If expects. In Dev, note whether report-only records results while security defaults are on. In Prod, watch for up to two days |
| 6.4 | **The cutover.** In Dev only, first add yourself as a required reviewer on the `dev-policy` environment. In a pull request that changes nothing else, set the four baseline policies to `on` for the tenant. When the policy job asks for approval, turn off security defaults (**Overview** > **Properties** > **Manage security defaults** > **Disabled**), approve straight away, and note both times. In Dev, remove the reviewer afterwards | `verify` passes. The gap between the two times is recorded |
| 6.5 | Sign in by hand again, as in 6.3 | `admin` is asked for a passkey, test1 and `synced` for MFA, and test1's code sign-in is blocked. The emergency account gets in, and no policy applies to it |
| 6.6 | **Conditional Access** > **Policies**: list the Microsoft-managed policies. In each, exclude the `emergency` group, and set it on or off on purpose | Each has a recorded decision |
| 6.7 | test1 registers a passkey. In a pull request, set `service-desk-passkey` to `on` for the tenant: it covers only the pilot group. Once all three tenants have run the pilot, one pull request makes it cover everyone, and its release goes through Dev, Test, and Prod | test1 is asked for a passkey at `service-desk`, and gets in |
| 6.8 | **Dev only:** the emergency drill in [the runbook](runbooks/emergency-access.md#the-drill-in-dev) | The policy is off, and the next release turns it back on |

## Phase 7: access packages

Each tenant in turn. The [Phase 7 guide](phases/phase-7-guide.md) gives the by-hand steps.

| # | Do | Expect |
| --- | --- | --- |
| 7.1 | Make the catalog by hand, record its `catalogId`, and run `entra-iac bootstrap <env> identities --apply` (guide, section 5) | The catalog holds only `service-desk` and `service-desk-scim`, and `idac-read` can read it |
| 7.2 | **Dev only:** try `idac-deploy`'s *Access package manager* role, including the two requests Phase 9 needs: cancelling a request, and asking to remove an assignment | Each is allowed. If one is refused, stop: nothing is widened without a new decision |
| 7.3 | In a pull request: give `service-desk-scim` its `Agent` and `Administrator` roles, which changes a guardrail and a Terraform rule, and add the two package files from the guide's section 2, listing the tenant | The release makes both packages, and `verify` reports them |
| 7.4 | Remove the assignments made by hand in Phase 2 | Nobody has access except through a package |
| 7.5 | test1 asks for "Service desk agent" at `https://myaccess.microsoft.com`, and `admin` approves under **Approvals** | test1 signs in to `service-desk` as an agent. In Dev and Test, test1's account appears in the sample app within about 40 minutes |
| 7.6 | Wait about a day, the package's expiry | test1's access ends with no step by anyone. In Dev and Test, the account in the sample app is disabled |
| 7.7 | test1 asks again, and `admin` denies it | Nothing is given |
| 7.8 | test2 looks for the package at My Access | test2 cannot ask for it |
| 7.9 | While test1 holds "Service desk agent," test1 asks for "Service desk administrator" | It is refused |
| 7.10 | The first review comes within about a day. `admin`, as reviewer, denies test1 | test1's access is removed |
| 7.11 | `idac-deploy` tries to add an application to the catalog, and to change another catalog. How to try it is settled when Phase 7 starts, as Phase 2's drills did for owners | Both are refused |

## Phase 8: drift

All three tenants, with the four changes in Dev. The [Phase 8 guide](phases/phase-8-guide.md) gives the by-hand steps.

| # | Do | Expect |
| --- | --- | --- |
| 8.1 | Give `idac-read` `AuditLog.Read.All` in `bootstrap/terraform/permissions.json`, and run `entra-iac bootstrap <env> identities --apply` | `idac-read` holds it |
| 8.2 | **Actions** > **Drift scan** > **Run workflow**. Record each tenant's expected outside objects in `policies/drift.json`, including the Microsoft-managed policies with their states. Scan again | The second scan is clean: harmless differences are not reported |
| 8.3 | Add the daily schedule and the run after each release to `drift.yml` | The next release is followed by a scan |
| 8.4 | **Dev:** by hand, change a redirect address on `service-desk`; grant an extra Graph permission to one of its applications; upload a certificate to `service-desk`, since new secrets are refused; and add an exclusion to a Conditional Access policy. Then scan | Four critical findings, each with an issue that names who made the change |
| 8.5 | Put each right: run the release again for the redirect address and the policy, and remove the grant and the certificate by hand. Then scan | Each issue closes |

An incomplete scan is reported as incomplete, never clean. The scan's tests cover that. It is tried in a tenant only if a part cannot be read anyway.

## Phase 9: retire and restore

All three tenants, through ordinary releases. The [Phase 9 guide](phases/phase-9-guide.md) gives the by-hand steps.

| # | Do | Expect |
| --- | --- | --- |
| 9.1 | In a pull request: set `RETIREMENT_STARTED` to `True`, and give `service-desk-scim` `"retireWith": "service-desk"` | CI passes |
| 9.2 | In a pull request, set both applications to `retiring`. Take `service-desk` out of the What If sign-ins, and delete `service-desk-passkey`, with its removal approved in advance for each tenant | The plan's summary lists what depends on each. Sign-in to `service-desk` is off, its grants are revoked, and its packages close. In Dev and Test, the accounts in the sample app are disabled. The quarantine starts in each tenant |
| 9.3 | A day later, once Prod's quarantine has passed: in a pull request, set both to `retired`, and delete the package files | The plan's checks pass, both applications are deleted, and their original IDs are recorded |
| 9.4 | Within 30 days: restore both applications and their enterprise applications in each tenant by hand. In a pull request, set both to `active`, with their IDs under `restore` for every tenant, and put back the package files, the passkey policy, and the What If sign-in | Terraform imports the originals and makes nothing new. Grants and packages are made again. Provisioning comes back within a day. test1 can ask for access and sign in again |
| 9.5 | Turn `service-desk-passkey` back on in each tenant. It came back in report-only | test1 is asked for a passkey again |

## When each trial ends

- **Leave a baseline you can live with,** because a policy can then only be viewed or deleted, not changed. The four baseline policies are on, the emergency accounts are excluded, and every Microsoft-managed policy is set on purpose.
- **Do not change Dev's or Test's policies afterwards.** The policy job would be refused.
- **Watch the first release after it ends.** It shows whether `verify`'s What If check and the package reads still answer without a license. If they do not, Dev's `verify` fails and stops every release there. That is a decision for then.
