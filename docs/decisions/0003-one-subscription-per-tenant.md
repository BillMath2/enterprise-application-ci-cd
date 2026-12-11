# 3. Give each tenant its own Azure subscription

**Decided:** December 10, 2026

**Choice:** Each tenant has a subscription with its own storage for Terraform state and evidence.

**Why:** A subscription belongs to one tenant. When storage sits in the same tenant as the pipeline identity, that one identity can use both. The setup is then the same three times, and no Dev or Test identity ever exists in Prod.

**Rejected:** One shared subscription. It would need about a dozen extra identities and a second sign-in for every job.
