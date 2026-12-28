from __future__ import annotations

import os
from typing import Any

SERVICE_NAME = "personal-timeline-opportunity-radar"
SERVICE_VERSION = "0.3.0"
API_CONTRACT_VERSION = 1


def runtime_metadata(service: Any) -> dict[str, object]:
    """Return the immutable runtime identity used by the desktop handshake."""
    sources = getattr(service, "configured_sources", service.sources)
    return {
        "service_name": SERVICE_NAME,
        "service_version": SERVICE_VERSION,
        "api_contract_version": API_CONTRACT_VERSION,
        "config_fingerprint": service.config_fingerprint,
        "source_count": len(sources),
        "enabled_source_count": sum(1 for source in sources if source.enabled),
        "process_id": os.getpid(),
        "effective_source_count": len(service.sources),
        "effective_enabled_source_count": sum(1 for source in service.sources if source.enabled),
    }
