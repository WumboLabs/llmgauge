"""Static internal runtime capability registry (architecture §7.1.2, §7.3).

One module-level mapping from backend id to the workflow capabilities each
runtime adapter actually implements. This replaces the duplicated closed
allowlists and the blanket ``reject_unsupported_vllm_command`` gate with a
capability query. The registry is internal, closed, and edited per runtime;
it is not a plugin system and is never user-extensible.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RuntimeCapabilities:
    """Closed workflow-capability flags for one backend adapter."""

    run: bool
    run_batch: bool
    context_ladder: bool
    fit_ladder: bool
    multi_turn: bool
    managed_lifecycle: bool


RUNTIME_CAPABILITIES: dict[str, RuntimeCapabilities] = {
    "llama.cpp": RuntimeCapabilities(
        run=True,
        run_batch=True,
        context_ladder=True,
        fit_ladder=True,
        multi_turn=True,
        managed_lifecycle=True,
    ),
    "vllm": RuntimeCapabilities(
        run=True,
        run_batch=True,
        context_ladder=True,
        fit_ladder=False,
        multi_turn=True,
        managed_lifecycle=True,
    ),
}

# Capability statements recorded when a workflow fails closed for a runtime.
# The vLLM fit-ladder deferral is the accepted DEFERRED_WITH_REASON
# disposition from docs/FIRST_CLASS_RUNTIME_ARCHITECTURE.md §7.3/§13 M5.
CAPABILITY_DEFERRAL_REASONS: dict[tuple[str, str], str] = {
    (
        "vllm",
        "fit_ladder",
    ): (
        "fit-ladder is deferred for backend=vllm with reason: llama.cpp's "
        "fit ladder falls back across context/batch/ubatch/GPU-layer axes "
        "that are direct-process settings; a vLLM server's fit surface is "
        "admission viability and bounded launch configuration "
        "(--max-model-len, --gpu-memory-utilization, --dtype), which needs "
        "its own separately accepted server-fit design. Use `llmgauge run "
        "--backend vllm` (external mode, or --vllm-managed with bounded "
        "launch options) and `run-ladder` for the context-only axis."
    ),
    (
        "vllm",
        "context_ladder_external",
    ): (
        "the context ladder for backend=vllm external mode cannot "
        "establish each rung's requested context: server context is owned "
        "by the operator's launch configuration, and a client-side setting "
        "does not reconfigure a running server. Use --vllm-managed so each "
        "rung launches an owned server with a validated --max-model-len, "
        "or run single prompts against the external server."
    ),
    (
        "vllm",
        "context_ladder_managed_mismatch",
    ): (
        "the context ladder rung cannot be established for this managed "
        "vLLM profile: the profile pins vllm_max_model_len to a value "
        "different from the rung context size, so the owned server would "
        "not run the rung's requested context. Remove the profile's "
        "vllm_max_model_len (the ladder then launches each rung's server "
        "with --max-model-len set to the rung) or ladder only at the "
        "pinned value."
    ),
}


def runtime_capabilities(backend: str) -> RuntimeCapabilities:
    """Return the closed capability set for a normalized backend id."""
    try:
        return RUNTIME_CAPABILITIES[backend]
    except KeyError as exc:  # pragma: no cover - backend admission is upstream
        raise ValueError(f"unknown backend: {backend}") from exc
