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
| An application asks for too much access | Blocked and unlisted permissions are refused in CI, and again by the consent job just before it grants. A drill hands the consent job a plan CI should have refused | Built in Phase 3 |
| A grant is made by hand, outside the pipeline | The plan reads every grant of every managed application. It revokes any Microsoft Graph grant no file asks for, and stops if it finds a grant to another API or consent one person gave, so an administrator decides | Built in Phase 3 |
| A grant cannot be read, and is taken to be missing | Any failed read of a grant stops the plan, so the release stops. A drill reads grants as an identity that may not | Built in Phase 3 |
| A sign-in is completed by someone other than the person who started it | The sample app uses the authorization code flow with PKCE, a state and a nonce, through MSAL. It checks the token's issuer, audience and tenant itself. Its session cookie is `Secure` and `HttpOnly`; it is `SameSite=None` so that Entra's posted answer reaches it, which the state makes safe. A session lasts an hour from when it starts, a sign-in must be finished within ten minutes, and signing out deletes the session | Built in Phase 4 |
| A SAML application signs with an expired or unexpected certificate | Each certificate is listed in the application's file, lasts less than a year, and is made active by the pipeline. Verify accepts only the listed certificates' credentials, warns 60, 30 and 7 days before one expires, and fails once the active one has. Certificates are rotated in three steps, never replacing the only active one, and `saml-demo`'s check stops a release in any tenant whose page does not trust the active certificate. A rollover, and switching back, were tested on December 15, 2026 | Built in Phase 4 |
| A forged, altered or replayed SAML answer signs someone in to the SAML page | The page accepts an assertion only if a certificate it trusts by thumbprint signed it with RSA-SHA256, and only if it is from this tenant, for `saml-demo`, sent to the page's own address, answering the request this browser started, and valid now. Each request can be answered once, and who signed in is read only from the signed part. Its tests forge each case, including a signed assertion wrapped around a forged one | Built in Phase 4 |
| Someone calls a SCIM endpoint to read or change accounts | The endpoint accepts only an unexpired token the app issued under its current connection. A token comes only from the client credentials grant, for the one client identifier and secret the app's settings name, and lasts an hour. The app keeps only hashes of the secret and of its tokens, and the secret alone opens nothing. Each tenant has its own secret. The status page needs no token, and shows only counts | Built in Phase 5. Drills in Dev on December 19, 2026 refused a wrong client identifier, a wrong secret, the hash, the secret sent as a token, and every token issued before the secret was replaced or the connection turned off |
| Provisioning sends people or details it should not, or sends them somewhere else | Only users given access are sent, with only the attributes the file lists, from the template's own mappings, and no groups. Each environment names its own endpoint, and no two may name the same one. Only an administrator's setup script saves the connection. Every plan compares the saved endpoint, client identifier, scope, and deletion limit with the files, and stops if they differ | Built in Phase 5 |
| A provisioning job starts with a broken connection | Deploy starts a job only after Entra's connection test passes, because Entra itself would start one whose test had just failed. A drill broke the app's side: the release stopped, and the job stayed paused | Built in Phase 5, drilled December 19, 2026 |
| A mistake removes many accounts at once | Accidental-deletion protection with a limit of 2 a cycle, saved by the setup script and checked by every plan. Verify fails while a job is in quarantine | Built in Phase 5. Never tripped: see [tests to consider for later releases](future-tests.md) |
| An application trusts an identity it should not | An application may trust only the managed identity its file names, in its own tenant; verify refuses any other trust | Built in Phase 3 |
| An application's own check reaches a tenant, or leaks what it sees | Checks run in a job that supplies no tenant credentials and cannot obtain an OIDC token. They are trusted repository scripts, not sandboxed: they can read the runner's files and use the network, so they are reviewed like any code. Their output is cut to one line, not redacted, so a check must print only safe status messages. The sample app reports only whether each call was allowed, never what it read | Built in Phase 3 |
| Something in Prod that we did not create is changed | Protected list, checked against every plan, and the pipeline may change only what it owns | Built |
| An application is deleted by accident | Removals must be declared, and applications can only be retired | Built for files and plans |
| The permission-granting identity is misused | Its own identity and environment, `main` only, an approval in Test and Prod that covers each grant and the objects it goes to, a job that runs only when grants change and grants only to objects `idac-deploy` alone owns, and a record of every request, including one that got no answer. Alerts for unapproved grants come in Phase 8. None of this contains it once compromised: it is equivalent to a Global Administrator | Built in Phase 3, alerts in Phase 8 |
| A plan changes after it is approved | The deploy job plans again and stops unless the result is identical | Built |
| A release stops part way while reporting success | Every job after one that can be skipped states what it waits for, so a skipped deploy or grant cannot skip the checks after it. A test enforces it | Built in Phase 3, after a release stopped after Dev this way |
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
- **An application's owner can use its permissions.** An owner can add a credential, and `idac-deploy` owns every managed application, so it could act as `service-desk` with `User.Read.All`. The tenant's rule refuses client secrets, verify refuses a trust the file does not name, and the allowlist keeps highly privileged permissions off managed applications.
- **One stored secret in each tenant, for provisioning.** Entra does not offer workload identity federation for a custom application's provisioning, so it connects with a client secret. Entra holds it and never shows it, and the app keeps only its hash. If it leaked, it would open only that tenant's SCIM endpoint. `entra-iac bootstrap <env> provisioning --apply --new-secret` replaces it, and every token issued before is refused at once.
- **Putting back the very same connection by hand would bring back its unexpired tokens,** for an hour at most. The setup script always makes a new secret, so this does not happen in normal use. A fix is listed in [tests to consider for later releases](future-tests.md).
- **Dev grants without an approval.** Dev is disposable, so its consent environment has none. Test's approval is the rehearsal for Prod's.
