from __future__ import annotations

import hashlib
import importlib
import json
import sys
from types import SimpleNamespace

from radar_engine.config import load_source_registry
from radar_engine.version import API_CONTRACT_VERSION, SERVICE_VERSION, runtime_metadata


def test_source_registry_fingerprint_matches_exact_loaded_bytes(tmp_path):
    config = tmp_path / "sources.json"
    raw = json.dumps(
        [
            {"id": "one", "name": "One", "url": "https://example.com/one"},
            {"id": "two", "name": "Two", "url": "https://example.com/two", "enabled": False},
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    config.write_bytes(raw)

    sources, fingerprint = load_source_registry(config)

    assert [source.id for source in sources] == ["one", "two"]
    assert fingerprint == hashlib.sha256(raw).hexdigest()
    assert sum(source.enabled for source in sources) == 1


def test_runtime_metadata_reports_the_loaded_registry_snapshot(tmp_path):
    config = tmp_path / "sources.json"
    raw = b'[{"id":"one","name":"One","url":"https://example.com"}]'
    config.write_bytes(raw)
    sources, fingerprint = load_source_registry(config)
    service = SimpleNamespace(sources=sources, config_fingerprint=fingerprint)

    metadata = runtime_metadata(service)

    assert metadata["service_name"] == "personal-timeline-opportunity-radar"
    assert metadata["service_version"] == SERVICE_VERSION
    assert metadata["api_contract_version"] == API_CONTRACT_VERSION
    assert metadata["config_fingerprint"] == hashlib.sha256(raw).hexdigest()
    assert metadata["source_count"] == 1
    assert metadata["enabled_source_count"] == 1
    assert isinstance(metadata["process_id"], int)


def test_importing_fastapi_app_does_not_initialize_or_mutate_sqlite(monkeypatch, tmp_path):
    database = tmp_path / "must-not-be-created-on-import.sqlite3"
    monkeypatch.setenv("RADAR_DB_PATH", str(database))
    sys.modules.pop("radar_engine.api", None)

    api = importlib.import_module("radar_engine.api")

    assert api.service is None
    assert api.app.version == SERVICE_VERSION
    assert any(getattr(route, "path", None) == "/api/version" for route in api.app.routes)
    assert not database.exists()


def test_version_and_health_endpoints_report_the_live_registry(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from radar_engine.config import load_sources

    expected_sources = load_sources()
    expected_enabled = sum(source.enabled for source in expected_sources)
    database = tmp_path / "isolated-radar.sqlite3"
    monkeypatch.setenv("RADAR_DB_PATH", str(database))
    monkeypatch.setenv("RADAR_SCHEDULER_ENABLED", "0")
    sys.modules.pop("radar_engine.api", None)
    api = importlib.import_module("radar_engine.api")

    with TestClient(api.app) as client:
        version = client.get("/api/version")
        health = client.get("/api/health")
        stats = client.get("/api/stats")
        diagnostics = client.get("/api/diagnostics")

        assert version.status_code == 200
        assert health.status_code == 200
        assert stats.status_code == 200
        assert diagnostics.status_code == 200
        metadata = version.json()
        assert metadata["service_version"] == SERVICE_VERSION
        assert metadata["api_contract_version"] == API_CONTRACT_VERSION
        assert metadata["source_count"] == len(expected_sources)
        assert metadata["enabled_source_count"] == expected_enabled
        assert len(metadata["config_fingerprint"]) == 64
        assert health.json()["config_fingerprint"] == metadata["config_fingerprint"]
        assert "sources" not in health.json()
        assert stats.json()["sources"] == len(expected_sources)
        assert stats.json()["enabled_sources"] == expected_enabled
        assert diagnostics.json()["summary"]["total_sources"] == len(expected_sources)

    assert api.service is None
    assert database.exists()
