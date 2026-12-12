# Threat model

What could go wrong, what stops it, and what is still open. Update this file when a control is built or changed.

## What we are protecting

1. Control of the three tenants, Prod most of all
2. The pipeline identities, especially the one that grants permissions
3. The record of what was approved and deployed

The data in the tenants is synthetic, so losing it is an inconvenience. Losing control of a tenant is not.

## Who we trust

- **The engineer,** who writes and approves every change. There is no second person yet.
- **GitHub and Microsoft** to run their platforms correctly.
- **The on-premises Active Directory** that syncs into Prod, but only for ordinary accounts. Whoever controls it controls those accounts.

We do not trust pull requests, forks, or anything a pull request changes, until it is merged.

## Threats

| Threat | Control | State |
| --- | --- | --- |
| A pull request runs code that reaches a tenant | The pull request workflow has no credentials, no OIDC permission, and no secrets, and a test enforces it | Built |
| A skipped check lets a bad change merge | One required check that always runs and fails unless every other job passed | Built; GitHub must still be set to require it |
| A compromised action or package | Actions pinned to a commit, packages pinned to a hash | Built |
| A deleted and re-created repository impersonates this one | Identities trust GitHub's permanent owner and repository IDs, not names | Built |
| Someone adds a credential to a pipeline identity | These identities have no owners, so only an administrator can. Entra also refuses a new client secret on them, even from an administrator. A drill shows `idac-deploy` cannot add a secret or an outside trust to them | Built. An administrator could still add a certificate or an outside trust; Phase 8 will report it |
| Someone adds a client secret to a managed application | The tenant's rule: Entra refuses a new client secret on any application made after December 10, 2026. Verify also fails a release if one exists | Built in Phase 1, and tested in all three tenants |
| `idac-deploy` gives someone access to an application it owns | Entra allows an owner to do this, although Graph's permission table does not say so. It cannot reach Microsoft Graph or any application it does not own. The pipeline has no code that does it, and Prod releases need approval | Found in Phase 2. Accepted; Phase 7 moves access to access packages, and Phase 8 reports access given any other way |
| A sign-in is sent to the wrong tenant or another application | Each redirect address must be in its own tenant's domain, or in none of them, and may be used only once | Built in Phase 1 |
| A template's recorded settings are changed to send sign-ins elsewhere | `templates.json` gives applications made from a template their sign-in addresses, outside the redirect address rules. It is reviewed like any change, and its schema accepts only `https` addresses. The enterprise drill fails if it no longer matches what Microsoft's template sets | Built in Phase 2. The drill runs by hand, so a bad change is caught in review or at the next drill, not by CI |
| The pipeline takes over an application by mistake | An administrator must make `idac-deploy` its only owner first. The plan refuses one with a secret, a certificate, an outside trust, or another owner of its enterprise application, and one older than the tenant's rule against secrets | Built in Phase 1 |
| A manifest points at the wrong tenant | Microsoft is asked which tenant holds each domain | Built |
| An application asks for too much access | Blocked and unclassified permissions are refused | Built for files; the job that grants them must check again |
| Something in Prod that we did not create is changed | Protected list, checked against every plan, and the pipeline may change only what it owns | Built |
| An application is deleted by accident | Removals must be declared, and applications can only be retired | Built for files and plans |
| The permission-granting identity is misused | Its own approval, `main` only, and alerts for unapproved grants. None of this contains it once compromised: it is equivalent to a Global Administrator | Phases 3 and 8 |
| A plan changes after it is approved | The deploy job plans again and stops unless the result is identical | Built |
| An old release overwrites a newer one | Each release records its commit before it changes anything, and older commits are refused | Built |
| An interrupted release creates a duplicate | The plan looks for an existing application first, including one a template run left under a temporary name. See the [runbook](runbooks/interrupted-release.md) | Built; the template case in Phase 2, tested by a drill |
| An administrator is locked out | Emergency accounts with tested passkeys that do not depend on the custom domain | Done December 11, 2026 |
| A stolen password is used to sign in | Security defaults make MFA compulsory in all three tenants until Phase 6 replaces them | On; checked December 11, 2026 |
| The domain is stolen or redirected | MFA, transfer lock, and automatic renewal | Done December 11, 2026 |
| The GitHub account is taken over | Two-factor authentication | Done; this account controls every tenant |
| Something private is published | Sanitized output, private state, and no secrets in files | Partly built |

## Accepted risks

- **One person approves their own changes.** The approval step is a pause to think, not an independent review.
- **This repository is public,** because GitHub offers approval gates only on public repositories for free accounts. Tenant IDs, domains, and the list of permissions can be read by anyone.
- **Dev and Test have one emergency account each,** where Microsoft recommends two.
