# Get back in after a Conditional Access lockout

Use this when a Conditional Access policy stops people signing in, and it cannot wait for a release: after a cutover from security defaults, after a policy is turned on, or when the everyday administrator is locked out.

The way back in is an emergency account. Each tenant has one, and Prod has two. Each is a Global Administrator on the tenant's `.onmicrosoft.com` domain, so a problem with the custom domain cannot stop it. It signs in with a passkey kept on a security key, and never with a password ([Phase 0 guide](../phases/phase-0-guide.md#2-administrator-and-emergency-accounts)). It is in the tenant's `emergency` group, which every policy excludes: CI, Terraform, and each plan refuse a policy that does not exclude it. After each cutover, the Microsoft-managed policies exclude the emergency accounts too ([Phase 6 guide](../phases/phase-6-guide.md#8-still-to-do)).

## Get in

1. Open a private browser window, and go to the Entra admin center, `https://entra.microsoft.com`.
2. Sign in as the tenant's emergency account, with its passkey on the security key.
3. Check the tenant's name at the top right before changing anything.

If no emergency account can sign in, none of this repository's policies is the cause, because they all exclude the emergency accounts. Ask Microsoft's support for help from another tenant's admin center. Getting a tenant back that way can take days.

## Find the policy

1. Go to **Monitoring & health** > **Sign-in logs**, and find a refused sign-in by the person who is locked out.
2. Open it, and choose the **Conditional Access** tab. It lists each policy, and whether it refused the sign-in. The pipeline's policies are named `idac:<key>`.

## Turn it off

1. Go to **Conditional Access** > **Policies**, and open the policy.
2. Under **Enable policy**, choose **Report-only**, which goes on recording what the policy would do, or **Off**. Then **Save**.
3. **Check:** in another private window, the person who was locked out signs in.

Turn off only the policy that refused the sign-in. Do not plan on going back to security defaults. Fix the policy instead.

## Afterwards

**The next release puts the policy back,** in the state its file gives this tenant. Its plan lists the change of state, such as `disabled to enabled`. In Test and Prod, the policy job waits for your approval, so do not approve it until the cause is fixed. In Dev there is no approval, so any merge to `main` turns the policy back on.

To keep it off while you find the cause:

1. In a pull request, set this tenant's state in `policies/conditional-access/<key>.json` to the one you chose: `report-only` or `off`. The release then has nothing to change.
2. Fix the cause. For example, an account registers the sign-in method the policy asks for, or the policy file is corrected.
3. Turn it back on in another pull request, and check the sign-in again.

**Record it** in the guide of the phase under way, under **Problems found**: which policy, who was locked out and for how long, what was turned off, and when it came back on.

**Check the emergency account's own sign-ins.** In **Sign-in logs**, filter by the emergency account. Every sign-in listed should be one you made.

## The drill in Dev

Phase 6 asks for this once, in Dev, after its cutover.

1. Sign in as Dev's emergency account, as above.
2. Turn `idac:block-device-code` to **Off**. Nobody in the lab signs in with a code, so turning it off affects no one.
3. **Check:** **Conditional Access** > **Policies** lists it as **Off**.
4. On GitHub, **Actions** > **Release** > **Run workflow**, on `main`. Dev's plan lists the policy's change of state, `disabled to enabled`. Dev's policy job puts it back without an approval, and `verify` passes. Test and Prod have nothing to change.
5. **Check:** the policy list shows it as **On** again.
6. Record the date, the run, and both checks in the Phase 6 guide.
