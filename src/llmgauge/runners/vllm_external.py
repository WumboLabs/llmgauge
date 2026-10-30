"""Externally managed vLLM OpenAI-compatible client (first production slice).

Does not start, stop, supervise, or recover the server. Operator owns lifecycle.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from llmgauge.runners.vllm_http import (
    PROXY_BYPASS_POLICY,
    ValidatedEndpoint,
    VllmTransportError,
    decode_json_object,
    http_request,
    http_request_stream,
    sanitize_endpoint_identity,
    validate_vllm_endpoint,
)

VLLM_RUNTIME_EVIDENCE_SCHEMA = "llmgauge.vllm_runtime_evidence.v0"
VLLM_REQUEST_EVIDENCE_SCHEMA = "llmgauge.vllm_request_evidence.v0"
VLLM_STREAM_EVIDENCE_SCHEMA = "llmgauge.vllm_stream_evidence.v0"
VLLM_RUNTIME_EVIDENCE_FILENAME = "vllm-runtime-evidence.json"

DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_REQUEST_TIMEOUT = 120.0
DEFAULT_MAX_RESPONSE_BYTES = 2_000_000

# vLLM SSE streaming evidence bounds (all untrusted-server safe).
STREAM_TRANSPORT_MODE = "openai_compatible_sse"
DEFAULT_MAX_STREAM_EVENT_BYTES = 1_000_000
DEFAULT_MAX_STREAM_EVENTS = 2_000_000
MAX_TOKEN_IDS_PER_EVENT = 4096
MAX_TOKEN_IDS_TOTAL = 1_000_000
# `return_token_ids` is a vLLM extension added upstream by PR #22587 and
# present in releases since v0.10.2 (re-verified against upstream tags; the
# earlier "absent in 0.14.0 / present since 0.15.1" lineage claim was
# incorrect). V1 admits only the exact qualified runtime whose detailed SSE
# token/event semantics were inspected end-to-end: vLLM 0.27.1. Field
# availability is not protocol qualification; older, newer, suffixed, and
# unknown versions fail closed.
QUALIFIED_STREAMING_VLLM_VERSION = (0, 27, 1)
VLLM_TTFT_METRIC_ID = "llmgauge.metric.v1.time_to_first_token"
VLLM_TTFT_BOUNDARY = "request_transmit_to_first_generated_token"
FIRST_TOKEN_CHANNELS = frozenset({"reasoning", "content", "other_generated"})
OBSERVATION_METHOD = "llmgauge.vllm_stream_evidence.v0"



def classify_first_generated_token_channel(
    reasoning: str | None,
    content: str | None,
) -> str:
    """Classify the first generated token channel from validated delta fields.

    Must match the collector's semantics: a non-empty delta string claims its
    channel; a token-bearing event with no qualifying delta text is
    ``other_generated``.

    Args:
        reasoning: The reasoning text from the delta, or ``None`` if absent.
        content: The content text from the delta, or ``None`` if absent.

    Returns:
        One of ``"reasoning"``, ``"content"``, ``"other_generated"``.
    """
    if reasoning:
        return "reasoning"
    if content:
        return "content"
    return "other_generated"

# Bounded untrusted server metadata (version endpoint + OpenAI-compatible fields).
MAX_VLLM_VERSION_LENGTH = 64
MAX_SYSTEM_FINGERPRINT_LENGTH = 256
SERVER_STATE_READY = "ready"
SERVER_STATE_UNKNOWN = "unknown"
SYSTEM_FINGERPRINT_STATUS_PRESENT = "present"
SYSTEM_FINGERPRINT_STATUS_ABSENT = "absent"
SYSTEM_FINGERPRINT_STATUS_INVALID = "invalid"

FAILURE_CLASSES = frozenset(
    {
        "endpoint_unavailable",
        "readiness_failure",
        "served_model_mismatch",
        "request_timeout",
        "malformed_response",
        "server_request_error",
        "request_execution_failure",
        "incomplete_usage_metadata",
        "unsupported_capability",
        "operator_cancellation",
        "model_admission_load_failure",
    }
)


def _contains_control_characters(value: str) -> bool:
    """True if any C0 control character or DEL is present."""
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def parse_bounded_server_string(
    value: Any,
    *,
    max_length: int,
) -> str | None:
    """Accept a non-empty string within length and character bounds, else None.

    Treats server-supplied metadata as untrusted. Does not raise; callers map
    None to unknown/absent/invalid without embedding raw payloads.
    """
    if not isinstance(value, str):
        return None
    if not value or len(value) > max_length:
        return None
    if _contains_control_characters(value):
        return None
    return value


def extract_system_fingerprint(
    payload: dict[str, Any],
) -> tuple[str | None, str]:
    """Extract optional top-level system_fingerprint from a chat response.

    Returns (fingerprint_or_none, status) where status is present|absent|invalid.
    Invalid metadata never includes the raw value and does not fail the response.
    """
    if "system_fingerprint" not in payload:
        return None, SYSTEM_FINGERPRINT_STATUS_ABSENT
    raw = payload.get("system_fingerprint")
    if raw is None:
        return None, SYSTEM_FINGERPRINT_STATUS_ABSENT
    parsed = parse_bounded_server_string(
        raw,
        max_length=MAX_SYSTEM_FINGERPRINT_LENGTH,
    )
    if parsed is None:
        return None, SYSTEM_FINGERPRINT_STATUS_INVALID
    return parsed, SYSTEM_FINGERPRINT_STATUS_PRESENT


def ordered_unique_fingerprints(values: list[str]) -> list[str]:
    """Preserve first-seen order of non-empty fingerprint strings."""
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def streaming_ttft_version_admitted(vllm_version: str) -> tuple[bool, str]:
    """Admit the `return_token_ids` streaming observation method for a version.

    V1 is deliberately conservative: the extension was added upstream by PR
    #22587 and is present in releases since v0.10.2 (re-verified against
    upstream tags). Detailed SSE token/event semantics were inspected
    end-to-end only against the exact qualified runtime vLLM 0.27.1, so V1
    admits exactly that version. Field availability since 0.10.2 is not
    protocol qualification: older, newer, suffixed, and unknown or
    unparseable versions fail closed rather than guess token-ID streaming
    semantics.
    """
    version = parse_bounded_server_string(vllm_version, max_length=MAX_VLLM_VERSION_LENGTH)
    if version is None:
        return False, "observed_version_unavailable"
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if match is None:
        return False, "observed_version_unparseable"
    observed = tuple(int(part) for part in match.groups())
    if observed != QUALIFIED_STREAMING_VLLM_VERSION:
        return False, "observed_version_not_qualified"
    return True, "observed_version_exact_0.27.1"


@dataclass(frozen=True)
class VllmExternalConfig:
    endpoint_url: str
    served_model: str
    max_tokens: int
    temperature: float
    top_p: float
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    # Explicit opt-in streaming evidence mode (default remains non-streaming).
    streaming_evidence: bool = False
    # Requested context is recorded for evidence only; not sent as a vLLM field
    # unless a later contract admits it.
    ctx_size: int | None = None
    # Lifecycle ownership label recorded in evidence. External mode (the
    # default and historical value) never claims process ownership; managed
    # mode sets "llmgauge_managed" only when LLMGauge launched the server.
    lifecycle_ownership: str = "external_operator"


@dataclass
class VllmRequestResult:
    success: bool
    generated_text: str = ""
    finish_reason: str | None = None
    backend_finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    usage_complete: bool = False
    request_wall_time_seconds: float | None = None
    end_to_end_completion_tps: float | None = None
    failure_class: str | None = None
    failure_detail: str | None = None
    http_status: int | None = None
    observed_model: str | None = None
    endpoint_identity: dict[str, Any] = field(default_factory=dict)
    request_evidence: dict[str, Any] = field(default_factory=dict)
    incomplete_usage: bool = False
    system_fingerprint: str | None = None
    system_fingerprint_status: str | None = None
    # Streaming evidence mode fields (additive; absent for non-streaming).
    streaming: bool = False
    transport_mode: str | None = None
    time_to_first_token_seconds: float | None = None
    first_token_channel: str | None = None
    first_token_event_index: int | None = None
    stream_evidence: dict[str, Any] | None = None
    stream_terminal_state: str | None = None


@dataclass
class VllmReadinessResult:
    success: bool
    endpoint_identity: dict[str, Any]
    served_models: list[str] = field(default_factory=list)
    observed_model: str | None = None
    failure_class: str | None = None
    failure_detail: str | None = None
    http_status: int | None = None
    wall_time_seconds: float | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    vllm_version: str = "unknown"
    server_state: str = SERVER_STATE_UNKNOWN


def build_endpoint_identity(url: str) -> dict[str, Any]:
    endpoint = validate_vllm_endpoint(url)
    return sanitize_endpoint_identity(endpoint)


def _error_result(
    *,
    failure_class: str,
    detail: str,
    endpoint_identity: dict[str, Any] | None = None,
    http_status: int | None = None,
    wall_time: float | None = None,
    observed_model: str | None = None,
    request_transmitted: bool = True,
    streaming: bool = False,
    transport_mode: str | None = None,
    vllm_version: str | None = None,
    lifecycle_ownership: str = "external_operator",
) -> VllmRequestResult:
    evidence: dict[str, Any] = {
        "schema_version": VLLM_REQUEST_EVIDENCE_SCHEMA,
        "lifecycle_ownership": lifecycle_ownership,
        "streaming": streaming,
        "failure_class": failure_class,
        "failure_detail": detail,
        "http_status": http_status,
        "endpoint_identity": endpoint_identity or {},
        "request_wall_time_seconds": wall_time,
        "request_transmitted": request_transmitted,
    }
    if streaming:
        evidence["transport_mode"] = transport_mode or STREAM_TRANSPORT_MODE
        evidence["stream_terminal_state"] = "request_error"
    return VllmRequestResult(
        success=False,
        failure_class=failure_class,
        failure_detail=detail,
        http_status=http_status,
        request_wall_time_seconds=wall_time,
        endpoint_identity=endpoint_identity or {},
        observed_model=observed_model,
        request_evidence=evidence,
        streaming=streaming,
        transport_mode=transport_mode if streaming else None,
    )


def _map_transport_error(
    exc: VllmTransportError,
    *,
    wall_time: float | None = None,
    readiness: bool = False,
    request_transmitted: bool = True,
    lifecycle_ownership: str = "external_operator",
) -> VllmRequestResult | VllmReadinessResult:
    failure_class = exc.failure_class
    if readiness and failure_class in {
        "endpoint_unavailable",
        "request_timeout",
        "malformed_response",
        "server_request_error",
    }:
        # Readiness-specific class when the check itself cannot establish ready API.
        if failure_class == "endpoint_unavailable":
            mapped = failure_class
        elif failure_class == "request_timeout":
            mapped = "readiness_failure"
        else:
            mapped = "readiness_failure"
    else:
        mapped = failure_class

    if readiness:
        return VllmReadinessResult(
            success=False,
            endpoint_identity=exc.endpoint_identity or {},
            failure_class=mapped,
            failure_detail=exc.detail,
            http_status=exc.http_status,
            wall_time_seconds=wall_time,
            evidence={
                "schema_version": VLLM_RUNTIME_EVIDENCE_SCHEMA,
                "lifecycle_ownership": lifecycle_ownership,
                "proxy_bypass_policy": PROXY_BYPASS_POLICY,
                "failure_class": mapped,
                "failure_detail": exc.detail,
                "http_status": exc.http_status,
                "endpoint_identity": exc.endpoint_identity or {},
            },
        )

    return _error_result(
        failure_class=mapped,
        detail=exc.detail,
        endpoint_identity=exc.endpoint_identity,
        http_status=exc.http_status,
        wall_time=wall_time,
        request_transmitted=request_transmitted,
        lifecycle_ownership=lifecycle_ownership,
    )


def _server_error_class(status: int) -> str:
    if status >= 500:
        return "server_request_error"
    if status >= 400:
        return "server_request_error"
    return "malformed_response"


def _version_path_for_endpoint(endpoint_path: str) -> str:
    """vLLM exposes version at server root `/version`, not under `/v1`."""
    _ = endpoint_path  # endpoint base path does not relocate /version
    return "/version"


def fetch_vllm_version(
    config: VllmExternalConfig,
    *,
    endpoint: ValidatedEndpoint | None = None,
) -> str:
    """GET /version on the local server; return a bounded version string or unknown.

    Never fails the evaluation run. Does not store raw response bodies on parse
    failure. Does not infer version from labels, model names, packages, or
    system_fingerprint.
    """
    try:
        if endpoint is None:
            endpoint = validate_vllm_endpoint(config.endpoint_url)
        response = http_request(
            endpoint,
            method="GET",
            path=_version_path_for_endpoint(endpoint.path),
            body=None,
            connect_timeout=config.connect_timeout,
            request_timeout=min(config.request_timeout, config.connect_timeout + 15.0),
            max_response_bytes=min(config.max_response_bytes, 64_000),
        )
    except VllmTransportError:
        return "unknown"

    if response.status != 200:
        return "unknown"

    try:
        payload = decode_json_object(response.body)
    except VllmTransportError:
        return "unknown"

    version = parse_bounded_server_string(
        payload.get("version"),
        max_length=MAX_VLLM_VERSION_LENGTH,
    )
    if version is None:
        return "unknown"
    return version


def check_readiness_and_model(
    config: VllmExternalConfig,
) -> VllmReadinessResult:
    """Bounded readiness + served-model discovery/validation (not an eval request)."""
    started = time.monotonic()
    try:
        endpoint = validate_vllm_endpoint(config.endpoint_url)
    except VllmTransportError as exc:
        return _map_transport_error(
            exc,
            wall_time=time.monotonic() - started,
            readiness=True,
            lifecycle_ownership=config.lifecycle_ownership,
        )  # type: ignore[return-value]

    identity = sanitize_endpoint_identity(endpoint)
    base_path = endpoint.path.rstrip("/")
    # OpenAI-compatible models listing under /v1/models (or endpoint base + /v1/models).
    if base_path in {"", "/"}:
        models_path = "/v1/models"
    elif base_path.endswith("/v1"):
        models_path = f"{base_path}/models"
    else:
        models_path = f"{base_path}/v1/models"

    try:
        response = http_request(
            endpoint,
            method="GET",
            path=models_path,
            body=None,
            connect_timeout=config.connect_timeout,
            request_timeout=min(config.request_timeout, config.connect_timeout + 30.0),
            max_response_bytes=config.max_response_bytes,
        )
    except VllmTransportError as exc:
        if not exc.endpoint_identity:
            exc.endpoint_identity = identity
        return _map_transport_error(  # type: ignore[return-value]
            exc,
            wall_time=time.monotonic() - started,
            readiness=True,
            lifecycle_ownership=config.lifecycle_ownership,
        )
    except KeyboardInterrupt:
        return VllmReadinessResult(
            success=False,
            endpoint_identity=identity,
            failure_class="operator_cancellation",
            failure_detail="keyboard_interrupt",
            wall_time_seconds=time.monotonic() - started,
        )

    wall = time.monotonic() - started
    if response.status != 200:
        return VllmReadinessResult(
            success=False,
            endpoint_identity=response.endpoint_identity or identity,
            failure_class="readiness_failure",
            failure_detail=f"models_http_{response.status}",
            http_status=response.status,
            wall_time_seconds=wall,
            evidence={
                "schema_version": VLLM_RUNTIME_EVIDENCE_SCHEMA,
                "lifecycle_ownership": config.lifecycle_ownership,
                "proxy_bypass_policy": PROXY_BYPASS_POLICY,
                "failure_class": "readiness_failure",
                "failure_detail": f"models_http_{response.status}",
                "http_status": response.status,
                "endpoint_identity": response.endpoint_identity or identity,
            },
        )

    try:
        payload = decode_json_object(response.body)
    except VllmTransportError as exc:
        return VllmReadinessResult(
            success=False,
            endpoint_identity=response.endpoint_identity or identity,
            failure_class="readiness_failure",
            failure_detail=exc.detail,
            http_status=response.status,
            wall_time_seconds=wall,
        )

    data = payload.get("data")
    if not isinstance(data, list):
        return VllmReadinessResult(
            success=False,
            endpoint_identity=response.endpoint_identity or identity,
            failure_class="readiness_failure",
            failure_detail="models_list_missing",
            http_status=response.status,
            wall_time_seconds=wall,
        )

    served: list[str] = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            served.append(item["id"])

    requested = config.served_model
    if requested not in served:
        return VllmReadinessResult(
            success=False,
            endpoint_identity=response.endpoint_identity or identity,
            served_models=served,
            failure_class="served_model_mismatch",
            failure_detail="requested_model_not_listed",
            http_status=response.status,
            wall_time_seconds=wall,
            evidence={
                "schema_version": VLLM_RUNTIME_EVIDENCE_SCHEMA,
                "lifecycle_ownership": config.lifecycle_ownership,
                "proxy_bypass_policy": PROXY_BYPASS_POLICY,
                "requested_served_model": requested,
                "observed_served_models": served,
                "failure_class": "served_model_mismatch",
                "failure_detail": "requested_model_not_listed",
                "endpoint_identity": response.endpoint_identity or identity,
                "vllm_version": "unknown",
                # Distinct from readiness_status: no API-ready observation.
                "server_state": SERVER_STATE_UNKNOWN,
            },
        )

    # Version is best-effort after a successful models list + model presence check.
    vllm_version = fetch_vllm_version(config, endpoint=endpoint)
    # server_state=ready means only: models GET succeeded, payload valid, and
    # requested served model is listed. Not process state, PID, GPU, or warmth.
    return VllmReadinessResult(
        success=True,
        endpoint_identity=response.endpoint_identity or identity,
        served_models=served,
        observed_model=requested,
        wall_time_seconds=wall,
        vllm_version=vllm_version,
        server_state=SERVER_STATE_READY,
        evidence={
            "schema_version": VLLM_RUNTIME_EVIDENCE_SCHEMA,
            "lifecycle_ownership": config.lifecycle_ownership,
            "proxy_bypass_policy": PROXY_BYPASS_POLICY,
            "requested_served_model": requested,
            "observed_served_models": served,
            "observed_served_model": requested,
            "readiness_status": "ready",
            "endpoint_identity": response.endpoint_identity or identity,
            "vllm_version": vllm_version,
            "server_state": SERVER_STATE_READY,
            "vllm_version_source": (
                "server_/version" if vllm_version != "unknown" else "unavailable"
            ),
        },
    )


def _extract_chat_text(payload: dict[str, Any]) -> tuple[str, str | None, str | None]:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise VllmTransportError("malformed_response", "choices_missing")
    first = choices[0]
    if not isinstance(first, dict):
        raise VllmTransportError("malformed_response", "choice_not_object")

    backend_finish = first.get("finish_reason")
    finish_reason = backend_finish if isinstance(backend_finish, str) else None

    message = first.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content, finish_reason, finish_reason
        if content is None:
            return "", finish_reason, finish_reason
        raise VllmTransportError("malformed_response", "message_content_not_string")

    text = first.get("text")
    if isinstance(text, str):
        return text, finish_reason, finish_reason

    raise VllmTransportError("malformed_response", "message_missing")


def _extract_usage(
    payload: dict[str, Any],
) -> tuple[int | None, int | None, bool]:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return None, None, False

    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    prompt_ok = isinstance(prompt_tokens, int) and not isinstance(prompt_tokens, bool)
    completion_ok = isinstance(completion_tokens, int) and not isinstance(
        completion_tokens, bool
    )
    if prompt_ok and completion_ok:
        return int(prompt_tokens), int(completion_tokens), True
    return (
        int(prompt_tokens) if prompt_ok else None,
        int(completion_tokens) if completion_ok else None,
        False,
    )


def run_chat_completion(
    config: VllmExternalConfig,
    *,
    prompt: str,
    system_prompt: str | None = None,
) -> VllmRequestResult:
    """One non-streaming text chat-completions request with wall-time measurement."""
    if not isinstance(prompt, str) or not prompt:
        return _error_result(
            failure_class="unsupported_capability",
            detail="empty_prompt",
            request_transmitted=False,
            lifecycle_ownership=config.lifecycle_ownership,
        )
    messages: list[dict[str, str]] = []
    system_text: str | None = None
    if isinstance(system_prompt, str) and system_prompt:
        system_text = system_prompt
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    return _post_chat_messages(
        config,
        messages,
        input_form="chat_messages",
        system_text=system_text,
        user_text=prompt,
    )


def run_chat_completion_messages(
    config: VllmExternalConfig,
    *,
    messages: list[dict[str, str]],
) -> VllmRequestResult:
    """One non-streaming chat-completions request carrying an ordered message list.

    The multi-turn engine's visible-message projection arrives with roles
    already resolved (supplied feedback delivered as marked inert user
    text). The transport validates the bounded shape and never reorders,
    merges, or re-roles the list.
    """
    if not isinstance(messages, list) or not messages:
        return _error_result(
            failure_class="unsupported_capability",
            detail="empty_messages",
            request_transmitted=False,
            lifecycle_ownership=config.lifecycle_ownership,
        )
    for message in messages:
        if (
            not isinstance(message, dict)
            or message.get("role") not in ("system", "user", "assistant")
            or not isinstance(message.get("content"), str)
            or not message["content"]
        ):
            return _error_result(
                failure_class="unsupported_capability",
                detail="invalid_message_entry",
                request_transmitted=False,
                lifecycle_ownership=config.lifecycle_ownership,
            )
    return _post_chat_messages(
        config,
        [dict(message) for message in messages],
        input_form="ordered_chat_messages",
        system_text=None,
        user_text=None,
    )


def _post_chat_messages(
    config: VllmExternalConfig,
    messages: list[dict[str, str]],
    *,
    input_form: str,
    system_text: str | None,
    user_text: str | None,
) -> VllmRequestResult:
    """Shared chat-completions POST, response validation, and evidence build."""
    started = time.monotonic()
    try:
        endpoint = validate_vllm_endpoint(config.endpoint_url)
    except VllmTransportError as exc:
        return _map_transport_error(  # type: ignore[return-value]
            exc,
            wall_time=time.monotonic() - started,
            request_transmitted=False,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    identity = sanitize_endpoint_identity(endpoint)
    base_path = endpoint.path.rstrip("/")
    if base_path in {"", "/"}:
        chat_path = "/v1/chat/completions"
    elif base_path.endswith("/v1"):
        chat_path = f"{base_path}/chat/completions"
    else:
        chat_path = f"{base_path}/v1/chat/completions"

    # Wall time boundary: immediately before admitted-request serialization
    # through receipt and validation of the complete response (Area 4
    # request_wall_time). Serialization, transport, server work, response
    # transfer, and validation all fall inside the window.
    transmit_start = time.monotonic()

    request_body = {
        "model": config.served_model,
        "messages": messages,
        "max_tokens": int(config.max_tokens),
        "temperature": float(config.temperature),
        "top_p": float(config.top_p),
        "stream": False,
    }
    body_bytes = json.dumps(request_body, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )

    try:
        response = http_request(
            endpoint,
            method="POST",
            path=chat_path,
            body=body_bytes,
            connect_timeout=config.connect_timeout,
            request_timeout=config.request_timeout,
            max_response_bytes=config.max_response_bytes,
        )
    except VllmTransportError as exc:
        if not exc.endpoint_identity:
            exc.endpoint_identity = identity
        return _map_transport_error(  # type: ignore[return-value]
            exc,
            wall_time=time.monotonic() - transmit_start,
            lifecycle_ownership=config.lifecycle_ownership,
        )
    except KeyboardInterrupt:
        return _error_result(
            failure_class="operator_cancellation",
            detail="keyboard_interrupt",
            endpoint_identity=identity,
            wall_time=time.monotonic() - transmit_start,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    identity = response.endpoint_identity or identity

    if response.status >= 400:
        # Do not copy full error bodies into evidence.
        return _error_result(
            failure_class=_server_error_class(response.status),
            detail=f"http_{response.status}",
            endpoint_identity=identity,
            http_status=response.status,
            wall_time=time.monotonic() - transmit_start,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    if response.status != 200:
        return _error_result(
            failure_class="malformed_response",
            detail=f"unexpected_http_{response.status}",
            endpoint_identity=identity,
            http_status=response.status,
            wall_time=time.monotonic() - transmit_start,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    try:
        payload = decode_json_object(response.body)
        text, finish_reason, backend_finish = _extract_chat_text(payload)
        prompt_tokens, completion_tokens, usage_complete = _extract_usage(payload)
    except VllmTransportError as exc:
        return _error_result(
            failure_class=exc.failure_class,
            detail=exc.detail,
            endpoint_identity=identity,
            http_status=response.status,
            wall_time=time.monotonic() - transmit_start,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    # Optional opaque backend metadata; invalid values never discard the answer.
    system_fingerprint, fingerprint_status = extract_system_fingerprint(payload)

    observed_model = payload.get("model")
    if not isinstance(observed_model, str):
        observed_model = None
    if observed_model is not None and observed_model != config.served_model:
        return _error_result(
            failure_class="served_model_mismatch",
            detail="response_model_mismatch",
            endpoint_identity=identity,
            http_status=response.status,
            wall_time=time.monotonic() - transmit_start,
            observed_model=observed_model,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    # Validation completed: wall time now spans serialization through the
    # validated complete response (Area 4 request_wall_time boundary).
    wall = time.monotonic() - transmit_start

    e2e_tps: float | None = None
    if (
        completion_tokens is not None
        and wall > 0
        and completion_tokens >= 0
    ):
        e2e_tps = float(completion_tokens) / wall

    incomplete_usage = not usage_complete
    evidence: dict[str, Any] = {
        "schema_version": VLLM_REQUEST_EVIDENCE_SCHEMA,
        "lifecycle_ownership": config.lifecycle_ownership,
        "streaming": False,
        "input_form": input_form,
        "system_text": system_text,
        "user_text": user_text,
        "request_messages": list(messages),
        "combined_prompt_artifact_note": (
            "raw/*.prompt.md is a human-readable SYSTEM/USER combined form for "
            "compatibility; it is not claimed identical to request_messages"
            if input_form == "chat_messages"
            else "raw/*.prompt.md is a human-readable flattened rendering of the "
            "ordered messages for compatibility; the transmitted request "
            "preserved role-labeled messages in request_messages"
        ),
        "requested_served_model": config.served_model,
        "observed_served_model": observed_model or config.served_model,
        "endpoint_identity": identity,
        "http_status": response.status,
        "finish_reason": finish_reason,
        "backend_finish_reason": backend_finish,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "usage_complete": usage_complete,
        "token_count_source": "backend_usage" if usage_complete else "backend_usage_partial",
        "request_wall_time_seconds": wall,
        "request_wall_time_boundary": "request_transmit_to_validated_response",
        "request_transmitted": True,
        "end_to_end_completion_tps": e2e_tps,
        "connect_seconds": response.connect_seconds,
        "proxy_bypass_policy": PROXY_BYPASS_POLICY,
        "max_tokens_field": "max_tokens",
        "incomplete_usage_metadata": incomplete_usage,
        "system_fingerprint_status": fingerprint_status,
    }
    if system_fingerprint is not None:
        evidence["system_fingerprint"] = system_fingerprint
        evidence["system_fingerprint_claim"] = (
            "opaque backend-provided metadata; not a stable server, build, "
            "model, hardware, or reproducibility identity"
        )

    return VllmRequestResult(
        success=True,
        generated_text=text,
        finish_reason=finish_reason,
        backend_finish_reason=backend_finish,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        usage_complete=usage_complete,
        request_wall_time_seconds=wall,
        end_to_end_completion_tps=e2e_tps,
        observed_model=observed_model or config.served_model,
        endpoint_identity=identity,
        request_evidence=evidence,
        incomplete_usage=incomplete_usage,
        failure_class="incomplete_usage_metadata" if incomplete_usage else None,
        failure_detail="usage_fields_incomplete" if incomplete_usage else None,
        system_fingerprint=system_fingerprint,
        system_fingerprint_status=fingerprint_status,
    )


def _stream_result(
    *,
    config: VllmExternalConfig,
    identity: dict[str, Any],
    transmit_start: float,
    observed: "_StreamObservation",
    http_status: int | None = None,
    transport_error: VllmTransportError | None = None,
) -> VllmRequestResult:
    """Build a VllmRequestResult from a completed or failed stream observation."""
    wall = time.monotonic() - transmit_start
    generated_text = "".join(observed.content_parts)
    e2e_tps: float | None = None
    if (
        observed.completion_tokens is not None
        and wall > 0
        and observed.completion_tokens >= 0
    ):
        e2e_tps = float(observed.completion_tokens) / wall
    incomplete_usage = observed.usage_present and not observed.usage_complete
    if not observed.usage_present:
        incomplete_usage = True
    success = (
        observed.done_received
        and observed.finish_reason is not None
        and observed.server_error is None
        and observed.malformed_detail is None
        and transport_error is None
    )
    if transport_error is not None:
        failure_class = transport_error.failure_class
        failure_detail = transport_error.detail
        status = transport_error.http_status
    elif observed.malformed_detail is not None:
        failure_class = "malformed_response"
        failure_detail = observed.malformed_detail
        status = http_status
    elif observed.server_error is not None:
        failure_class = "server_request_error"
        failure_detail = (
            observed.server_error.get("detail")
            if isinstance(observed.server_error, dict)
            else None
        )
        status = http_status
    elif incomplete_usage:
        failure_class = "incomplete_usage_metadata"
        failure_detail = "usage_fields_incomplete"
        status = http_status
    else:
        failure_class = None
        failure_detail = None
        status = http_status

    evidence: dict[str, Any] = {
        "schema_version": VLLM_REQUEST_EVIDENCE_SCHEMA,
        "lifecycle_ownership": config.lifecycle_ownership,
        "streaming": True,
        "transport_mode": STREAM_TRANSPORT_MODE,
        "observation_method": OBSERVATION_METHOD,
        "return_token_ids": True,
        "stream_options": {"include_usage": True},
        "input_form": "chat_messages",
        "system_text": None,
        "user_text": None,
        "requested_served_model": config.served_model,
        "observed_served_model": observed.observed_model or config.served_model,
        "endpoint_identity": identity,
        "http_status": status,
        "finish_reason": observed.finish_reason,
        "backend_finish_reason": observed.finish_reason,
        "prompt_tokens": observed.prompt_tokens,
        "completion_tokens": observed.completion_tokens,
        "usage_complete": observed.usage_complete,
        "token_count_source": (
            "backend_usage" if observed.usage_complete else "backend_usage_partial"
        ),
        "request_wall_time_seconds": wall,
        "request_wall_time_boundary": "request_transmit_to_validated_response",
        "request_transmitted": True,
        "end_to_end_completion_tps": e2e_tps,
        "proxy_bypass_policy": PROXY_BYPASS_POLICY,
        "max_tokens_field": "max_tokens",
        "incomplete_usage_metadata": incomplete_usage,
        "system_fingerprint_status": observed.system_fingerprint_status,
        "time_to_first_token_seconds": (
            observed.first_token["elapsed_seconds"] if observed.first_token else None
        ),
        "first_token_channel": (
            observed.first_token["channel"] if observed.first_token else None
        ),
        "first_token_event_index": (
            observed.first_token["event_index"] if observed.first_token else None
        ),
        "stream_terminal_state": observed._terminal_state,
    }
    if observed.system_fingerprint is not None:
        evidence["system_fingerprint"] = observed.system_fingerprint
        evidence["system_fingerprint_claim"] = (
            "opaque backend-provided metadata; not a stable server, build, "
            "model, hardware, or reproducibility identity"
        )

    return VllmRequestResult(
        success=success,
        generated_text=generated_text,
        finish_reason=observed.finish_reason,
        backend_finish_reason=observed.finish_reason,
        prompt_tokens=observed.prompt_tokens,
        completion_tokens=observed.completion_tokens,
        usage_complete=observed.usage_complete,
        request_wall_time_seconds=wall,
        end_to_end_completion_tps=e2e_tps,
        failure_class=failure_class,
        failure_detail=failure_detail,
        http_status=status,
        observed_model=observed.observed_model or config.served_model,
        endpoint_identity=identity,
        request_evidence=evidence,
        incomplete_usage=incomplete_usage,
        system_fingerprint=observed.system_fingerprint,
        system_fingerprint_status=observed.system_fingerprint_status,
        # Streaming-specific fields.
        streaming=True,
        transport_mode=STREAM_TRANSPORT_MODE,
        time_to_first_token_seconds=(
            observed.first_token["elapsed_seconds"] if observed.first_token else None
        ),
        first_token_channel=(
            observed.first_token["channel"] if observed.first_token else None
        ),
        first_token_event_index=(
            observed.first_token["event_index"] if observed.first_token else None
        ),
        stream_terminal_state=observed._terminal_state,
    )


@dataclass
class _StreamObservation:
    """Accumulated state during one streaming chat-completion observation."""

    transmit_start: float
    content_parts: list[str] = field(default_factory=list)
    reasoning_parts: list[str] = field(default_factory=list)
    first_token: dict[str, Any] | None = None
    finish_reason: str | None = None
    observed_model: str | None = None
    usage_present: bool = False
    usage_complete: bool = False
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    system_fingerprint: str | None = None
    system_fingerprint_status: str = SYSTEM_FINGERPRINT_STATUS_ABSENT
    done_received: bool = False
    server_error: dict[str, Any] | None = None
    malformed_detail: str | None = None
    total_token_ids: int = 0
    event_records: list[dict[str, Any]] = field(default_factory=list)
    _terminal_state: str = "no_events"


def run_chat_completion_stream(
    config: VllmExternalConfig,
    *,
    prompt: str,
    system_prompt: str | None = None,
    vllm_version: str = "unknown",
) -> VllmRequestResult:
    """One streaming text chat-completions request with TTFT measurement.

    Uses the qualified vLLM token-ID extension to establish the first
    generated-token boundary. Preserves authoritative per-event stream
    evidence for TTFT recomputation.
    """
    if not isinstance(prompt, str) or not prompt:
        return _error_result(
            failure_class="unsupported_capability",
            detail="empty_prompt",
            request_transmitted=False,
            streaming=True,
            transport_mode=STREAM_TRANSPORT_MODE,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    started = time.monotonic()
    try:
        endpoint = validate_vllm_endpoint(config.endpoint_url)
    except VllmTransportError as exc:
        return _map_transport_error(
            exc,
            wall_time=time.monotonic() - started,
            request_transmitted=False,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    identity = sanitize_endpoint_identity(endpoint)
    base_path = endpoint.path.rstrip("/")
    if base_path in {"", "/"}:
        chat_path = "/v1/chat/completions"
    elif base_path.endswith("/v1"):
        chat_path = f"{base_path}/chat/completions"
    else:
        chat_path = f"{base_path}/v1/chat/completions"

    transmit_start = time.monotonic()

    messages: list[dict[str, str]] = []
    if isinstance(system_prompt, str) and system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    request_body = {
        "model": config.served_model,
        "messages": messages,
        "max_tokens": int(config.max_tokens),
        "temperature": float(config.temperature),
        "top_p": float(config.top_p),
        "stream": True,
        "return_token_ids": True,
        "stream_options": {"include_usage": True},
    }
    body_bytes = json.dumps(
        request_body, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")

    obs = _StreamObservation(transmit_start=transmit_start)
    transport_error: VllmTransportError | None = None
    http_status: int | None = None

    try:
        for event in http_request_stream(
            endpoint,
            method="POST",
            path=chat_path,
            body=body_bytes,
            connect_timeout=config.connect_timeout,
            request_timeout=config.request_timeout,
            max_response_bytes=config.max_response_bytes,
            max_event_bytes=DEFAULT_MAX_STREAM_EVENT_BYTES,
            max_event_count=DEFAULT_MAX_STREAM_EVENTS,
        ):
            elapsed = event.monotonic_seconds - transmit_start
            rec: dict[str, Any] = {
                "index": event.index,
                "elapsed_seconds": elapsed,
                "kind": "done" if event.is_done else "data",
                "data": event.data,
                "token_ids_count": 0,
                "ttft_trigger": False,
            }
            obs.event_records.append(rec)

            if event.is_done:
                obs.done_received = True
                # Terminal state set by a prior error/malformed must not be
                # overwritten by the trailing [DONE] marker; the server_error
                # or malformed classification is the authoritative terminal
                # state.  A clean [DONE] with no prior error is done_received.
                if obs._terminal_state == "no_events":
                    obs._terminal_state = "done_received"
                break

            if not event.data.strip():
                continue

            try:
                payload = json.loads(event.data)
            except json.JSONDecodeError:
                obs.malformed_detail = "stream_json_decode_error"
                obs._terminal_state = "malformed"
                break
            if not isinstance(payload, dict):
                obs.malformed_detail = "stream_json_not_object"
                obs._terminal_state = "malformed"
                break

            if "error" in payload:
                err = payload["error"]
                if isinstance(err, dict):
                    obs.server_error = {
                        "class": parse_bounded_server_string(
                            err.get("type") or err.get("code") or "unknown",
                            max_length=64,
                        ),
                        "detail": parse_bounded_server_string(
                            str(err.get("message", "")),
                            max_length=256,
                        ),
                    }
                else:
                    obs.server_error = {"class": "unknown", "detail": None}
                obs._terminal_state = "server_error"
                continue

            choices = payload.get("choices")
            if not isinstance(choices, list):
                obs.malformed_detail = "choices_not_list"
                obs._terminal_state = "malformed"
                break
            if len(choices) == 0:
                # Usage-only chunk when stream_options.include_usage is set.
                usage = payload.get("usage")
                if isinstance(usage, dict):
                    pt = usage.get("prompt_tokens")
                    ct = usage.get("completion_tokens")
                    pt_ok = isinstance(pt, int) and not isinstance(pt, bool)
                    ct_ok = isinstance(ct, int) and not isinstance(ct, bool)
                    if pt_ok:
                        obs.prompt_tokens = int(pt)
                    if ct_ok:
                        obs.completion_tokens = int(ct)
                    obs.usage_complete = pt_ok and ct_ok
                    obs.usage_present = True
                fp, fstat = extract_system_fingerprint(payload)
                if fp is not None:
                    obs.system_fingerprint = fp
                    obs.system_fingerprint_status = fstat
                continue

            choice = choices[0]
            if not isinstance(choice, dict):
                obs.malformed_detail = "choice_not_object"
                obs._terminal_state = "malformed"
                break

            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                obs.malformed_detail = "delta_not_object"
                obs._terminal_state = "malformed"
                break

            # Extract token IDs with validation.
            token_ids_raw = choice.get("token_ids")
            token_ids: list[int] = []
            if token_ids_raw is not None:
                if not isinstance(token_ids_raw, list):
                    obs.malformed_detail = "malformed_token_ids"
                    obs._terminal_state = "malformed"
                    break
                token_ids = []
                malformed = False
                for tid in token_ids_raw:
                    if isinstance(tid, int) and not isinstance(tid, bool):
                        token_ids.append(tid)
                    else:
                        malformed = True
                        break
                if malformed:
                    obs.malformed_detail = "malformed_token_ids"
                    obs._terminal_state = "malformed"
                    break
                if len(token_ids) > MAX_TOKEN_IDS_PER_EVENT:
                    obs.malformed_detail = "token_ids_per_event_exceeds_limit"
                    obs._terminal_state = "malformed"
                    break
                obs.total_token_ids += len(token_ids)
                if obs.total_token_ids > MAX_TOKEN_IDS_TOTAL:
                    obs.malformed_detail = "token_ids_total_exceeds_limit"
                    obs._terminal_state = "malformed"
                    break
                rec["token_ids_count"] = len(token_ids)

            # Content and reasoning from delta.
            content = delta.get("content")
            if isinstance(content, str):
                obs.content_parts.append(content)
            elif content is not None:
                obs.malformed_detail = "delta_content_not_string"
                obs._terminal_state = "malformed"
                break
            reasoning = delta.get("reasoning")
            if isinstance(reasoning, str):
                obs.reasoning_parts.append(reasoning)
            elif reasoning is not None:
                obs.malformed_detail = "delta_reasoning_not_string"
                obs._terminal_state = "malformed"
                break

            # TTFT: first token-bearing event wins; later chunks never replace it.
            if token_ids and obs.first_token is None:
                obs.first_token = {
                    "event_index": event.index,
                    "elapsed_seconds": elapsed,
                    "channel": classify_first_generated_token_channel(
                        reasoning, content
                    ),
                    "token_ids_in_event": len(token_ids),
                }
                rec["ttft_trigger"] = True

            # Finish reason.
            fr = choice.get("finish_reason")
            if isinstance(fr, str):
                obs.finish_reason = fr

            # Model identity: contradictory identities fail closed.
            model = payload.get("model")
            if isinstance(model, str):
                if obs.observed_model is None:
                    obs.observed_model = model
                elif obs.observed_model != model:
                    obs.malformed_detail = "served_model_contradiction"
                    obs._terminal_state = "malformed"
                    break

            # System fingerprint.
            fp, fstat = extract_system_fingerprint(payload)
            if fp is not None:
                obs.system_fingerprint = fp
                obs.system_fingerprint_status = fstat
    except VllmTransportError as exc:
        transport_error = exc
        http_status = exc.http_status

    # Terminal-state classification (failure table in the architecture doc).
    if transport_error is not None:
        if obs._terminal_state == "no_events" and obs.event_records:
            # Token (or metadata) then transport failure.
            if transport_error.failure_class == "request_timeout":
                obs._terminal_state = "timeout"
            else:
                obs._terminal_state = "request_error"
        elif not obs.event_records:
            obs._terminal_state = "request_error"
    elif obs.malformed_detail is not None:
        pass  # already classified
    elif obs.server_error is not None:
        pass  # already classified
    elif obs.done_received and obs.finish_reason is None:
        obs.malformed_detail = "finish_reason_missing"
        obs._terminal_state = "malformed"
    elif not obs.done_received:
        obs._terminal_state = "premature_eof"

    # Build the contained stream evidence document whenever any stream event
    # was received (or an HTTP status was observed). Connect failures before
    # any event keep a minimal request-evidence failure record instead.
    stream_ev: dict[str, Any] | None = None
    if obs.event_records:
        vq_admitted, vq_reason = streaming_ttft_version_admitted(vllm_version)
        terminal_rec = {
            "state": obs._terminal_state,
            "finish_reason": obs.finish_reason,
            "usage_present": obs.usage_present,
            "done_received": obs.done_received,
            "server_error": obs.server_error is not None,
            "malformed_event_index": None,
        }
        stream_ev = {
            "schema_version": VLLM_STREAM_EVIDENCE_SCHEMA,
            "transport_mode": STREAM_TRANSPORT_MODE,
            "streaming": True,
            "observation_method": OBSERVATION_METHOD,
            "vllm_version": vllm_version,
            "vllm_version_source": (
                "server_/version" if vllm_version != "unknown" else "unavailable"
            ),
            "version_qualification": {
                "admitted": vq_admitted,
                "rule": vq_reason,
                "observed_vllm_version": vllm_version,
            },
            "return_token_ids": True,
            "stream_options": {"include_usage": True},
            "request_start_relationship": "elapsed_seconds_since_transmit_start",
            "events": obs.event_records,
            "first_token": (
                {
                    "event_index": obs.first_token["event_index"],
                    "elapsed_seconds": obs.first_token["elapsed_seconds"],
                    "channel": obs.first_token["channel"],
                    "token_ids_in_event": obs.first_token["token_ids_in_event"],
                }
                if obs.first_token is not None
                else None
            ),
            "terminal": terminal_rec,
            "failure": {
                "class": (
                    transport_error.failure_class
                    if transport_error is not None
                    else (
                        obs.malformed_detail
                        or (
                            obs.server_error.get("class")
                            if isinstance(obs.server_error, dict)
                            else None
                        )
                    )
                ),
                "detail": (
                    transport_error.detail
                    if transport_error is not None
                    else (
                        obs.malformed_detail
                        or (
                            obs.server_error.get("detail")
                            if isinstance(obs.server_error, dict)
                            else None
                        )
                    )
                ),
            },
        }
        if transport_error is not None:
            stream_ev["failure"]["http_status"] = transport_error.http_status

    if transport_error is not None and not obs.event_records:
        return _error_result(
            failure_class=transport_error.failure_class,
            detail=transport_error.detail,
            endpoint_identity=identity,
            http_status=transport_error.http_status,
            wall_time=time.monotonic() - transmit_start,
            request_transmitted=True,
            streaming=True,
            transport_mode=STREAM_TRANSPORT_MODE,
            vllm_version=vllm_version,
            lifecycle_ownership=config.lifecycle_ownership,
        )

    result = _stream_result(
        config=config,
        identity=identity,
        transmit_start=transmit_start,
        observed=obs,
        http_status=http_status,
        transport_error=transport_error,
    )
    if stream_ev is not None:
        result.stream_evidence = stream_ev
    return result


def build_vllm_metrics(result: VllmRequestResult) -> dict[str, Any]:
    """Additive metrics map; does not claim llama.cpp decode-equivalent throughput."""
    return {
        "prompt_eval_tokens": result.prompt_tokens,
        "prompt_eval_tps": None,
        "generation_tokens": result.completion_tokens,
        # Intentionally null: e2e throughput is not decode-only generation_tps.
        "generation_tps": None,
        "peak_vram_mib": None,
        "vram_headroom_mib": None,
        "request_wall_time_seconds": result.request_wall_time_seconds,
        "end_to_end_completion_tps": result.end_to_end_completion_tps,
        "prompt_tokens_source": (
            "backend_usage" if result.prompt_tokens is not None else "unknown"
        ),
        "completion_tokens_source": (
            "backend_usage" if result.completion_tokens is not None else "unknown"
        ),
        "finish_reason": result.finish_reason,
        "backend_finish_reason": result.backend_finish_reason,
        "usage_complete": result.usage_complete,
        "streaming": result.streaming,
        "time_to_first_token_seconds": result.time_to_first_token_seconds,
        "first_token_channel": result.first_token_channel,
    }


def build_runtime_evidence_document(
    *,
    config: VllmExternalConfig,
    readiness: VllmReadinessResult,
    endpoint_identity: dict[str, Any],
    observed_system_fingerprints: list[str] | None = None,
    streaming_evidence: bool = False,
) -> dict[str, Any]:
    """Build run-level vLLM evidence. server_state is API-ready observation only."""
    vllm_version = readiness.vllm_version if readiness.success else "unknown"
    if readiness.success:
        server_state = readiness.server_state or SERVER_STATE_READY
    else:
        server_state = SERVER_STATE_UNKNOWN
    fingerprints = ordered_unique_fingerprints(observed_system_fingerprints or [])
    doc: dict[str, Any] = {
        "schema_version": VLLM_RUNTIME_EVIDENCE_SCHEMA,
        "lifecycle_ownership": config.lifecycle_ownership,
        "backend": "vllm",
        "proxy_bypass_policy": PROXY_BYPASS_POLICY,
        "endpoint_identity": endpoint_identity,
        "requested_served_model": config.served_model,
        "observed_served_model": readiness.observed_model,
        "observed_served_models": readiness.served_models,
        "readiness_status": "ready" if readiness.success else "failed",
        "readiness_failure_class": readiness.failure_class,
        "readiness_failure_detail": readiness.failure_detail,
        "readiness_wall_time_seconds": readiness.wall_time_seconds,
        "connect_timeout_seconds": config.connect_timeout,
        "request_timeout_seconds": config.request_timeout,
        "max_response_bytes": config.max_response_bytes,
        "vllm_version": vllm_version,
        "vllm_version_source": (
            "server_/version" if vllm_version != "unknown" else "unavailable"
        ),
        # Distinct from readiness_status: ready only after successful models check
        # and served-model presence. Not process ownership, cold/warm, or GPU state.
        "server_state": server_state,
        "server_state_meaning": (
            "api_ready_observation"
            if server_state == SERVER_STATE_READY
            else "unavailable"
        ),
        "streaming": streaming_evidence,
        "authentication": "none",
        "observed_system_fingerprints": fingerprints,
        "system_fingerprint_claim": (
            "opaque backend-provided metadata when present; equality does not "
            "prove identical runtime state; inequality must not be overinterpreted"
        ),
    }
    if streaming_evidence:
        doc["transport_mode"] = STREAM_TRANSPORT_MODE
        doc["vllm_streaming_evidence"] = True
        doc["token_id_extension"] = {"field": "return_token_ids", "value": True}
    return doc


def format_failure_log(result: VllmRequestResult | VllmReadinessResult) -> str:
    """Sanitized transport/error log text (no raw URLs, headers, or bodies)."""
    lines = [
        "llmgauge vllm external adapter",
        f"failure_class={getattr(result, 'failure_class', None) or 'none'}",
        f"failure_detail={getattr(result, 'failure_detail', None) or 'none'}",
        f"http_status={getattr(result, 'http_status', None)}",
    ]
    identity = getattr(result, "endpoint_identity", {}) or {}
    if identity:
        lines.append(
            "endpoint_identity="
            f"scheme={identity.get('scheme')},"
            f"loopback_class={identity.get('loopback_class')},"
            f"port={identity.get('port')}"
        )
    return "\n".join(lines) + "\n"
