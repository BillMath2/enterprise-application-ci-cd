# 4. Split pipeline identities by how much damage each could do

**Decided:** December 10, 2026

**Choice:** Four identities per tenant (read, deploy, consent, policy), and a fifth for AI agents in Phase 10. A new one is added only when new authority would widen what an existing one can reach.

**Why:** The consent identity can grant itself anything, so it is equivalent to a Global Administrator. Nothing else should run with that power. Access packages stay with the deploy identity, because its catalog holds only applications it already owns.

**Rejected:** One identity per tenant, which would run every change with full power. Six identities, which added work without containing anything more.
