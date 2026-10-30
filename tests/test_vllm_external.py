"""Deterministic tests for the externally managed vLLM adapter."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from llmgauge.core.artifacts import write_json, write_text
from llmgauge.core.public_export import export_public_run
from llmgauge.core.reports import build_markdown_report
from llmgauge.core.result_validation import validate_result_data, validate_result_dir
from llmgauge.runners.vllm_external import (
    MAX_SYSTEM_FINGERPRINT_LENGTH,
    VllmExternalConfig,
    build_runtime_evidence_document,
    build_vllm_metrics,
    check_readiness_and_model,
    extract_system_fingerprint,
    fetch_vllm_version,
    format_failure_log,
    ordered_unique_fingerprints,
    parse_bounded_server_string,
    run_chat_completion,
    run_chat_completion_messages,
)


class _VllmHandler(BaseHTTPRequestHandler):
    state: dict[str, Any] = {}

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/version" or path.endswith("/version"):
            mode = self.state.get("version_mode", "ok")
            if mode == "missing":
                self.send_response(404)
                self.end_headers()
                return
            if mode == "error":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"error")
                return
            if mode == "malformed":
                body = b'{"version":{"nested":true}}'
            elif mode == "empty":
                body = b'{"version":""}'
            elif mode == "control":
                body = json.dumps({"version": "0.1\n0"}).encode()
            else:
                version = self.state.get("vllm_version", "0.25.1")
                body = json.dumps({"version": version}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path.endswith("/models") or path == "/v1/models":
            mode = self.state.get("models_mode", "ok")
            if mode == "mismatch":
                body = json.dumps(
                    {"object": "list", "data": [{"id": "other-model", "object": "model"}]}
                ).encode()
            elif mode == "error":
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"unavailable")
                return
            elif mode == "malformed":
                body = b'{"data":"nope"}'
            else:
                model = self.state.get("model_id", "test-model")
                body = json.dumps(
                    {"object": "list", "data": [{"id": model, "object": "model"}]}
                ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b""
        self.state["last_request_body"] = raw
        mode = self.state.get("chat_mode", "ok")

        if mode == "server_error":
            body = b'{"error":{"message":"fail"}}'
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if mode == "malformed_openai":
            body = b'{"choices":[]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if mode == "bad_json":
            body = b"{not json"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if mode == "model_mismatch":
            body = json.dumps(
                {
                    "id": "chatcmpl-1",
                    "model": "wrong-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "hi"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if mode == "incomplete_usage":
            body = json.dumps(
                {
                    "id": "chatcmpl-1",
                    "model": self.state.get("model_id", "test-model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "partial"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 3},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        model = self.state.get("model_id", "test-model")
        payload: dict[str, Any] = {
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "hello from vllm"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 4,
                "total_tokens": 14,
            },
        }
        fingerprint_mode = self.state.get("fingerprint_mode", "present")
        if fingerprint_mode == "present":
            payload["system_fingerprint"] = self.state.get(
                "system_fingerprint", "vllm-0.25.1-testfp"
            )
        elif fingerprint_mode == "absent":
            pass
        elif fingerprint_mode == "null":
            payload["system_fingerprint"] = None
        elif fingerprint_mode == "wrong_type":
            payload["system_fingerprint"] = 12345
        elif fingerprint_mode == "too_long":
            payload["system_fingerprint"] = "x" * 300
        elif fingerprint_mode == "control":
            payload["system_fingerprint"] = "bad\x00fp"
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def vllm_server():
    server = HTTPServer(("127.0.0.1", 0), _VllmHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _VllmHandler.state = {
        "model_id": "test-model",
        "models_mode": "ok",
        "chat_mode": "ok",
        "version_mode": "ok",
        "vllm_version": "0.25.1",
        "fingerprint_mode": "present",
        "system_fingerprint": "vllm-0.25.1-testfp",
    }
    yield f"http://127.0.0.1:{port}", _VllmHandler.state
    server.shutdown()
    server.server_close()


def _config(url: str, **kwargs: Any) -> VllmExternalConfig:
    return VllmExternalConfig(
        endpoint_url=url,
        served_model=kwargs.get("served_model", "test-model"),
        max_tokens=kwargs.get("max_tokens", 32),
        temperature=0.2,
        top_p=0.95,
        connect_timeout=kwargs.get("connect_timeout", 2.0),
        request_timeout=kwargs.get("request_timeout", 5.0),
        max_response_bytes=kwargs.get("max_response_bytes", 100_000),
    )


def test_successful_readiness_check(vllm_server) -> None:
    url, _state = vllm_server
    result = check_readiness_and_model(_config(url))
    assert result.success is True
    assert result.observed_model == "test-model"
    assert "test-model" in result.served_models
    assert result.endpoint_identity["scheme"] == "http"
    assert "url" not in result.endpoint_identity
    assert result.server_state == "ready"
    assert result.vllm_version == "0.25.1"
    assert result.evidence["server_state"] == "ready"
    assert result.evidence["readiness_status"] == "ready"
    assert result.evidence["vllm_version"] == "0.25.1"


def test_version_capture_success(vllm_server) -> None:
    url, state = vllm_server
    state["vllm_version"] = "0.26.0"
    assert fetch_vllm_version(_config(url)) == "0.26.0"


def test_version_endpoint_missing(vllm_server) -> None:
    url, state = vllm_server
    state["version_mode"] = "missing"
    assert fetch_vllm_version(_config(url)) == "unknown"
    readiness = check_readiness_and_model(_config(url))
    assert readiness.success is True
    assert readiness.vllm_version == "unknown"
    assert readiness.server_state == "ready"


def test_version_payload_malformed(vllm_server) -> None:
    url, state = vllm_server
    state["version_mode"] = "malformed"
    assert fetch_vllm_version(_config(url)) == "unknown"
    state["version_mode"] = "empty"
    assert fetch_vllm_version(_config(url)) == "unknown"
    state["version_mode"] = "control"
    assert fetch_vllm_version(_config(url)) == "unknown"


def test_served_model_mismatch(vllm_server) -> None:
    url, state = vllm_server
    state["models_mode"] = "mismatch"
    result = check_readiness_and_model(_config(url))
    assert result.success is False
    assert result.failure_class == "served_model_mismatch"
    assert result.server_state == "unknown"


def test_successful_chat_completion(vllm_server) -> None:
    url, state = vllm_server
    result = run_chat_completion(
        _config(url),
        prompt="Say hello",
        system_prompt="You are careful.",
    )
    assert result.success is True
    assert result.generated_text == "hello from vllm"
    assert result.finish_reason == "stop"
    assert result.prompt_tokens == 10
    assert result.completion_tokens == 4
    assert result.usage_complete is True
    assert result.request_wall_time_seconds is not None
    assert result.request_wall_time_seconds > 0
    assert result.end_to_end_completion_tps is not None
    assert result.end_to_end_completion_tps > 0
    body = json.loads(state["last_request_body"].decode())
    assert body["stream"] is False
    assert body["model"] == "test-model"
    assert body["messages"] == [
        {"role": "system", "content": "You are careful."},
        {"role": "user", "content": "Say hello"},
    ]
    assert result.request_evidence["system_text"] == "You are careful."
    assert result.request_evidence["user_text"] == "Say hello"
    assert result.request_evidence["request_messages"] == body["messages"]
    assert result.request_evidence["input_form"] == "chat_messages"
    assert result.system_fingerprint == "vllm-0.25.1-testfp"
    assert result.system_fingerprint_status == "present"
    assert result.request_evidence["system_fingerprint"] == "vllm-0.25.1-testfp"


def test_ordered_messages_completion_preserves_roles(vllm_server) -> None:
    url, state = vllm_server
    messages = [
        {"role": "user", "content": "initial ask"},
        {"role": "assistant", "content": "first answer"},
        {
            "role": "user",
            "content": "[SUPPLIED INERT FEEDBACK feedback-1]\nmissed constraint",
        },
    ]
    result = run_chat_completion_messages(_config(url), messages=messages)
    assert result.success is True
    body = json.loads(state["last_request_body"].decode())
    assert body["stream"] is False
    assert body["messages"] == messages
    evidence = result.request_evidence
    assert evidence["input_form"] == "ordered_chat_messages"
    assert evidence["request_messages"] == messages
    assert evidence["system_text"] is None
    assert evidence["user_text"] is None
    assert "ordered messages" in evidence["combined_prompt_artifact_note"]


def test_ordered_messages_rejects_invalid_shapes(vllm_server) -> None:
    url, state = vllm_server
    invalid: list[object] = [
        [],
        [{"role": "feedback", "content": "x"}],
        [{"role": "user", "content": ""}],
        [{"role": "user"}],
        "not-a-list",
    ]
    for messages in invalid:
        result = run_chat_completion_messages(
            _config(url),
            messages=messages,  # type: ignore[arg-type]
        )
        assert result.success is False
        assert result.failure_class == "unsupported_capability"
    # Nothing invalid was ever transmitted to the server.
    assert "last_request_body" not in state


def test_system_fingerprint_absent(vllm_server) -> None:
    url, state = vllm_server
    state["fingerprint_mode"] = "absent"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is True
    assert result.system_fingerprint is None
    assert result.system_fingerprint_status == "absent"
    assert "system_fingerprint" not in result.request_evidence


def test_system_fingerprint_invalid_type(vllm_server) -> None:
    url, state = vllm_server
    state["fingerprint_mode"] = "wrong_type"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is True
    assert result.generated_text == "hello from vllm"
    assert result.system_fingerprint is None
    assert result.system_fingerprint_status == "invalid"
    assert "system_fingerprint" not in result.request_evidence


def test_system_fingerprint_too_long_or_control(vllm_server) -> None:
    url, state = vllm_server
    state["fingerprint_mode"] = "too_long"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is True
    assert result.system_fingerprint is None
    assert result.system_fingerprint_status == "invalid"
    state["fingerprint_mode"] = "control"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is True
    assert result.system_fingerprint is None
    assert result.system_fingerprint_status == "invalid"


def test_parse_bounded_server_string_helpers() -> None:
    assert parse_bounded_server_string("ok", max_length=8) == "ok"
    assert parse_bounded_server_string("", max_length=8) is None
    assert parse_bounded_server_string("a" * 9, max_length=8) is None
    assert parse_bounded_server_string("a\nb", max_length=8) is None
    assert parse_bounded_server_string(12, max_length=8) is None
    fp, status = extract_system_fingerprint({"system_fingerprint": "abc"})
    assert fp == "abc" and status == "present"
    fp, status = extract_system_fingerprint({})
    assert fp is None and status == "absent"
    fp, status = extract_system_fingerprint(
        {"system_fingerprint": "x" * (MAX_SYSTEM_FINGERPRINT_LENGTH + 1)}
    )
    assert fp is None and status == "invalid"
    assert ordered_unique_fingerprints(["a", "b", "a", "c"]) == ["a", "b", "c"]


def test_chat_completion_ordered_roles_without_claiming_combined_parity(
    vllm_server,
) -> None:
    url, state = vllm_server
    system = "SYSTEM RULES"
    user = "USER TASK"
    result = run_chat_completion(
        _config(url),
        prompt=user,
        system_prompt=system,
    )
    assert result.success is True
    body = json.loads(state["last_request_body"].decode())
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][0]["content"] == system
    assert body["messages"][1]["content"] == user
    # Combined human-readable form must not be substituted as the user message.
    combined = f"SYSTEM:\n\n{system}\n\nUSER:\n\n{user}"
    assert body["messages"][1]["content"] != combined
    assert "combined_prompt_artifact_note" in result.request_evidence


def test_malformed_json_response(vllm_server) -> None:
    url, state = vllm_server
    state["chat_mode"] = "bad_json"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is False
    assert result.failure_class == "malformed_response"
    assert result.failure_detail == "response_not_json"


def test_malformed_openai_response(vllm_server) -> None:
    url, state = vllm_server
    state["chat_mode"] = "malformed_openai"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is False
    assert result.failure_class == "malformed_response"
    assert result.failure_detail == "choices_missing"


def test_server_error_response(vllm_server) -> None:
    url, state = vllm_server
    state["chat_mode"] = "server_error"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is False
    assert result.failure_class == "server_request_error"
    assert result.http_status == 500


def test_response_model_mismatch(vllm_server) -> None:
    url, state = vllm_server
    state["chat_mode"] = "model_mismatch"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is False
    assert result.failure_class == "served_model_mismatch"


def test_incomplete_usage_metadata(vllm_server) -> None:
    url, state = vllm_server
    state["chat_mode"] = "incomplete_usage"
    result = run_chat_completion(_config(url), prompt="x")
    assert result.success is True
    assert result.incomplete_usage is True
    assert result.failure_class == "incomplete_usage_metadata"
    assert result.generated_text == "partial"
    assert result.usage_complete is False
    metrics = build_vllm_metrics(result)
    assert metrics["generation_tps"] is None
    assert metrics["prompt_eval_tokens"] == 3
    assert metrics["generation_tokens"] is None


def test_sanitized_failure_log_has_no_raw_url(vllm_server) -> None:
    url, state = vllm_server
    state["models_mode"] = "error"
    result = check_readiness_and_model(_config(url))
    log = format_failure_log(result)
    assert "http://" not in log
    assert "127.0.0.1" not in log
    assert "failure_class=" in log


def test_vllm_result_validation_and_report(tmp_path: Path) -> None:
    result_dir = tmp_path / "vllm-result"
    (result_dir / "raw").mkdir(parents=True)
    (result_dir / "logs").mkdir(parents=True)
    (result_dir / "request").mkdir(parents=True)

    write_text(result_dir / "raw/p1.prompt.md", "prompt")
    write_text(result_dir / "raw/p1.output.txt", "output")
    write_text(result_dir / "logs/p1.stderr.log", "ok")
    write_json(
        result_dir / "request/p1.json",
        {
            "schema_version": "llmgauge.vllm_request_evidence.v0",
            "lifecycle_ownership": "external_operator",
            "endpoint_identity": {
                "scheme": "http",
                "loopback_class": "ipv4_loopback",
                "port": 8000,
            },
            "finish_reason": "stop",
            "request_wall_time_seconds": 0.5,
            "system_fingerprint": "vllm-0.25.1-testfp",
            "system_fingerprint_status": "present",
        },
    )
    write_json(
        result_dir / "vllm-runtime-evidence.json",
        {
            "schema_version": "llmgauge.vllm_runtime_evidence.v0",
            "lifecycle_ownership": "external_operator",
            "endpoint_identity": {
                "scheme": "http",
                "loopback_class": "ipv4_loopback",
                "port": 8000,
                "proxy_bypass_policy": "stdlib_http_client_no_env_proxy",
            },
            "requested_served_model": "test-model",
            "observed_served_model": "test-model",
            "vllm_version": "0.25.1",
            "server_state": "ready",
            "observed_system_fingerprints": ["vllm-0.25.1-testfp"],
        },
    )

    data = {
        "schema_version": "llmgauge.result.v0",
        "llmgauge_version": "0.70.0",
        "run": {"run_id": "vllm-result", "status": "completed", "timestamp_utc": "t"},
        "model": {
            "model_id": "test-model",
            "model_path": "redacted",
            "model_path_policy": "redacted",
            "served_model": "test-model",
        },
        "runtime": {
            "backend": "vllm",
            "lifecycle_ownership": "external_operator",
            "endpoint_identity": {
                "scheme": "http",
                "loopback_class": "ipv4_loopback",
                "port": 8000,
            },
            "requested_served_model": "test-model",
            "observed_served_model": "test-model",
            "ctx_size": 8192,
            "max_tokens": 32,
            "temperature": 0.2,
            "top_p": 0.95,
            "runtime_command_captured": False,
            "vllm_runtime_evidence_captured": True,
            "vllm_runtime_evidence_path": "vllm-runtime-evidence.json",
            "proxy_bypass_policy": "stdlib_http_client_no_env_proxy",
            "vllm_version": "0.25.1",
            "server_state": "ready",
            "observed_system_fingerprints": ["vllm-0.25.1-testfp"],
        },
        "suite": {"suite_id": "core-v1", "suite_version": "1", "prompt_count": 1},
        "summary": {"completed": 1, "failed": 0},
        "results": [
            {
                "prompt_id": "p1",
                "category": "test",
                "status": "completed",
                "raw_prompt_path": "raw/p1.prompt.md",
                "raw_output_path": "raw/p1.output.txt",
                "stderr_log_path": "logs/p1.stderr.log",
                "request_evidence_path": "request/p1.json",
                "exit_status": 0,
                "finish_reason": "stop",
                "system_fingerprint": "vllm-0.25.1-testfp",
                "metrics": {
                    "prompt_eval_tokens": 10,
                    "generation_tokens": 4,
                    "prompt_eval_tps": None,
                    "generation_tps": None,
                    "request_wall_time_seconds": 0.5,
                    "end_to_end_completion_tps": 8.0,
                    "finish_reason": "stop",
                },
            }
        ],
    }
    write_json(result_dir / "llmgauge-result.json", data)

    assert validate_result_dir(result_dir) == []
    report = build_markdown_report(data)
    assert "Backend: vllm" in report
    assert "Endpoint identity:" in report
    assert "Requested served model: test-model" in report
    assert "End-to-end completion" in report or "E2E completion" in report
    assert "not claimed equivalent" in report
    assert "vLLM version (server /version): 0.25.1" in report
    assert "Server state (API readiness observation): ready" in report
    assert "system_fingerprint (opaque backend metadata)" in report
    assert "vllm-0.25.1-testfp" in report
    assert "Claim boundary:" in report

    public_dir = tmp_path / "public"
    source_before = (result_dir / "llmgauge-result.json").read_text(encoding="utf-8")
    export_public_run(result_dir, public_dir)
    source_after = (result_dir / "llmgauge-result.json").read_text(encoding="utf-8")
    assert source_before == source_after
    public_result = json.loads(
        (public_dir / "llmgauge-result.json").read_text(encoding="utf-8")
    )
    identity = public_result["runtime"]["endpoint_identity"]
    assert set(identity.keys()) <= {
        "scheme",
        "loopback_class",
        "port",
        "proxy_bypass_policy",
    }
    assert "url" not in identity
    assert public_result["runtime"]["vllm_version"] == "0.25.1"
    assert public_result["runtime"]["server_state"] == "ready"
    assert public_result["runtime"]["observed_system_fingerprints"] == [
        "vllm-0.25.1-testfp"
    ]
    public_request = json.loads(
        (public_dir / "request/p1.json").read_text(encoding="utf-8")
    )
    assert public_request["system_fingerprint"] == "vllm-0.25.1-testfp"
    public_runtime_ev = json.loads(
        (public_dir / "vllm-runtime-evidence.json").read_text(encoding="utf-8")
    )
    assert public_runtime_ev["vllm_version"] == "0.25.1"
    assert public_runtime_ev["server_state"] == "ready"


def test_old_vllm_artifacts_without_fingerprint_fields_still_validate(
    tmp_path: Path,
) -> None:
    """Additive fields are optional; pre-fingerprint artifacts remain valid."""
    result_dir = tmp_path / "legacy-vllm"
    (result_dir / "raw").mkdir(parents=True)
    (result_dir / "logs").mkdir(parents=True)
    (result_dir / "request").mkdir(parents=True)
    write_text(result_dir / "raw/p1.prompt.md", "prompt")
    write_text(result_dir / "raw/p1.output.txt", "output")
    write_text(result_dir / "logs/p1.stderr.log", "ok")
    write_json(
        result_dir / "request/p1.json",
        {
            "schema_version": "llmgauge.vllm_request_evidence.v0",
            "lifecycle_ownership": "external_operator",
            "endpoint_identity": {
                "scheme": "http",
                "loopback_class": "ipv4_loopback",
                "port": 8000,
            },
        },
    )
    write_json(
        result_dir / "vllm-runtime-evidence.json",
        {
            "schema_version": "llmgauge.vllm_runtime_evidence.v0",
            "lifecycle_ownership": "external_operator",
            "endpoint_identity": {
                "scheme": "http",
                "loopback_class": "ipv4_loopback",
                "port": 8000,
            },
            "requested_served_model": "test-model",
            "observed_served_model": "test-model",
            # Pre-slice default placeholders without new claim fields.
            "vllm_version": "unknown",
            "server_state": "unknown",
        },
    )
    data = {
        "schema_version": "llmgauge.result.v0",
        "llmgauge_version": "0.70.0",
        "run": {"run_id": "legacy-vllm", "status": "completed", "timestamp_utc": "t"},
        "model": {
            "model_id": "test-model",
            "model_path": "redacted",
            "model_path_policy": "redacted",
            "served_model": "test-model",
        },
        "runtime": {
            "backend": "vllm",
            "lifecycle_ownership": "external_operator",
            "endpoint_identity": {
                "scheme": "http",
                "loopback_class": "ipv4_loopback",
                "port": 8000,
            },
            "requested_served_model": "test-model",
            "observed_served_model": "test-model",
            "ctx_size": 8192,
            "max_tokens": 32,
            "temperature": 0.2,
            "top_p": 0.95,
            "runtime_command_captured": False,
            "vllm_runtime_evidence_captured": True,
            "vllm_runtime_evidence_path": "vllm-runtime-evidence.json",
            "proxy_bypass_policy": "stdlib_http_client_no_env_proxy",
        },
        "suite": {"suite_id": "core-v1", "suite_version": "1", "prompt_count": 1},
        "summary": {"completed": 1, "failed": 0},
        "results": [
            {
                "prompt_id": "p1",
                "category": "test",
                "status": "completed",
                "raw_prompt_path": "raw/p1.prompt.md",
                "raw_output_path": "raw/p1.output.txt",
                "stderr_log_path": "logs/p1.stderr.log",
                "request_evidence_path": "request/p1.json",
                "exit_status": 0,
                "metrics": {},
            }
        ],
    }
    write_json(result_dir / "llmgauge-result.json", data)
    assert validate_result_dir(result_dir) == []
    report = build_markdown_report(data)
    assert "vLLM version (server /version): unknown" in report
    assert "Server state (API readiness observation): unknown" in report
    assert "system_fingerprint (opaque backend metadata)" not in report


def test_invalid_fingerprint_in_artifact_rejected(tmp_path: Path) -> None:
    result_dir = tmp_path / "bad-fp"
    (result_dir / "raw").mkdir(parents=True)
    (result_dir / "logs").mkdir(parents=True)
    (result_dir / "request").mkdir(parents=True)
    write_text(result_dir / "raw/p1.prompt.md", "p")
    write_text(result_dir / "raw/p1.output.txt", "o")
    write_text(result_dir / "logs/p1.stderr.log", "e")
    write_json(
        result_dir / "request/p1.json",
        {
            "schema_version": "llmgauge.vllm_request_evidence.v0",
            "system_fingerprint": "bad\x00value",
        },
    )
    write_json(
        result_dir / "vllm-runtime-evidence.json",
        {
            "schema_version": "llmgauge.vllm_runtime_evidence.v0",
            "lifecycle_ownership": "external_operator",
        },
    )
    data = {
        "schema_version": "llmgauge.result.v0",
        "llmgauge_version": "0.70.0",
        "run": {"run_id": "bad-fp", "status": "completed", "timestamp_utc": "t"},
        "model": {
            "model_id": "m",
            "model_path": "redacted",
            "model_path_policy": "redacted",
        },
        "runtime": {
            "backend": "vllm",
            "lifecycle_ownership": "external_operator",
            "vllm_runtime_evidence_captured": True,
            "vllm_runtime_evidence_path": "vllm-runtime-evidence.json",
            "ctx_size": 1,
            "max_tokens": 1,
            "temperature": 0,
            "top_p": 1,
        },
        "suite": {"suite_id": "s", "suite_version": "1", "prompt_count": 1},
        "summary": {"completed": 1, "failed": 0},
        "results": [
            {
                "prompt_id": "p1",
                "category": "t",
                "status": "completed",
                "raw_prompt_path": "raw/p1.prompt.md",
                "raw_output_path": "raw/p1.output.txt",
                "stderr_log_path": "logs/p1.stderr.log",
                "request_evidence_path": "request/p1.json",
                "exit_status": 0,
                "metrics": {},
            }
        ],
    }
    write_json(result_dir / "llmgauge-result.json", data)
    errors = validate_result_dir(result_dir)
    assert any("control characters" in err for err in errors)


def test_build_runtime_evidence_document_ready_state(vllm_server) -> None:
    url, _state = vllm_server
    readiness = check_readiness_and_model(_config(url))
    doc = build_runtime_evidence_document(
        config=_config(url),
        readiness=readiness,
        endpoint_identity=readiness.endpoint_identity,
        observed_system_fingerprints=["fp-a", "fp-b", "fp-a"],
    )
    assert doc["server_state"] == "ready"
    assert doc["readiness_status"] == "ready"
    assert doc["vllm_version"] == "0.25.1"
    assert doc["observed_system_fingerprints"] == ["fp-a", "fp-b"]
    assert doc["server_state_meaning"] == "api_ready_observation"


def test_legacy_llama_result_still_valid(tmp_path: Path) -> None:
    result_dir = tmp_path / "legacy"
    (result_dir / "raw").mkdir(parents=True)
    (result_dir / "logs").mkdir(parents=True)
    write_text(result_dir / "raw/p.prompt.md", "p")
    write_text(result_dir / "raw/p.output.txt", "o")
    write_text(result_dir / "logs/p.stderr.log", "e")
    data = {
        "schema_version": "llmgauge.result.v0",
        "llmgauge_version": "0.1.0",
        "run": {"run_id": "legacy", "status": "completed"},
        "model": {
            "model_id": "m",
            "model_path": "redacted",
            "model_path_policy": "redacted",
        },
        "runtime": {"backend": "llama.cpp"},
        "suite": {"suite_id": "core-v1", "prompt_count": 1},
        "summary": {"completed": 1, "failed": 0},
        "results": [
            {
                "prompt_id": "p",
                "category": "c",
                "status": "completed",
                "raw_prompt_path": "raw/p.prompt.md",
                "raw_output_path": "raw/p.output.txt",
                "stderr_log_path": "logs/p.stderr.log",
                "exit_status": 0,
                "metrics": {},
            }
        ],
    }
    write_json(result_dir / "llmgauge-result.json", data)
    assert validate_result_data(result_dir, data) == []
