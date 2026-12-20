import json
import logging
from fastapi.testclient import TestClient

from app.main import app
from app.core.logging_config import JsonFormatter, validate_or_generate_request_id
from app.core.observability import _before_send

client = TestClient(app, raise_server_exceptions=False)


def test_request_id_validation_and_generation():
    assert validate_or_generate_request_id("req-valid-12345678") == "req-valid-12345678"
    # Reject newline/log-injection or overly short IDs
    injected = validate_or_generate_request_id("bad\nid\r\nFAKE_LOG")
    assert injected != "bad\nid\r\nFAKE_LOG"
    assert len(injected) == 32
    assert len(validate_or_generate_request_id("short")) == 32


def test_json_formatter_and_redaction():
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="nexavault.http",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Auth header authorization=Bearer secret_jwt_token_123",
        args=(),
        exc_info=None,
    )
    record.request_id = "req-abc-12345678"
    record.method = "GET"
    record.path = "/health/live"
    record.status_code = 200
    record.duration_ms = 1.25

    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "nexavault.http"
    assert parsed["request_id"] == "req-abc-12345678"
    assert parsed["method"] == "GET"
    assert parsed["path"] == "/health/live"
    assert parsed["status_code"] == 200
    assert parsed["duration_ms"] == 1.25
    assert "secret_jwt_token_123" not in parsed["message"]
    assert "[REDACTED]" in parsed["message"]


def test_correlation_id_propagation_and_health_endpoints():
    # Incoming valid X-Request-ID is echoed back
    custom_id = "stage1-trace-0001"
    live_resp = client.get("/health/live", headers={"X-Request-ID": custom_id})
    assert live_resp.status_code == 200
    assert live_resp.headers.get("X-Request-ID") == custom_id
    assert live_resp.json()["status"] == "alive"

    # Readiness check verifies DB & storage
    ready_resp = client.get("/health/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["status"] == "ready"
    assert ready_resp.json()["database"] == "ok"
    assert "X-Request-ID" in ready_resp.headers

    # HTTPException preserves X-Request-ID
    err_resp = client.get("/api/v1/auth/me", headers={"X-Request-ID": custom_id})
    assert err_resp.status_code == 401
    assert err_resp.headers.get("X-Request-ID") == custom_id
    assert err_resp.json()["request_id"] == custom_id


def test_sentry_before_send_scrubs_sensitive_data():
    event = {
        "request": {
            "headers": {"authorization": "Bearer abc.def.ghi", "user-agent": "pytest"},
            "data": {"email": "user@nexavault.edu", "password": "MySecretPassword!"},
            "cookies": {"session": "xyz"},
        }
    }
    scrubbed = _before_send(event, {})
    assert scrubbed["request"]["headers"]["authorization"] == "[Filtered]"
    assert scrubbed["request"]["headers"]["user-agent"] == "pytest"
    assert scrubbed["request"]["data"]["password"] == "[Filtered]"
    assert scrubbed["request"]["cookies"] == "[Filtered]"
    assert "request_id" in scrubbed["tags"]
