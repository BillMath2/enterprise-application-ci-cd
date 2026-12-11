# 1. Use three tenants, one per environment

**Decided:** December 10, 2026

**Choice:** Dev, Test, and Prod each have their own Entra tenant. Prod uses the root domain, `barndogcorp.com`.

**Why:** Some settings apply to a whole tenant, so two environments cannot each own a copy in one. A separate Test tenant makes a passing test real evidence. The root domain for Prod mirrors what a company would do.

**Cost:** Licenses are bought three times, and each phase is verified three times.

**Exception:** Prod already held a lab, including users synced from an on-premises Active Directory. It stays and is protected, so Dev and Test cannot show how a change affects synced users.
