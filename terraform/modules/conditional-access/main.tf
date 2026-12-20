terraform {
  required_providers {
    azuread = {
      source = "hashicorp/azuread"
    }
  }
}

variable "manifest" {
  description = "One file from policies/conditional-access/"
  type        = any
}

variable "environment" {
  type = string
}

variable "groups" {
  description = "This tenant's groups, by their name in environments/<environment>.json"
  type        = map(string)
}

variable "applications" {
  description = "The client ID of each application the deploy stack made, by its key"
  type        = map(string)
}

locals {
  states = {
    "off"         = "disabled"
    "report-only" = "enabledForReportingButNotEnforced"
    "on"          = "enabled"
  }

  # Microsoft's built-in authentication strengths. Their IDs are the same in every tenant.
  strengths = {
    "mfa"                = "00000000-0000-0000-0000-000000000002"
    "phishing-resistant" = "00000000-0000-0000-0000-000000000004"
  }

  roles = jsondecode(file("${path.module}/directory-roles.json")).roles

  users        = var.manifest.users
  all_users    = try(local.users.all, false)
  role_ids     = [for name in try(local.users.roles, []) : local.roles[name]]
  group_ids    = [for name in try(local.users.groups, []) : var.groups[name]]
  excluded_ids = [for name in local.users.excludeGroups : var.groups[name]]

  # Only the chosen side of a condition is checked, so a key that names no application fails
  # here only when the policy names applications.
  all_applications = contains(var.manifest.applications, "all")
  application_ids  = local.all_applications ? ["All"] : [for key in var.manifest.applications : var.applications[key]]
}

resource "azuread_conditional_access_policy" "this" {
  display_name = "idac:${var.manifest.key}"
  state        = local.states[var.manifest.environments[var.environment]]

  conditions {
    client_app_types                     = try(var.manifest.clientAppTypes, ["all"])
    authentication_flow_transfer_methods = try(var.manifest.authenticationFlows, null)

    applications {
      included_applications = local.application_ids
    }

    users {
      included_users  = local.all_users ? ["All"] : null
      included_roles  = length(local.role_ids) > 0 ? local.role_ids : null
      included_groups = length(local.group_ids) > 0 ? local.group_ids : null
      excluded_groups = local.excluded_ids
    }
  }

  grant_controls {
    operator                          = "OR"
    built_in_controls                 = var.manifest.grant == "block" ? ["block"] : null
    authentication_strength_policy_id = var.manifest.grant == "block" ? null : "/policies/authenticationStrengthPolicies/${local.strengths[var.manifest.grant]}"
  }

  lifecycle {
    # CI refuses such a file first, and each plan checks the policy again.
    precondition {
      condition     = contains(local.excluded_ids, try(var.groups["emergency"], "none"))
      error_message = "Every policy must exclude the emergency group."
    }
  }
}

output "object_id" {
  value = azuread_conditional_access_policy.this.object_id
}
