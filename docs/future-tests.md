# Tests to consider for later releases

These tests were left out of a phase because this lab cannot need them. What each one covers is still built, and still checked where noted. Pick one up when a release needs the proof.

## 1. A spike in deletions trips the brake (Phase 5)

**Dropped from Phase 5 on December 19, 2026.** Only one user is given access in this lab, so there is nobody to remove in bulk.

**What is in place.** The setup script saves accidental-deletion protection with a limit of 2, and every plan checks that it is still set. Above that limit, Entra holds the removals and puts the job in quarantine until an administrator allows or rejects them. Disables count as well as deletions, and the limit applies to each cycle. [Accidental deletions](https://learn.microsoft.com/en-us/entra/identity/app-provisioning/accidental-deletions)

**What the test would prove.** That Entra reads the saved setting as intended, and counts the app's disables towards it. And that `verify` reports the quarantine.

**What it takes.** Dev, three temporary users, and about two hours, mostly waiting for cycles. Provisioning logs need P1, so in Dev the evidence is the job's status and the app's counts.

1. Give three temporary users access to `service-desk-scim`, alongside test1. Wait until the app shows 4 active.
2. Remove all three at once. Expected: the job goes into quarantine, and the app still shows 4 active.
3. Start a release. Expected: `verify` stops with `its provisioning job is in quarantine`.
4. Reject the removals by giving the access back and restarting the job, or allow them. Check the result in the app.
5. If the access was given back, remove it at most two users a cycle, so the limit is not tripped again. Then delete the users.

**A one-minute check instead.** In Dev's admin center, **Enterprise apps > service-desk-scim > Provisioning > Properties** should show accidental-deletion prevention on, with a limit of 2. This shows that Entra reads the setting, but not that the brake fires.

## 2. Putting back the same connection brings back its tokens (Phase 5)

**Found on December 19, 2026, in the token drill.** A token is tied to the exact client identifier and hash it was issued under. If the connection were turned off and the very same settings were then put back by hand, a token that had not expired would work again, for the rest of its hour at most.

**Why it was left.** The setup script always makes a new secret, so this does not happen in normal use.

**If it is ever wanted.** The setup script would also save when it connected, and the app would refuse tokens issued before then. Restarts would not change that time, so tokens would still survive them. The test: turn the connection off, put the same settings back, and expect the old token to be refused.

## 3. Every account the policies cover can complete MFA (Phase 6)

**Dropped from Phase 6 on December 21, 2026.** Only a few accounts sign in to this lab: the administrators, test1, the emergency accounts, and in Prod one synced account. They register their methods before any policy is enforced. The rest, mostly Prod's other synced accounts, are not used.

**What the test would prove.** That no account the policies cover is left unable to sign in once MFA is required.

**What it takes.** Before each cutover, in the Entra admin center, **Authentication methods** > **User registration details** must show an MFA method for every account the policies cover. The report needs P1 or P2.

## 4. A timed lockout drill with a second administrator (Phase 6)

**Dropped from Phase 6 on December 21, 2026.** The drill that stays has an emergency account turn one policy off in Dev.

**What the test would prove.** How long recovery takes, and that an everyday administrator other than the one locked out can recover from the runbook alone.

**What it takes.** Dev after its cutover, and a second administrator account. Time it from the first refused sign-in to the policy being off, then let the next release put the policy back.

## 5. Security defaults can be restored after a cutover (Phase 6)

**Dropped from Phase 6 on December 21, 2026.** The plan does not count on going back. If a cutover goes wrong, the policies are fixed, using an emergency account if needed.

**What the test would prove.** Whether a tenant can return to security defaults. Microsoft allows that only once no Conditional Access policy is left, and the policies Microsoft adds cannot be deleted. [Returning to security defaults](https://learn.microsoft.com/en-us/microsoft-365/admin/security-and-compliance/set-up-multi-factor-authentication?view=o365-worldwide), [Microsoft-managed policies](https://learn.microsoft.com/en-us/entra/identity/conditional-access/managed-policies)

**What it takes.** Dev after its cutover. Remove every `idac:` policy through a release, with each removal approved in `policies/approved-removals.json`. See whether any Microsoft-managed policy is left, try to turn security defaults on, and record the answer. Then put the baseline back with another release.
