output "cloud_run_service_url" {
  description = "HTTPS endpoint for the deployed FitFuel Coach Cloud Run service."
  value       = google_cloud_run_v2_service.fitfuel_coach.uri
}

output "service_account_email" {
  description = "Least-privilege runtime service account email."
  value       = google_service_account.agent_runtime.email
}

output "artifact_registry_repository" {
  description = "Docker image repository path."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_repo.repository_id}"
}

output "secret_ids" {
  description = "Provisioned Secret Manager secret identifiers."
  value = {
    gemini_api_key = google_secret_manager_secret.gemini_api_key.secret_id
    session_db_url = google_secret_manager_secret.session_db_url.secret_id
  }
}
