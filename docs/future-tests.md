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
