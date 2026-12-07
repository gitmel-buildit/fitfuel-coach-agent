resource "google_service_account" "agent_runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "FitFuel Coach ADK Agent Runtime Service Account"

  depends_on = [google_project_service.apis]
}

locals {
  agent_runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/dlp.user",
  ])
}

resource "google_project_iam_member" "agent_roles" {
  for_each = local.agent_runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}
