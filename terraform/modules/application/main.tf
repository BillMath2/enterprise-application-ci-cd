terraform {
  required_providers {
    azuread = {
      source = "hashicorp/azuread"
    }
  }
}

variable "manifest" {
  description = "One file from applications/"
  type        = any
}

variable "environment" {
  type = string
}

variable "owner_object_id" {
  description = "idac-deploy. Never a person, because an owner can add credentials."
  type        = string
}

variable "tenant_id" {
  description = "This tenant. A managed identity in it signs in with tokens it issues."
  type        = string
}

locals {
  redirect_uris = try(var.manifest.environments[var.environment].redirectUris, [])

  # What the application asks Microsoft Graph for. CI refuses a permission whose ID is not
  # recorded, and each plan checks the recorded IDs against Graph. Granting is separate.
  graph_app_id = "00000003-0000-0000-c000-000000000000"
  graph_ids    = jsondecode(file("${path.module}/graph-permissions.json")).permissions
  graph_access = [
    for p in try(var.manifest.graphPermissions, []) : {
      id   = local.graph_ids[p.value][p.type]
      type = p.type == "application" ? "Role" : "Scope"
    }
  ]

  # A user-assigned managed identity in this tenant that may sign in as this application.
  managed_identity = try(var.manifest.environments[var.environment].managedIdentity, null)

  # Roles a person can be given. Their IDs are worked out from the key and the role, so they
  # never change.
  roles = try(var.manifest.roles, [])
  # From Phase 10: roles another application or an AI agent can be given, on an API the
  # pipeline registers. Nobody signs in with them. Their IDs are worked out the same way.
  application_roles = try(var.manifest.applicationRoles, [])

  # SAML sign-in, for an application from a template.
  saml        = try(var.manifest.signOn.mode, null) == "saml"
  entity_id   = try(var.manifest.environments[var.environment].entityId, null)
  sign_on_url = try(var.manifest.environments[var.environment].signOnUrl, null)
  # The service's reply address, if the file names one; otherwise the template's own.
  template_redirects = local.template == null ? [] : local.template.redirectUris
  reply_urls         = try(var.manifest.environments[var.environment].redirectUris, local.template_redirects)
  certificates       = { for c in try(var.manifest.signingCertificates, []) : c.name => c }

  # Microsoft's template for any application that is not in the gallery.
  non_gallery = "8adf8e6e-67b2-4cf2-a259-e3dc5476c621"
  template_id = (
    var.manifest.createdFrom == "gallery" ? try(var.manifest.templateId, null) :
    var.manifest.createdFrom == "nonGallery" ? local.non_gallery : null
  )

  # What the template sets, which Terraform must send back or it clears it. CI refuses a
  # template that is not recorded in templates.json.
  template = local.template_id == null ? null : jsondecode(file("${path.module}/templates.json")).templates[local.template_id]

  # The tag that lists an enterprise application under Enterprise applications in the admin
  # center. One made from a template keeps the template's own tags, which include it.
  enterprise_tags = local.template == null ? ["WindowsAzureActiveDirectoryIntegratedApp"] : local.template.enterpriseTags

  # A template makes the enterprise application together with the application, and an
  # application being taken over may already have one. Either way it is taken over, not made.
  enterprise_exists = local.template_id != null || can(var.manifest.environments[var.environment].adoptObjectId)

  # Phase 9: a retiring application's enterprise application lets nobody sign in, unless it
  # provisions accounts in this tenant. Then it keeps running until they are disabled.
  provisions = can(var.manifest.provisioning) && try(var.manifest.environments[var.environment].provisioning, null) != null
  signs_in   = try(var.manifest.lifecycle, "active") != "retiring" || local.provisions

  # Exactly one of the two application resources below exists.
  client_id      = one(concat(azuread_application.this[*].client_id, azuread_application.from_template[*].client_id))
  object_id      = one(concat(azuread_application.this[*].object_id, azuread_application.from_template[*].object_id))
  application_id = one(concat(azuread_application.this[*].id, azuread_application.from_template[*].id))
}

# A registered application. Before Phase 2 this was the only kind, without a count.
resource "azuread_application" "this" {
  count = local.template_id == null ? 1 : 0

  display_name     = var.manifest.key
  description      = var.manifest.purpose
  sign_in_audience = "AzureADMyOrg"
  owners           = [var.owner_object_id]

  # The key finds this application again if a run is interrupted before its ID is saved.
  notes                   = "idac:${var.manifest.key}"
  prevent_duplicate_names = true

  dynamic "web" {
    for_each = length(local.redirect_uris) > 0 ? [local.redirect_uris] : []
    content {
      redirect_uris = web.value
    }
  }

  dynamic "app_role" {
    for_each = toset(local.roles)
    content {
      allowed_member_types = ["User"]
      description          = "${app_role.value} in ${var.manifest.key}"
      display_name         = app_role.value
      enabled              = true
      id                   = uuidv5("url", "https://idac.invalid/${var.manifest.key}/roles/${app_role.value}")
      value                = app_role.value
    }
  }

  dynamic "app_role" {
    for_each = toset(local.application_roles)
    content {
      allowed_member_types = ["Application"]
      description          = "${app_role.value} in ${var.manifest.key}, for applications and agents"
      display_name         = app_role.value
      enabled              = true
      id                   = uuidv5("url", "https://idac.invalid/${var.manifest.key}/roles/${app_role.value}")
      value                = app_role.value
    }
  }

  # An API that applications call takes version 2 tokens, which name the caller in azp.
  dynamic "api" {
    for_each = length(local.application_roles) > 0 ? [2] : []
    content {
      requested_access_token_version = api.value
    }
  }

  dynamic "required_resource_access" {
    for_each = length(local.graph_access) > 0 ? [local.graph_access] : []
    content {
      resource_app_id = local.graph_app_id

      dynamic "resource_access" {
        for_each = required_resource_access.value
        content {
          id   = resource_access.value.id
          type = resource_access.value.type
        }
      }
    }
  }
}

moved {
  from = azuread_application.this
  to   = azuread_application.this[0]
}

# An application made from one of Microsoft's templates, which also makes its enterprise
# application. Right after the template makes the pair, the provider writes the application's
# home page, sign-in addresses, and token version, and would clear what the template set.
# So it is given the template's own values, from templates.json.
resource "azuread_application" "from_template" {
  count = local.template_id == null ? 0 : 1

  display_name     = var.manifest.key
  description      = var.manifest.purpose
  sign_in_audience = "AzureADMyOrg"
  owners           = [var.owner_object_id]
  template_id      = local.template_id

  notes                   = "idac:${var.manifest.key}"
  prevent_duplicate_names = true

  # A SAML application's identifier, as the service it signs in to expects it.
  identifier_uris = local.entity_id == null ? [] : [local.entity_id]

  web {
    homepage_url  = local.template.homePageUrl
    redirect_uris = local.reply_urls
  }

  api {
    requested_access_token_version = local.template.requestedAccessTokenVersion
  }

  dynamic "required_resource_access" {
    for_each = length(local.graph_access) > 0 ? [local.graph_access] : []
    content {
      resource_app_id = local.graph_app_id

      dynamic "resource_access" {
        for_each = required_resource_access.value
        content {
          id   = resource_access.value.id
          type = resource_access.value.type
        }
      }
    }
  }

  # The template's roles and its user_impersonation scope stay as it made them. No file
  # describes them yet, so Terraform would otherwise remove them.
  lifecycle {
    ignore_changes = [app_role, api[0].oauth2_permission_scope]
  }
}

# The application's presence in this tenant. Nobody can use it until someone is given access.
resource "azuread_service_principal" "this" {
  client_id                    = local.client_id
  owners                       = [var.owner_object_id]
  app_role_assignment_required = true
  account_enabled              = local.signs_in
  notes                        = "idac:${var.manifest.key}"
  use_existing                 = local.enterprise_exists

  # The provider writes the tags whenever it makes or takes over an enterprise application, so
  # it must be given the ones that list it, or the template's own.
  tags = local.enterprise_tags

  # SAML sign-in, starting at the service's own sign-on address.
  preferred_single_sign_on_mode = local.saml ? "saml" : null
  login_url                     = local.sign_on_url
}

# The certificates Entra signs SAML answers with. The tenant's rule allows at most a year, so each
# has the end date its file gives. Which one is active is set after they exist: see saml.py.
resource "azuread_service_principal_token_signing_certificate" "this" {
  for_each = local.certificates

  service_principal_id = azuread_service_principal.this.id
  display_name         = "CN=${var.manifest.key}-${each.key}"
  end_date             = "${each.value.expires}T00:00:00Z"
}

# The managed identity named in the file may sign in as this application, so whatever runs
# with that identity needs no secret. Verify refuses any other identity this application trusts.
resource "azuread_application_federated_identity_credential" "managed_identity" {
  count = local.managed_identity == null ? 0 : 1

  application_id = local.application_id
  display_name   = "managed-identity"
  description    = "A managed identity in this tenant, named in applications/${var.manifest.key}.json"
  issuer         = "https://login.microsoftonline.com/${var.tenant_id}/v2.0"
  subject        = local.managed_identity
  audiences      = ["api://AzureADTokenExchange"]
}

output "client_id" {
  value = local.client_id
}

output "object_id" {
  value = local.object_id
}

output "service_principal_object_id" {
  value = azuread_service_principal.this.object_id
}

output "signing_certificates" {
  description = "Each SAML signing certificate's thumbprint, by its name in the file"
  value       = { for name, c in azuread_service_principal_token_signing_certificate.this : name => c.thumbprint }
}
