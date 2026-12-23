# Phase 4: what was built, and how to build it by hand

**Signed off on December 15, 2026.** Everything in Phase 4 is built and tested in all three tenants, and every item on its done-when list was met: see section 7. Codex reviewed it in two rounds, and all five of its findings were fixed: see section 8.

Phase 4 makes real sign-in work through both protocols. `service-desk` signs people in to the sample app with OIDC, and `saml-demo` signs them in with SAML to a small page of its own in the sample app, which took the place of Microsoft's SAML Toolkit website when that was stopped. Each tenant has two synthetic test users: `test1`, who is given access, and `test2`, who is not. Use this guide to review what was done, or to rebuild it without the scripts. It builds on the [Phase 0](phase-0-guide.md) to [Phase 3](phase-3-guide.md) guides, whose values are used here too.

Signing in as a person stays a manual check, recorded here, because automating it would mean weakening MFA. Everything that can be checked without signing in runs in the pipeline.

Commands are for PowerShell. Replace anything in `<angle brackets>`.

## Contents

| # | Section | Status |
| --- | --- | --- |
| - | [Phase diagrams](#phase-diagrams) | Visual reference |
| 1 | [What Phase 4 found out first](#1-what-phase-4-found-out-first) | ✅ Answered |
| 2 | [OIDC sign-in to the sample app](#2-oidc-sign-in-to-the-sample-app) | ✅ All three tenants |
| 3 | [SAML sign-in to saml-demo's page](#3-saml-sign-in-to-saml-demos-page) | ✅ All three tenants |
| 4 | [Who may sign in](#4-who-may-sign-in) | ✅ All three tenants |
| 5 | [The sign-in tests](#5-the-sign-in-tests) | ✅ All three tenants |
| 6 | [The certificate rollover](#6-the-certificate-rollover) | ✅ All three tenants, and the recovery in Dev |
| 7 | [What Phase 4 proved](#7-what-phase-4-proved) | ✅ |
| 8 | [Problems found, and how they were fixed](#8-problems-found-and-how-they-were-fixed) | Ongoing |
| 9 | [How to undo it](#9-how-to-undo-it) | Reference |

**Decisions made with the engineer at the start:**
- **The sample app keeps its Container Apps addresses**, so no DNS work is needed. The custom-domain addresses in `service-desk`'s file from Phase 0 were placeholders, and are replaced.
- **No custom claims policy.** Entra's standard claims and the apps' roles cover every test, so the claims policy the plan describes is not built. The plan's question about assigning one without policy write access stays open.
- **The engineer does the SAML Toolkit's side,** which needs an account on Microsoft's toolkit website. **Changed on December 14, 2026:** the toolkit's website was stopped, so `saml-demo` signs in to a small SAML page in the sample app instead, with no outside account. See [section 3](#3-saml-sign-in-to-saml-demos-page).

## Phase diagrams

**Outcome:** a person given access can sign in through OIDC or SAML, and the app checks what that person may open. These flows work separately in Dev, Test, and Prod. An administrator assigns the test users by hand; interactive sign-in is also tested by hand.

### OIDC: sign in, then check the person's role

Use three lanes for the person, the sample app, and that environment's Entra tenant. The code travels through the browser; the app exchanges it directly with Entra.

```text
PERSON + BROWSER            SERVICE-DESK APP                          ENTRA ID
        |                           |                                     |
        |-- 1. Open /login -------->|                                     |
        |<- 2. Redirect ------------|                                     |
        |-- 3. Sign in with MFA ----------------------------------------->|
        |                           |                            [Check assignment]
        |                           |                        No: refuse / Yes: continue
        |<- 4. Form with code --------------------------------------------|
        |-- 5. Post code ---------->|                                     |
        |                           |-- 6. Redeem code ------------------>|
        |                           |<- 7. ID token ----------------------|
        |                           |                                     |
        |                  [Validate response]                            |
        |                 [Check role for page]                           |
        |<- 8. Allow / refuse ------|                                     |

 Step 6: PKCE + proof from the app's managed identity; no client secret.
 Checks: state, nonce, issuer, audience, tenant, and the requested page's role.
 Result for the assigned Agent: /agent allowed; /admin refused.
```

### SAML: accept a signed answer from the right tenant

Keep the SAML page separate from `service-desk` in the illustration, although both run in the same sample app. SAML access opens the SAML pages only.

```text
PERSON + BROWSER             SAML-DEMO PAGE                           ENTRA ID
        |                           |                                     |
        |-- 1. /saml/login -------->|                                     |
        |<- 2. Redirect ------------|                                     |
        |-- 3. Request + sign-in with MFA ------------------------------->|
        |                           |                            [Check assignment]
        |                           |                             [Check reply URL]
        |                           |                       Bad: refuse / Good: continue
        |<- 4. Form with signed answer -----------------------------------|
        |-- 5. Post answer -------->|                                     |
        |                           |                                     |
        |               [Check trusted signature]                         |
        |               [Check tenant + audience]                         |
        |               [Check address + request]                         |
        |              [Check time + one-time use]                        |
        |                           |                                     |
        |<- 6. /saml/me if valid ---|                                     |
        |<- Refuse if invalid ------|                                     |
```

### Certificate rollover: overlap trust before switching

Draw this as five ordered stages. The three releases follow Dev -> Test -> Prod, with approval for Prod writes. The administrator refreshes the page's trust between releases.

```text
 +-----------------------------------------------------------------+
 | 1. RELEASE: add NEW certificate; Entra still signs with OLD     |
 +-----------------------------------------------------------------+
                                  |
                                  v
 +-----------------------------------------------------------------+
 | 2. ADMIN: refresh sample app; page now trusts OLD and NEW       |
 +-----------------------------------------------------------------+
                                  |
                                  v
 +-----------------------------------------------------------------+
 | 3. RELEASE: make NEW active; verify, then test sign-in by hand  |
 +-----------------------------------------------------------------+
                                  |
                         Sign-in confirmed
                                  v
 +-----------------------------------------------------------------+
 | 4. RELEASE: remove OLD certificate using a declared removal     |
 +-----------------------------------------------------------------+
                                  |
                                  v
 +-----------------------------------------------------------------+
 | 5. ADMIN: refresh sample app; page now trusts NEW only          |
 +-----------------------------------------------------------------+

 Recovery was tested in Dev before step 4:
 switch signing back to OLD while the page still trusts both.
```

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

✅ **Released to all three tenants on December 13, 2026.** Pull request #36 deployed the app, and #37 gave `service-desk` its roles and sign-in addresses. Tested by hand on December 15: see [section 5](#5-the-sign-in-tests).

**The app** is in `samples/service-desk/app.py`:
- **Sign-in:** it uses MSAL, Microsoft's supported library, with the authorization code flow and PKCE. Entra posts the code back in a form, so it never appears in an address.
- **No secret:** the app's credential, when it redeems the code, is its managed identity's token. `service-desk` trusts that identity, from Phase 3.
- **Checks on the token:** MSAL checks the state and the nonce. The app also checks the token's issuer, audience and tenant.
- **Sessions,** kept in memory and shared with the SAML page: a session lasts an hour from when it starts, about as long as Entra's tokens, and a sign-in must be finished within ten minutes of starting. Signing out ends the session at once.
- **Roles:** the roles in the token decide what someone may open:

| Page | Opens for |
| --- | --- |
| `/me` | Anyone signed in. It shows their roles, and the token's issuer, audience and tenant |
| `/agent` | The `Agent` or `Administrator` role |
| `/admin` | The `Administrator` role |
| `/logout` | Anyone. It ends the session, then signs out at Entra |

**How a sign-in goes:**

```mermaid
sequenceDiagram
  autonumber
  actor P as Person, in a browser
  participant A as Sample app
  participant M as Its managed identity
  participant E as Entra ID, this tenant
  P->>A: Open /login
  A-->>P: Redirect to Entra, for service-desk,<br/>with PKCE, a state and a nonce
  P->>E: Sign in, with MFA
  Note over E: Given access to service-desk?<br/>If not, AADSTS50105
  E-->>P: A form that posts the code to /signin-oidc
  P->>A: Post the code and the state
  A->>M: Ask for a token
  M-->>A: Token that proves it is service-desk
  A->>E: Redeem the code with the PKCE verifier<br/>and that token, with no secret
  E-->>A: ID token, with the person's roles
  Note over A: MSAL checks the state and the nonce.<br/>The app checks issuer, audience and tenant
  A-->>P: Redirect to /me
  P->>A: Open /agent or /admin
  A-->>P: Allowed or refused, by role
```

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

✅ **Released to all three tenants, in three parts.** Pull request #37 gave `saml-demo` SAML sign-in and its first certificate on December 13, 2026. On December 15, #39 built the page it signs in to, and #40 gave `saml-demo` the page's addresses. Tested by hand on December 15: see [section 5](#5-the-sign-in-tests).

**Why a page of our own:** the plan named Microsoft's SAML Toolkit website as `saml-demo`'s service. On December 14, 2026, every page of it answered "Error 403 - This web app is stopped", and Claims X-Ray, the other tool Microsoft suggested, no longer exists. So the sample app plays the toolkit's part. `saml-demo`'s page is at `<address>/saml`, in the same container as the OIDC sample, and needs no outside account.

**What `saml-demo` gets in Entra:**
- **SAML sign-in.** Its enterprise application's single sign-on mode is set to SAML.
- **A signing certificate,** listed in its file by name and end date, which Terraform makes in each tenant. The first, `2026-12`, was replaced by `2026-12-b` in the rollover: see [section 6](#6-the-certificate-rollover).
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
  - each listed certificate has exactly its three credentials on the enterprise application: a signing key, a verifying key, and the signing key's password, which has the signing key's ID. Without the signing key or its password, Entra could not sign with it. Any other credential is refused;
  - a warning 60, 30 and 7 days before a certificate expires, and a failure from the day the active one expires. A certificate ends at midnight UTC as the date in its file begins.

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

**How a sign-in goes:**

```mermaid
sequenceDiagram
  autonumber
  actor P as Person, in a browser
  participant S as SAML page, in the sample app
  participant E as Entra ID, this tenant
  P->>S: Open /saml/login
  S-->>P: Redirect to the SAML sign-in of this tenant, with a request<br/>that names the saml-demo identifier and the page reply address
  P->>E: Sign in, with MFA
  Note over E: Given access to saml-demo?<br/>Is the reply address one saml-demo lists?
  E-->>P: A form that posts the signed answer to /saml/acs
  P->>S: Post the answer
  Note over S: Signed by a certificate the page trusts?<br/>From this tenant, for saml-demo, sent to this address,<br/>answering this request, valid now, and used once?
  S-->>P: Redirect to /saml/me
```

**Its own check:** `checks/saml-demo/sign-in.py` runs after every release, without signing anyone in:
1. `saml-demo`'s sign-on address sends a browser to this tenant's SAML sign-in. The request names `saml-demo`'s identifier and reply address, exactly as its file lists them, and asks for the answer to be posted back.
2. The page trusts the certificate `saml-demo`'s file marks active, which verify has already found Entra signs with. The check finds it in Entra's published metadata by its name, since Terraform gives each certificate the common name `saml-demo-<name>`. If a release switches to a certificate the page does not trust yet, it stops in that tenant, before the next one. Entra also publishes a new certificate before it is active. The page can trust it only once bootstrap runs, after the release that made it, so the check reports it and does not stop for it.

Unlike `service-desk`'s check, this one cannot watch Entra refuse a wrong reply address. A normal request shows the sign-in page whatever the address, and a silent one is refused for having no session before Entra looks at the address. Verify already compares the addresses Entra holds with the file, and signing in is tested by hand.

**By hand:**
1. In the admin center, go to **Enterprise applications** > `saml-demo` > **Single sign-on**, and select **SAML**.
2. Make its signing certificate with Graph, not in the admin center. `saml-demo`'s check finds the certificate by the name Terraform gives it, `CN=saml-demo-<name>`, and the admin center names each new certificate itself. A certificate's name cannot be changed once it is made. Here `<name>` and `<expires>` are the active entry in `saml-demo`'s file:

   ```powershell
   $sp = az ad sp list --filter "appId eq '<client ID>'" --query "[0].id" -o tsv
   '{"displayName":"CN=saml-demo-<name>","endDateTime":"<expires>T00:00:00Z"}' | Set-Content -Encoding ascii certificate.json
   $thumbprint = az rest --method POST --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/addTokenSigningCertificate" --headers "Content-Type=application/json" --body '@certificate.json' --query thumbprint -o tsv
   "{`"preferredTokenSigningKeyThumbprint`":`"$thumbprint`"}" | Set-Content -Encoding ascii active.json
   az rest --method PATCH --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$sp" --headers "Content-Type=application/json" --body '@active.json'
   ```

   The second command makes the certificate, with its three credentials, and prints its thumbprint. The last makes it the one Entra signs with. Under **SAML Certificates**, the admin center then shows it as active.
3. Under **Basic SAML Configuration**, set the identifier, reply address and sign-on address in the table above. Remove the toolkit's reply address.
4. Redeploy the sample app with `entra-iac bootstrap <env> sample-app --apply`. It runs the image built from the last commit that changed the app, and sets the page to trust `saml-demo`'s certificates. To set them by hand instead, go to **Container Apps** > `service-desk` > **Containers** > **Environment variables**, and set `IDAC_SAML_THUMBPRINTS` to the thumbprints, separated by commas.
5. Open `<address>/saml`, and check that it lists the thumbprint.

**Check:**

```powershell
az ad app show --id <client ID> --query "{identifier:identifierUris, addresses:web.redirectUris}"
python -I -S checks/saml-demo/sign-in.py   # with IDAC_ENVIRONMENT, IDAC_TENANT_ID, IDAC_CLIENT_ID set
```

## 4. Who may sign in

✅ **Given by an administrator on December 13, 2026,** in all three tenants, once #37 had made `service-desk`'s roles. Until Phase 7, access is given by hand.

| Test user | `service-desk` | `saml-demo` |
| --- | --- | --- |
| `test1` | The `Agent` role | Access, through the template's default role, `msiam_access` |
| `test2` | Nothing | Nothing |

Both enterprise applications require access to be given, so Entra refuses everyone else after their password, with `AADSTS50105`. The engineer made the two test users in each tenant at the start of the phase, in that tenant's own domain. Their sign-in names are not recorded here.

**By hand,** as an administrator, in each tenant:
1. Go to **Enterprise applications** > `service-desk` > **Users and groups** > **Add user/group**. Select `test1`, select the role `Agent`, and select **Assign**.
2. Go to **Enterprise applications** > `saml-demo` > **Users and groups** > **Add user/group**. Select `test1`. If a role is asked for, select `msiam_access`. Then select **Assign**.
3. Give `test2` nothing.

**Check:** each application's **Users and groups** page lists `test1` alone, with the role above. Or:

```powershell
$sp = az ad sp list --filter "appId eq '<client ID>'" --query "[0].id" -o tsv
az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp/appRoleAssignedTo" --query "value[].{who:principalDisplayName, role:appRoleId}"
```

## 5. The sign-in tests

✅ **Run by the engineer on December 15, 2026,** in each tenant, with that tenant's own test users. What each page showed is recorded below without sign-in names, display names or object IDs.

**How to run them,** in each tenant, in a new private browser window for each account, so the browser does not reuse an earlier sign-in:
1. **OIDC:** open `<address>/login` and sign in. Then open `<address>/agent` and `<address>/admin`.
2. **SAML:** open `<address>/saml/login` and sign in.
3. Do both as `test1`, then as `test2`.

**OIDC, `service-desk`:**

| Tenant | `test1`: `/me` | `test1`: `/agent` | `test1`: `/admin` | `test2` |
| --- | --- | --- | --- | --- |
| Dev | Signed in, with the role `Agent`. Issuer, audience and tenant are Dev's own | Allowed | Refused: "needs the role Administrator" | Refused by Entra: `AADSTS50105` |
| Test | The same, with Test's own | Allowed | Refused | Refused: `AADSTS50105` |
| Prod | The same, with Prod's own | Allowed | Refused | Refused: `AADSTS50105` |

What `/me` showed:

```json
{"signedIn": true, "roles": ["Agent"], "issuer": "https://login.microsoftonline.com/<tenant ID>/v2.0",
 "audience": "<service-desk's client ID in that tenant>", "tenant": "<tenant ID>"}
```

**SAML, `saml-demo`:**

| Tenant | `test1`: `/saml/me` | `test2` |
| --- | --- | --- |
| Dev | Signed in. Issued by Dev, for Dev's page, signed with `6D1B0132…` (`2026-12`) | Refused by Entra: `AADSTS50105` |
| Test | Signed in. Issued by Test, for Test's page, signed with `4C3847EE…` (`2026-12`) | Refused: `AADSTS50105` |
| Prod | Signed in. Issued by Prod, for Prod's page, signed with `FA4D9D0D…` (`2026-12`) | Refused: `AADSTS50105` |

What `/saml/me` showed, with values replaced:

```json
{"signedIn": true, "with": "SAML", "nameId": "<an opaque value, the same for test1 each time>",
 "attributes": {
   "http://schemas.microsoft.com/identity/claims/tenantid": ["<tenant ID>"],
   "http://schemas.microsoft.com/identity/claims/objectidentifier": ["<test1's object ID>"],
   "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name": ["<test1's sign-in name>"],
   "http://schemas.microsoft.com/identity/claims/displayname": ["<test1's display name>"],
   "http://schemas.microsoft.com/identity/claims/identityprovider": ["https://sts.windows.net/<tenant ID>/"],
   "http://schemas.microsoft.com/claims/authnmethodsreferences": ["http://schemas.microsoft.com/claims/multipleauthn"]},
 "issuer": "https://sts.windows.net/<tenant ID>/", "audience": "<address>/saml", "signedWith": "<thumbprint>"}
```

These are Entra's standard claims, since no claims policy was built. The name ID is an opaque value, and the sign-in name comes in the `name` claim. `authnmethodsreferences` shows that MFA was used.

**One more refusal, by accident:** Dev's `test1` and `test2` were first tried at Prod's page. Entra in Prod refused both with `AADSTS50020`, because the account is not in that tenant, and named `saml-demo` by the page's identifier. So an account from one tenant cannot use another tenant's application, even one it has access to at home.

**A wrong reply address, in Dev:** a sign-in request made with the page's own code, for `saml-demo`'s identifier but with the reply address `<address>/saml/acs-not-registered`, which `saml-demo` does not list. After `test1`'s password, Entra refused it with `AADSTS50011`: the reply address in the request does not match those configured for the application, which it named by the page's identifier. No automated check can show this, because Entra looks at the reply address only after a sign-in.

After the certificate rollover, `test1` signed in again with SAML in each tenant: see [section 6](#6-the-certificate-rollover).

## 6. The certificate rollover

✅ **Done in all three tenants on December 15, 2026, with no failed sign-in,** following the [rollover runbook](../runbooks/rotate-a-saml-certificate.md). The recovery steps were tested in Dev.

| Step | How | What happened |
| --- | --- | --- |
| 1. Add a certificate | Pull request #41 added `2026-12-b`, inactive, ending December 14, 2027 | Each tenant's plan only created it, and Entra kept signing with `2026-12`. `saml-demo`'s check reported that the page did not trust `2026-12-b` yet |
| 2. Trust it | `entra-iac bootstrap <env> sample-app --apply` in each tenant | Each page trusted both certificates, and the check passed with two trusted |
| 3. Switch | Pull request #42 made `2026-12-b` active | Each plan only activated it, verify confirmed it, and `test1` signed in with the new certificate in each tenant |
| 4. Remove the old one | Pull request #43 deleted `2026-12`, with its removal approved for each tenant | Each plan only deleted it, and verify found only `2026-12-b`'s credentials left |
| 5. Stop trusting it | Bootstrap again in each tenant | Each page trusts `2026-12-b` alone, and the check passes with one trusted |

`test1`'s SAML sign-in after the switch:

| Tenant | Signed with |
| --- | --- |
| Dev | `C55C6380…` (`2026-12-b`) |
| Test | `A94E18F6…` (`2026-12-b`) |
| Prod | `038C4D31…` (`2026-12-b`) |

The name ID, issuer and audience were the same as before the switch, so a new certificate did not change who `test1` is to the page.

**The recovery test, in Dev,** after step 3 and before step 4, as the runbook's [If sign-in fails after the switch](../runbooks/rotate-a-saml-certificate.md#if-sign-in-fails-after-the-switch) describes:
1. The engineer switched back by hand, the emergency way: in the admin center, `saml-demo` > **Single sign-on** > **SAML Certificates** > **Edit** > `2026-12` > **Make certificate active** > **Save**. Graph then showed `2026-12` active.
2. `test1` signed in, signed with `6D1B0132…`, the old certificate. Nothing failed, because the page still trusted both.
3. A release was started by hand, with no change to any file (run 49560321031). Dev's plan found the switch and made `2026-12-b` active again, as the runbook warns. Test and Prod had nothing to change.
4. `test1` signed in, signed with `C55C6380…` again.

The other way back, setting `active` in the file and releasing, runs the same code as step 3.

**What the rollover showed:**
- **Entra publishes a certificate before it is active.** `saml-demo`'s federation metadata named `2026-12-b` as soon as it existed. The check from #40 required the page to trust every published certificate, so it would have stopped step 1 in Dev. #41 changed it to require the active one, as [section 3](#3-saml-sign-in-to-saml-demos-page) describes.
- **A certificate's removal is approved by its verifying key's ID.** That is the key ID Terraform records, because the azuread provider looks it up on purpose. Neither the plan nor the admin center shows it, so the runbook's **Check** command now lists it.
- **Deleting a certificate removes all three of its credentials.** The provider removes every credential with the certificate's thumbprint, and verify found none left.

**Check:**

```powershell
$sp = az ad sp list --filter "appId eq '<client ID>'" --query "[0].id" -o tsv
az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$sp?`$select=preferredTokenSigningKeyThumbprint,keyCredentials" --query "{active:preferredTokenSigningKeyThumbprint, certificates:keyCredentials[?usage=='Verify'].{name:displayName, keyId:keyId, ends:endDateTime}}"
```

Then open `<address>/saml`, which lists the thumbprints the page trusts.

## 7. What Phase 4 proved

| Done when | Evidence |
| --- | --- |
| Assigned users sign in through both protocols with the expected claims and roles, and unassigned users are refused | Section 5: in all three tenants, `test1` signed in with OIDC, with the `Agent` role, and with SAML, and each token or answer came from that tenant, for that application. `test2` was refused by both applications in all three |
| A wrong redirect, issuer, audience, or role is refused | **Role:** `test1` was refused `/admin` in all three tenants. **Redirect:** after every release, `service-desk`'s check proves Entra answers no address nobody registered, and verify compares every address Entra holds with the files. For SAML, Entra refused a request with an unregistered reply address in Dev, with `AADSTS50011`. **Issuer and audience:** the sample app refuses an OIDC token from another issuer, for another audience or from another tenant, and the SAML page refuses an answer from another tenant, for another application or sent to another address. Their tests forge each one. Entra itself refused a Dev account at Prod's page |
| A certificate rollover completes without a failed sign-in, and the recovery steps are tested | Section 6: three pull requests and two bootstraps in each tenant, with sign-in tested after the switch, and the recovery tested in Dev |

**Evidence the plan asks for:** the sequence diagrams are in sections 2 and 3. What the pages showed, with names removed, and the pass and fail results are in section 5. The rollover's results are in section 6, and its runbook is [rotate-a-saml-certificate.md](../runbooks/rotate-a-saml-certificate.md).

## 8. Problems found, and how they were fixed

| Problem | Cause | Fix |
| --- | --- | --- |
| MSAL warned that the code should come back in a form, not in the address | The first version used the default, an address | The answer is posted in a form. The session cookie is `SameSite=None`, so the browser sends it with that post, and the state MSAL checks ties the answer to the sign-in |
| The first version of the sign-in check could not find the app's redirect | The Container Apps front end sends header names in lower case | The check reads headers without regard to case |
| Entra showed its sign-in page even for a wrong reply address, so the check could not see a refusal | Entra checks the address only after someone signs in | The check asks with `prompt=none`, which makes Entra decide at once where to answer |
| Test's deploy made `saml-demo`'s certificate active, read it straight back, and found none (run 49156841666) | Entra had not caught up yet. Read again later, the certificate was active | The deploy job looks again for about a minute before it calls an activation not confirmed, as the consent job does for grants (#38) |
| Microsoft's SAML Toolkit website answered "Error 403 - This web app is stopped" on December 14, 2026 | Microsoft stopped it. No notice was found, and Claims X-Ray, the other tool it suggested, is gone too | The sample app has its own SAML page. See [section 3](#3-saml-sign-in-to-saml-demos-page) |
| `saml-demo`'s check could not watch Entra refuse a wrong reply address, as `service-desk`'s does | Asked for a silent sign-in (`IsPassive`), Entra answers `AADSTS50058`, nobody is signed in, before it looks at the identifier or the address. A normal request shows the sign-in page whatever they are | The check proves what the page asks for and what it trusts. Verify compares Entra's addresses with the file, and signing in is tested by hand |
| The admin center greyed out `saml-demo`'s certificate downloads | They stay unavailable until the application has an identifier | Not needed: the page trusts thumbprints, which bootstrap reads from Entra. The certificate itself is in the application's federation metadata, `https://login.microsoftonline.com/<tenant ID>/federationmetadata/2007-06/federationmetadata.xml?appid=<client ID>`, as the `X509Certificate` of the signing key |
| GitHub started no runs for the merge of #39: no CI, no release, no image build | The push never reached GitHub Actions. GitHub's status page showed no incident | The image workflow was started by hand, which builds only `main`. That release would have changed nothing, and #40's release covered it. Had the old run arrived late, it would have stopped itself, because every release refuses to run after a newer one |
| The check from #40 would have stopped #41's release in Dev | It required the page to trust every certificate in Entra's metadata, and Entra publishes a certificate before it is active. The page can trust it only after the release that made it | The check requires the page to trust the active certificate, which it finds by name, and only reports the others (#41) |
| The runbook said a certificate's key ID, needed to approve its removal, is in the plan or the admin center | Neither shows it. It is the ID of the certificate's verifying key, which the azuread provider records on purpose, and a comment said its signing key | The runbook's **Check** command lists each certificate's key ID by name, and the comment is fixed (#43) |
| Codex: verify accepted a certificate that had lost its signing key or its password, so Entra could not sign with it | Verify checked only that every credential belonged to a listed certificate, not that each certificate kept all three | Verify requires exactly a signing key, a verifying key, and a password with the signing key's ID for each listed certificate. A missing verifying key was already caught: Terraform's plan, which verify runs first, would make the certificate again |
| Codex: verify called the active certificate fine for a day after it expired | A certificate ends at midnight UTC as the date in its file begins, and verify counted that date as still valid | Verify fails from that date, and its warnings count down to it |
| Codex: a signed-in session never expired | Sessions stayed in memory until the app restarted, and signing out only emptied one | A session lasts an hour from when it starts, a sign-in must be finished within ten minutes, every request forgets expired sessions, and signing out deletes the session and its cookie (#44). Each tenant's sample app runs this once bootstrap deploys the new image |
| Codex: the by-hand step made the certificate in the admin center | The admin center names a new certificate itself, so `saml-demo`'s check could not find it by name | Section 3 makes it with Graph's `addTokenSigningCertificate`, named as Terraform names it, then makes it active |
| Codex: tests pinned the certificates in `saml-demo`'s file, or removed them from it | A rollover changes that list and an undo removes it, so either would fail CI | The tests build their own SAML settings. The one test of the real files checks only that each names an active certificate it lists |

## 9. How to undo it

1. **The sign-in addresses and roles.** In a pull request, restore `service-desk`'s file to Phase 3: no `signOn` or `roles`, and its old addresses. Its release removes the roles and the addresses.
2. **SAML.** In the same pull request, remove `signOn`, `signingCertificates` and `checks` from `saml-demo`'s file, and its `entityId`, `redirectUris` and `signOnUrl`, which puts back the toolkit's reply address. Remove `checks/saml-demo/`, and list each tenant's certificate, `2026-12-b`, in `policies/approved-removals.json`, with the key ID the [rollover runbook](../runbooks/rotate-a-saml-certificate.md)'s **Check** command shows. Then, in each tenant, set the single sign-on mode back to none in the admin center: Terraform no longer sets it.
3. **Access.** In each tenant, remove `test1` from both enterprise applications' **Users and groups**.
4. **The sample app.** Revert pull requests #39 and #36, and redeploy with `entra-iac bootstrap <env> sample-app --apply`.
