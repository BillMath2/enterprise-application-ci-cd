variable "environment" {
  type        = string
  description = "dev, test, or prod"

  validation {
    condition     = contains(["dev", "test", "prod"], var.environment)
    error_message = "The environment must be dev, test, or prod."
  }
}

variable "tenant_id" {
  type        = string
  description = "The tenant recorded in environments/<environment>.json"
}

variable "subscription_id" {
  type        = string
  description = "That tenant's own Azure subscription"
}

variable "storage_account_id" {
  type        = string
  description = "The storage account that holds state and evidence"
}

variable "has_catalog" {
  type        = bool
  default     = false
  description = "True once environments/<environment>.json records the catalog for access packages"
}

variable "has_agent" {
  type        = bool
  default     = false
  description = "True once the tenant has an AI agent: an agent file lists it, or it records idac-agent"
}

variable "github_subject_prefix" {
  type        = string
  description = "How GitHub identifies this repository when a job signs in"

  validation {
    # The permanent IDs stop a deleted and re-created repository from being trusted.
    condition     = can(regex("^repo:[^/*@]+@[0-9]+/[^/*@]+@[0-9]+$", var.github_subject_prefix))
    error_message = "The prefix must include the permanent owner and repository IDs."
  }
}
