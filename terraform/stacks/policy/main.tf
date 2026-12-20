terraform {
  required_version = "~> 1.17"

  required_providers {
    azuread = {
      source  = "hashicorp/azuread"
      version = "3.10.0"
    }
  }

  # The storage account is supplied by the pipeline. Only idac-policy writes this state.
  backend "azurerm" {
    container_name   = "state-policy"
    key              = "policy.tfstate"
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

variable "groups" {
  description = "The groups in environments/<environment>.json, such as the emergency group"
  type        = map(string)
  default     = {}
}

variable "applications" {
  # Read from the deploy stack's output, so a policy can name only an application that an
  # earlier release made.
  description = "The client ID of each application the deploy stack made, by its key"
  type        = map(string)
  default     = {}
}

variable "policies" {
  description = "The policies folder"
  type        = string
  default     = "../../../policies/conditional-access"
}

locals {
  manifests = {
    for file in fileset(var.policies, "*.json") :
    trimsuffix(file, ".json") => jsondecode(file("${var.policies}/${file}"))
  }

  # A tenant has only the policies whose files give it a state.
  wanted = {
    for key, manifest in local.manifests : key => manifest
    if contains(keys(manifest.environments), var.environment)
  }
}

module "policy" {
  source   = "../../modules/conditional-access"
  for_each = local.wanted

  manifest     = each.value
  environment  = var.environment
  groups       = var.groups
  applications = var.applications
}

output "policies" {
  value = { for key, policy in module.policy : key => policy.object_id }
}
