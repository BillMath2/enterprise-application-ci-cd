# Phase 4: what was built, and how to build it by hand

**In progress.** This guide records each part as it is built and released.

Phase 4 makes real sign-in work through both protocols. `service-desk` signs people in to the sample app with OIDC, and `saml-demo` signs them in with SAML to a small page of its own in the sample app, which took the place of Microsoft's SAML Toolkit website when that was stopped. Each tenant has two synthetic test users: `test1`, who is given access, and `test2`, who is not. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md) to [Phase 3](phase-3-guide.md) guides, whose values are used here too.

Signing in as a person stays a manual check, recorded here, because automating it would mean weakening MFA. Everything that can be checked without signing in runs in the pipeline.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| 1 | [What Phase 4 found out first](#1-what-phase-4-found-out-first) | ✅ Answered |
| 2 | [OIDC sign-in to the sample app](#2-oidc-sign-in-to-the-sample-app) | ⏳ The app is deployed; its registration is released by pull request 2 |
| 3 | [SAML sign-in to saml-demo's page](#3-saml-sign-in-to-saml-demos-page) | ⏳ Pull request #40 gives `saml-demo` the page's addresses |
| 4 | [Who may sign in](#4-who-may-sign-in) | ⏳ After pull request 2 |
| 5 | [The sign-in tests](#5-the-sign-in-tests) | ⏳ |
| 6 | [The certificate rollover](#6-the-certificate-rollover) | ⏳ |
| 7 | [Problems found, and how they were fixed](#7-problems-found-and-how-they-were-fixed) | Ongoing |
| 8 | [How to undo it](#8-how-to-undo-it) | Reference |

**Decisions made with the engineer at the start:**
- **The sample app keeps its Container Apps addresses**, so no DNS work is needed. The custom-domain addresses in `service-desk`'s file from Phase 0 were placeholders, and are replaced.
- **No custom claims policy.** Entra's standard claims and the apps' roles cover every test, so the claims policy the plan describes is not built. The plan's question about assigning one without policy write access stays open.
- **The engineer does the SAML Toolkit's side,** which needs an account on Microsoft's toolkit website. **Changed on December 14, 2026:** the toolkit's website was stopped, so `saml-demo` signs in to a small SAML page in the sample app instead, with no outside account. See [section 3](#3-saml-sign-in-to-saml-demos-page).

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

## 3. SAML sign-in to saml-demo's page

⏳ **Built in three parts.** Pull request #37 gave `saml-demo` SAML sign-in and its certificate. Pull request #39 built the page it signs in to, and pull request #40 gives `saml-demo` the page's addresses.

**Why a page of our own:** the plan named Microsoft's SAML Toolkit website as `saml-demo`'s service. On December 14, 2026, every page of it answered "Error 403 - This web app is stopped", and Claims X-Ray, the other tool Microsoft suggested, no longer exists. So the sample app plays the toolkit's part. `saml-demo`'s page is at `<address>/saml`, in the same container as the OIDC sample, and needs no outside account.

**What `saml-demo` gets in Entra:**
- **SAML sign-in.** Its enterprise application's single sign-on mode is set to SAML.
- **A signing certificate,** listed in its file as `2026-12`, which expires on December 1, 2027. Terraform makes it in each tenant.
- **That certificate made active.** Terraform cannot set which certificate is active, so the deploy job does it once the certificate exists, then reads it back.
- **The page's addresses,** in each tenant. The sample app's address is in `checks/service-desk/addresses.json`:

  | Setting in Entra | Value |
  | --- | --- |
  | Identifier | `<address>/saml` |
  | Reply address | `<address>/saml/acs`, in place of the toolkit's |
  | Sign-on address | `<address>/saml/login`, so the My Apps tile starts the sign-in at the page |

  The tenants' rule for identifiers refuses one that names no tenant, but SAML applications are exempt from it (`excludeSaml`). So `saml-demo` can use the page's own address.
- **Verify's checks:**
  - the active certificate is the one the file marks;
  - the enterprise application holds only the three credentials of each listed certificate;
  - a warning 60, 30 and 7 days before a certificate expires, and a failure once the active one has.

**The page** is in `samples/service-desk/saml_page.py`:

| Page | What it does |
| --- | --- |
| `/saml` | Shows what `saml-demo` must list for the page: its identifier, reply address and sign-on address. It also lists the thumbprints of the certificates the page trusts |
| `/saml/login` | Starts a sign-in. It sends the browser to this tenant's SAML sign-in, with a request that names `saml-demo`'s identifier and the page's reply address |
| `/saml/acs` | Takes Entra's answer, which the browser posts back, and checks it |
| `/saml/me` | Shows who signed in, their claims, and which certificate signed the answer |

- **What it checks.** It accepts an answer only if:
  - a certificate it trusts signed the assertion, with RSA-SHA256. The page uses the certificate in the answer only if its thumbprint is one it trusts, and only while that certificate is valid;
  - the assertion was issued by this tenant and is for `saml-demo`'s identifier;
  - it was sent to the page's reply address, and answers the request this browser started;
  - it is valid now, give or take three minutes.

  Who signed in is read only from what Entra signed, and each request can be answered once.
- **What it trusts:** the certificates its settings name, by thumbprint. `entra-iac bootstrap <env> sample-app` sets them to every signing certificate `saml-demo` has in that tenant, active or not. This replaces uploading the certificate to the toolkit. In a rollover, run it after adding the new certificate, so the page trusts both before Entra switches.
- **Separate from `service-desk`.** `saml-demo` is its own application in Entra, with its own access. A SAML sign-in opens only the `/saml` pages, never `service-desk`'s.
- **The library.** `signxml` checks the signature. It refuses SHA-1, DTDs and expired certificates, and hands back only the part of the answer that was signed.

**Its own check:** `checks/saml-demo/sign-in.py` runs after every release, without signing anyone in:
1. `saml-demo`'s sign-on address sends a browser to this tenant's SAML sign-in. The request names `saml-demo`'s identifier and reply address, exactly as its file lists them, and asks for the answer to be posted back.
2. The page trusts the certificate `saml-demo`'s file marks active, which verify has already found Entra signs with. The check finds it in Entra's published metadata by its name, since Terraform gives each certificate the common name `saml-demo-<name>`. If a release switches to a certificate the page does not trust yet, it stops in that tenant, before the next one. Entra also publishes a new certificate before it is active. The page can trust it only once bootstrap runs, after the release that made it, so the check reports it and does not stop for it.

Unlike `service-desk`'s check, this one cannot watch Entra refuse a wrong reply address. A normal request shows the sign-in page whatever the address, and a silent one is refused for having no session before Entra looks at the address. Verify already compares the addresses Entra holds with the file, and signing in is tested by hand.

**By hand:**
1. In the admin center, go to **Enterprise applications** > `saml-demo` > **Single sign-on** > **SAML**. Under **SAML Certificates**, add a certificate that expires in less than a year, and make it active. Note its thumbprint.
2. Under **Basic SAML Configuration**, set the identifier, reply address and sign-on address in the table above. Remove the toolkit's reply address.
3. Redeploy the sample app with `entra-iac bootstrap <env> sample-app --apply`. It runs the image built from the last commit that changed the app, and sets the page to trust `saml-demo`'s certificates. To set them by hand instead, go to **Container Apps** > `service-desk` > **Containers** > **Environment variables**, and set `IDAC_SAML_THUMBPRINTS` to the thumbprints, separated by commas.
4. Open `<address>/saml`, and check that it lists the thumbprint.

**Check:**

```powershell
az ad app show --id <client ID> --query "{identifier:identifierUris, addresses:web.redirectUris}"
python -I -S checks/saml-demo/sign-in.py   # with IDAC_ENVIRONMENT, IDAC_TENANT_ID, IDAC_CLIENT_ID set
```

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
| Microsoft's SAML Toolkit website answered "Error 403 - This web app is stopped" on December 14, 2026 | Microsoft stopped it. No notice was found, and Claims X-Ray, the other tool it suggested, is gone too | The sample app has its own SAML page. See [section 3](#3-saml-sign-in-to-saml-demos-page) |
| `saml-demo`'s check could not watch Entra refuse a wrong reply address, as `service-desk`'s does | Asked for a silent sign-in (`IsPassive`), Entra answers `AADSTS50058`, nobody is signed in, before it looks at the identifier or the address. A normal request shows the sign-in page whatever they are | The check proves what the page asks for and what it trusts. Verify compares Entra's addresses with the file, and signing in is tested by hand |
| The admin center greyed out `saml-demo`'s certificate downloads | They stay unavailable until the application has an identifier | Not needed: the page trusts thumbprints, which bootstrap reads from Entra. The certificate itself is in the application's federation metadata, `https://login.microsoftonline.com/<tenant ID>/federationmetadata/2007-06/federationmetadata.xml?appid=<client ID>`, as the `X509Certificate` of the signing key |

## 8. How to undo it

1. **The sign-in addresses and roles.** In a pull request, restore `service-desk`'s file to Phase 3: no `signOn` or `roles`, and its old addresses. Its release removes the roles and the addresses.
2. **SAML.** In the same pull request, remove `signOn`, `signingCertificates` and `checks` from `saml-demo`'s file, and its `entityId`, `redirectUris` and `signOnUrl`, which puts back the toolkit's reply address. Remove `checks/saml-demo/`, and list each tenant's certificate in `policies/approved-removals.json`, as the [rollover runbook](../runbooks/rotate-a-saml-certificate.md) shows. Then, in each tenant, set the single sign-on mode back to none in the admin center: Terraform no longer sets it.
3. **The sample app.** Revert pull requests #39 and #36, and redeploy with `entra-iac bootstrap <env> sample-app --apply`.
