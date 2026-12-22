# The pipeline's own identities. An administrator runs this; the pipeline never does.

locals {
  graph_app_id = "00000003-0000-0000-c000-000000000000"
  # Each identity's Graph permissions. The drift scan reads the same file, so that it can report
  # a permission that is given to one of these identities by any other means.
  permissions = jsondecode(file("${path.module}/permissions.json"))

  # Add an identity or permission only when a phase needs it.
  identities = merge(
    local.always,
    { for name, identity in local.with_agent : name => identity if var.has_agent },
  )

  always = {
    read = {
      purpose            = "Plans, verification, and drift. Cannot change anything."
      github_environment = "${var.environment}-read"
      # Directory.Read.All, from Phase 3, is the least that can list delegated grants.
      # Synchronization.Read.All, from Phase 5, reads provisioning jobs and their mappings.
      # Policy.Read.All, from Phase 6, reads Conditional Access policies and asks What If.
      # EntitlementManagement.Read.All, from Phase 7, reads the access packages, but only once the
      # tenant records the catalog an administrator made for them.
      # The Agent ID read permissions, from Phase 10, read the agent's objects, but only once the
      # tenant has an agent.
      graph_permissions = concat(
        local.permissions.identities.read,
        var.has_catalog ? local.permissions.withCatalog.read : [],
        var.has_agent ? local.permissions.withAgent.read : []
      )
      containers = {
        state-deploy = "Storage Blob Data Reader"
        state-policy = "Storage Blob Data Reader"
        evidence     = "Storage Blob Data Contributor"
      }
    }
    deploy = {
      purpose            = "Applications this identity owns."
      github_environment = var.environment
      graph_permissions  = local.permissions.identities.deploy
      containers = {
        state-deploy = "Storage Blob Data Contributor"
        evidence     = "Storage Blob Data Contributor"
      }
    }
    # Equivalent to a Global Administrator: it can grant any permission, even to itself. Its
    # GitHub environment needs an approval in Test and Prod, and its job is short.
    consent = {
      purpose            = "Graph permissions granted to the applications the pipeline manages."
      github_environment = "${var.environment}-consent"
      # From Phase 10, in a tenant with an AI agent, it also reads the agent's blueprint and
      # agent identity, to give the agent identity the test tool's role.
      graph_permissions = concat(
        local.permissions.identities.consent,
        var.has_agent ? local.permissions.withAgent.consent : []
      )
      containers = {
        evidence = "Storage Blob Data Contributor"
      }
    }
    # Can change every Conditional Access policy and security defaults, so a mistake can lock
    # everyone out. Its GitHub environment needs an approval in Test and Prod.
    policy = {
      purpose            = "Conditional Access policies."
      github_environment = "${var.environment}-policy"
      graph_permissions  = local.permissions.identities.policy
      containers = {
        state-policy = "Storage Blob Data Contributor"
        # The applications' IDs, for policies that name an application.
        state-deploy = "Storage Blob Data Reader"
        evidence     = "Storage Blob Data Contributor"
      }
    }
  }

  # From Phase 10, only in a tenant with an AI agent. It makes the agent's blueprint, the
  # blueprint's principal and federated credential, and the agent identity, and it changes the
  # agent identity's sponsor and turns it on or off. Entra makes it the owner of what it creates.
  # AgentIdentity.ReadWrite.All is the only permission Graph lists for changing a sponsor. It
  # cannot delete a blueprint: an administrator does that. Its environment needs an approval in
  # Prod.
  with_agent = {
    agent = {
      purpose            = "AI agents' identities in Microsoft Entra Agent ID."
      github_environment = "${var.environment}-agent"
      graph_permissions  = local.permissions.withAgent.agent
      containers = {
        evidence = "Storage Blob Data Contributor"
      }
    }
  }

  graph_roles = merge([
    for name, identity in local.identities : {
      for permission in identity.graph_permissions :
      "${name}/${permission}" => { identity = name, permission = permission }
    }
  ]...)

  storage_roles = merge([
    for name, identity in local.identities : {
      for container, role in identity.containers :
      "${name}/${container}" => { identity = name, container = container, role = role }
    }
  ]...)
}

data "azuread_service_principal" "graph" {
  client_id = local.graph_app_id
}

# No owners are set, because an owner could add a credential and act as the pipeline.
resource "azuread_application" "pipeline" {
  for_each = local.identities

  display_name            = "idac-${each.key}"
  description             = each.value.purpose
  notes                   = "Created by bootstrap/terraform. Do not edit by hand."
  sign_in_audience        = "AzureADMyOrg"
  prevent_duplicate_names = true

  required_resource_access {
    resource_app_id = local.graph_app_id

    dynamic "resource_access" {
      for_each = each.value.graph_permissions
      content {
        id   = data.azuread_service_principal.graph.app_role_ids[resource_access.value]
        type = "Role"
      }
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "azuread_service_principal" "pipeline" {
  for_each = local.identities

  client_id   = azuread_application.pipeline[each.key].client_id
  description = each.value.purpose
  notes       = "Created by bootstrap/terraform. Do not edit by hand."

  lifecycle {
    prevent_destroy = true
  }
}

# Each identity trusts one GitHub environment, so no password or key exists.
resource "azuread_application_federated_identity_credential" "github" {
  for_each = local.identities

  application_id = azuread_application.pipeline[each.key].id
  display_name   = "github-${each.value.github_environment}"
  description    = "GitHub jobs that use the ${each.value.github_environment} environment"
  issuer         = "https://token.actions.githubusercontent.com"
  audiences      = ["api://AzureADTokenExchange"]
  subject        = "${var.github_subject_prefix}:environment:${each.value.github_environment}"
}

resource "azuread_app_role_assignment" "graph" {
  for_each = local.graph_roles

  app_role_id         = data.azuread_service_principal.graph.app_role_ids[each.value.permission]
  principal_object_id = azuread_service_principal.pipeline[each.value.identity].object_id
  resource_object_id  = data.azuread_service_principal.graph.object_id
}

# Before Phase 3 each identity had one permission, recorded under the identity's name.
moved {
  from = azuread_app_role_assignment.graph["read"]
  to   = azuread_app_role_assignment.graph["read/Application.Read.All"]
}

moved {
  from = azuread_app_role_assignment.graph["deploy"]
  to   = azuread_app_role_assignment.graph["deploy/Application.ReadWrite.OwnedBy"]
}

resource "azurerm_role_assignment" "storage" {
  for_each = local.storage_roles

  scope                = "${var.storage_account_id}/blobServices/default/containers/${each.value.container}"
  role_definition_name = each.value.role
  principal_id         = azuread_service_principal.pipeline[each.value.identity].object_id
  principal_type       = "ServicePrincipal"
}
