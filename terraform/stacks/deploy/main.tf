terraform {
  required_version = "~> 1.17"

  required_providers {
    azuread = {
      source  = "hashicorp/azuread"
      version = "3.10.0"
    }
  }

  # The storage account is supplied by the pipeline.
  backend "azurerm" {
    container_name   = "state-deploy"
    key              = "deploy.tfstate"
    use_azuread_auth = true
  }
}

provider "azuread" {
  tenant_id = var.tenant_id
}

variable "environment" {
  type = string
}

variable "tenant_id" {
  type = string
}

variable "deploy_object_id" {
  # Set from the environment file. Plans run as idac-read, so asking Entra "who am I"
  # would record the wrong owner.
  type = string
}

variable "manifests" {
  description = "The applications folder"
  type        = string
  default     = "../../../applications"
}

locals {
  manifests = {
    for file in fileset(var.manifests, "*.json") :
    trimsuffix(file, ".json") => jsondecode(file("${var.manifests}/${file}"))
  }

  # A retiring application stays until it is retired, with sign-in off (Phase 9).
  applications = {
    for key, manifest in local.manifests : key => manifest
    if contains(["active", "retiring"], manifest.lifecycle)
  }

  # An application left behind by an interrupted run is taken over instead of created again.
  adopted = {
    for key, manifest in local.applications : key => manifest.environments[var.environment].adoptObjectId
    if can(manifest.environments[var.environment].adoptObjectId)
  }

  # Phase 9: an application back from retired is its original objects, which an administrator
  # restored, imported. The plan refuses to make one again instead.
  restored = {
    for key, manifest in local.applications : key => manifest.environments[var.environment].restore
    if can(manifest.environments[var.environment].restore)
  }
}

import {
  for_each = { for key, ids in local.restored : key => ids if local.applications[key].createdFrom == "registration" }
  to       = module.application[each.key].azuread_application.this[0]
  id       = "/applications/${each.value.application}"
}

import {
  for_each = { for key, ids in local.restored : key => ids if local.applications[key].createdFrom != "registration" }
  to       = module.application[each.key].azuread_application.from_template[0]
  id       = "/applications/${each.value.application}"
}

import {
  for_each = local.restored
  to       = module.application[each.key].azuread_service_principal.this
  id       = "/servicePrincipals/${each.value.servicePrincipal}"
}

import {
  for_each = { for key, id in local.adopted : key => id if local.applications[key].createdFrom == "registration" }
  to       = module.application[each.key].azuread_application.this[0]
  id       = "/applications/${each.value}"
}

import {
  for_each = { for key, id in local.adopted : key => id if local.applications[key].createdFrom != "registration" }
  to       = module.application[each.key].azuread_application.from_template[0]
  id       = "/applications/${each.value}"
}

module "application" {
  source   = "../../modules/application"
  for_each = local.applications

  manifest        = each.value
  environment     = var.environment
  owner_object_id = var.deploy_object_id
  tenant_id       = var.tenant_id
}

output "applications" {
  value = {
    for key, app in module.application : key => {
      client_id                   = app.client_id
      object_id                   = app.object_id
      service_principal_object_id = app.service_principal_object_id
      signing_certificates        = app.signing_certificates
    }
  }
}
