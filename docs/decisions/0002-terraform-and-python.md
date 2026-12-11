# 2. Use Terraform, with Python for the gaps

**Decided:** December 10, 2026

**Choice:** Terraform's `azuread` provider manages the objects it covers well. Python handles permission grants, provisioning, application roles in access packages, AI agent objects, and all checks.

**Why:** Terraform already solves state, planning, import, and drift comparison. Building that again would be the larger job. For the Python parts, the provider either has no support or asks for far more permission than Microsoft Graph needs.

**Rejected:** A custom Python engine for everything. It would show more Graph work, but most of the effort would go into rebuilding Terraform.

**Cost:** Two languages, and Terraform state that must be kept private.
