# Phase 4: what was built, and how to build it by hand

**In progress.** This guide records each part as it is built and released.

Phase 4 makes real sign-in work through both protocols. `service-desk` signs people in to the sample app with OIDC, and `saml-demo` signs them in to Microsoft's SAML Toolkit with SAML. Each tenant has two synthetic test users: `test1`, who is given access, and `test2`, who is not. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md) to [Phase 3](phase-3-guide.md) guides, whose values are used here too.

Signing in as a person stays a manual check, recorded here, because automating it would mean weakening MFA. Everything that can be checked without signing in runs in the pipeline.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What Phase 4 found out first](#1-what-phase-4-found-out-first) | ✅ Answered |
| 2 | [OIDC sign-in to the sample app](#2-oidc-sign-in-to-the-sample-app) | ⏳ The app is deployed; its registration is released by pull request 2 |
| 3 | [SAML sign-in to the SAML Toolkit](#3-saml-sign-in-to-the-saml-toolkit) | ⏳ Released by pull request 2; the Toolkit's side follows |
| 4 | [Who may sign in](#4-who-may-sign-in) | ⏳ After pull request 2 |
| 5 | [The sign-in tests](#5-the-sign-in-tests) | ⏳ |
| 6 | [The certificate rollover](#6-the-certificate-rollover) | ⏳ |
| 7 | [Problems found, and how they were fixed](#7-problems-found-and-how-they-were-fixed) | Ongoing |
| 8 | [How to undo it](#8-how-to-undo-it) | Reference |

**Decisions made with the engineer at the start:**
- **The sample app keeps its Container Apps addresses**, so no DNS work is needed. The custom-domain addresses in `service-desk`'s file from Phase 0 were placeholders, and are replaced.
- **No custom claims policy.** Entra's standard claims and the apps' roles cover every test, so the claims policy the plan describes is not built. The plan's question about assigning one without policy write access stays open.
- **The engineer does the SAML Toolkit's side,** which needs an account on Microsoft's toolkit website.

## 1. What Phase 4 found out first

✅ **Answered on December 13, 2026,** as an administrator in Dev, on a throwaway copy of the SAML Toolkit application that was then deleted.

| Question | Answer |
| --- | --- |
| Does the tenant's rule from Phase 1 allow a SAML signing certificate? Microsoft adds a password to every one, and the rule refuses new passwords | **Yes.** A one-year certificate was made |
| Does the rule's one-year limit apply to SAML signing certificates? | **Yes.** A two-year one was refused with `CredentialInvalidLifetimeAsPerAppPolicy` |
| Can a certificate be made active through Graph? | **Yes,** with `preferredTokenSigningKeyThumbprint` |
| What does a certificate add to the enterprise application? | A signing key, a verifying key, and a password for the signing key. All three are named after the certificate, and identified by its thumbprint |

So `saml-demo` needs no exemption from the tenant's rule. Its certificates last less than a year, and verify accepts exactly those three credentials for each certificate its file lists.

## 2. OIDC sign-in to the sample app

⏳ **The app was deployed to all three tenants on December 13, 2026,** after pull request #36. Its registration is released by pull request 2.

**The app** is in `samples/service-desk/app.py`:
- **Sign-in:** it uses MSAL, Microsoft's supported library, with the authorization code flow and PKCE. Entra posts the code back in a form, so it never appears in an address.
- **No secret:** the app's credential, when it redeems the code, is its managed identity's token. `service-desk` trusts that identity, from Phase 3.
- **Checks on the token:** MSAL checks the state and the nonce. The app also checks the token's issuer, audience and tenant.
- **Roles:** the roles in the token decide what someone may open:

| Page | Opens for |
| --- | --- |
| `/me` | Anyone signed in. It shows their roles, and the token's issuer, audience and tenant |
| `/agent` | The `Agent` or `Administrator` role |
| `/admin` | The `Administrator` role |
| `/logout` | Anyone. It ends the session, then signs out at Entra |

**What `service-desk`'s registration gets:**
- the roles `Agent` and `Administrator`, for people. Their IDs are worked out from the key and the role, so they never change;
- the app's sign-in address, `<address>/signin-oidc`, and `<address>/`, where Entra sends people after signing out. The address is in `checks/service-desk/addresses.json`.

**Its own checks:** `checks/service-desk/sign-in.py` runs after every release without signing anyone in:
1. The app's `/login` sends a browser to this tenant's own sign-in, for `service-desk`, with the right address, PKCE, and a form-post answer.
2. Asked not to show a sign-in page (`prompt=none`), Entra answers that address: it posts "login required" there.
3. Asked the same for an address nobody registered, Entra answers nothing there. It shows its own error page instead.

Without `prompt=none`, Entra shows its sign-in page first, and refuses a wrong address only after the password.

**By hand:** in the admin center, go to **App registrations** > `service-desk`.
1. Under **App roles**, create two roles: display name and value `Agent`, then `Administrator`, each for **Users/Groups** and enabled.
2. Under **Authentication**, set the **Web** redirect addresses to the two addresses above, and remove the old ones.
3. Redeploy the sample app with `entra-iac bootstrap <env> sample-app --apply`. It runs the image built from the last commit that changed the app.

**Check:**

```powershell
az ad app show --id <client ID> --query "{roles:appRoles[].value, addresses:web.redirectUris}"
python -I -S checks/service-desk/sign-in.py   # with IDAC_ENVIRONMENT, IDAC_TENANT_ID, IDAC_CLIENT_ID set
```

## 3. SAML sign-in to the SAML Toolkit

⏳ **Released by pull request 2.** The Toolkit's side follows, then a third pull request gives `saml-demo` the Toolkit's identifier and reply address.

**What `saml-demo` gets:**
- **SAML sign-in.** Its enterprise application's single sign-on mode is set to SAML.
- **A signing certificate,** listed in its file as `2026-12`, which expires on December 1, 2027. Terraform makes it in each tenant.
- **That certificate made active.** Terraform cannot set which certificate is active, so the deploy job does it once the certificate exists, then reads it back.
- **Verify's checks:**
  - the active certificate is the one the file marks;
  - the enterprise application holds only the three credentials of each listed certificate;
  - a warning 60, 30 and 7 days before a certificate expires, and a failure once the active one has.

**By hand:** in the admin center, go to **Enterprise applications** > `saml-demo` > **Single sign-on** > **SAML**. Under **SAML Certificates**, add a certificate that expires in less than a year, and make it active.

## 4. Who may sign in

⏳ **After pull request 2.** Until Phase 7, an administrator gives access by hand.

| Test user | `service-desk` | `saml-demo` |
| --- | --- | --- |
| `test1` | Given the `Agent` role | Given access |
| `test2` | Nothing | Nothing |

## 5. The sign-in tests

⏳

## 6. The certificate rollover

⏳ See the [rollover runbook](../runbooks/rotate-a-saml-certificate.md).

## 7. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| MSAL warned that the code should come back in a form, not in the address | The first version used the default, an address | The answer is posted in a form. The session cookie is `SameSite=None`, so the browser sends it with that post, and the state MSAL checks ties the answer to the sign-in |
| The first version of the sign-in check could not find the app's redirect | The Container Apps front end sends header names in lower case | The check reads headers without regard to case |
| Entra showed its sign-in page even for a wrong reply address, so the check could not see a refusal | Entra checks the address only after someone signs in | The check asks with `prompt=none`, which makes Entra decide at once where to answer |

## 8. How to undo it

1. **The sign-in addresses and roles.** In a pull request, restore `service-desk`'s file to Phase 3: no `signOn` or `roles`, and its old addresses. Its release removes the roles and the addresses.
2. **SAML.** In the same pull request, remove `signOn` and `signingCertificates` from `saml-demo`'s file, and list each tenant's certificate in `policies/approved-removals.json`, as the [rollover runbook](../runbooks/rotate-a-saml-certificate.md) shows. Then, in each tenant, set the single sign-on mode back to none in the admin center: Terraform no longer sets it.
3. **The sample app.** Revert pull request #36 and redeploy with `entra-iac bootstrap <env> sample-app --apply`.
