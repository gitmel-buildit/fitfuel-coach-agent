variable "project_id" {
  description = "Google Cloud project ID for deploying FitFuel Coach."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service and Artifact Registry repository name."
  type        = string
  default     = "fitfuel-coach-agent"
}

variable "container_image" {
  description = "Container image URI built from Dockerfile and pushed to Artifact Registry."
  type        = string
  default     = "us-central1-docker.pkg.dev/PROJECT_ID/fitfuel-coach-agent/fitfuel-coach-agent:latest"
}

variable "fast_model" {
  description = "Low-latency Gemini model for coordination, compaction, and critique."
  type        = string
  default     = "gemini-flash-latest"
}

variable "planning_model" {
  description = "Reasoning Gemini model for nutrition and progressive overload planning."
  type        = string
  default     = "gemini-pro-latest"
}

variable "enable_cloud_dlp" {
  description = "Enable Google Cloud Sensitive Data Protection (DLP) API for PII redaction."
  type        = bool
  default     = true
}

variable "vertex_agent_engine_id" {
  description = "Optional Vertex AI Agent Engine ID for managed Sessions and Memory Bank."
  type        = string
  default     = ""
}
