"""Active PII and sensitive health data redaction for logs and long-term memory.

Supports Google Cloud Sensitive Data Protection (Cloud DLP `dlp_v2.DlpServiceClient`) when
`FITFUEL_ENABLE_CLOUD_DLP=TRUE` and `GCP_PROJECT_ID` is configured, paired with an always-on
deterministic local scrubber so no sensitive emails, phones, addresses, SSNs, payment cards,
API keys, or medical identifiers ever reach log files or memory stores.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from fitfuel_coach.config.settings import FitFuelSettings, get_settings

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]?\d{3,4}[\s.-]?\d{3,4}(?!\w)"
)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z0-9.\s]{2,35}\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way)\b\.?",
    re.IGNORECASE,
)
_MRN_RE = re.compile(r"\b(?:MRN|PATIENT[-_ ]?ID|HEALTH[-_ ]?ID)[:#\s-]*[A-Z0-9]{4,16}\b", re.I)
_API_KEY_RE = re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z]{16,})\b")
_NAMED_PERSON_RE = re.compile(
    r"\b(?:my name is|i am called|patient name:?)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\b",
    re.IGNORECASE,
)

SENSITIVE_DICT_KEYS = frozenset(
    {
        "email",
        "email_address",
        "phone",
        "phone_number",
        "mobile",
        "address",
        "street_address",
        "home_address",
        "ssn",
        "social_security_number",
        "credit_card",
        "card_number",
        "password",
        "secret",
        "api_key",
        "access_token",
        "authorization",
        "medical_record_number",
        "mrn",
        "full_name",
    }
)

CLOUD_DLP_INFO_TYPES = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "PERSON_NAME",
    "STREET_ADDRESS",
    "US_SOCIAL_SECURITY_NUMBER",
    "CREDIT_CARD_NUMBER",
    "MEDICAL_RECORD_NUMBER",
)


class PiiRedactor:
    """Scrubs PII and sensitive health identifiers before logging or memory persistence."""

    def __init__(
        self,
        settings: FitFuelSettings | None = None,
        dlp_client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        if not (self._settings.enable_cloud_dlp and self._settings.gcp_project_id):
            return None
        if self._dlp_client is not None:
            return self._dlp_client
        try:
            from google.cloud import dlp_v2  # type: ignore[import-untyped]

            self._dlp_client = dlp_v2.DlpServiceClient()
        except ImportError:
            return None
        return self._dlp_client

    def _deidentify_with_cloud_dlp(self, text: str) -> str:
        client = self._get_dlp_client()
        if client is None or not text:
            return text
        parent = f"projects/{self._settings.gcp_project_id}/locations/{self._settings.gcp_region}"
        inspect_config = {
            "info_types": [{"name": t} for t in CLOUD_DLP_INFO_TYPES],
        }
        deidentify_config = {
            "info_type_transformations": {
                "transformations": [
                    {"primitive_transformation": {"replace_with_info_type_config": {}}}
                ]
            }
        }
        response = client.deidentify_content(
            request={
                "parent": parent,
                "deidentify_config": deidentify_config,
                "inspect_config": inspect_config,
                "item": {"value": text},
            }
        )
        return str(response.item.value)

    def redact_text(self, text: str) -> str:
        """Apply Cloud DLP (when enabled) plus deterministic local regex redaction."""
        if not text:
            return text

        redacted = self._deidentify_with_cloud_dlp(text)
        redacted = _API_KEY_RE.sub("[REDACTED_SECRET]", redacted)
        redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", redacted)
        redacted = _SSN_RE.sub("[REDACTED_SSN]", redacted)
        redacted = _MRN_RE.sub("[REDACTED_HEALTH_ID]", redacted)
        redacted = _ADDRESS_RE.sub("[REDACTED_ADDRESS]", redacted)
        redacted = _CARD_RE.sub("[REDACTED_CARD]", redacted)
        redacted = _PHONE_RE.sub("[REDACTED_PHONE]", redacted)
        redacted = _NAMED_PERSON_RE.sub(
            lambda m: m.group(0).replace(m.group(1), "[REDACTED_NAME]"),
            redacted,
        )
        return redacted

    def redact_payload(self, value: Any) -> Any:
        """Recursively redact sensitive keys and string values inside dicts/lists."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for key, item in value.items():
                key_str = str(key)
                if key_str.lower() in SENSITIVE_DICT_KEYS:
                    cleaned[key_str] = "[REDACTED]"
                else:
                    cleaned[key_str] = self.redact_payload(item)
            return cleaned
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return [self.redact_payload(item) for item in value]
        return value


@lru_cache(maxsize=1)
def get_pii_redactor() -> PiiRedactor:
    """Return cached PiiRedactor instance."""
    return PiiRedactor()
