locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudtrace.googleapis.com",
    "dlp.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
  ])
}

resource "google_project_service" "apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "agent_repo" {
  location      = var.region
  repository_id = var.service_name
  description   = "Container images for FitFuel Coach ADK agent"
  format        = "DOCKER"

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket" "agent_staging" {
  name                        = "${var.project_id}-${var.service_name}-staging"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = true

  versioning {
    enabled = true
  }

  depends_on = [google_project_service.apis]
}

resource "google_cloud_run_v2_service" "fitfuel_coach" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.agent_runtime.email

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      env {
        name  = "FITFUEL_ENV"
        value = "production"
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_REGION"
        value = var.region
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "FITFUEL_FAST_MODEL"
        value = var.fast_model
      }
      env {
        name  = "FITFUEL_PLANNING_MODEL"
        value = var.planning_model
      }
      env {
        name  = "FITFUEL_OTEL_EXPORTER"
        value = "gcp_trace"
      }
      env {
        name  = "FITFUEL_ENABLE_CLOUD_DLP"
        value = var.enable_cloud_dlp ? "TRUE" : "FALSE"
      }
      env {
        name  = "FITFUEL_USE_SECRET_MANAGER"
        value = "TRUE"
      }
      env {
        name  = "FITFUEL_GEMINI_SECRET_NAME"
        value = google_secret_manager_secret.gemini_api_key.secret_id
      }
      env {
        name  = "FITFUEL_SESSION_DB_SECRET_NAME"
        value = google_secret_manager_secret.session_db_url.secret_id
      }
      env {
        name  = "VERTEX_AGENT_ENGINE_ID"
        value = var.vertex_agent_engine_id
      }

      # Secure runtime secret mounting via Secret Manager (never plaintext in Terraform)
      env {
        name = "FITFUEL_SESSION_DB_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_db_url.secret_id
            version = "latest"
          }
        }
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      startup_probe {
        http_get {
          path = "/health"
        }
      }
    }
  }

  depends_on = [
    google_project_service.apis,
    google_project_iam_member.agent_roles,
    google_secret_manager_secret_iam_member.session_db_accessor,
  ]
}
