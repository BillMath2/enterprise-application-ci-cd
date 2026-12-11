output "client_ids" {
  description = "Recorded in environments/<environment>.json"
  value       = { for name, app in azuread_application.pipeline : name => app.client_id }
}

output "deploy_object_id" {
  description = "The owner that deployed applications must have"
  value       = azuread_service_principal.pipeline["deploy"].object_id
}
