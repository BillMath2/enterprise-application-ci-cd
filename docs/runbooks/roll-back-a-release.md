# Roll back a release

Use this when a change has gone out and has to come back out, in one tenant or in all three.

The pipeline has no rollback button. A rollback is a new change: revert the pull request, and let a normal release carry the revert through Dev, Test, and Prod, with the same checks and approvals as any other change. Most changes undo cleanly that way. [What a revert does not undo](#what-a-revert-does-not-undo) covers the ones that do not: a new or deleted application, a revoked permission, and a SAML certificate rollover.

## Before you start

- **Running an older release again is not a rollback.** Once a newer commit has started changing a tenant, the plan refuses a release of any older one, with `a newer or unrelated release already started`. An old release can undo nothing.
- **A failed release has not undone what it already did.** A failed check stops promotion, but it does not reverse earlier writes. Dev may have the change while Test and Prod do not. The revert's release brings every tenant back into step.
- **If it cannot wait for a release,** use the by-hand way first: [revoke a permission](revoke-a-permission.md#in-an-emergency-by-hand), or [switch back to the old certificate](rotate-a-saml-certificate.md#if-sign-in-fails-after-the-switch). Then revert the file as below. Otherwise the next release puts the change back.

## The normal way: revert the pull request

1. **Open the revert.** On GitHub, open the merged pull request and choose **Revert**. GitHub opens a new pull request that undoes it. From a terminal instead: make a branch from `main`, run `git revert <merge commit>`, push it, and open a pull request.
2. **Read CI's answer.** CI checks the revert like any other change, and refuses some reverts outright: see [What a revert does not undo](#what-a-revert-does-not-undo). If the revert deletes something Terraform manages, approve that deletion in the same pull request: see [When the revert deletes something](#when-the-revert-deletes-something).
3. **Merge it.** The release plans each tenant in turn. Read each plan's summary: it should list the opposite of the original change, and nothing else.
4. **Approve as usual:** Prod's deploy when anything changes there, consent in Test and Prod when grants change, and policy in Test and Prod when Conditional Access changes.
5. **Check** that `verify` and each application's own checks pass in all three tenants.

If more than one pull request needs undoing, revert each one, newest first.

## When the revert deletes something

The plan refuses to delete or replace anything Terraform manages unless the deletion was approved in advance, tenant by tenant. That covers, for example, a SAML certificate or a Conditional Access policy that the original change added. The plan names each one: `<address>: delete was not approved in advance`.

In the revert's pull request, add one entry for each tenant to `policies/approved-removals.json`: the tenant, the stack (`deploy` or `policy`), the address the plan named, the object's ID, `delete`, a reason, and an end date a few days away. Step 4 of [Rotate a SAML certificate](rotate-a-saml-certificate.md) shows an entry, and how to find a certificate's ID. Remove the entries in a later pull request.

An application itself is never deleted this way: see the next section.

## What a revert does not undo

### A new application

Reverting the pull request that added an application's file would delete the application. The plan refuses that: `would delete an application. Retire it through its lifecycle instead`.

Retire it instead, as in the [Phase 9 guide](../phases/phase-9-guide.md): set its `lifecycle` to `retiring`, wait for the 24-hour quarantine to pass in each tenant, then set it to `retired`. Until Phase 9's tenant work starts, CI refuses any lifecycle but `active`, so the application stays. It is closed anyway until someone is given access to it, so remove by hand anyone who was.

### A retired application

**While it is retiring,** a revert is an ordinary change. The 24-hour quarantine is the window for changing your mind. The revert's release sets the application back to `active`: sign-in comes back on, the consent job grants its permissions again (with approval in Test and Prod), its access packages can be asked for again, and `verify` records that the quarantine has ended. Two things do not come back:

- **the access package assignments it ended.** People ask for access again.
- **the old grants.** The consent job makes new ones.

**Once it is retired,** its objects are deleted, and CI refuses a plain revert. A revert would make a new application with a new client ID, and everything that knows the old one would stop working. Bring back the originals instead, within 30 days. An administrator restores the application and its enterprise application in each tenant. Then one pull request sets `lifecycle` to `active` and lists both objects' IDs under `restore` for every tenant. The [Phase 9 guide](../phases/phase-9-guide.md#3-retired-and-coming-back) gives the steps. After 30 days, Entra has removed them for good. Onboarding the application again makes a new one, with a new client ID.

### A revoked permission

Reverting the pull request that removed a Graph permission asks for it again, and the consent job grants it again, with approval in Test and Prod.

- **It is a new grant, not the old one brought back.** Evidence keeps both the revocation and the new grant.
- **Calls the application made while the permission was gone failed, and stay failed.** Nothing replays them.
- **The application needs a new token to use it.** A token issued while the permission was gone does not carry it until that token expires, usually within about an hour.

The other way round, reverting a pull request that added a permission revokes it. That undoes cleanly, but a token the application already holds keeps working until it expires. Judge either by a call made with a new token.

If the permission was revoked by hand in an emergency, the file still asks for it, and the next release grants it again unless the file changes.

### A SAML certificate rollover

A rollover is three pull requests: add a certificate, switch to it, and remove the old one ([Rotate a SAML certificate](rotate-a-saml-certificate.md)). Whether a revert is safe depends on which one it undoes:

| Reverting | What happens |
| --- | --- |
| Adding the new certificate | Deletes it. This needs an approved removal, as above. Safe: nothing signs with it yet |
| The switch | Switches back to the old certificate. Safe while the old certificate still exists and the service still trusts it |
| Removing the old certificate | **Do not revert it.** The old certificate's private key is gone with it. A revert makes a new certificate under the old name, with a new key, which the service does not trust |

If the new certificate itself is the problem after the old one has gone, rotate again: add another certificate, make the service trust it, and switch to it. For `saml-demo`, after any of these, run `entra-iac bootstrap <env> sample-app --apply` in each tenant, so that its page trusts the certificates the file lists.

### Conditional Access

Reverting a change to a policy's settings, or its state, is an ordinary change. Sign-ins the policy blocked in the meantime stay blocked: the person signs in again. Reverting a pull request that added a policy deletes the policy, so it needs an approved removal in the `policy` stack, as above. Reverting one that deleted a policy makes it again, as a new policy with a new ID. The plan refuses a new policy that is already on, so bring it back in report-only, and turn it on in a second pull request. Emergency accounts are excluded from every policy, so they can still sign in while a revert waits for its release.

## Check

- Each tenant's plan for the revert listed only the undoing of the original change.
- The release succeeded in all three tenants, and `verify` read back no remaining changes.
- For a permission, each application's own checks show its calls allowed or refused as the file now says.
- The revert's pull request says what was rolled back, and why.
