# Cloud Logging log-based metrics for AgentOps observability & guardrail monitoring

resource "google_logging_metric" "guardrail_triggers" {
  name        = "fitfuel_guardrail_triggers"
  description = "Counts SafetyAndPolicyPlugin guardrail interventions across FitFuel Coach."
  filter      = "jsonPayload.service=\"fitfuel-coach-agent\" AND jsonPayload.event=\"guardrail_triggered\""

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.apis]
}

resource "google_logging_metric" "tool_outcome_errors" {
  name        = "fitfuel_tool_outcome_errors"
  description = "Counts intent-vs-outcome tool failures and exceptions."
  filter      = "jsonPayload.service=\"fitfuel-coach-agent\" AND jsonPayload.event=\"tool_outcome\" AND jsonPayload.metadata.intent_outcome_aligned=false"

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.apis]
}

resource "google_monitoring_alert_policy" "high_tool_error_rate" {
  display_name = "FitFuel Coach - Elevated Tool Failure Rate"
  combiner     = "OR"

  conditions {
    display_name = "Tool outcome failures > 10 in 5 minutes"

    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.tool_outcome_errors.name}\" AND resource.type=\"cloud_run_revision\""
      comparison      = "COMPARISON_GT"
      threshold_value = 10
      duration        = "300s"

      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  depends_on = [google_logging_metric.tool_outcome_errors]
}
