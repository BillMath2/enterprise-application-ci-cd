# Entra Identity as Code: Implementation Plan

> **Superseded on 10 December 2026.** The final plan is [Microsoft Entra Identity as Code — Implementation Plan](entra-identity-as-code-implementation-plan.md). This earlier alternative is kept for reference only. Do not build from it.

Draft, 10 December 2026. Based on `github-cicd-entra-environments.md`, section 7.

The plan keeps the ten phases in their original order and adds a Phase 0 for the foundation they all depend on. Dev, Test, and Prod tenants have already been created. The estimate is about 55 focused working days for one person, deploying to all three tenants, plus the report-only observation periods in Phase 6. Phases 0 to 3 are enough to show as a working portfolio piece.

## 1. Decisions needed before starting

| # | Decision | Recommended default | Why it matters |
|---|---|---|---|
| 1 | Public or private repository? | Public, with lab tenants that hold only synthetic data | On GitHub Free, Pro and Team, required reviewers work only on public repositories. A private repository on those plans has no production approval gate. |
| 2 | Which tenants will you use? | Confirmed: three existing tenants, one per environment (section 3) | Dev is `dev.barndogcorp.com`, Test is `test.barndogcorp.com`, and Prod is `barndogcorp.com`. Bootstrap each separately and require successful Dev and Test verification before production promotion. |
| 3 | What licences will you buy? | Entra ID Free for Phases 0 to 5, then P2 for a few test users in each tenant from Phase 6 | Conditional Access needs P1, and basic access packages need P2. See section 6. |
| 4 | Who approves production? | You, with "prevent self-review" off and the gap documented | That setting blocks whoever started the deployment from approving it. Turn it on if a second person can review. |

## 2. Changes to the source design

The source architecture is sound: one repository, trunk-based promotion, one set of code, and OIDC instead of stored secrets. These points need to change before it is built.

1. **The approver would approve blind.** A job that targets `prod` waits for approval before it runs, so it cannot show what it will change. A separate `prod-plan` environment, with a read-only identity and no approval, produces the plan first.
2. **One deployment app per tenant is too powerful.** With every phase's Graph permissions, "App C" could grant itself any role. The plan uses three identities per tenant (section 3).
3. **The OIDC subject format has changed.** Repositories created after 15 July 2026 include immutable owner and repository IDs in the `sub` claim. Federated credentials copied from older examples will fail.
4. **Dev and Test each have their own tenant.** Use the three existing tenants from the first working deployment, with Test providing independent validation before promotion to Prod.
5. **Drift detection and removal arrive too late.** Both depend on comparing desired and actual state, so that engine is built in Phases 0 and 1. Phases 8 and 9 add scheduling, reporting and process.
6. **Small gaps.** The workflow calls `deploy-entra.yml`, which is missing from the repository tree. Nothing triggers CI on feature branches or pull requests.

## 3. Target design

### Tenants

| Environment | Tenant domain | Tenant ID | Purpose |
|---|---|---|---|
| `dev` | `dev.barndogcorp.com` | `bae113fe-c5a7-4575-8bc6-83b53fc19e4d` | First deployment of every change, and destructive drills |
| `test` | `test.barndogcorp.com` | `221d9498-364a-45f5-9eca-8bb5c5f517c1` | Same release as production, and rehearsal of tenant-wide changes |
| `prod` | `barndogcorp.com` | `93981eba-ea10-4b66-a2c6-1fb824b6645f` | Production stage, with approval after Dev and Test verification |

All three tenants already exist, and their tenant IDs are in the table above. Record their initial `onmicrosoft.com` domains and automation client/object IDs during bootstrap; these have not yet been supplied in this plan. Store the mapping in `environments/dev.json`, `environments/test.json`, and `environments/prod.json`, and reject duplicate tenant GUIDs across environments.

- **Nothing is shared between tenants except the code.** Each has its own identities, credentials and GitHub environments.
- **Tenants are identified by tenant ID, not by domain.** `environments/*.json` holds both, and CI fails if they do not belong together.
- **Test users sign in with the custom domain**, so screenshots and logs show which environment they came from.
- **Emergency accounts use the `.onmicrosoft.com` domain**, so a DNS problem cannot lock you out.
- **Identifier URIs, reply URLs and entity IDs differ in each environment.** Identifier URIs must be unique across all of Entra ID.

`dev` and `test` are subdomains, each verified in its own tenant with a DNS TXT record. Microsoft allows a subdomain to be verified in a different tenant from its root domain.

### Identities in each tenant

A person creates these once in each tenant with a bootstrap script: nine automation identities in total. The pipeline refuses to modify them.

| Identity | GitHub environment | Used for | Microsoft Graph access |
|---|---|---|---|
| `idac-plan` | `{env}-plan` | Plans, post-deployment checks, drift | Read-only: `Application.Read.All`, `Policy.Read.All`, `Synchronization.Read.All`, `EntitlementManagement.Read.All`, `AuditLog.Read.All` |
| `idac-deploy` | `{env}` | Phases 1, 2, 4, 5, 7, 9, 10 | `Application.ReadWrite.OwnedBy`, plus narrow additions by phase |
| `idac-privileged` | `{env}-privileged` | Phases 3 and 6 | `AppRoleAssignment.ReadWrite.All`, `DelegatedPermissionGrant.ReadWrite.All`, `Application.Read.All`, `Policy.Read.All`, `Policy.ReadWrite.ConditionalAccess` |

The nine GitHub execution environments are `dev-plan`, `dev`, `dev-privileged`, `test-plan`, `test`, `test-privileged`, `prod-plan`, `prod`, and `prod-privileged`. Each environment uses only the identity and tenant GUID for its matching tenant.

Two risks drive this split:

- **`idac-privileged` is equivalent to a Global Administrator**, because `AppRoleAssignment.ReadWrite.All` lets an app grant itself more access. It gets its own approval and its own short workflow. Phase 3 tests a narrower replacement.
- **`idac-deploy` can inherit the rights of any app it owns**, because an owner can add credentials. The permission allow-list in Phase 3 is therefore also the upper limit on what `idac-deploy` can reach.

The pipeline has no group write permission. Bootstrap creates the emergency-access exclusion group and the pilot groups, and access packages assign app roles directly.

### Federated credential subject

```
repo:<owner>@<owner_id>/<repo>@<repo_id>:environment:prod-plan
```

Matching is case-sensitive. Microsoft and GitHub document this format for branches but not for environments, so print the real `sub` claim from a test job and copy it exactly.

### Pipeline

```
Pull request:   lint → unit tests → schema and guardrail checks → dev plan

Merge to main:  validate
                → dev-plan  → dev  → dev-privileged  → verify-dev
                → test-plan → test → test-privileged → verify-test
                → prod-plan → prod (approval) → prod-privileged (approval) → verify-prod
```

- **Same version throughout.** All stages run from one commit in one workflow run, with locked dependencies.
- **Approved plan equals applied plan.** The apply job recalculates the plan and stops if it differs from the approved one.
- **Verify means an empty plan.** After each apply, a second plan must show no changes.
- **One deployment per tenant at a time**, through a GitHub concurrency group.
- **Fork pull requests never reach a tenant.** They run offline checks only. `pull_request_target` is not used.
- **Branch limits.** `{env}`, `{env}-privileged` and `prod-plan` accept deployments from `main` only, and administrators cannot bypass protection on `prod` or `prod-privileged`.

Every stage must pass before the next one is planned. Test always runs; failed, cancelled, or skipped verification blocks promotion. There is no tenant-enable variable or Test bypass. The plan jobs use these dependencies:

```yaml
plan-test:
  needs: verify-dev

plan-prod:
  needs: [verify-dev, verify-test]
  if: >-
    success() && needs.verify-dev.result == 'success' &&
    needs.verify-test.result == 'success'
```

### Repository

```
entra-identity-automation/
├── .github/workflows/     ci.yml, deploy.yml, plan-entra.yml, deploy-entra.yml,
│                          deploy-privileged.yml, drift.yml, decommission.yml
├── bootstrap/             run by a person: identities, credentials, GitHub environments
├── environments/          dev.json, test.json, prod.json
├── applications/          one manifest per application or agent
├── policies/
│   ├── conditional-access/
│   ├── identity-governance/
│   └── graph-permissions/ allow-list and risk tiers
├── schemas/               JSON Schema for every manifest type
├── src/idac/              Graph client, plan engine, one module per resource type
├── scripts/               onboard-app.py, validate-app.py, remove-app.py (thin wrappers)
├── tests/                 unit, guardrail, integration
└── docs/                  decision records, threat model, runbooks
```

### Application manifest

Each phase adds one section to the same file.

```json
{
  "id": "service-desk",
  "owner": "it-operations",
  "lifecycle": "active",
  "type": "gallery-or-custom-enterprise-app",
  "signOn": { "mode": "saml", "entityId": "...", "replyUrls": ["..."] },
  "graphPermissions": [
    { "value": "User.Read.All", "kind": "application",
      "justification": "Look up the requester", "reviewBy": "2027-06-30" }
  ],
  "provisioning": { "enabled": true, "scope": "assigned" },
  "access": { "package": "service-desk-agent" }
}
```

## 4. Phases

Effort is in focused working days. Each phase ends when its applicable "Done when" checks pass in Dev, Test, and Prod, and each includes a short decision record and a runbook. Destructive experiments and lockout drills explicitly assigned to Dev stay in Dev; their evidence is reviewed before promotion.

### Phase 0: Foundation (7 days, Entra ID Free)

**Build**
- Install Python and the Azure CLI. Neither was found on this machine's PATH. Git and the GitHub CLI are present, and this folder is not yet a Git repository.
- Confirm that each custom domain is verified and primary in the tenant whose ID is recorded in section 3, and record the three initial `onmicrosoft.com` domains. Create two emergency access accounts in each tenant (six total), with passkeys (FIDO2) that are separate from your daily admin sign-in.
- Write the bootstrap script for the three identities, their federated credentials, the GitHub environments and the branch rules. Get it working in Dev, then run it unchanged for Test and Prod.
- Build the engine core: load manifests, read the tenant, calculate a plan, apply it, verify it. Include retry handling for throttling and replication delay.
- Add CI: lint, unit tests, schema validation, secret scanning, dependency scanning, and actions pinned to commit hashes.

**Done when**
- Each job signs in to the right tenant with no stored secret, and a Dev or Test identity cannot sign in to Prod.
- The same minimal release passes Dev, Test, and approved Prod deployment. A failed, cancelled, or skipped Test verification stops the release before production is planned.
- A job on a feature branch is refused a token for `prod`.
- An emergency account has signed in successfully in each tenant, and the tests are recorded.

### Phase 1: Automated application registration (4 days, Free)

**Build**
- Create and update registrations through the Graph upsert call `PATCH /applications(uniqueName='...')` with `Prefer: create-if-missing`. The stable key makes reruns safe and removes the need for a state file.
- Enforce standards: named owner, single-tenant by default, no wildcard or plain HTTP redirect URIs, no client secrets.
- Add a basic delete command, limited to the dev tenant, so tests can clean up.

**Guardrail:** the engine only changes applications that carry its key. It reports any others and leaves them alone.

**Done when**
- The first deployment creates the app and the second reports no changes.
- A manifest with a client secret or wildcard URI fails CI.
- You have confirmed that `idac-deploy` owns the objects it creates. `Application.ReadWrite.OwnedBy` depends on this, and the Graph pages I checked do not state it for app-only callers.

### Phase 2: Enterprise application creation (3 days, Free)

**Build**
- Create service principals for custom apps. Create gallery and non-gallery apps by instantiating an application template (non-gallery template ID `8adf8e6e-67b2-4cf2-a259-e3dc5476c621`).
- Write the engine's key onto template-created apps straight afterwards. Look for a half-finished earlier attempt before creating another.
- Set "assignment required" to on by default, so new apps are closed until access is granted.

**Note:** assigning users to an app needs `AppRoleAssignment.ReadWrite.All` when no user is signed in. Assignments therefore run in the privileged job from Phase 3, and access packages take over in Phase 7.

**Done when**
- One custom and one gallery app deploy to all three tenants.
- Stopping a run between creation and key-writing, then rerunning, leaves one app and not two.
- An unassigned user is refused sign-in.

### Phase 3: Microsoft Graph permission configuration (5 days, Free; P1 for the role test)

This phase carries the most risk and is the strongest portfolio material.

**Build**
- Declare permissions by name in the manifest. The engine resolves their IDs from the tenant's Microsoft Graph service principal.
- Treat the request (`requiredResourceAccess`) and the grant (`appRoleAssignedTo`, `oauth2PermissionGrants`) as separate changes. Only the privileged job makes grants.
- Classify permissions in a tier file:

| Tier | Examples | Rule |
|---|---|---|
| Blocked | `RoleManagement.ReadWrite.Directory`, `AppRoleAssignment.ReadWrite.All`, `Application.ReadWrite.All`, `Directory.ReadWrite.All` | The pipeline never grants these |
| Sensitive | `User.Read.All`, `Mail.Read`, `Group.ReadWrite.All` | Justification, review date and security approval required |
| Standard | `User.Read`, `openid`, `profile` | Normal pull request review |

- Anything not listed is blocked. Removing a permission from the manifest revokes the grant.
- Test a replacement for `AppRoleAssignment.ReadWrite.All`: a custom directory role tied to an app consent policy that lists the allowed permissions. Microsoft documents this for application permissions in general. The pages I checked do not say whether it covers Microsoft Graph app roles or can be held by a service principal, so prove it in dev first. Custom roles need P1, so this test can wait until Phase 6.

**Done when**
- A pull request asking for a blocked permission fails CI, and the privileged job also refuses it if CI is bypassed.
- A removed permission is revoked in the next deployment.
- The threat model covers the ownership risk described in section 3.

### Phase 4: SAML and OIDC configuration (5 days, Free)

**Build**
- **OIDC:** redirect URIs, optional claims, implicit grant off, and federated or certificate credentials only.
- **SAML:** sign-on mode, entity ID, reply URLs, claims mapping policy, signing certificate and active certificate thumbprint.
- **Certificate rollover:** add the new certificate, give the application time to trust it, then switch. Warn at 60, 30 and 7 days before expiry.
- Use the Microsoft Entra SAML Toolkit gallery app as the SAML test target, and a small sample web app for OIDC.

**Added permissions for `idac-deploy`:** `Policy.Read.All` and `Policy.ReadWrite.ApplicationConfiguration`.

**Done when**
- A test user signs in through both protocols, and the token or assertion contains the expected claims.
- A certificate rollover completes without a failed sign-in.

Interactive sign-in stays a recorded manual test, because automating it would mean weakening MFA.

### Phase 5: SCIM provisioning configuration (5 days, Free for users, P1 for groups)

**Build**
- Host a small SCIM 2.0 test endpoint over HTTPS with TLS 1.2, for example on Azure Container Apps. Give each environment its own path, data and credential, so a Dev run cannot change production accounts. This is the only part that needs an Azure subscription.
- Automate the sequence: find the job template, create the job, test the credentials, save them, set attribute mappings, start the job.
- Provision assigned users only, and turn on accidental-deletion protection.
- Prefer OAuth client credentials for the endpoint. Either way, the endpoint credential for each environment is the only secret this platform holds. Keep it as an environment secret, mask it in logs and rotate it on a schedule.

**Permission:** `Application.ReadWrite.OwnedBy` is enough for jobs on apps that `idac-deploy` owns.

**Done when**
- Creating, updating and disabling a test user each reach the endpoint. Use provision-on-demand for fast tests, because the normal cycle is about 40 minutes.
- Wrong credentials stop the deployment before the job starts.

Saved credentials cannot be read back, so drift detection can only report that they exist.

### Phase 6: Conditional Access policies (6 days plus report-only observation in each tenant, P1)

A mistake here can lock everyone out of the tenant.

**Build**
- Start with four policies: MFA for all users, phishing-resistant MFA for administrators, block legacy authentication, and block device code flow. Turn off security defaults as part of the rollout. Work out the steps in Dev, rehearse them in Test exactly as they will run in production, then repeat them in Prod.
- Move each policy through `disabled`, `report-only` and `enabled`, with a separate pull request for each step. The engine refuses to create a policy that is already enabled.
- Run Microsoft's What If API against a fixed set of sign-in scenarios before and after each change, and show the differences in the plan.

**Guardrails**
- Every policy must exclude the emergency access group. CI checks this, and the engine checks it again at deployment.
- The exclusion group is protected from ordinary group administrators.
- A policy stays in report-only for at least one week in each tenant, as Microsoft recommends. Include the staged Dev, Test, and Prod observation periods in the calendar schedule.

**Recovery:** use an emergency account, or redeploy the previous commit. User-targeted policies do not apply to the pipeline's identity, so it keeps working during a user lockout. Entra Backup and Recovery, available with P1 or P2, is a third option, with daily backups kept for seven days.

**Done when**
- All four policies are enforced in production, and the What If results match expectations.
- A policy without the exclusion fails CI.
- A lockout drill in dev is completed and timed.

### Phase 7: Identity governance and access packages (6 days, P2)

**Build**
- Define catalogs, access packages and assignment policies as files: who can request, who approves, when access expires and how often it is reviewed.
- Build two packages, for example "Service desk agent" and "Application administrator", with a separation-of-duties rule between them.
- Replace the direct user assignments from Phase 3 with access packages.

**Permission:** give `idac-deploy` the *Catalog owner* or *Access package manager* role instead of `EntitlementManagement.ReadWrite.All`. Microsoft supports this for app-only calls. Bootstrap creates the catalog and assigns the role.

**Optional, needs Entra ID Governance:** automatic assignment policies, Logic Apps extensions and lifecycle workflows.

**Done when**
- A test user requests access, is approved, signs in, and loses access at expiry with no manual step.
- A user who holds one package is refused the conflicting one.

### Phase 8: Configuration drift detection (4 days, Free for the engine)

**Build**
- Run the plan engine on a schedule against each tenant with the read-only identity. Report three cases: changed, missing and unmanaged.
- Use the audit log to show who made the change and when.
- Open or update one GitHub issue per drifted object, and close it when the drift clears.
- Add Microsoft's Tenant Configuration Management monitors for tenant-wide settings that the repository does not manage. They run every six hours, with up to 30 monitors and 800 resources per day per tenant. Third-party sources tie this to P1 or P2, so confirm the licence first.

**Response:** never correct production automatically. A person either redeploys the approved configuration or opens a pull request to accept the change. Automatic correction is acceptable in dev.

**Done when**
- A manual portal change to an app and to a Conditional Access policy are both reported by the next scheduled run, with the person who made them.
- A run that fails to complete raises an alert, so silence never looks like "no drift". GitHub also disables scheduled workflows in public repositories after 60 days without activity, so monitor for that.

### Phase 9: Application decommissioning (4 days, Free; P1 for the sign-in check)

**Build**
- Control removal through the manifest's `lifecycle` value:

| State | What happens | How to undo it |
|---|---|---|
| `active` | Normal operation | n/a |
| `disabled` | Sign-in blocked and provisioning paused, with everything else kept for 30 days | Change the value back |
| `retired` | Grants and assignments revoked, access package entries removed, then the app deleted | Restore within 30 days |

- Use a separate `decommission.yml`, because the order is reversed: the privileged job revokes grants before `idac-deploy` deletes the app.
- Check sign-in logs before retirement, and stop if the app is still in use. Reading these logs through Graph needs P1.

**Guardrails:** deleting a manifest file never deletes an app. Each run has a deletion limit. The pipeline never permanently deletes anything.

**Done when**
- An app goes through all three states, and the evidence is saved.
- A retired app is restored in dev and works again.
- Removing a manifest file produces a warning and no deletion.

### Phase 10: AI agent identity and access governance (6 days, licence depends on scope)

Microsoft Entra Agent ID is now generally available, with its resource types documented in Graph v1.0.

**Build without extra licences**
- Deploy an agent identity blueprint, its principal and one agent identity from `applications/ai-agent.json`.
- Require a human sponsor, a stated purpose, a review date and a list of allowed tools in the manifest.
- Use federated credentials on the blueprint, not secrets.
- Apply a stricter permission list than Phase 3. Microsoft already blocks agent identities from holding high-risk permissions such as `Application.ReadWrite.All`.
- Build a small read-only agent to prove the design, and an emergency stop that disables its identity.

**Build with licences:** Conditional Access for agents, and access packages for agents. Both need Microsoft 365 E7, or Agent 365 with at least Entra ID P1 or Microsoft 365 E3.

**Added permissions for `idac-deploy`:** `AgentIdentityBlueprint.Create` and `AgentIdentity.Create.All`. Confirm what updates and deletion need during the phase.

**Done when**
- An agent without a sponsor, or with a blocked permission, fails CI.
- The agent completes its task and is refused something outside its scope.
- The emergency stop is tested and timed. Tokens already issued can stay valid until they expire, so measure the real delay.

## 5. Milestones

| Milestone | Phases | Days | What you can show |
|---|---|---|---|
| M1: Secure pipeline | 0 to 3 | 19 | Secretless Dev → Test → Prod deployment, plan and approval, permission guardrails |
| M2: Application integration | 4 and 5 | 10 | SAML, OIDC and SCIM from one manifest |
| M3: Access control | 6 and 7 | 12, plus observation in each tenant | Safe Conditional Access rollout, request-based access |
| M4: Operations | 8 and 9 | 8 | Drift reports, reversible removal |
| M5: AI agents | 10 | 6 | Governed agent identity with an emergency stop |

Phases 0 to 3 must run in order. After that the order is flexible, apart from two links: Phase 9 should follow Phase 7, because removal has to clean up access packages, and the licensed part of Phase 10 also builds on Phases 6 and 7. Phase 8 can start any time after Phase 3 and grow from there.

## 6. Licences and cost

List prices per user per month, billed yearly, from Microsoft's pricing page:

| Licence | Price | Needed for |
|---|---|---|
| Entra ID Free | $0 | Phases 0 to 5, 8 and 9 |
| Entra ID P1 | $7 | Phase 6, group provisioning, custom roles, sign-in log checks |
| Entra ID P2 | $10 | Phase 7; includes P1 |
| Entra ID Governance | $7, on top of P1 or P2 | Optional parts of Phase 7 |
| Agent 365 | About $15 (third-party sources) | Optional parts of Phase 10 |

Using the $10 P2 planning price above, five synthetic test users in each of the three tenants means 15 licensed users and $150 per month. All three stages need licenses for the users and features exercised in that stage. Microsoft offers trials of P1, P2 and Governance, but the Governance trial needs a P1 or similar product already purchased. Start each tenant's trial when its Phase 6 work begins, allowing for the staged observation periods.

The Microsoft 365 developer sandbox is a weak fit. It is limited to Visual Studio subscribers, certain partners and certain support customers. It includes P1 but not P2, and it may need to be recreated every 90 days.

## 7. Main risks

| Risk | Control |
|---|---|
| `idac-privileged` is misused | Separate approval, `main` only, blocked permissions enforced in code, scoped role if the Phase 3 test succeeds |
| Conditional Access lockout | Emergency accounts, forced exclusion, report-only first, rehearsed recovery |
| The public repository exposes configuration | Lab tenants with synthetic data only. Logs, plans and artifacts are public, so a real company should use a private repository on a plan that supports approvals. |
| One person writes and approves changes | Documented as a lab limit, with the two-person setting ready to turn on |
| A job targets the wrong tenant or unrelated resources | Validate the configured tenant GUID and managed-object scope before changes; inventory existing workloads in `barndogcorp.com` before tenant-wide policy changes |
| Wide deletion by mistake | Deletion limit, staged removal, 30-day restore |
| Preview or changed Graph APIs | Use v1.0 endpoints only, and record any exception |

## 8. Items to confirm during the build

| Item | Phase |
|---|---|
| Exact OIDC subject for environments in the new format | 0 |
| `idac-deploy` automatically owns what it creates | 1 |
| The engine's key can be added to template-created apps | 2 |
| A scoped custom role can replace `AppRoleAssignment.ReadWrite.All` | 3 |
| A catalog owner identity can add the apps it owns to a catalog | 7 |
| Licence for configuration monitors, and whether each of the four daily runs counts towards the 800 limit | 8 |
| Trial lengths and current Agent 365 price | 6, 10 |

## 9. First week

1. Record the confirmed tenant mapping and settle the remaining decisions in section 1.
2. Create the repository and confirm it issues the new subject format.
3. Confirm that each custom domain belongs to its recorded tenant ID, record its initial domain, and configure and test emergency access in all three.
4. Bootstrap `idac-plan` only in Dev, and get one read-only job signing in from GitHub. Then repeat it for Test and Prod.
5. Write the environment and application manifest schemas and the first plan engine test, then establish the mandatory Dev → Test → Prod dependencies.

## Sources

Checked on 10 December 2026.

**GitHub**
- [Deployments and environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
- [OpenID Connect reference](https://docs.github.com/en/actions/reference/security/oidc)
- [Immutable subject claims announcement](https://blog.github.com/changelog/2026-04-23-immutable-subject-claims-for-github-actions-oidc-tokens/)

**Microsoft Entra**
- [GitHub immutable subjects](https://learn.microsoft.com/en-us/entra/workload-id/workload-identities-github-immutable-subjects)
- [Manage custom domains](https://learn.microsoft.com/en-us/entra/identity/users/domains-manage)
- [Emergency access accounts](https://learn.microsoft.com/en-us/entra/identity/role-based-access-control/security-emergency-access)
- [Custom roles for app consent](https://learn.microsoft.com/en-us/entra/identity/role-based-access-control/custom-consent-permissions)
- [Plan Conditional Access](https://learn.microsoft.com/en-us/entra/identity/conditional-access/plan-conditional-access)
- [Develop a SCIM endpoint](https://learn.microsoft.com/en-us/entra/identity/app-provisioning/use-scim-to-provision-users-and-groups)
- [Recover from deletions](https://learn.microsoft.com/en-us/entra/architecture/recover-from-deletions)
- [Backup and Recovery](https://learn.microsoft.com/en-us/entra/backup/overview)
- [What's new in Agent ID](https://learn.microsoft.com/en-us/entra/agent-id/whats-new-agent-id)
- [Conditional Access for agents](https://learn.microsoft.com/en-us/entra/identity/conditional-access/agent-id)

**Microsoft Graph**
- [Upsert application](https://learn.microsoft.com/en-us/graph/api/application-upsert?view=graph-rest-1.0)
- [Instantiate application template](https://learn.microsoft.com/en-us/graph/api/applicationtemplate-instantiate?view=graph-rest-1.0)
- [Grant an app role](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-approleassignedto?view=graph-rest-1.0)
- [Configure SAML sign-on](https://learn.microsoft.com/en-us/graph/application-saml-sso-configure-api)
- [Add synchronization secrets](https://learn.microsoft.com/en-us/graph/api/synchronization-serviceprincipal-put-synchronization?view=graph-rest-1.0)
- [Conditional Access What If](https://learn.microsoft.com/en-us/graph/api/conditionalaccessroot-evaluate?view=graph-rest-1.0)
- [Create an access package](https://learn.microsoft.com/en-us/graph/api/entitlementmanagement-post-accesspackages?view=graph-rest-1.0)
- [Tenant Configuration Management](https://learn.microsoft.com/en-us/graph/api/resources/unified-tenant-configuration-management-api-overview?view=graph-rest-1.0)
- [Agent ID in Graph](https://learn.microsoft.com/en-us/graph/api/resources/agentid-platform-overview?view=graph-rest-1.0)

**Licensing**
- [Entra pricing](https://www.microsoft.com/en-us/security/business/microsoft-entra-pricing)
- [Entra licensing](https://learn.microsoft.com/en-us/entra/fundamentals/licensing)
- [Governance licensing](https://learn.microsoft.com/en-us/entra/id-governance/licensing-fundamentals)
- [Developer Program FAQ](https://learn.microsoft.com/en-us/office/developer-program/microsoft-365-developer-program-faq)
- [Agent 365 pricing (third party)](https://samexpert.com/agent-365/)
